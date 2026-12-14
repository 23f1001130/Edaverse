"""The server-funded "hosted" AI provider: key stays server-side, model is fixed, quota enforced."""
import pytest

from app.routers import ai as ai_router
from app.services import hosted_ai
from tests.test_audit_regressions import client, _upload, _token  # noqa: F401  (fixture reuse)


@pytest.fixture
def calls(monkeypatch):
    seen = []

    async def fake_stream(messages, provider, model, api_key):
        seen.append((provider, model, api_key))
        yield "Looks good."

    async def no_tool(*a, **k):
        return None

    monkeypatch.setattr(ai_router, "stream_ai", fake_stream)
    monkeypatch.setattr(ai_router, "_dataframe_tool_answer", no_tool)
    monkeypatch.setenv("HOSTED_AI_API_KEY", "server-secret")
    monkeypatch.setenv("HOSTED_AI_PROVIDER", "groq")
    monkeypatch.setenv("HOSTED_AI_DAILY_LIMIT", "2")
    monkeypatch.delenv("HOSTED_AI_MODEL", raising=False)
    hosted_ai._reset_for_tests()
    yield seen
    hosted_ai._reset_for_tests()


def _chat(client, did, headers=None, **extra):
    body = {"provider": "hosted", "messages": [{"role": "user", "content": "Summarise the risks in this data"}], **extra}
    return client.post(f"/api/datasets/{did}/chat", json=body, headers=headers or {})


def test_status_reports_hosted_without_leaking_key(client, calls):
    status = client.get("/api/ai/status").json()["hosted"]
    assert status == {"available": True, "model": "openai/gpt-oss-120b", "daily_limit": 2, "remaining": 2}
    assert "server-secret" not in client.get("/api/ai/status").text


def test_hosted_uses_server_key_and_ignores_client_model_and_key(client, calls):
    did = _upload(client)
    r = _chat(client, did, model="gpt-4.1", api_key="attacker-key")
    assert r.status_code == 200 and "Looks good." in r.text
    assert calls == [("groq", "openai/gpt-oss-120b", "server-secret")]


def test_hosted_daily_quota_is_enforced_per_visitor(client, calls):
    did = _upload(client)
    assert _chat(client, did).status_code == 200
    assert _chat(client, did).status_code == 200
    blocked = _chat(client, did)
    assert blocked.status_code == 429 and "free edaverse AI" in blocked.json()["detail"]
    assert client.get("/api/ai/status").json()["hosted"]["remaining"] == 0
    # A signed-in user has a separate, larger allowance.
    alice = _token("alice")
    mine = _upload(client, headers=alice)
    assert _chat(client, mine, headers=alice).status_code == 200


def test_factual_and_cached_answers_do_not_spend_quota(client, calls):
    did = _upload(client)
    body = {"provider": "hosted", "messages": [{"role": "user", "content": "how many rows"}]}
    for _ in range(4):
        assert client.post(f"/api/datasets/{did}/chat", json=body).status_code == 200
    for _ in range(3):
        r = client.post(f"/api/datasets/{did}/insight", json={"provider": "hosted"})
        assert r.status_code == 200 and r.json()["insight"] == "Looks good."
    assert len(calls) == 1
    assert client.get("/api/ai/status").json()["hosted"]["remaining"] == 1


def test_hosted_unavailable_without_server_key(client, calls, monkeypatch):
    monkeypatch.delenv("HOSTED_AI_API_KEY")
    assert client.get("/api/ai/status").json()["hosted"] == {"available": False}
    did = _upload(client)
    assert _chat(client, did).status_code == 503
    assert calls == []


def test_provider_failure_refunds_the_free_request(client, calls, monkeypatch):
    async def broken(messages, provider, model, api_key):
        raise ValueError("Provider error 404: model_not_found")
        yield  # pragma: no cover

    monkeypatch.setattr(ai_router, "stream_ai", broken)
    did = _upload(client)
    r = client.post(f"/api/datasets/{did}/insight", json={"provider": "hosted"})
    assert r.status_code == 502 and "no longer offers this model" in r.json()["detail"]
    chat = _chat(client, did)
    assert "no longer offers this model" in chat.text
    assert client.get("/api/ai/status").json()["hosted"]["remaining"] == 2


@pytest.mark.parametrize("question", [
    "Churn rate by contract type",
    "Average b per a",
    "Compare c across b",
    "What is the distribution of c",
])
def test_two_column_questions_are_not_answered_by_single_column_shortcuts(client, calls, question):
    did = _upload(client)
    body = {"provider": "hosted", "messages": [{"role": "user", "content": question}]}
    r = client.post(f"/api/datasets/{did}/chat", json=body)
    assert "typed as" not in r.text and "Looks good." in r.text
    assert len(calls) == 1


def test_simple_column_questions_still_use_instant_answers(client, calls):
    did = _upload(client)
    for q, expected in [("what type is column b", "b is typed as"), ("how many rows", "7"), ("missing values in a", "a has")]:
        r = client.post(f"/api/datasets/{did}/chat", json={"provider": "hosted", "messages": [{"role": "user", "content": q}]})
        assert expected in r.text, (q, r.text)
    assert calls == []
