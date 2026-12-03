"""Provider choice for outbound email: Mailgun first, Postmark as fallback."""
import httpx
import pytest

from app.core.config import settings
from app.services import email as email_mod


class _Resp:
    def __init__(self, status, payload=None, text=""):
        self.status_code = status
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


def _fake_client(calls, answers):
    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kw):
            calls.append((url, kw))
            for prefix, resp in answers.items():
                if url.startswith(prefix):
                    if isinstance(resp, Exception):
                        raise resp
                    return resp
            raise AssertionError(f"unexpected url {url}")

    return _Client


def _service(monkeypatch, *, mailgun_key="", domain="", region="us", postmark=""):
    monkeypatch.setattr(settings, "MAILGUN_API_KEY", mailgun_key)
    monkeypatch.setattr(settings, "MAILGUN_DOMAIN", domain)
    monkeypatch.setattr(settings, "MAILGUN_REGION", region)
    monkeypatch.setattr(settings, "POSTMARK_API_KEY", postmark)
    monkeypatch.setattr(settings, "EMAIL_FROM", "dev@watchsphere.io")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    return email_mod.EmailService()


MG_US = "https://api.mailgun.net"
MG_EU = "https://api.eu.mailgun.net"
PM = "https://api.postmarkapp.com"
PM_OK = _Resp(200, {"ErrorCode": 0})


async def _send(svc):
    return await svc._send_email("a@b.com", "Code", "<p>1</p>", "1")


@pytest.mark.asyncio
async def test_mailgun_used_when_configured(monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", _fake_client(calls, {MG_US: _Resp(200), PM: PM_OK}))
    svc = _service(monkeypatch, mailgun_key="k", domain="mg.watchsphere.io", postmark="p")
    assert await _send(svc) is True
    assert len(calls) == 1
    url, kw = calls[0]
    assert url == f"{MG_US}/v3/mg.watchsphere.io/messages"
    assert kw["auth"] == ("api", "k")
    assert kw["data"]["from"] == "WatchSphere <dev@watchsphere.io>"
    assert kw["data"]["to"] == "a@b.com"


@pytest.mark.asyncio
async def test_eu_region_uses_eu_endpoint(monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", _fake_client(calls, {MG_EU: _Resp(200)}))
    svc = _service(monkeypatch, mailgun_key="k", domain="mg.watchsphere.io", region="EU ")
    assert await _send(svc) is True
    assert calls[0][0].startswith(MG_EU + "/v3/")


@pytest.mark.asyncio
async def test_falls_back_to_postmark_when_mailgun_refuses(monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", _fake_client(
        calls, {MG_US: _Resp(403, text="Domain not verified"), PM: PM_OK}))
    svc = _service(monkeypatch, mailgun_key="k", domain="mg.watchsphere.io", postmark="p")
    assert await _send(svc) is True
    assert [c[0].split("/")[2] for c in calls] == ["api.mailgun.net", "api.postmarkapp.com"]


@pytest.mark.asyncio
async def test_falls_back_to_postmark_when_mailgun_unreachable(monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", _fake_client(
        calls, {MG_US: httpx.ConnectError("down"), PM: PM_OK}))
    svc = _service(monkeypatch, mailgun_key="k", domain="mg.watchsphere.io", postmark="p")
    assert await _send(svc) is True
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_mailgun_failure_without_postmark_is_reported(monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", _fake_client(calls, {MG_US: _Resp(401)}))
    svc = _service(monkeypatch, mailgun_key="k", domain="mg.watchsphere.io")
    assert await _send(svc) is False


@pytest.mark.asyncio
async def test_postmark_only_when_mailgun_incomplete(monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", _fake_client(calls, {PM: PM_OK}))
    svc = _service(monkeypatch, mailgun_key="k", domain="", postmark="p")
    assert await _send(svc) is True
    assert calls[0][0] == f"{PM}/email"


@pytest.mark.asyncio
async def test_no_provider_fails_in_production(monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "AsyncClient", _fake_client(calls, {}))
    svc = _service(monkeypatch)
    assert await _send(svc) is False
    assert calls == []
