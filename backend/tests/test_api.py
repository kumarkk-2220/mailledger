from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import JobRun, Transaction
from tests.fake_mailbox import FakeMailbox
from tests.test_sync import hdfc_upi, run_sync


@pytest.fixture()
def client(session):
    from app.main import create_app

    return TestClient(create_app())


def test_full_api_flow(client, session, settings):
    st = client.get("/api/auth/status").json()
    assert st["has_users"] is False and st["registration_open"] is True

    r = client.post("/api/auth/register", json={"email": "me@example.com", "password": "correct horse battery",
                                                "full_name": "Kambaloori Prasanna Kumar"})
    assert r.status_code == 201 and r.json()["is_admin"] is True
    assert client.get("/api/auth/me").json()["full_name"] == "Kambaloori Prasanna Kumar"

    r = client.patch("/api/auth/me", json={"name_aliases": ["Prasanna", "K Prasanna Kumar"]})
    assert r.json()["name_aliases"] == ["K Prasanna Kumar", "Prasanna"]

    # simulate a connected mailbox + sync
    from app.core.security import encrypt_json
    from app.db.models import MailAccount, User

    user = session.scalar(select(User))
    acc = MailAccount(user_id=user.id, provider="imap", auth_type="app_password", email_address="me@example.com",
                      credentials_enc=encrypt_json({"username": "x", "password": "y"}), sync_cursor={})
    session.add(acc)
    session.commit()
    box = FakeMailbox()
    box.add(hdfc_upi("450.00", "swiggy@icici", "SWIGGY", "600000000100", hours_ago=3))
    box.add(hdfc_upi("120.00", "chai@icici", "CHAIPOINT", "600000000101", hours_ago=2))
    run_sync(session, settings, user, box)

    page = client.get("/api/transactions").json()
    assert page["total"] == 2
    unassigned = client.get("/api/transactions", params={"category_id": -1}).json()
    assert unassigned["total"] == 1
    tid = unassigned["items"][0]["id"]

    cats = client.get("/api/categories").json()
    food = next(c for c in cats if c["name"] == "Food & Dining")
    r = client.patch(f"/api/transactions/{tid}", json={"category_id": food["id"], "apply_to_merchant": True,
                                                       "user_notes": "morning tea"})
    assert r.status_code == 200 and r.json()["user_category_id"] == food["id"]
    detail = client.get(f"/api/transactions/{tid}").json()
    assert detail["user_notes"] == "morning tea" and detail["email_body_text"] and len(detail["sources"]) == 1
    assert any(rule["pattern"] == "CHAIPOINT" for rule in client.get("/api/rules").json())

    summary = client.get("/api/analytics/summary").json()
    assert summary["spent"] == 570.0 and summary["unassigned"] == 0
    ts = client.get("/api/analytics/timeseries", params={"granularity": "quarter", "group_by": "category"}).json()
    assert ts["keys"] == ["Food & Dining"]
    assert client.get("/api/analytics/breakdown", params={"by": "merchant"}).json()[0]["label"] == "SWIGGY"
    assert client.get("/api/analytics/filters").json()["banks"] == ["HDFC Bank"]

    # settings: allowed and rejected overrides
    r = client.put("/api/settings", json={"sync": {"interval_minutes": 15, "lookback_days": 45}})
    assert r.status_code == 200
    eff = client.get("/api/settings").json()["effective"]
    assert eff["sync.interval_minutes"] == 15 and eff["sync.lookback_days"] == 45
    assert client.put("/api/settings", json={"database": {"url": "x"}}).status_code == 422
    assert "security.jwt_secret" not in client.get("/api/settings").json()["server"]

    # manual sync is queued for the worker; jobs list shows history
    assert client.post("/api/sync").status_code == 202
    assert session.scalar(select(JobRun).where(JobRun.status == "queued")) is not None
    assert len(client.get("/api/jobs").json()) >= 2

    csv_text = client.get("/api/transactions/export.csv").text
    assert "SWIGGY" in csv_text and "Food & Dining" in csv_text

    # auth boundaries (first let the "worker" finish the queued job so login queues a fresh one)
    for j in session.scalars(select(JobRun).where(JobRun.status == "queued")):
        j.status = "success"
    session.commit()
    client.post("/api/auth/logout")
    assert client.get("/api/transactions").status_code == 401
    assert client.post("/api/auth/login", json={"email": "me@example.com", "password": "nope-nope-nope"}).status_code == 401
    r = client.post("/api/auth/login", json={"email": "me@example.com", "password": "correct horse battery"})
    assert r.status_code == 200
    assert session.scalar(select(JobRun).where(JobRun.trigger == "login")) is not None  # reconcile on login


def test_form_posts_are_rejected(client):
    r = client.post("/api/auth/login", data={"email": "a@b.c", "password": "x"})
    assert r.status_code == 415


def test_users_cannot_see_each_other(client, session, settings):
    client.post("/api/auth/register", json={"email": "a@example.com", "password": "correct horse battery"})
    other = TestClient(client.app)
    other.post("/api/auth/register", json={"email": "b@example.com", "password": "correct horse battery"})
    from app.db.models import User

    a = session.scalar(select(User).where(User.email == "a@example.com"))
    t = Transaction(user_id=a.id, txn_datetime=__import__("datetime").datetime.now(), direction="debit", amount=1)
    session.add(t)
    session.commit()
    assert other.get(f"/api/transactions/{t.id}").status_code == 404
    assert other.get("/api/transactions").json()["total"] == 0
