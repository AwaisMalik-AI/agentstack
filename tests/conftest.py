"""Ensure settings exist before any `app` import (models pull in database engine)."""

import os

# Force valid Postgres URL for Settings validation (no DB connection in these unit tests).
os.environ["DATABASE_URL"] = "postgresql://agentstack:agentstack@127.0.0.1:5432/agentstack"
os.environ["SECRET_KEY"] = "pytest-secret-key-32-chars-minimum!"
