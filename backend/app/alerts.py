"""
Alerts. When ALERT_URL is set (an ntfy topic, or anything that takes a plain
text POST), an unexpected error sends one short line there, and so does a
daily total that is used up.

A crash line holds the error type, the route and the place in our code. It never
holds the error message, the request, a file name or anything a person typed or
uploaded, because messages can quote their input.
"""
import os
import time
import traceback
import urllib.request

ALERT_URL = os.environ.get("ALERT_URL", "").strip()
QUIET_SECONDS = 3600  # the same line is sent once an hour per server instance
_sent: dict = {}


def notice(text: str) -> None:
    line = f"Procurement Pilot ({os.environ.get('VERCEL_ENV', 'local')}): {text}"
    print(f"[alert] {line}", flush=True)
    if not ALERT_URL or time.time() - _sent.get(line, 0) < QUIET_SECONDS:
        return
    _sent[line] = time.time()
    try:
        urllib.request.urlopen(urllib.request.Request(ALERT_URL, data=line.encode(), method="POST"), timeout=3).close()
    except Exception as e:
        print(f"[alert] not sent: {type(e).__name__}", flush=True)


def crash(exc: BaseException, route: str) -> None:
    ours = [f for f in traceback.extract_tb(exc.__traceback__) if f"{os.sep}app{os.sep}" in f.filename]
    place = f"{os.path.basename(ours[-1].filename)}:{ours[-1].lineno}" if ours else "unknown place"
    notice(f"{type(exc).__name__} in {route} at {place}")
