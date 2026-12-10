"""Browser security headers for every response.

The Content-Security-Policy only lets the page run its own scripts (plus the two small inline
scripts in index.html and offline.html, allowed by hash), load fonts from Google Fonts, and talk to
this server. If someone ever manages to slip HTML into a product name or a note, the browser still
refuses to run it. The API docs page (/api/docs) loads Swagger from a CDN, so it gets no CSP.
"""
from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S | re.I)


def inline_script_hashes(dist: Path) -> list[str]:
    """CSP hashes of the inline scripts in the built HTML files, so they keep working after a rebuild."""
    hashes: set[str] = set()
    for page in ("index.html", "offline.html"):
        file = dist / page
        if file.is_file():
            for body in INLINE_SCRIPT.findall(file.read_text(encoding="utf-8")):
                digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
                hashes.add(f"'sha256-{digest}'")
    return sorted(hashes)


def content_security_policy(dist: Path) -> str:
    scripts = " ".join(["'self'", *inline_script_hashes(dist)])
    return "; ".join([
        "default-src 'self'",
        f"script-src {scripts}",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' data: https://fonts.gstatic.com",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",           # the camera scanner
        "connect-src 'self'",                # the API and live updates (same-origin WebSocket)
        "worker-src 'self'",
        "manifest-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])


def security_headers(dist: Path, *, https: bool) -> tuple[dict[str, str], str]:
    """(headers for every response, the CSP for app pages)."""
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Permissions-Policy": "camera=(self), microphone=(), geolocation=(), payment=(), usb=()",
        "Cross-Origin-Opener-Policy": "same-origin",
    }
    if https:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers, content_security_policy(dist)
