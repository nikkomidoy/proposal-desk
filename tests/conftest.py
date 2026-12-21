import threading
import time
from urllib.parse import urlsplit

import httpx2
import pytest
import uvicorn

from desk.models import FreelancerProfile

from . import fake_upwork


@pytest.fixture(scope="session")
def _server():
    server = uvicorn.Server(
        uvicorn.Config(
            fake_upwork.build_app(), host="127.0.0.1", port=fake_upwork.PORT, log_level="error"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started:
        assert time.time() < deadline, "fake Upwork did not start"
        time.sleep(0.05)
    yield
    server.should_exit = True
    thread.join(5)


@pytest.fixture
def upwork(_server, settings, monkeypatch):
    settings.UPWORK_MCP_URL = f"{fake_upwork.BASE}/mcp"
    monkeypatch.setenv("ANTHROPIC_BASE_URL", fake_upwork.BASE)
    fake_upwork.state.reset()
    return fake_upwork.state


@pytest.fixture
def client(admin_client):
    return admin_client


@pytest.fixture
def connected(client, upwork):
    """Signed in to the fake Upwork through the real OAuth flow, with a filled-in profile."""
    profile = FreelancerProfile.load()
    profile.name = "Sam"
    profile.experience = "Built a scheduling API in Django on AWS."
    profile.save()
    url = client.post("/api/upwork/connect").json()["url"]
    back = urlsplit(httpx2.get(url).headers["location"])
    response = client.get(f"{back.path}?{back.query}")
    assert response.status_code == 302
    return upwork
