from types import SimpleNamespace

import app.dm_service as dm_service


class FakeResponse:
    def __init__(self, status_code, json_data=None, headers=None):
        self.status_code = status_code
        self._json_data = json_data or {}
        self.headers = headers or {}

    def json(self):
        return self._json_data


def test_send_dm_retries_500(monkeypatch):
    responses = [
        FakeResponse(500),
        FakeResponse(202, {"dm_id": "dm-1", "status": "queued"}),
    ]
    calls = []

    monkeypatch.setattr(dm_service.httpx, "post", lambda *a, **k: calls.append(1) or responses.pop(0))
    monkeypatch.setattr(dm_service.time, "sleep", lambda _: None)
    monkeypatch.setattr(dm_service, "PSEUDOGRAM_API_KEY", "secret")

    response = dm_service.send_dm("u1", "hello", "c1", "idem-1")

    assert response.status_code == 202
    assert len(calls) == 2


def test_send_dm_respects_retry_after(monkeypatch):
    responses = [
        FakeResponse(429, headers={"Retry-After": "3"}),
        FakeResponse(202, {"dm_id": "dm-2", "status": "queued"}),
    ]
    waits = []

    monkeypatch.setattr(dm_service.httpx, "post", lambda *a, **k: responses.pop(0))
    monkeypatch.setattr(dm_service.time, "sleep", lambda value: waits.append(value))

    response = dm_service.send_dm("u1", "hello", "c1", "idem-2")

    assert response.status_code == 202
    assert waits[0] == 3
