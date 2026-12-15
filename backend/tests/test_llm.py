import pytest

from app import llm

CHECKS = [{"name": "GST registration", "status": "FLAG", "reason": "Name differs from the GSTN record", "source": "GSTN"},
          {"name": "PAN", "status": "PASS", "reason": "Matches", "source": "Income Tax"}]
TENDER = {"title": "Tanker transport", "spec": "GST, PAN"}


@pytest.mark.parametrize("tool_calling", [False, True])
@pytest.mark.parametrize("reply", [
    {"choices": []},                    # content-filter reply with no choices
    {"choices": [{"message": None}]},   # message present but null
    {"choices": [{}]},                  # choice with no message
    [],                                 # body that is not an object at all
], ids=["no-choices", "null-message", "no-message", "list-body"])
def test_a_malformed_provider_reply_falls_back_to_the_deterministic_summary(monkeypatch, reply, tool_calling):
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "LLM_TOOL_CALLING", tool_calling)
    monkeypatch.setattr(llm, "_post", lambda payload: reply)
    out = llm.reason(TENDER, "Acme Logistics", CHECKS, 89, "Needs review")
    assert out["ai_source"] == "deterministic"
    assert out["ai_reasoning"].startswith(llm.deterministic_summary("Acme Logistics", CHECKS, 89, "Needs review"))
    assert "Reasoning layer unavailable this run" in out["ai_reasoning"]
