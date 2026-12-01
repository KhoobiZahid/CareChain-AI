"""End-to-end API tests: auth, upload -> OCR -> review -> chain -> consent access -> insights -> audit."""
import datetime as dt

import pytest

from conftest import sample

PW = "StrongPass123"


def reg(client, email, role, name, **kw):
    r = client.post("/auth/register", json={"email": email, "password": PW, "full_name": name, "role": role, **kw})
    assert r.status_code == 201, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}, r.json()["user"]


def login(client, email, pw):
    return client.post("/auth/login", json={"email": email, "password": pw})


def upload(client, h, name):
    with open(sample(name), "rb") as f:
        r = client.post("/documents", headers=h, files={"file": (name, f, "application/octet-stream")})
    assert r.status_code == 202, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def world(client):
    ph, pu = reg(client, "ayesha@example.org", "patient", "Ayesha Khan", date_of_birth="1992-04-02", sex="female")
    p2h, p2u = reg(client, "other@example.org", "patient", "Other Person", sex="male")
    dh, du = reg(client, "dr.shah@example.org", "provider", "Dr Imran Shah")
    ah = {"Authorization": "Bearer " + login(client, "admin@example.org", "AdminPass12345").json()["token"]}
    docs = {n: upload(client, ph, n) for n in ("c01_consultation.pdf", "c02_cbc_report.pdf", "c03_lft_report.pdf", "c04_prescription.pdf")}
    return dict(ph=ph, pu=pu, p2h=p2h, dh=dh, du=du, ah=ah, docs=docs)


def test_health_and_auth_required(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/documents").status_code == 401
    assert client.get("/documents", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_password_policy_and_duplicate_email(client):
    r = client.post("/auth/register", json={"email": "weak@example.org", "password": "short", "full_name": "Weak One", "role": "patient"})
    assert r.status_code == 422
    reg(client, "dupe@example.org", "patient", "First Owner")
    r = client.post("/auth/register", json={"email": "DUPE@example.org", "password": PW, "full_name": "Dup Licate", "role": "patient"})
    assert r.status_code == 409
    r = client.post("/auth/register", json={"email": "x@example.org", "password": PW, "full_name": "Not Admin", "role": "admin"})
    assert r.status_code == 422  # admin cannot self-register


def test_login_lockout(client):
    reg(client, "lock@example.org", "patient", "Lock Test")
    for _ in range(5):
        assert login(client, "lock@example.org", "WrongPass999").status_code == 401
    assert login(client, "lock@example.org", PW).status_code == 423


def test_documents_processed_with_extraction(client, world):
    h = world["ph"]
    docs = {d["filename"]: d for d in client.get("/documents", headers=h).json()}
    assert docs["c02_cbc_report.pdf"]["doc_type"] == "lab_report" and docs["c02_cbc_report.pdf"]["status"] == "needs_review"
    assert docs["c01_consultation.pdf"]["doc_type"] == "consultation_note"
    assert docs["c04_prescription.pdf"]["doc_type"] == "prescription"
    d = client.get(f"/documents/{world['docs']['c02_cbc_report.pdf']}", headers=h).json()
    labs = [f for f in d["fields"] if f["kind"] == "lab"]
    assert len(labs) == 12 and d["header"]["patient_name"]["value"] == "Ayesha Khan"
    hgb = next(f for f in labs if f["data"]["test_code"] == "HGB")
    assert hgb["data"]["value"] == 8.5 and hgb["review_status"] == "pending"
    assert "Hemoglobin" in d["extracted_text"]
    pages = client.get(f"/documents/{d['id']}/pages", headers=h).json()
    assert len(pages) == 1 and pages[0]["words"]


def test_original_file_and_integrity(client, world):
    h, did = world["ph"], world["docs"]["c02_cbc_report.pdf"]
    r = client.get(f"/documents/{did}/file", headers=h)
    assert r.status_code == 200 and r.content[:5] == b"%PDF-"
    v = client.get(f"/documents/{did}/verify-integrity", headers=h).json()
    assert v["intact"] and v["recorded_sha256"] == v["current_sha256"]
    assert client.get(f"/documents/{did}/pages/1/image", headers=h).status_code == 200


def test_other_patient_cannot_access(client, world):
    did = world["docs"]["c02_cbc_report.pdf"]
    for path in (f"/documents/{did}", f"/documents/{did}/file", f"/documents/{did}/pages", f"/documents/{did}/verify-integrity"):
        assert client.get(path, headers=world["p2h"]).status_code == 404


def test_provider_cannot_use_patient_endpoints(client, world):
    assert client.get("/documents", headers=world["dh"]).status_code == 403
    assert client.get("/timeline", headers=world["dh"]).status_code == 403


def test_unsupported_upload_rejected(client, world):
    r = client.post("/documents", headers=world["ph"], files={"file": ("x.exe", b"MZ\x90\x00 binary", "application/octet-stream")})
    assert r.status_code == 415


def test_review_edit_accept_reject(client, world):
    h = world["ph"]
    did = world["docs"]["c02_cbc_report.pdf"]
    fields = client.get(f"/documents/{did}", headers=h).json()["fields"]
    hgb = next(f for f in fields if f["data"].get("test_code") == "HGB")
    # edit: correct a value; status recomputed server-side and the original is preserved
    r = client.patch(f"/fields/{hgb['id']}", headers=h, json={"action": "edit", "data": {"value": 9.1}})
    assert r.status_code == 200
    f = r.json()["field"]
    assert f["data"]["value"] == 9.1 and f["data"]["status"] == "LOW" and f["original"]["value"] == 8.5 and f["review_status"] == "edited"
    r = client.patch(f"/fields/{hgb['id']}", headers=h, json={"action": "edit", "data": {"value": 8.5}})
    assert r.json()["field"]["data"]["value"] == 8.5
    esr = next(f for f in fields if f["data"].get("test_code") == "ESR")
    assert client.patch(f"/fields/{esr['id']}", headers=h, json={"action": "reject"}).json()["field"]["review_status"] == "rejected"
    assert client.patch(f"/fields/{hgb['id']}", headers=h, json={"action": "bogus"}).status_code == 422
    # other patient cannot review
    assert client.patch(f"/fields/{hgb['id']}", headers=world["p2h"], json={"action": "accept"}).status_code == 404


def test_confirm_remaining_and_documents_reviewed(client, world):
    h = world["ph"]
    for name, did in world["docs"].items():
        client.post(f"/documents/{did}/confirm-high-confidence", headers=h)
        d = client.get(f"/documents/{did}", headers=h).json()
        for f in d["fields"]:
            if f["review_status"] == "pending":
                assert client.patch(f"/fields/{f['id']}", headers=h, json={"action": "accept"}).status_code == 200
        assert client.get(f"/documents/{did}", headers=h).json()["status"] == "reviewed", name


def test_timeline_chain_and_findings(client, world):
    h = world["ph"]
    tl = client.get("/timeline", headers=h).json()
    types = [e["type"] for e in tl]
    assert {"consultation", "test_order", "lab_report", "prescription", "follow_up"} <= set(types)
    ch = client.get("/chain", headers=h).json()
    rel = {l["relation"] for l in ch["links"]}
    assert {"ordered", "fulfilled_by", "followed_by", "follow_up"} <= rel
    assert all(l["status"] == "proposed" for l in ch["links"])  # proposals until the patient confirms
    fulfilled = [l for l in ch["links"] if l["relation"] == "fulfilled_by"]
    orders = {e["id"]: e for e in ch["events"] if e["type"] == "test_order"}
    assert {orders[l["from"]]["data"]["panel"] for l in fulfilled} >= {"CBC", "LFT"}
    # Ferritin was ordered but no report exists -> potential missing record (worded as potential)
    fs = client.get("/findings", headers=h).json()
    assert any(f["kind"] == "missing_link" and "Ferritin" in f["message"] and f["message"].startswith("Potential") for f in fs)
    assert client.patch(f"/links/{fulfilled[0]['id']}", headers=h, json={"status": "confirmed"}).status_code == 200


def test_compare_and_contradiction_rule(client, world):
    h = world["ph"]
    d_rep = upload(client, h, "c05_cbc_repeat.pdf")
    d_con = upload(client, h, "c06_cbc_conflict_same_date.pdf")
    for did in (d_rep, d_con):
        client.post(f"/documents/{did}/confirm-high-confidence", headers=h)
        for f in client.get(f"/documents/{did}", headers=h).json()["fields"]:
            if f["review_status"] == "pending":
                client.patch(f"/fields/{f['id']}", headers=h, json={"action": "accept"})
    cmp_ = client.get("/labs/compare?code=HGB", headers=h).json()[0]
    assert cmp_["latest"]["value"] == 10.8 and cmp_["previous"]["value"] in (8.5, 12.2)
    # two same-day documents disagree (8.5 vs 12.2), so 'previous' is whichever was recorded last; direction must match it
    exp = "up" if 10.8 > cmp_["previous"]["value"] else "down"
    assert cmp_["change"]["direction"] == exp and "interpretation" not in cmp_
    assert len(cmp_["series"]) == 3
    fs = client.get("/findings", headers=h).json()
    assert any(f["kind"] == "potential_contradiction" and "Hemoglobin" in f["message"] for f in fs)


def test_ask_your_records(client, world):
    h = world["ph"]
    r = client.post("/ask", headers=h, json={"question": "What was my latest hemoglobin?"}).json()
    assert r["grounded"] and "10.8" in r["answer"] and r["sources"]
    r = client.post("/ask", headers=h, json={"question": "What medicines were prescribed?"}).json()
    assert r["grounded"] and "Ferrous" in r["answer"]
    r = client.post("/ask", headers=h, json={"question": "What was my latest troponin level?"}).json()
    assert not r["grounded"]
    r = client.post("/ask", headers=h, json={"question": "Which airline did I fly to Dubai with?"}).json()
    assert not r["grounded"] and "No supporting record" in r["answer"]
    r = client.post("/ask", headers=h, json={"question": "Do I have cancer? Should I take more iron?"}).json()
    assert r["method"] == "declined_medical_advice"


def test_patient_summary_only_verified(client, world):
    s = client.get("/summary", headers=world["ph"]).json()
    assert s["patient"]["patient_id"].startswith("CC-") and s["current_medications"] and "NOT included" in s["basis"]


def test_provider_access_requires_verification_and_consent(client, world):
    pid = world["pu"]["patient"]["patient_id"]
    dh = world["dh"]
    r = client.post("/provider/access-requests", headers=dh, json={"patient_code": pid})
    assert r.status_code == 403  # unverified provider
    assert client.post(f"/admin/providers/{world['du']['id']}/verify", headers=world["ah"]).status_code == 200
    assert client.post("/provider/access-requests", headers=world["ph"], json={"patient_code": pid}).status_code == 403
    r = client.post("/provider/access-requests", headers=dh, json={"patient_code": pid, "message": "referral"})
    assert r.status_code == 201
    # Patient ID alone grants nothing
    assert client.get(f"/provider/patients/{pid}/overview", headers=dh).status_code == 403
    # unknown id gives the same answer as no consent
    assert client.get("/provider/patients/CC-ZZZZZZZZ/overview", headers=dh).status_code == 403
    # unknown ID is answered like success (no enumeration of Patient IDs) but creates nothing
    r = client.post("/provider/access-requests", headers=dh, json={"patient_code": "CC-ZZZZZZZZ"})
    assert r.status_code == 201 and r.json()["id"] is None


def test_patient_approves_provider_reads_and_insights(client, world):
    ph, dh = world["ph"], world["dh"]
    pid = world["pu"]["patient"]["patient_id"]
    reqs = client.get("/access/requests", headers=ph).json()
    rid = reqs[0]["id"]
    assert client.post(f"/access/requests/{rid}/decision", headers=world["p2h"], json={"approve": True}).status_code == 404
    r = client.post(f"/access/requests/{rid}/decision", headers=ph, json={"approve": True, "minutes": 30}).json()
    assert r["status"] == "approved" and r["session"]
    ov = client.get(f"/provider/patients/{pid}/overview", headers=dh)
    assert ov.status_code == 200 and ov.json()["documents"]
    cbc = world["docs"]["c02_cbc_report.pdf"]
    ins = client.get(f"/provider/patients/{pid}/documents/{cbc}/insights", headers=dh)
    assert ins.status_code == 200
    body = ins.json()
    hgb = next(t for t in body["tests"] if t["extracted_fact"]["test"] == "Hemoglobin")
    assert hgb["extracted_fact"]["status"] == "LOW" and hgb["extracted_fact"]["result"] == 8.5
    causes = [c["consideration"] for c in hgb["ai_generated"]["possible_causes"]]
    assert "Iron deficiency" in causes and "Vitamin B12 deficiency" in causes
    assert "ferritin" in " ".join(hgb["ai_generated"]["investigations_a_doctor_may_consider"]).lower()
    assert "not diagnoses" in body["disclaimer"] and any(p["pattern"].startswith("Microcytic") for p in body["patterns"])
    # patients can never reach Insights, and no insights field leaks into patient endpoints
    assert client.get(f"/provider/patients/{pid}/documents/{cbc}/insights", headers=ph).status_code == 403
    assert "possible_causes" not in client.get(f"/documents/{cbc}", headers=ph).text
    assert "possible_causes" not in client.get("/labs/compare", headers=ph).text
    # provider can download only via a session and it is audited
    assert client.get(f"/provider/patients/{pid}/documents/{cbc}/file", headers=dh).status_code == 200


def test_session_expiry_and_revoke(client, world):
    from app.db import session
    from app.models import AccessSession
    ph, dh = world["ph"], world["dh"]
    pid = world["pu"]["patient"]["patient_id"]
    db = session()
    s = db.query(AccessSession).first()
    s.expires_at = dt.datetime.utcnow() - dt.timedelta(minutes=1)
    db.commit()
    db.close()
    assert client.get(f"/provider/patients/{pid}/overview", headers=dh).status_code == 403  # expired
    # a new request needs fresh approval
    rid = client.post("/provider/access-requests", headers=dh, json={"patient_code": pid}).json()["id"]
    client.post(f"/access/requests/{rid}/decision", headers=ph, json={"approve": True, "minutes": 10})
    assert client.get(f"/provider/patients/{pid}/overview", headers=dh).status_code == 200
    sess = [s for s in client.get("/access/sessions", headers=ph).json() if s["state"] == "active"][0]
    assert client.post(f"/access/sessions/{sess['id']}/revoke", headers=ph).status_code == 200
    assert client.get(f"/provider/patients/{pid}/overview", headers=dh).status_code == 403
    # rejected requests give no access
    rid = client.post("/provider/access-requests", headers=dh, json={"patient_code": pid}).json()["id"]
    client.post(f"/access/requests/{rid}/decision", headers=ph, json={"approve": False})
    assert client.get(f"/provider/patients/{pid}/overview", headers=dh).status_code == 403


def test_audit_trail_and_chain_verification(client, world):
    ah, ph = world["ah"], world["ph"]
    acts = {a["action"] for a in client.get("/admin/audit?limit=1000", headers=ah).json()}
    for needed in ("document.upload", "document.ocr_completed", "field.edit", "field.accept", "access.requested", "access.approved",
                   "access.expired", "access.revoked", "access.rejected", "insights.generated", "record.viewed_overview"):
        assert needed in acts, needed
    v = client.get("/admin/audit/verify", headers=ah).json()
    assert v["valid"] and v["entries"] > 30
    assert client.get("/admin/audit", headers=ph).status_code == 403
    mine = client.get("/audit/me", headers=ph).json()
    assert any(a["action"] == "access.approved" for a in mine)
    # tamper with the database directly -> verification fails
    from app.db import session
    from sqlalchemy import text
    db = session()
    db.execute(text("UPDATE audit_log SET action='access.denied' WHERE action='access.approved' AND id=(SELECT MIN(id) FROM audit_log WHERE action='access.approved')"))
    db.commit()
    db.close()
    bad = client.get("/admin/audit/verify", headers=ah).json()
    assert not bad["valid"] and bad["reason"]


def test_admin_user_management(client, world):
    ah = world["ah"]
    users = client.get("/admin/users", headers=ah).json()
    assert len(users) >= 4
    roles = client.get("/admin/roles", headers=ah).json()
    assert "insights:read" in roles["provider"] and "insights:read" not in roles["patient"]
    other = next(u for u in users if u["email"] == "other@example.org")
    assert client.patch(f"/admin/users/{other['id']}", headers=ah, json={"is_active": False}).status_code == 200
    assert client.post("/auth/login", json={"email": "other@example.org", "password": PW}).status_code == 401
    admin = next(u for u in users if u["role"] == "admin")
    assert client.patch(f"/admin/users/{admin['id']}", headers=ah, json={"is_active": False}).status_code == 409
    assert client.get("/admin/users", headers=world["ph"]).status_code == 403


def test_delete_document(client, world):
    h = world["ph"]
    n = len(client.get("/documents", headers=h).json())
    did = world["docs"]["c03_lft_report.pdf"]
    assert client.delete(f"/documents/{did}", headers=h).status_code == 204
    assert len(client.get("/documents", headers=h).json()) == n - 1
    assert client.get(f"/documents/{did}", headers=h).status_code == 404
