from app.services.crew_runtime import CrewRuntime


def test_support_crew_fallback():
    result = CrewRuntime().run("support", "Customer cannot reset password")
    assert result.crew == "support"
    assert len(result.steps) == 3
    assert result.final
    assert result.handoff_memory
