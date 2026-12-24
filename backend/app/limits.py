"""
Counted limits: wrong sign-ins per 15 minutes, and per day the model, document
reading, translation and evaluations.

Counts live in the database, so every server instance sees the same number. A
person is a keyed hash of the network address, never the address itself, and
rows older than a week are deleted. If the count can't be read, the request goes
through: a counter must never take the workstation down.

  LIMITS   override, "name=per person/everyone,..." e.g. LIMITS=ai=100/600,upload=40/120
  AI_OFF   1 switches the model, document reading and translation off (redeploy to apply)
"""
import hashlib
import hmac
import ipaddress
import os
from datetime import datetime, timedelta, timezone

from fastapi import Request

from . import alerts
from .auth import JWT_SECRET, USERS
from .db import get_db

IST = timezone(timedelta(hours=5, minutes=30))
WRONG_TRIES = 10
TRY_MINUTES = 15
KEEP_DAYS = 7
# name: (per person, everyone) per day in India. Translation counts characters, and only new ones.
DAILY = {"ai": (100, 600), "upload": (40, 120), "translate": (30_000, 60_000), "evaluate": (200, 2000)}
for _entry in filter(None, os.environ.get("LIMITS", "").replace(" ", "").split(",")):
    _name, _, _pair = _entry.partition("=")
    _person, _, _all = _pair.partition("/")
    if _name in DAILY and _person.isdigit() and _all.isdigit():
        DAILY[_name] = (int(_person), int(_all))
AI_OFF = os.environ.get("AI_OFF", "").strip().lower() in ("1", "on", "true", "yes")


def _person(request: Request) -> str:
    """Vercel sets x-forwarded-for itself, so a caller can't choose it. An IPv6 home gets one count, not 2^64."""
    ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (request.client.host if request.client else "")
    try:
        if ipaddress.ip_address(ip).version == 6:
            ip = str(ipaddress.ip_network(f"{ip}/64", strict=False))
    except ValueError:
        pass
    return hmac.new(JWT_SECRET.encode(), ip.encode(), hashlib.sha256).hexdigest()[:20]


def _add(conn, period: str, name: str, amount: int = 1) -> int:
    return conn.execute(
        "INSERT INTO usage_counts (period, name, n) VALUES (?,?,?) "
        "ON CONFLICT (period, name) DO UPDATE SET n = usage_counts.n + excluded.n RETURNING n",
        (period, name, amount)).fetchone()["n"]


def take(request: Request, name: str, amount: int = 1) -> bool:
    """Count one use. False when this person or everyone together is over today's limit, or the switch is off."""
    if AI_OFF and name != "evaluate":
        return False
    per_person, everyone = DAILY[name]
    now = datetime.now(IST)
    today = now.date().isoformat()
    try:
        with get_db() as conn:
            # The person is counted first, so one person over the limit can't use up everybody's share.
            if _add(conn, today, f"{name}:{_person(request)}", amount) > per_person:
                return False
            total = _add(conn, today, name, amount)
            if total == amount:  # first use of the day
                conn.execute("DELETE FROM usage_counts WHERE period < ?", ((now - timedelta(days=KEEP_DAYS)).date().isoformat(),))
        if total - amount <= everyone < total:  # true once a day
            alerts.notice(f"today's total for {name} is used up")
        return total <= everyone
    except Exception as e:
        print(f"[limits] not counted: {type(e).__name__}", flush=True)
        return True


def _sign_in_key(request: Request, username: str) -> tuple[str, str]:
    now = datetime.now(IST)
    window = now.replace(minute=now.minute - now.minute % TRY_MINUTES).strftime("%Y-%m-%dT%H:%M")
    return window, f"signin:{username if username in USERS else '-'}:{_person(request)}"


def sign_in_allowed(request: Request, username: str) -> bool:
    """Counted before the password is checked, per account and network, so nobody can lock an account for others."""
    try:
        with get_db() as conn:
            return _add(conn, *_sign_in_key(request, username)) <= WRONG_TRIES
    except Exception as e:
        print(f"[limits] not counted: {type(e).__name__}", flush=True)
        return True


def sign_in_worked(request: Request, username: str) -> None:
    try:
        with get_db() as conn:
            conn.execute("DELETE FROM usage_counts WHERE period=? AND name=?", _sign_in_key(request, username))
    except Exception as e:
        print(f"[limits] not cleared: {type(e).__name__}", flush=True)
