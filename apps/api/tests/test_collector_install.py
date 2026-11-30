import io
import tarfile

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_install_script_is_served_without_login_and_without_secrets():
    r = client.get("/collector/install.sh")
    assert r.status_code == 200
    assert r.text.startswith("#!/bin/sh")
    assert "\r" not in r.text
    assert "wd_" not in r.text.replace("wd_...", "")  # no real token inside


def test_bundle_has_only_collector_code():
    r = client.get("/collector/bundle.tgz")
    assert r.status_code == 200
    names = tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz").getnames()
    assert "requirements.txt" in names and "collector/main.py" in names
    assert all(n == "requirements.txt" or (n.startswith("collector/") and n.endswith(".py")) for n in names)
    assert not any(".env" in n or "deploy" in n.split("/")[-1].replace("deploy.py", "") for n in names)


def test_cors_preflight_allows_every_method_the_dashboard_uses():
    for method in ("DELETE", "PATCH", "PUT", "POST"):
        r = client.options("/sites/x", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": method, "Access-Control-Request-Headers": "authorization"})
        assert r.status_code == 200 and method in r.headers["access-control-allow-methods"], method
