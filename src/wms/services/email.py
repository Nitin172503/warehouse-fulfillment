"""Outgoing email through Resend (https://resend.com), using only the standard library.

Optional: without WMS_EMAIL_API_KEY nothing is sent and callers fall back to showing links on
screen. Sending never raises: failures are logged and reported to the caller as False.
"""

from __future__ import annotations

import html
import json
import logging
import urllib.error
import urllib.request

from ..config import get_settings

log = logging.getLogger("wms.email")
API = "https://api.resend.com/emails"


def configured() -> bool:
    s = get_settings()
    return bool(s.email_api_key and s.email_from)


def send(to: str | list[str], subject: str, text: str, *, button: tuple[str, str] | None = None) -> bool:
    """Send a short plain email (with an HTML version). Returns True if the provider accepted it."""
    s = get_settings()
    recipients = [to] if isinstance(to, str) else [t for t in to if t]
    if not configured() or not recipients:
        return False
    body_html = "".join(f"<p>{html.escape(p)}</p>" for p in text.split("\n\n"))
    if button:
        label, url = button
        body_html += (f'<p><a href="{html.escape(url)}" style="display:inline-block;background:#01ffc3;color:#021f28;'
                      f'padding:10px 18px;border-radius:8px;font-weight:700;text-decoration:none">{html.escape(label)}</a></p>'
                      f'<p style="color:#4b6f77;font-size:12px">Or open: {html.escape(url)}</p>')
        text += f"\n\n{label}: {url}"
    page = (f'<div style="font-family:Montserrat,Arial,sans-serif;color:#021f28;max-width:560px">'
            f'<p style="font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#0b8f8a;font-size:12px">'
            f'Warehouse Control</p>{body_html}</div>')
    payload = json.dumps({"from": s.email_from, "to": recipients, "subject": subject, "html": page, "text": text}).encode()
    req = urllib.request.Request(API, data=payload, method="POST", headers={
        "Authorization": f"Bearer {s.email_api_key}", "Content-Type": "application/json", "User-Agent": "warehouse-control"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return 200 <= r.status < 300
    except urllib.error.HTTPError as e:
        log.warning("email to %d recipient(s) rejected: HTTP %s %s", len(recipients), e.code, e.read()[:200])
    except Exception as e:  # noqa: BLE001 - network problems must not break the request
        log.warning("email not sent: %s", e)
    return False
