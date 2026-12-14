"""Secrets that travel in URLs, kept out of the logs.

A Face ID terminal posts every scan to `/api/v1/devices/hik/<token>/`: the token is the terminal's
credential, and gunicorn's access log (the request line, `%(r)s`), Django's "Not Found: <path>" and
"Internal Server Error: <path>" would print it in full on every request. Telegram's launch data
(`initData`, `tgWebAppData`, its `hash`) travels in request bodies here, but is cut too should it
ever appear in a query string, as are a query's `secret`, `token`, `passphrase` and `password`
(the Ko‘z video relay's auth calls carry its secret so, docs/KOZ.md §13.5). `redact(text)` keeps
the first 4 characters of each:

    redact("POST /api/v1/devices/hik/AbCdEfGhIjKlMnOpQrStUvWx/ HTTP/1.1")
        -> "POST /api/v1/devices/hik/AbCd…/ HTTP/1.1"

Wired in two places: `RedactSecrets`, the filter on the console handler (config/settings/base.py
LOGGING), and gunicorn's access log (config/gunicorn.conf.py `logger_class`). Plain Python, no
Django: gunicorn loads it before Django is set up.
"""

import logging
import re

KEEP = 4
CUT = "…"
DEVICE_TOKEN = re.compile(r"(/devices/hik/)([^/?#\s\"']+)")
QUERY_SECRET = re.compile(
    r"(?i)((?:^|[?&;\s])(?:initData|init_data|tgWebAppData|hash|secret|token|passphrase|password)=)"
    r"([^&#\s\"']+)"
)


def _short(match: re.Match) -> str:
    value = match.group(2)
    return match.group(1) + (value[:KEEP] + CUT if len(value) > KEEP else value)


def redact(text):
    """`text` with every terminal token and Telegram launch value cut to its first 4 characters;
    anything that isn't a string comes back as it is."""
    if not isinstance(text, str) or ("/devices/hik/" not in text and "=" not in text):
        return text
    return QUERY_SECRET.sub(_short, DEVICE_TOKEN.sub(_short, text))


class RedactSecrets(logging.Filter):
    """A logging filter: every record leaves with `redact` applied to its message (its arguments
    folded in, so a path given as an argument is cut too). Never drops a record."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a broken format string is the formatter's problem, not ours
            return True
        clean = redact(message)
        if clean != message:
            record.msg, record.args = clean, ()
        return True
