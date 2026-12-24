"""Counted limits, the short error answer and crash alerts.

Every test uses its own network address, so the counts never mix.
"""
import io
import urllib.error

import pytest
from fastapi.testclient import TestClient

from app import alerts, limits, llm, main, sarvam
from app.db import get_db

from .test_api import OFF, client

VALVES = {"tender_id": "pipeline-valves", "bidder_name": "Petrotech Valve Industries Private Limited"}
SAMPLE = open(main.FRONTEND_DIR / "samples" / "petrotech-registration-sample.pdf", "rb").read()


def sign_in(user, password, ip):
    return client.post("/api/auth/login", json={"username": user, "password": password}, headers={"X-Forwarded-For": ip})


def at(ip):
    return {**OFF, "X-Forwarded-For": ip}


def upload(ip, blob=SAMPLE):
    return client.post("/api/documents/extract", data=VALVES, files={"file": ("bid.pdf", blob, "application/pdf")}, headers=at(ip))


@pytest.fixture
def daily(monkeypatch):
    with get_db() as conn:
        conn.execute("DELETE FROM usage_counts")
    monkeypatch.setattr(limits, "DAILY", dict(limits.DAILY))
    return limits.DAILY


def test_wrong_tries_are_limited_per_account_and_network():
    for _ in range(limits.WRONG_TRIES):
        assert sign_in("officer1", "nope", "10.0.0.1").status_code == 401
    r = sign_in("officer1", "nope", "10.0.0.1")
    assert r.status_code == 429 and "Wait 15 minutes" in r.json()["detail"]
    assert sign_in("officer1", "officer123", "10.0.0.1").status_code == 429  # the right password doesn't end the wait
    assert sign_in("approver1", "approver123", "10.0.0.1").status_code == 200  # other accounts still work here
    assert sign_in("officer1", "officer123", "10.0.0.2").status_code == 200  # and the account works elsewhere


def test_a_correct_sign_in_starts_the_count_again():
    for _ in range(3):
        for _ in range(limits.WRONG_TRIES - 1):
            assert sign_in("officer1", "nope", "10.0.0.3").status_code == 401
        assert sign_in("officer1", "officer123", "10.0.0.3").status_code == 200


def test_made_up_accounts_share_one_count():
    codes = [sign_in(f"nobody{i}", "x", "10.0.0.4").status_code for i in range(limits.WRONG_TRIES + 1)]
    assert codes == [401] * limits.WRONG_TRIES + [429]


def test_one_ipv6_home_is_one_person():
    for i in range(limits.WRONG_TRIES):
        assert sign_in("officer1", "nope", f"2001:db8:1:2::{i + 1:x}").status_code == 401
    assert sign_in("officer1", "nope", "2001:db8:1:2:ffff::9").status_code == 429
    assert sign_in("officer1", "nope", "2001:db8:1:3::1").status_code == 401


def test_evaluation_keeps_working_when_the_model_limit_is_reached(monkeypatch, daily):
    daily["ai"] = (2, 100)
    calls = []
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "_post", lambda payload: calls.append(1) or {"choices": [{"message": {"content": "Looks fine."}}]})
    out = [client.get("/api/evaluate-seed", params=VALVES, headers=at("10.0.1.1")).json() for _ in range(3)]
    assert [o["ai_source"].split(":")[0] for o in out] == ["model", "model", "deterministic"]
    assert "today's limit" in out[2]["ai_reasoning"] and len(calls) == 2
    assert out[2]["compliance_score"] == out[0]["compliance_score"] == 100


def test_uploads_are_limited_per_person_and_for_everyone(daily, capsys):
    daily["upload"] = (2, 3)
    assert [upload("10.0.2.1").status_code for _ in range(3)] == [200, 200, 429]
    assert [upload("10.0.2.2").status_code for _ in range(2)] == [200, 429]  # 3 for everyone; the refused one did not count
    r = upload("10.0.2.3")
    assert r.status_code == 429 and r.json()["detail"] == main.UPLOADS_USED
    assert capsys.readouterr().out.count("today's total for upload is used up") == 1  # said once, not for every refusal


def test_translation_counts_new_characters_only(monkeypatch, daily):
    daily["translate"] = (30, 100)
    monkeypatch.setattr(sarvam, "configured", lambda: True)
    monkeypatch.setattr(sarvam, "_translate_raw", lambda text, target: text.replace("line", "rekha"))

    def ask(*texts):
        return client.post("/api/translate", json={"target": "hi-IN", "texts": list(texts)}, headers=at("10.0.3.1"))
    first = "limit test line number one"
    assert ask(first).json()["translations"] == ["limit test rekha number one"]
    for _ in range(3):
        assert ask(first).json()["cached"] == 1  # known lines stay free
    second = "limit test line number two"
    r = ask(first, second).json()  # what does not fit stays in English, what is known is still translated
    assert r["translations"] == ["limit test rekha number one", second]
    assert (r["translated"], r["cached"], r["failed"]) == (0, 1, 1) and "stay in English" in r["note"]
    assert ask("two").json()["translated"] == 1  # the refused line did not use up the day


def test_the_day_never_goes_past_the_translation_total(monkeypatch, daily):
    sent = []
    monkeypatch.setattr(sarvam, "configured", lambda: True)
    monkeypatch.setattr(sarvam, "_translate_raw", lambda text, target: sent.append(len(text)) or text)
    for i in range(30):  # thirty people, one new line each
        client.post("/api/translate", json={"target": "ta-IN", "texts": [f"visitor {i} reads a new line of forty letters"]},
                    headers=at(f"10.0.8.{i}"))
    assert 400 < sum(sent) <= daily["translate"][1] == 500


def test_scanned_pages_have_their_own_total(monkeypatch, daily):
    pages = []
    monkeypatch.setattr(sarvam, "configured", lambda: True)
    monkeypatch.setattr(sarvam, "parse_pdf", lambda blob: pages.append(1) or [(1, "GSTIN 24AAACP1234A1Z5")])
    scan = open(main.FRONTEND_DIR / "samples" / "ratnagiri-registration-scanned-sample.pdf", "rb").read()
    said = [upload("10.0.9.1", scan).json()["summary"] for _ in range(3)]
    assert ["today's limit" in s for s in said] == [False, False, True] and len(pages) == 2


def test_reading_a_tender_counts_as_a_model_answer(monkeypatch, daily):
    daily["ai"] = (1, 1)
    calls = []
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "_post", lambda payload: calls.append(1) or {"choices": [{"message": {"content": "[]"}}]})
    tender = open(main.FRONTEND_DIR / "samples" / "tanker-transport-tender-sample.pdf", "rb").read()
    for _ in range(2):
        r = client.post("/api/rulebooks/extract", data={"tender_id": "tanker-transport"},
                        files={"file": ("t.pdf", tender, "application/pdf")}, headers=at("10.0.10.1"))
        assert r.status_code == 200 and r.json()["rules"]
    assert len(calls) == 1


def test_the_switch_turns_the_paid_parts_off(monkeypatch, daily):
    monkeypatch.setattr(limits, "AI_OFF", True)
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "_post", lambda payload: pytest.fail("the model was called"))
    r = client.get("/api/evaluate-seed", params=VALVES, headers=at("10.0.4.1")).json()
    assert r["ai_source"] == "deterministic" and r["compliance_score"] == 100
    assert upload("10.0.4.1").status_code == 429


def test_a_broken_counter_never_stops_the_app(monkeypatch):
    def broken():
        raise RuntimeError("database away")
    monkeypatch.setattr(limits, "get_db", broken)
    assert sign_in("officer1", "officer123", "10.0.5.1").status_code == 200
    assert upload("10.0.5.1").status_code == 200
    # Without a count nothing that costs credits is sent.
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "_post", lambda payload: pytest.fail("the model was called"))
    assert client.get("/api/evaluate-seed", params=VALVES, headers=at("10.0.5.1")).json()["ai_source"] == "deterministic"


def test_no_address_is_stored():
    sign_in("officer1", "nope", "203.0.113.77")
    with get_db() as conn:
        names = [r["name"] for r in conn.execute("SELECT name FROM usage_counts").fetchall()]
    assert names and not any("203.0.113.77" in n for n in names)


def test_very_long_input_is_refused():
    assert sign_in("officer1", "x" * 5000, "10.0.6.1").status_code == 422
    body = {**VALVES, "decision": "Hold for Review", "override_reason": "x" * 5000}
    assert client.post("/api/officer-decision", json=body, headers=OFF).status_code == 422


def test_only_our_own_site_may_call_the_api_from_a_browser():
    own = "https://procurement-pilot-sih.vercel.app"
    assert client.get("/api/health", headers={"Origin": own}).headers["access-control-allow-origin"] == own
    assert "access-control-allow-origin" not in client.get("/api/health", headers={"Origin": "https://example.org"}).headers


def test_provider_text_stays_out_of_the_answer(monkeypatch, capsys):
    def refuse(payload):
        body = io.BytesIO(b'{"error": {"code": "invalid_request", "message": "you sent: private words"}}')
        raise urllib.error.HTTPError("https://api.example", 400, "bad", {}, body)
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "_post", refuse)
    out = llm.reason({"title": "t", "spec": "s"}, "Acme", [], 100, "Compliant")
    assert "private words" not in out["ai_reasoning"] and "400" not in out["ai_reasoning"]
    log = capsys.readouterr().out
    assert "HTTP 400 invalid_request" in log and "private words" not in log


def test_a_crash_gives_a_short_answer_and_an_alert_without_content(monkeypatch, capsys):
    sent = []

    class Done:
        def close(self):
            pass
    monkeypatch.setattr(alerts, "ALERT_URL", "https://alerts.example/topic")
    monkeypatch.setattr(alerts, "_sent", {})
    monkeypatch.setattr(alerts.urllib.request, "urlopen", lambda req, timeout: sent.append(req.data.decode()) or Done())

    def boom(tender_id, tender):
        raise ValueError("private words typed by a person")
    monkeypatch.setattr(main.collusion, "screen", boom)
    c = TestClient(main.app)
    for _ in range(2):
        r = c.get("/api/collusion-check", params={"tender_id": "pipeline-valves"}, headers=OFF)
        assert r.status_code == 500 and r.json() == {"detail": "Something went wrong on our side. Try again in a minute."}
    assert len(sent) == 1 and sent[0].startswith("Procurement Pilot (local): ValueError in /api/collusion-check at main.py:")
    assert "private words" not in sent[0] + capsys.readouterr().out
