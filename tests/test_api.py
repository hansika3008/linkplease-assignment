import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app import main, models
from app.database import Base, SessionLocal, engine


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # Tests use the existing application database configuration but clear the
    # tables before each test so the assertions are deterministic.
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    for table in (
        models.DMJob,
        models.DuplicateEvent,
        models.DeletedComment,
        models.Event,
        models.Rule,
    ):
        db.query(table).delete()
    db.commit()
    db.close()

    monkeypatch.setattr(main, "PSEUDOGRAM_API_KEY", "test-secret")

    class FakeResponse:
        status_code = 202
        headers = {}

        def json(self):
            return {"dm_id": "dm_test", "status": "queued"}

    class FakeStatusResponse:
        status_code = 200

        def json(self):
            return {"dm_id": "dm_test", "status": "delivered"}

    monkeypatch.setattr(main, "send_dm", lambda **kwargs: FakeResponse())
    monkeypatch.setattr(main, "get_dm_status", lambda dm_id: FakeStatusResponse())
    monkeypatch.setattr(main.time, "sleep", lambda _: None)

    return TestClient(main.app)


def signed_headers(payload):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(b"test-secret", raw, hashlib.sha256).hexdigest()
    return {
        "X-PseudoGram-Signature": f"sha256={signature}",
        "Content-Type": "application/json",
    }, raw


def test_rule_creation(client):
    response = client.post(
        "/rules",
        json={"keyword": "PRICE", "dm_message": "price list"},
    )
    assert response.status_code == 201
    assert response.json()["keyword"] == "PRICE"


def test_invalid_signature_rejected(client):
    payload = {"event_id": "evt1", "event_type": "comment.created", "data": {}}
    response = client.post(
        "/webhook",
        content=json.dumps(payload),
        headers={"X-PseudoGram-Signature": "sha256=bad"},
    )
    assert response.status_code == 401


def test_duplicate_webhook_blocked(client):
    client.post(
        "/rules",
        json={"keyword": "PRICE", "dm_message": "price list"},
    )
    payload = {
        "event_id": "evt-dup",
        "event_type": "comment.created",
        "data": {
            "comment_id": "c1",
            "text": "price please",
            "from": {"user_id": "u1", "username": "user"},
        },
    }
    headers, raw = signed_headers(payload)
    first = client.post("/webhook", content=raw, headers=headers)
    second = client.post("/webhook", content=raw, headers=headers)
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"


def test_deleted_before_created_prevents_job(client):
    client.post(
        "/rules",
        json={"keyword": "PRICE", "dm_message": "price list"},
    )

    deleted = {
        "event_id": "evt-del",
        "event_type": "comment.deleted",
        "data": {"comment_id": "c-del"},
    }
    headers, raw = signed_headers(deleted)
    assert client.post("/webhook", content=raw, headers=headers).status_code == 200

    created = {
        "event_id": "evt-create-after-delete",
        "event_type": "comment.created",
        "data": {
            "comment_id": "c-del",
            "text": "PRICE",
            "from": {"user_id": "u1", "username": "user"},
        },
    }
    headers, raw = signed_headers(created)
    response = client.post("/webhook", content=raw, headers=headers)
    assert response.status_code == 200
    assert response.json()["jobs_created"] == 0


def test_stats_shape(client):
    response = client.get("/stats")
    assert response.status_code == 200
    assert set(response.json()) == {
        "sent",
        "failed",
        "queued",
        "duplicates_blocked",
    }


def test_case_insensitive_matching(client):
    client.post(
        "/rules",
        json={"keyword": "PRICE", "dm_message": "price list"},
    )
    payload = {
        "event_id": "evt-case",
        "event_type": "comment.created",
        "data": {
            "comment_id": "c-case",
            "text": "please send me the price",
            "from": {"user_id": "u-case", "username": "user"},
        },
    }
    headers, raw = signed_headers(payload)
    response = client.post("/webhook", content=raw, headers=headers)
    assert response.status_code == 200
    assert response.json()["jobs_created"] == 1


def test_same_user_rule_is_only_queued_once(client):
    client.post(
        "/rules",
        json={"keyword": "PRICE", "dm_message": "price list"},
    )

    for number in (1, 2):
        payload = {
            "event_id": f"evt-repeat-{number}",
            "event_type": "comment.created",
            "data": {
                "comment_id": f"c-repeat-{number}",
                "text": "PRICE",
                "from": {"user_id": "u-repeat", "username": "user"},
            },
        }
        headers, raw = signed_headers(payload)
        response = client.post("/webhook", content=raw, headers=headers)
        assert response.status_code == 200

    stats = client.get("/stats").json()
    assert stats["duplicates_blocked"] >= 1
