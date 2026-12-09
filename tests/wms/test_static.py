"""The React app is served with the right caching, and the install-as-app files are reachable."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from wms.config import get_settings
from wms.main import create_app


@pytest.fixture()
def site(tmp_path, db_session):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "icons").mkdir()
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "assets" / "index-abc123.js").write_text("console.log(1)")
    (dist / "sw.js").write_text("self.addEventListener('fetch', () => {})")
    (dist / "manifest.webmanifest").write_text('{"name": "Warehouse Control"}')
    (dist / "icons" / "icon-192.png").write_bytes(b"\\x89PNG")
    settings = get_settings().model_copy(update={"frontend_dist": str(dist)})
    return TestClient(create_app(settings, start_background=False))


def test_hashed_assets_are_cached_for_a_year(site):
    r = site.get("/assets/index-abc123.js")
    assert r.status_code == 200 and "immutable" in r.headers["cache-control"] and "31536000" in r.headers["cache-control"]


def test_app_shell_service_worker_and_manifest_are_always_rechecked(site):
    for path in ("/", "/orders", "/sw.js", "/manifest.webmanifest"):
        r = site.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", path
    assert site.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
    assert site.get("/icons/icon-192.png").headers["cache-control"] == "public, max-age=86400"


def test_real_build_has_the_install_files():
    dist = Path(__file__).resolve().parents[2] / "frontend" / "public"
    import json
    m = json.loads((dist / "manifest.webmanifest").read_text())
    assert m["display"] == "standalone" and m["start_url"] == "/"
    sizes = {i["sizes"] for i in m["icons"]}
    assert {"192x192", "512x512"} <= sizes and any(i.get("purpose") == "maskable" for i in m["icons"])
    for i in m["icons"]:
        assert (dist / i["src"].lstrip("/")).is_file()
    sw = (dist / "sw.js").read_text()
    assert '"/api/"' in sw  # API responses are never cached
