"""Retry helper: some local networks/antivirus silently close idle connections to Google APIs
(Windows error 10053). A retry opens a fresh connection. Not needed on Cloud Run."""
import time


def with_retry(fn, *args, attempts=6, **kwargs):
    for i in range(attempts):
        try:
            return fn(*args, **kwargs)
        except Exception as e:  # connection resets surface as RuntimeError/ConnectionError/503
            msg = str(e)
            transient = any(s in msg for s in ("10053", "10054", "Connection aborted", "Stream removed", "503", "UNAVAILABLE"))
            quota = "429" in msg or "Quota exceeded" in msg or "TooManyRequests" in type(e).__name__
            if not (transient or quota) or i == attempts - 1:
                raise
            time.sleep(30 if quota else 1 + i)  # per-minute API quota: wait for the next minute
