"""Sarvam replies that are not what the API promises, with urlopen faked (no network, no key needed)."""
import io
import urllib.request

import pytest

from app import sarvam


class _Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def replies(monkeypatch):
    def use(body: bytes):
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _Reply(body))
    return use


def test_a_200_that_is_not_json_raises_a_sarvam_error(replies):
    replies(b"<html><body>Bad gateway</body></html>")
    with pytest.raises(sarvam.SarvamError, match="not JSON"):
        sarvam._request("POST", "/translate", body=b"{}")


def test_translate_many_falls_back_to_english_on_a_non_json_reply(replies):
    replies(b"<html>maintenance</html>")
    out = sarvam.translate_many(["Bid rejected", "EMD missing"], "hi-IN", workers=1)
    assert out["results"] == {"Bid rejected": "Bid rejected", "EMD missing": "EMD missing"}
    assert out["failed"] == 2 and out["translated"] == 0


def test_a_json_reply_still_parses(replies):
    replies(b'{"translated_text": "ok"}')
    assert sarvam._request("POST", "/translate", body=b"{}") == {"translated_text": "ok"}
