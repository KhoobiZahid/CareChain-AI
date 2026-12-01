"""In-app notifications: events, privacy (no medical data), isolation, dedupe, read state, retention."""
import datetime as dt
import re

import pytest

from conftest import sample

PW = "StrongPass123"
PATIENT_NAME = "Noor Ahmed Zafar"
PHI_WORDS = re.compile(r"hemoglobin|haemoglobin|platelet|ferritin|8\.5|c02_cbc|c01_consult|noor|zafar|ahmed", re.I)


def reg(client, email, role, name, **kw):
    r = client.post("/auth/register", json={"email": email, "password": PW, "full_name": name, "role": role, **kw})
    assert r.status_code == 201, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}, r.json()["user"]


def notes(client, h, **params):
    r = client.get("/notifications", headers=h, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def types(client, h):
    return [n["type"] for n in notes(client, h)["items"]]


@pytest.fixture(scope="module")
def world(client):
    admin = {"Authorization": "Bearer " + client.post("/auth/login", json={"email": "admin@example.org", "password": "AdminPass12345"}).json()["token"]}
    before_admin = len(notes(client, admin)["items"])
    ph, pu = reg(client, "noor.notif@example.org", "patient", PATIENT_NAME, sex="female")
    dh, du = reg(client, "dr.notif@example.org", "provider", "Dr Kamal Raza")
    oh, _ = reg(client, "other.notif@example.org", "patient", "Someone Else")
    return dict(admin=admin, ph=ph, pu=pu, dh=dh, du=du, oh=oh, before_admin=before_admin, code=pu["patient"]["patient_id"])


def test_requires_login(client):
    assert client.get("/notifications").status_code == 401
    assert client.get("/notifications/unread-count").status_code == 401
    assert client.post("/notifications/read-all").status_code == 401


def test_admin_is_told_about_a_new_provider_and_provider_about_verification(client, world):
    adm = notes(client, world["admin"])
    mine = [n for n in adm["items"] if n["type"] == "provider_pending" and n["data"].get("user_id") == world["du"]["id"]]
    assert len(mine) == 1 and "Dr Kamal Raza" in mine[0]["body"]
    assert client.post(f"/admin/providers/{world['du']['id']}/verify", headers=world["admin"]).status_code == 200
    assert "provider_verified" in types(client, world["dh"])


def test_document_ready_notification_contains_no_medical_data(client, world):
    ph = world["ph"]
    with open(sample("c02_cbc_report.pdf"), "rb") as f:
        did = client.post("/documents", headers=ph, files={"file": ("c02_cbc_report.pdf", f, "application/pdf")}).json()["id"]
    items = notes(client, ph)["items"]
    ready = [n for n in items if n["type"] == "document_ready"]
    assert len(ready) == 1 and ready[0]["data"] == {"document_id": did} and not ready[0]["read"]
    for n in items:
        assert not PHI_WORDS.search(n["title"] + " " + n["body"]), n


def test_failed_document_notifies_patient(client, world):
    ph = world["ph"]
    # a valid PDF header but unreadable content makes processing fail (error recorded, never reported as success)
    r = client.post("/documents", headers=ph, files={"file": ("broken.pdf", b"%PDF-1.4 broken", "application/pdf")})
    assert r.status_code == 202
    assert any(n["type"] == "document_failed" and n["data"]["document_id"] == r.json()["id"] for n in notes(client, ph)["items"])


def test_access_request_notifies_patient_once_and_unknown_id_notifies_nobody(client, world):
    dh, ph, code = world["dh"], world["ph"], world["code"]
    r = client.post("/provider/access-requests", headers=dh, json={"patient_code": code, "message": "referral"})
    assert r.status_code == 201
    client.post("/provider/access-requests", headers=dh, json={"patient_code": code})  # duplicate pending request
    got = [n for n in notes(client, ph)["items"] if n["type"] == "access_requested"]
    assert len(got) == 1 and "Dr Kamal Raza" in got[0]["body"] and got[0]["data"]["request_id"] == r.json()["id"]
    total_before = sum(notes(client, h)["unread"] for h in (world["ph"], world["oh"], world["admin"]))
    assert client.post("/provider/access-requests", headers=dh, json={"patient_code": "CC-ZZZZZZZZ"}).status_code == 201
    assert sum(notes(client, h)["unread"] for h in (world["ph"], world["oh"], world["admin"])) == total_before
    assert "access_requested" not in types(client, world["oh"])  # other patient is not notified


def test_decision_and_revoke_notify_the_provider(client, world):
    dh, ph, code = world["dh"], world["ph"], world["code"]
    rid = client.get("/access/requests", headers=ph).json()[0]["id"]
    sess = client.post(f"/access/requests/{rid}/decision", headers=ph, json={"approve": True, "minutes": 30}).json()["session"]
    appr = [n for n in notes(client, dh)["items"] if n["type"] == "access_approved"]
    assert len(appr) == 1 and code in appr[0]["body"] and PATIENT_NAME.split()[0] not in appr[0]["body"]  # patient CODE, not name
    assert client.post(f"/access/sessions/{sess['id']}/revoke", headers=ph).status_code == 200
    assert "access_revoked" in types(client, dh)
    rid2 = client.post("/provider/access-requests", headers=dh, json={"patient_code": code}).json()["id"]
    client.post(f"/access/requests/{rid2}/decision", headers=ph, json={"approve": False})
    assert "access_rejected" in types(client, dh)


def test_expiring_and_expired_are_notified_once(client, world):
    from app.db import session
    from app.models import AccessSession
    dh, ph, code = world["dh"], world["ph"], world["code"]
    rid = client.post("/provider/access-requests", headers=dh, json={"patient_code": code}).json()["id"]
    sid = client.post(f"/access/requests/{rid}/decision", headers=ph, json={"approve": True, "minutes": 30}).json()["session"]["id"]
    db = session()
    s = db.get(AccessSession, sid)
    s.expires_at = dt.datetime.utcnow() + dt.timedelta(minutes=5)
    db.commit()
    db.close()
    for _ in range(3):  # polling repeatedly must not duplicate
        notes(client, dh)
        notes(client, ph)
    assert [n["type"] for n in notes(client, dh)["items"]].count("access_expiring") == 1
    assert [n["type"] for n in notes(client, ph)["items"]].count("access_expiring") == 1
    db = session()
    s = db.get(AccessSession, sid)
    s.expires_at = dt.datetime.utcnow() - dt.timedelta(minutes=1)
    db.commit()
    db.close()
    for _ in range(2):
        notes(client, dh)
    assert [n["type"] for n in notes(client, dh)["items"]].count("access_expired") == 1


def test_new_record_findings_notify_the_patient(client, world):
    ph = world["ph"]
    ids = []
    for name in ("c01_consultation.pdf", "c03_lft_report.pdf"):
        with open(sample(name), "rb") as f:
            ids.append(client.post("/documents", headers=ph, files={"file": (name, f, "application/pdf")}).json()["id"])
    for did in ids:
        client.post(f"/documents/{did}/confirm-high-confidence", headers=ph)
        for f in client.get(f"/documents/{did}", headers=ph).json()["fields"]:
            if f["review_status"] == "pending":
                client.patch(f"/fields/{f['id']}", headers=ph, json={"action": "accept"})
    fnd = [n for n in notes(client, ph)["items"] if n["type"] == "finding"]
    assert fnd and "not proof" in fnd[0]["body"] and not PHI_WORDS.search(fnd[0]["body"])  # CBC/Ferritin order without report
    assert not PHI_WORDS.search(" ".join(n["title"] + n["body"] for n in notes(client, ph)["items"]))


def test_read_state_unread_count_and_delete(client, world):
    ph = world["ph"]
    data = notes(client, ph)
    n_all = len(data["items"])
    assert data["unread"] == n_all and client.get("/notifications/unread-count", headers=ph).json()["unread"] == n_all
    first = data["items"][0]["id"]
    r = client.post(f"/notifications/{first}/read", headers=ph).json()
    assert r["read"] and r["unread"] == n_all - 1
    assert len(notes(client, ph, unread_only=True)["items"]) == n_all - 1
    assert client.post("/notifications/read-all", headers=ph).json()["unread"] == 0
    assert notes(client, ph)["unread"] == 0 and all(n["read"] for n in notes(client, ph)["items"])
    assert client.delete(f"/notifications/{first}", headers=ph).status_code == 204
    assert len(notes(client, ph)["items"]) == n_all - 1
    assert len(notes(client, ph, limit=2)["items"]) == 2


def test_users_cannot_touch_each_others_notifications(client, world):
    ph, oh = world["ph"], world["oh"]
    nid = notes(client, ph)["items"][0]["id"]
    assert client.post(f"/notifications/{nid}/read", headers=oh).status_code == 404
    assert client.delete(f"/notifications/{nid}", headers=oh).status_code == 404
    assert all(n["id"] != nid for n in notes(client, oh)["items"])
    client.post("/notifications/read-all", headers=oh)
    assert notes(client, ph)["items"], "other user's read-all must not affect mine"


def test_old_notifications_are_purged(client, world):
    from app.db import session
    from app.models import Notification, User
    from app.services import notify
    db = session()
    uid = db.query(User).filter(User.email == "noor.notif@example.org").one().id
    old = Notification(user_id=uid, type="finding", title="old", body="old", data={}, created_at=dt.datetime.utcnow() - dt.timedelta(days=120))
    db.add(old)
    db.commit()
    oid = old.id
    assert notify.purge_old(db) >= 1
    assert db.get(Notification, oid) is None
    db.close()
