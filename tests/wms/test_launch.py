"""Launch readiness: browser security headers and friendly errors."""
from pathlib import Path

from fastapi.testclient import TestClient

from wms.headers import content_security_policy, inline_script_hashes


def test_security_headers_on_pages_and_api(client):
    for path in ("/", "/api/health", "/inventory"):
        r = client.get(path)
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        assert r.headers["X-Frame-Options"] == "DENY"
        assert "camera=(self)" in r.headers["Permissions-Policy"]
        csp = r.headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
        assert "'unsafe-eval'" not in csp


def test_api_docs_keep_working_without_csp(client):
    r = client.get("/api/docs")
    assert r.status_code == 200
    assert "Content-Security-Policy" not in r.headers
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_hsts_only_over_https(client, monkeypatch):
    assert "Strict-Transport-Security" not in client.get("/api/health").headers
    from wms.config import get_settings
    from wms.main import create_app
    monkeypatch.setattr(get_settings(), "cookie_secure", True)
    with TestClient(create_app(start_background=False)) as c:
        assert "max-age=31536000" in c.get("/api/health").headers["Strict-Transport-Security"]


def test_inline_scripts_are_allowed_by_hash(tmp_path: Path):
    (tmp_path / "index.html").write_text("<html><script>var a = 1;</script><script type=module src=/x.js></script></html>")
    (tmp_path / "offline.html").write_text("<script>reload()</script>")
    hashes = inline_script_hashes(tmp_path)
    assert len(hashes) == 2 and all(h.startswith("'sha256-") for h in hashes)
    assert all(h in content_security_policy(tmp_path) for h in hashes)


def test_unexpected_errors_get_a_plain_message(app):
    def boom():
        raise RuntimeError("secret internal detail")
    app.add_api_route("/api/boom", boom)
    app.router.routes.insert(0, app.router.routes.pop())  # ahead of the front-end catch-all

    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/api/boom")
    assert r.status_code == 500
    body = r.json()["detail"]
    assert "Something went wrong" in body and "reference" in body
    assert "secret internal detail" not in body
