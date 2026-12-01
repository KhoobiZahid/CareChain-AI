"""Firebase Authentication integration, tested OFFLINE with the Firebase Auth *emulator mode* of firebase-admin
(unsigned tokens, real SDK verification code path, claims checked). NOT a test against a live Firebase project."""
import base64
import json
import time

import pytest

from conftest import sample

PW = "StrongPass123"
PROJECT = "demo-carechain"


def b64(d):
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()


def fb_token(uid, email, verified=True, aud=PROJECT, exp_in=3600, provider="password", extra=None):
    now = int(time.time())
    pl = {"iss": f"https://securetoken.google.com/{aud}", "aud": aud, "auth_time": now, "user_id": uid, "sub": uid, "iat": now,
          "exp": now + exp_in, "email": email, "email_verified": verified, "firebase": {"identities": {}, "sign_in_provider": provider}}
    pl.update(extra or {})
    return b64({"alg": "none", "typ": "JWT"}) + "." + b64(pl) + "."


def H(tok):
    return {"Authorization": "Bearer " + tok}


@pytest.fixture()
def fb(client, monkeypatch):
    from app import firebase_auth
    from app.config import get_settings
    s = get_settings()
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "localhost:9099")
    monkeypatch.setattr(s, "auth_backend", "both")
    monkeypatch.setattr(s, "firebase_project_id", PROJECT)
    monkeypatch.setattr(s, "firebase_web_api_key", "public-web-key")
    monkeypatch.setattr(s, "require_email_verified", False)
    firebase_auth.reset()
    yield s
    firebase_auth.reset()


def profile(role="patient", name="Fatima Noor", **kw):
    return {"full_name": name, "role": role, **kw}


def test_public_config_exposes_only_public_values(client, fb):
    c = client.get("/auth/config").json()
    assert c["firebase_enabled"] and c["firebase"] == {"project_id": PROJECT, "api_key": "public-web-key"}
    assert "private" not in json.dumps(c).lower()


def test_valid_token_without_profile_is_403_profile_missing(client, fb):
    r = client.get("/auth/me", headers=H(fb_token("u-new-1", "newone@example.org")))
    assert r.status_code == 403 and r.json()["detail"] == "profile_missing"


def test_firebase_register_login_and_idempotence(client, fb):
    tok = fb_token("u-pat-1", "fatima@example.org")
    r = client.post("/auth/firebase/register", headers=H(tok), json=profile(sex="female", date_of_birth="1995-05-05"))
    assert r.status_code == 201 and r.json()["created"] and r.json()["user"]["patient"]["patient_id"].startswith("CC-")
    me = client.get("/auth/me", headers=H(tok)).json()
    assert me["email"] == "fatima@example.org" and me["role"] == "patient"
    again = client.post("/auth/firebase/register", headers=H(tok), json=profile())
    assert again.status_code == 201 and again.json()["created"] is False and again.json()["user"]["id"] == me["id"]
    # the local password path cannot be used for a Firebase-only account
    assert client.post("/auth/login", json={"email": "fatima@example.org", "password": "anything12345"}).status_code == 401


def test_role_comes_from_database_not_token_claims(client, fb):
    tok = fb_token("u-pat-2", "claims@example.org", extra={"role": "admin", "admin": True})
    client.post("/auth/firebase/register", headers=H(tok), json=profile())
    assert client.get("/auth/me", headers=H(tok)).json()["role"] == "patient"
    assert client.get("/admin/users", headers=H(tok)).status_code == 403
    assert client.post("/auth/firebase/register", headers=H(fb_token("u-x", "x@example.org")), json=profile(role="admin")).status_code == 422


@pytest.mark.parametrize("kind", ["wrong_audience", "expired", "anonymous", "garbage", "no_token"])
def test_bad_firebase_tokens_rejected(client, fb, kind):
    tok = {"wrong_audience": fb_token("u1", "a@example.org", aud="other-project"),
           "expired": fb_token("u1", "a@example.org", exp_in=-4000),
           "anonymous": fb_token("u1", "a@example.org", provider="anonymous"),
           "garbage": b64({"alg": "RS256"}) + ".e30.AAAA", "no_token": ""}[kind]
    h = H(tok) if tok else {}
    assert client.get("/auth/me", headers=h).status_code == 401
    assert client.post("/auth/firebase/register", headers=h, json=profile()).status_code == 401


def test_link_existing_local_account_only_with_verified_email(client, fb):
    client.post("/auth/register", json={"email": "link@example.org", "password": PW, "full_name": "Link Me", "role": "patient"})
    unverified = fb_token("u-evil", "link@example.org", verified=False)
    assert client.post("/auth/firebase/register", headers=H(unverified), json=profile(name="Attacker")).status_code == 409
    assert client.get("/auth/me", headers=H(unverified)).status_code == 403  # not linked, no access to the victim's record
    verified = fb_token("u-owner", "link@example.org", verified=True)
    r = client.post("/auth/firebase/register", headers=H(verified), json=profile(name="Ignored"))
    assert r.status_code == 201 and r.json()["created"] is False and r.json()["user"]["full_name"] == "Link Me"
    assert client.get("/auth/me", headers=H(verified)).status_code == 200


def test_require_email_verified_flag(client, fb, monkeypatch):
    monkeypatch.setattr(fb, "require_email_verified", True)
    t = fb_token("u-unv", "unv@example.org", verified=False)
    assert client.post("/auth/firebase/register", headers=H(t), json=profile()).status_code == 403
    ok = fb_token("u-unv", "unv@example.org", verified=True)
    assert client.post("/auth/firebase/register", headers=H(ok), json=profile()).status_code == 201


def test_mode_switches(client, fb, monkeypatch):
    tok = fb_token("u-mode", "mode@example.org")
    client.post("/auth/firebase/register", headers=H(tok), json=profile())
    local = client.post("/auth/register", json={"email": "loc@example.org", "password": PW, "full_name": "Local User", "role": "patient"}).json()["token"]
    monkeypatch.setattr(fb, "auth_backend", "firebase")  # Firebase only
    assert client.get("/auth/me", headers=H(tok)).status_code == 200
    assert client.get("/auth/me", headers=H(local)).status_code == 401
    assert client.post("/auth/login", json={"email": "loc@example.org", "password": PW}).status_code == 404
    assert client.post("/auth/register", json={"email": "z@example.org", "password": PW, "full_name": "Zed Zed", "role": "patient"}).status_code == 404
    monkeypatch.setattr(fb, "auth_backend", "local")  # local only
    assert client.get("/auth/me", headers=H(tok)).status_code == 401
    assert client.get("/auth/me", headers=H(local)).status_code == 200


def test_certificate_fetch_failure_is_503_not_500(client, fb, monkeypatch):
    from firebase_admin import auth as fb_auth

    def boom(*a, **k):
        raise fb_auth.CertificateFetchError("network down", cause=None)
    monkeypatch.setattr(fb_auth, "verify_id_token", boom)
    r = client.get("/auth/me", headers=H(fb_token("u1", "a@example.org")))
    assert r.status_code == 503 and "temporarily" in r.json()["detail"]


def test_disabled_account_is_blocked_even_with_valid_firebase_token(client, fb):
    tok = fb_token("u-dis", "dis@example.org")
    uid = client.post("/auth/firebase/register", headers=H(tok), json=profile()).json()["user"]["id"]
    admin = client.post("/auth/login", json={"email": "admin@example.org", "password": "AdminPass12345"}).json()["token"]
    assert client.patch(f"/admin/users/{uid}", headers=H(admin), json={"is_active": False}).status_code == 200
    assert client.get("/auth/me", headers=H(tok)).status_code == 401
    client.patch(f"/admin/users/{uid}", headers=H(admin), json={"is_active": True})
    assert client.get("/auth/me", headers=H(tok)).status_code == 200


def test_full_patient_to_doctor_workflow_with_firebase_tokens(client, fb):
    pt, dt_ = fb_token("u-wf-pat", "wf.patient@example.org"), fb_token("u-wf-doc", "wf.doctor@example.org")
    code = client.post("/auth/firebase/register", headers=H(pt), json=profile(name="Ayesha Khan", sex="female")).json()["user"]["patient"]["patient_id"]
    doc = client.post("/auth/firebase/register", headers=H(dt_), json=profile(role="provider", name="Dr Wf")).json()["user"]
    with open(sample("c02_cbc_report.pdf"), "rb") as f:
        did = client.post("/documents", headers=H(pt), files={"file": ("c02.pdf", f, "application/pdf")}).json()["id"]
    d = client.get(f"/documents/{did}", headers=H(pt)).json()
    assert d["status"] == "needs_review" and len([x for x in d["fields"] if x["kind"] == "lab"]) == 12
    client.post(f"/documents/{did}/confirm-high-confidence", headers=H(pt))
    for f in client.get(f"/documents/{did}", headers=H(pt)).json()["fields"]:
        if f["review_status"] == "pending":
            client.patch(f"/fields/{f['id']}", headers=H(pt), json={"action": "accept"})
    # unverified doctor cannot request; admin verifies; Patient ID alone grants nothing
    assert client.post("/provider/access-requests", headers=H(dt_), json={"patient_code": code}).status_code == 403
    admin = client.post("/auth/login", json={"email": "admin@example.org", "password": "AdminPass12345"}).json()["token"]
    assert client.post(f"/admin/providers/{doc['id']}/verify", headers=H(admin)).status_code == 200
    assert client.post("/provider/access-requests", headers=H(dt_), json={"patient_code": code}).status_code == 201
    assert client.get(f"/provider/patients/{code}/overview", headers=H(dt_)).status_code == 403
    rid = client.get("/access/requests", headers=H(pt)).json()[0]["id"]
    assert client.post(f"/access/requests/{rid}/decision", headers=H(pt), json={"approve": True, "minutes": 15}).status_code == 200
    assert client.get(f"/provider/patients/{code}/overview", headers=H(dt_)).status_code == 200
    ins = client.get(f"/provider/patients/{code}/documents/{did}/insights", headers=H(dt_)).json()
    hgb = next(t for t in ins["tests"] if t["extracted_fact"]["test"] == "Hemoglobin")
    assert hgb["ai_generated"]["general_treatment_approaches"]["items"] and hgb["ai_generated"]["warning_signs_and_urgency"]
    # another Firebase patient cannot see this document; patients cannot reach insights
    other = fb_token("u-wf-other", "wf.other@example.org")
    client.post("/auth/firebase/register", headers=H(other), json=profile(name="Other One"))
    assert client.get(f"/documents/{did}", headers=H(other)).status_code == 404
    assert client.get(f"/provider/patients/{code}/documents/{did}/insights", headers=H(pt)).status_code == 403
