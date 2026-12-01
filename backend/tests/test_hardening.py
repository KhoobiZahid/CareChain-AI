"""Security hardening and insight-safety tests."""
import re
import threading

import pytest

from conftest import sample

PW = "StrongPass123"


def test_security_headers_and_cache(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer" and "no-store" in r.headers["cache-control"]


def test_cors_allows_local_dev_ports_only(client):
    ok = client.options("/health", headers={"Origin": "http://localhost:51234", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:51234"
    bad = client.options("/health", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in bad.headers


def test_rate_limit_on_credential_endpoints(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "RATE_LIMIT", 3)
    main._hits.clear()
    codes = [client.post("/auth/login", json={"email": f"nobody{i}@example.org", "password": "WrongPass123"}).status_code for i in range(5)]
    main._hits.clear()
    assert codes[:3] == [401, 401, 401] and codes[3:] == [429, 429]


def test_production_config_refuses_unsafe_settings(monkeypatch):
    from app.config import Settings
    with pytest.raises(RuntimeError) as e:
        Settings(env="prod", jwt_secret="", storage_encryption_key="", cors_origins="*", _env_file=None).validate_production()
    assert "ENCRYPTION_KEY" in str(e.value) and "JWT_SECRET" in str(e.value) and "CORS" in str(e.value)
    Settings(env="prod", jwt_secret="x" * 40, storage_encryption_key="k", cors_origins="https://a.example", _env_file=None).validate_production()


def test_download_filename_is_header_safe_and_not_in_audit_log(client):
    r = client.post("/auth/register", json={"email": "fn@example.org", "password": PW, "full_name": "File Name", "role": "patient"})
    h = {"Authorization": "Bearer " + r.json()["token"]}
    evil = 'Ayesha "Khan" CBC\r\nX-Injected: 1.pdf'
    with open(sample("c02_cbc_report.pdf"), "rb") as f:
        did = client.post("/documents", headers=h, files={"file": (evil, f, "application/pdf")}).json()["id"]
    d = client.get(f"/documents/{did}/file", headers=h)
    cd = d.headers["content-disposition"]
    assert d.status_code == 200 and "\r" not in cd and "\n" not in cd and "X-Injected" not in d.headers
    admin = client.post("/auth/login", json={"email": "admin@example.org", "password": "AdminPass12345"}).json()["token"]
    audit = client.get("/admin/audit?limit=1000", headers={"Authorization": "Bearer " + admin}).text
    assert "Ayesha" not in audit and "CBC" not in audit  # the immutable log must not contain file names (PHI)


def test_register_validates_birth_date(client):
    r = client.post("/auth/register", json={"email": "dob@example.org", "password": PW, "full_name": "Future Born", "role": "patient", "date_of_birth": "2999-01-01"})
    assert r.status_code == 422


def test_audit_chain_survives_concurrent_writers(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db import Base
    from app.services import audit
    eng = create_engine(f"sqlite:///{tmp_path}/c.db", connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng)
    errors = []

    def worker(n):
        s = S()
        try:
            for i in range(8):
                audit.log(s, f"w{n}.{i}", None, "t", i)
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))
        finally:
            s.close()

    ts = [threading.Thread(target=worker, args=(n,)) for n in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    s = S()
    res = audit.verify_chain(s)
    assert not errors, errors[:2]
    assert res["valid"] and res["entries"] == 40


def test_prev_hash_uniqueness_blocks_a_forked_chain(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import sessionmaker
    from app.db import Base
    from app.models import AuditLog
    from app.services import audit
    eng = create_engine(f"sqlite:///{tmp_path}/f.db")
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    audit.log(s, "a")
    audit.log(s, "b")
    s.add(AuditLog(id=3, ts="t", action="forged", prev_hash=s.get(AuditLog, 1).entry_hash, entry_hash="f" * 64, details={}))
    with pytest.raises(IntegrityError):
        s.commit()


# ------------------------------------------------------------------ insight safety
def row(name, code, value, unit, lo, hi, status, level="high", review="pending", issues=()):
    return dict(name=name, test_code=code, value=value, unit=unit, ref_low=lo, ref_high=hi, ref_source="report", status=status,
                critical=False, confidence_level=level, review_status=review, issues=list(issues))


def test_unreviewed_risky_rows_are_not_interpreted():
    from app.services.insights import build_insights
    rows = [row("Hemoglobin", "HGB", 8.5, "g/dL", 12, 15.5, "LOW", level="medium", issues=["test name 'Hemogiobin' fuzzy-matched to 'Hemoglobin' (90%)"]),
            row("Ferritin", "FERR", 6, "ng/mL", 11, 307, "LOW", level="high", issues=["unit text 'ng/mI' looks garbled by OCR; interpreted as 'ng/ml' - verify"]),
            row("Mystery", None, 12, "U/L", 1, 5, "HIGH"),
            row("Potassium", "K", 6.8, "mmol/L", 3.5, 5.1, "HIGH", level="high")]
    out = build_insights(rows, {"age": 40, "sex": "female", "pregnant": None})
    shown = [t["extracted_fact"]["test"] for t in out["tests"]]
    skipped = {n["name"]: n["reason"] for n in out["not_interpreted"]}
    assert shown == ["Potassium"]
    assert "fuzzy" in skipped["Hemoglobin"] and "garbled" in skipped["Ferritin"] and "not recognised" in skipped["Mystery"]
    # once a human has accepted the row it is interpreted, with the warning carried into the clinical context
    rows[0]["review_status"] = "accepted"
    out = build_insights(rows, {"age": 40, "sex": "female", "pregnant": None})
    hgb = next(t for t in out["tests"] if t["extracted_fact"]["test"] == "Hemoglobin")
    assert any("despite extraction warnings" in c for c in hgb["ai_generated"]["clinical_context"])


def test_insight_sections_are_complete_and_separated():
    from app.services.insights import build_insights
    out = build_insights([row("Hemoglobin", "HGB", 6.2, "g/dL", 12, 15.5, "LOW", review="accepted")] if False else
                         [dict(row("Hemoglobin", "HGB", 6.2, "g/dL", 12, 15.5, "LOW", review="accepted"), critical=True)], {"age": 30, "sex": "female", "pregnant": True})
    t = out["tests"][0]
    assert set(t) == {"extracted_fact", "ai_generated"}
    ai = t["ai_generated"]
    for k in ("what_it_measures", "possible_causes", "investigations_a_doctor_may_consider", "general_treatment_approaches", "warning_signs_and_urgency", "clinical_context", "uncertainty", "clinician_review"):
        assert k in ai and ai[k] not in (None, [], {}) or k == "uncertainty"
    assert "pregnan" in " ".join(ai["clinical_context"]).lower()
    assert out["critical_results"] == ["Hemoglobin"] and out["limitations"] and "not diagnoses" in out["disclaimer"]


def test_knowledge_base_contains_no_doses_or_prescriptions():
    from app.labs import knowledge, knowledge_extra
    blob = json_blob(knowledge.KB) + json_blob(knowledge_extra.T) + json_blob(knowledge_extra.W) + knowledge_extra.TREATMENT_NOTE
    assert not re.search(r"\b\d+(\.\d+)?\s?(mg|mcg|µg|ug|g|ml|iu|units)\b(?!/)", blob, re.I), re.findall(r".{20}\b\d+\s?(?:mg|mcg|iu)\b.{10}", blob, re.I)[:3]
    assert not re.search(r"\b(take|prescribe[ds]?|dose of|once daily|twice daily|tablet|capsule)\b", blob, re.I)


def test_every_catalogue_test_has_a_knowledge_entry_and_valid_ranges():
    from app.labs import catalog, knowledge
    for e in catalog.load_catalog():
        assert e["code"] in knowledge.KB, e["code"]
        assert e["unit"].lower().replace(" ", "") in e["unit_scales"]
        for sex, (lo, hi) in e["ref"].items():
            assert lo < hi and hi <= e["plausible"][1] and e["plausible"][0] < hi, (e["code"], sex)


def json_blob(o):
    import json
    return json.dumps(o, ensure_ascii=False)


def test_documents_stuck_in_processing_are_recovered_on_startup(client):
    from app.db import session
    from app.main import recover_interrupted_documents
    from app.models import Document, Patient
    r = client.post("/auth/register", json={"email": "stuck@example.org", "password": PW, "full_name": "Stuck Doc", "role": "patient"})
    h = {"Authorization": "Bearer " + r.json()["token"]}
    pid = r.json()["user"]["patient"]["patient_id"]
    db = session()
    p = db.query(Patient).filter(Patient.patient_code == pid).one()
    d = Document(patient_id=p.id, filename="x.pdf", mime="application/pdf", storage_key="docs/none", sha256="0" * 64, size_bytes=1, status="processing")
    db.add(d)
    db.commit()
    did = d.id
    db.close()
    assert recover_interrupted_documents() >= 1
    got = client.get(f"/documents/{did}", headers=h).json()
    assert got["status"] == "failed" and "interrupted" in got["errors"][0]

def test_renal_pattern_uses_only_abnormal_urea_or_bun():
    from app.services.insights import _patterns

    # UREA normal, BUN high: report BUN, not UREA.
    result = _patterns({
        "CREAT": {"status": "HIGH"},
        "UREA": {"status": "NORMAL"},
        "BUN": {"status": "HIGH"},
    })

    renal = next(p for p in result if p["pattern"] == "Reduced renal function pattern")
    assert renal["based_on"] == ["CREAT", "BUN"]

    # Both high: include both.
    result = _patterns({
        "CREAT": {"status": "HIGH"},
        "UREA": {"status": "HIGH"},
        "BUN": {"status": "HIGH"},
    })

    renal = next(p for p in result if p["pattern"] == "Reduced renal function pattern")
    assert renal["based_on"] == ["CREAT", "UREA", "BUN"]
