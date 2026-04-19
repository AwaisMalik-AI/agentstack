"""Specialized support agents built on AgentStack primitives (LLM, persistence, Celery)."""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.support import (
    CRMContact,
    Conversation,
    ConversationStatus,
    KnowledgeChunk,
    KnowledgeDocument,
    Ticket,
    TicketPriority,
    TicketStatus,
)
from app.services.support_chroma import query_similar, upsert_chunks
from app.services.support_embeddings import (
    cosine_similarity,
    embed_query,
    embed_texts,
    json_to_vector,
    vector_to_json,
)
from app.usecases.support.llm_utils import complete_text, extract_json_object

logger = logging.getLogger(__name__)

ROUTER_SYSTEM = """You are a routing model for a SaaS customer support platform.
Classify the user's latest message into exactly one intent:
- support: product help, how-to, troubleshooting, account access issues
- sales: pricing, plans, demos, upgrades, feature comparison
- billing: invoices, refunds, payment failures, subscription charges
- general: greetings, small talk, unclear or multi-topic
- escalation: explicit request for human, legal threat, abuse, severe outage

Choose the single best next_agent to handle this turn:
- knowledge: answer from documentation / policies (default for support, general)
- crm: lead enrichment, contact updates, sales-related CRM signals
- ticket: create or update support tickets, billing disputes needing tracking
- followup: user asks to be contacted later or scheduling
- escalation: immediate human handoff (do not try to resolve with docs)

Respond with ONLY valid JSON (no markdown) in this shape:
{"intent":"support|sales|billing|general|escalation","next_agent":"knowledge|crm|ticket|followup|escalation","confidence":0.0-1.0,"reasoning":"short"}
"""

ESCALATION_KEYWORDS = (
    "lawyer",
    "lawsuit",
    "sue",
    "refund now",
    "chargeback",
    "fraud",
    "cancel everything",
    "speak to a human",
    "real person",
    "manager",
    "escalate",
)

SUPERVISOR_SYSTEM = """You are a QA supervisor for AI customer support.
Given the latest customer message and the proposed bot reply, decide the action:
- send: reply is accurate, safe, and appropriately scoped
- escalate: needs a human (policy risk, anger, legal, unclear commitments)
- review: reply is weak or may be wrong; provide a safer modified_response

Return ONLY JSON:
{"action":"send|escalate|review","reason":"short","modified_response":"optional improved reply if review else empty string","confidence":0.0-1.0}
"""


def _chunk_text(text: str, max_tokens: int = 400, overlap: int = 40) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    try:
        import tiktoken

        enc = tiktoken.get_encoding("cl100k_base")
        ids = enc.encode(text)
        if not ids:
            return []
        parts: list[str] = []
        start = 0
        n = len(ids)
        while start < n:
            end = min(start + max_tokens, n)
            parts.append(enc.decode(ids[start:end]))
            if end >= n:
                break
            start = max(end - overlap, start + 1)
        return parts
    except Exception:
        size, ov = 500, 50
        chunks: list[str] = []
        i = 0
        n = len(text)
        while i < n:
            end = min(i + size, n)
            chunks.append(text[i:end])
            if end >= n:
                break
            i = max(end - ov, i + 1)
        return chunks


class SupportRouterAgent:
    """Classifies intent and selects the next specialist."""

    def route(
        self,
        message: str,
        conversation_history: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        user_prompt = f"Latest customer message:\n{message.strip()}"
        raw = complete_text(ROUTER_SYSTEM, user_prompt, conversation_history=conversation_history, temperature=0.1)
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        try:
            data = extract_json_object(raw)
        except (ValueError, json.JSONDecodeError) as e:
            logger.warning("Router JSON parse failed, using fallback: %s", e)
            data = {
                "intent": "general",
                "next_agent": "knowledge",
                "confidence": 0.4,
                "reasoning": "Fallback routing after parse error",
            }
        intent = str(data.get("intent", "general")).lower()
        next_agent = str(data.get("next_agent", "knowledge")).lower()
        valid_intents = {"support", "sales", "billing", "general", "escalation"}
        valid_agents = {"knowledge", "crm", "ticket", "followup", "escalation"}
        if intent not in valid_intents:
            intent = "general"
        if next_agent not in valid_agents:
            next_agent = "knowledge"
        try:
            confidence = float(data.get("confidence", 0.7))
        except (TypeError, ValueError):
            confidence = 0.5
        confidence = max(0.0, min(1.0, confidence))
        reasoning = str(data.get("reasoning", ""))[:2000]
        return {
            "next_agent": next_agent,
            "intent": intent,
            "confidence": confidence,
            "reasoning": reasoning,
            "execution_time_ms": elapsed_ms,
        }


class KnowledgeRAGAgent:
    """Ingest, embed, Chroma upsert, semantic search, grounded answers with citations."""

    def ingest_document(
        self,
        db: Session,
        content: str,
        title: str,
        doc_type: str,
        source_url: str | None,
    ) -> uuid.UUID:
        doc = KnowledgeDocument(
            title=title,
            content=content,
            doc_type=doc_type,
            chunk_count=0,
            source_url=source_url,
            is_active=True,
        )
        db.add(doc)
        db.flush()

        parts = _chunk_text(content)
        if not parts:
            parts = [content[:500]] if content else ["(empty document)"]

        vectors = embed_texts(parts)
        chunk_rows: list[KnowledgeChunk] = []
        embeddings_for_chroma: list[list[float]] = []
        documents_for_chroma: list[str] = []
        metadatas: list[dict[str, Any]] = []
        chunk_ids: list[uuid.UUID] = []

        for idx, piece in enumerate(parts):
            row_vec = vectors[idx] if idx < len(vectors) else vectors[0]
            cid = uuid.uuid4()
            chunk_rows.append(
                KnowledgeChunk(
                    id=cid,
                    document_id=doc.id,
                    content=piece,
                    embedding_vector=vector_to_json(np.asarray(row_vec, dtype=np.float32)),
                    chunk_index=idx,
                    extra_metadata={"title": title, "doc_type": doc_type},
                ),
            )
            chunk_ids.append(cid)
            embeddings_for_chroma.append(np.asarray(row_vec, dtype=np.float32).astype(float).tolist())
            documents_for_chroma.append(piece)
            metadatas.append(
                {
                    "document_id": str(doc.id),
                    "title": title,
                    "chunk_index": idx,
                },
            )

        db.add_all(chunk_rows)
        doc.chunk_count = len(chunk_rows)
        db.flush()
        try:
            upsert_chunks(chunk_ids, embeddings_for_chroma, documents_for_chroma, metadatas)
        except Exception as e:
            logger.warning("Chroma upsert failed (chunks still in Postgres): %s", e)
        logger.info("Ingested document %s with %s chunks", doc.id, len(chunk_rows))
        return doc.id

    def search(self, db: Session, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        qvec = embed_query(query)
        qlist = qvec.astype(float).tolist()
        ranked: list[tuple[uuid.UUID, float, KnowledgeChunk]] = []

        chroma_hits = query_similar(qlist, top_k=top_k * 2)
        if chroma_hits:
            id_map = {uuid.UUID(cid): score for cid, score in chroma_hits}
            if id_map:
                result = db.scalars(
                    select(KnowledgeChunk)
                    .options(selectinload(KnowledgeChunk.document))
                    .where(KnowledgeChunk.id.in_(id_map.keys())),
                ).all()
                for ch in result:
                    if ch.document and ch.document.is_active:
                        ranked.append((ch.id, id_map.get(ch.id, 0.0), ch))
                ranked.sort(key=lambda x: x[1], reverse=True)
        else:
            result = db.scalars(
                select(KnowledgeChunk).options(selectinload(KnowledgeChunk.document)).limit(2500),
            ).all()
            chunks = [c for c in result if c.document and c.document.is_active]
            scored: list[tuple[float, KnowledgeChunk]] = []
            for ch in chunks:
                try:
                    v = json_to_vector(ch.embedding_vector)
                    scored.append((cosine_similarity(qvec, v), ch))
                except Exception:
                    continue
            scored.sort(key=lambda x: x[0], reverse=True)
            ranked = [(c.id, s, c) for s, c in scored[: top_k * 2]]

        out: list[dict[str, Any]] = []
        for _cid, score, ch in ranked[:top_k]:
            doc = ch.document
            out.append(
                {
                    "chunk_id": str(ch.id),
                    "document_id": str(ch.document_id),
                    "title": doc.title if doc else "",
                    "content": ch.content,
                    "score": float(score),
                    "source_url": doc.source_url if doc else None,
                    "chunk_index": ch.chunk_index,
                },
            )
        return out

    def answer(
        self,
        db: Session,
        query: str,
        conversation_history: list[dict[str, str]] | None = None,
        top_k: int = 5,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        hits = self.search(db, query, top_k=top_k)
        if not hits:
            return {
                "answer": (
                    "I could not find relevant documentation for that question yet. "
                    "A human agent can help — say **escalate** if you need a person."
                ),
                "sources": [],
                "execution_time_ms": int((time.perf_counter() - start) * 1000),
            }
        context_blocks = []
        citations = []
        for i, h in enumerate(hits, start=1):
            context_blocks.append(f"[{i}] ({h['title']}) {h['content']}")
            citations.append(
                {
                    "index": i,
                    "document_id": h["document_id"],
                    "title": h["title"],
                    "source_url": h["source_url"],
                    "score": h["score"],
                },
            )
        system = """You are AgentStack Support, a careful customer support assistant.
Use ONLY the provided context snippets to answer. If the answer is not in the context, say you do not know from docs and offer escalation.
Cite sources inline like [1], [2] matching the bracketed context numbers. Be concise and actionable."""
        user_prompt = "Context:\n" + "\n\n".join(context_blocks) + "\n\nUser question:\n" + query.strip()
        answer_text = complete_text(system, user_prompt, conversation_history=conversation_history, temperature=0.2)
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return {
            "answer": answer_text.strip(),
            "sources": citations,
            "execution_time_ms": elapsed_ms,
        }


class CRMAgent:
    """Contacts, lead scoring, conversation summary sync."""

    def create_or_update_contact(
        self,
        db: Session,
        email: str,
        *,
        name: str | None = None,
        phone: str | None = None,
        company: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> CRMContact:
        email_norm = email.strip().lower()
        contact = db.scalars(select(CRMContact).where(CRMContact.email == email_norm)).first()
        now = datetime.now(UTC)
        if contact is None:
            contact = CRMContact(
                email=email_norm,
                name=name,
                phone=phone,
                company=company,
                lead_score=0,
                tags=list(tags or []),
                interaction_count=1,
                last_interaction=now,
                extra_metadata=dict(metadata or {}),
            )
            db.add(contact)
            db.flush()
            return contact
        if name:
            contact.name = name
        if phone:
            contact.phone = phone
        if company:
            contact.company = company
        if tags is not None:
            merged = set(contact.tags or [])
            merged.update(tags)
            contact.tags = list(merged)
        if metadata:
            base = dict(contact.extra_metadata or {})
            base.update(metadata)
            contact.extra_metadata = base
        contact.interaction_count = (contact.interaction_count or 0) + 1
        contact.last_interaction = now
        db.flush()
        return contact

    def update_lead_score(self, db: Session, email: str, signals: dict[str, Any]) -> CRMContact:
        email_norm = email.strip().lower()
        contact = db.scalars(select(CRMContact).where(CRMContact.email == email_norm)).first()
        if contact is None:
            contact = self.create_or_update_contact(db, email_norm)
        delta = 0
        weights = {
            "pricing_page_view": 5,
            "demo_request": 25,
            "high_intent_keyword": 10,
            "negative_sentiment": -5,
            "billing_issue": -3,
        }
        for key, val in signals.items():
            if isinstance(val, bool) and val and key in weights:
                delta += weights[key]
            elif key == "custom_delta" and isinstance(val, (int, float)):
                delta += int(val)
        contact.lead_score = max(0, min(100, (contact.lead_score or 0) + delta))
        db.flush()
        return contact

    def sync_conversation_summary(self, db: Session, conversation_id: uuid.UUID) -> dict[str, Any]:
        conv = db.scalars(
            select(Conversation)
            .options(selectinload(Conversation.messages))
            .where(Conversation.id == conversation_id),
        ).first()
        if conv is None:
            raise ValueError("Conversation not found")
        lines = []
        for m in sorted(conv.messages or [], key=lambda x: x.created_at):
            lines.append(f"{m.role.value}: {m.content[:2000]}")
        transcript = "\n".join(lines)[-12000:]
        system = (
            "Summarize the customer situation for a CRM timeline in 3-6 bullet points. "
            "No PII beyond what is already present."
        )
        summary_text = complete_text(system, f"Transcript:\n{transcript}", temperature=0.2)
        email = (conv.customer_email or "").strip().lower()
        if email:
            contact = self.create_or_update_contact(
                db,
                email,
                name=conv.customer_name,
                metadata={"last_conversation_id": str(conv.id)},
            )
            meta = dict(contact.extra_metadata or {})
            timelines = list(meta.get("conversation_summaries", []))
            timelines.append(
                {
                    "conversation_id": str(conv.id),
                    "summary": summary_text.strip(),
                    "at": datetime.now(UTC).isoformat(),
                },
            )
            meta["conversation_summaries"] = timelines[-20:]
            contact.extra_metadata = meta
            db.flush()
        return {"conversation_id": str(conv.id), "summary": summary_text.strip()}


class TicketAgent:
    """Tickets linked to conversations: create, escalate, resolve, patch."""

    def create_ticket(
        self,
        db: Session,
        conversation_id: uuid.UUID,
        title: str,
        description: str,
        priority: TicketPriority = TicketPriority.medium,
        assigned_to: uuid.UUID | None = None,
    ) -> Ticket:
        conv = db.get(Conversation, conversation_id)
        if conv is None:
            raise ValueError("Conversation not found")
        ticket = Ticket(
            conversation_id=conversation_id,
            title=title.strip()[:512],
            description=description.strip(),
            status=TicketStatus.open,
            priority=priority,
            assigned_to=assigned_to,
        )
        db.add(ticket)
        if conv.status not in (ConversationStatus.escalated, ConversationStatus.closed):
            conv.status = ConversationStatus.escalated
        db.flush()
        return ticket

    def escalate_ticket(self, db: Session, ticket_id: uuid.UUID, reason: str) -> Ticket:
        ticket = db.get(Ticket, ticket_id)
        if ticket is None:
            raise ValueError("Ticket not found")
        ticket.status = TicketStatus.escalated
        extra = (ticket.description or "") + f"\n\n[Escalation {datetime.now(UTC).isoformat()}]\n{reason.strip()}"
        ticket.description = extra[:65000]
        conv = db.get(Conversation, ticket.conversation_id)
        if conv:
            conv.status = ConversationStatus.escalated
        db.flush()
        return ticket

    def resolve_ticket(self, db: Session, ticket_id: uuid.UUID, resolution: str) -> Ticket:
        ticket = db.get(Ticket, ticket_id)
        if ticket is None:
            raise ValueError("Ticket not found")
        now = datetime.now(UTC)
        ticket.status = TicketStatus.resolved
        ticket.resolution = resolution.strip()
        ticket.resolved_at = now
        db.flush()
        return ticket

    def update_ticket_fields(
        self,
        db: Session,
        ticket_id: uuid.UUID,
        *,
        status: TicketStatus | None = None,
        priority: TicketPriority | None = None,
        assigned_to: uuid.UUID | None = None,
        resolution: str | None = None,
    ) -> Ticket:
        ticket = db.get(Ticket, ticket_id)
        if ticket is None:
            raise ValueError("Ticket not found")
        if status is not None:
            ticket.status = status
            if status in (TicketStatus.resolved, TicketStatus.closed) and ticket.resolved_at is None:
                ticket.resolved_at = datetime.now(UTC)
        if priority is not None:
            ticket.priority = priority
        if assigned_to is not None:
            ticket.assigned_to = assigned_to
        if resolution is not None:
            ticket.resolution = resolution
        db.flush()
        return ticket


class FollowUpAgent:
    """Celery-delayed follow-ups and draft replies."""

    def schedule_followup(self, conversation_id: uuid.UUID, delay_hours: float, message: str) -> str:
        from app.tasks.support_tasks import scheduled_followup

        countdown = max(1, int(delay_hours * 3600))
        async_result = scheduled_followup.apply_async(
            args=[str(conversation_id), message],
            countdown=countdown,
        )
        logger.info("Scheduled follow-up task %s for conversation %s", async_result.id, conversation_id)
        return str(async_result.id)

    def draft_response(
        self,
        conversation_history: list[dict[str, str]],
        context: str,
    ) -> str:
        system = (
            "You are drafting a concise customer support reply. "
            "Use the context and stay aligned with brand-safe, helpful tone."
        )
        user_prompt = f"Context:\n{context}\n\nDraft a reply given the recent conversation."
        return complete_text(system, user_prompt, conversation_history=conversation_history, temperature=0.4)


def _looks_like_ungrounded_claim(reply: str) -> bool:
    lower = reply.lower()
    risky = ("guarantee", "100%", "definitely refund", "we will refund", "i promise", "legal advice")
    if any(r in lower for r in risky) and not re.search(r"\[\d+\]", reply):
        return True
    return False


class SupervisorAgent:
    """Quality gate: confidence, sentiment signals, escalation keywords, LLM verdict."""

    def evaluate(
        self,
        conversation: Conversation,
        latest_message: str,
        agent_response: str,
        *,
        router_confidence: float | None = None,
    ) -> dict[str, Any]:
        start = time.perf_counter()
        text = (latest_message or "").lower()
        for kw in ESCALATION_KEYWORDS:
            if kw in text:
                return {
                    "action": "escalate",
                    "reason": f"Keyword trigger: {kw}",
                    "modified_response": "",
                    "confidence": 0.9,
                    "execution_time_ms": int((time.perf_counter() - start) * 1000),
                }
        if router_confidence is not None and router_confidence < 0.35:
            return {
                "action": "review",
                "reason": "Low routing confidence",
                "modified_response": agent_response,
                "confidence": router_confidence,
                "execution_time_ms": int((time.perf_counter() - start) * 1000),
            }
        if _looks_like_ungrounded_claim(agent_response):
            return {
                "action": "review",
                "reason": "Potential unsupported claim detected",
                "modified_response": (
                    "I want to make sure you get the right answer. "
                    "Let me connect you with a teammate who can confirm the details."
                ),
                "confidence": 0.55,
                "execution_time_ms": int((time.perf_counter() - start) * 1000),
            }
        user_prompt = f"Latest customer message:\n{latest_message}\n\nProposed bot reply:\n{agent_response}\n"
        raw = complete_text(SUPERVISOR_SYSTEM, user_prompt, temperature=0.1)
        try:
            data = extract_json_object(raw)
        except Exception as e:
            logger.warning("Supervisor JSON parse failed: %s", e)
            data = {"action": "send", "reason": "parse_fallback", "modified_response": "", "confidence": 0.5}
        action = str(data.get("action", "send")).lower()
        if action not in {"send", "escalate", "review"}:
            action = "send"
        reason = str(data.get("reason", ""))[:1500]
        modified = str(data.get("modified_response", "")).strip()
        try:
            conf = float(data.get("confidence", 0.75))
        except (TypeError, ValueError):
            conf = 0.5
        conf = max(0.0, min(1.0, conf))
        return {
            "action": action,
            "reason": reason,
            "modified_response": modified,
            "confidence": conf,
            "execution_time_ms": int((time.perf_counter() - start) * 1000),
        }
