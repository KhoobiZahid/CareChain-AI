"""Tamper-evident audit chain (SHA-256, previous-hash linking). NOT a blockchain."""
import os
import tempfile

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import AuditLog
from app.services import audit


@pytest.fixture()
def db():
    d = tempfile.mkdtemp()
    eng = create_engine(f"sqlite:///{d}/a.db")
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    for i in range(6):
        audit.log(s, f"action.{i}", None, "thing", i, 1, {"n": i})
    yield s
    s.close()


def test_valid_chain_and_links(db):
    res = audit.verify_chain(db)
    assert res["valid"] and res["entries"] == 6 and len(res["head_hash"]) == 64
    rows = db.query(AuditLog).order_by(AuditLog.id).all()
    assert rows[0].prev_hash == "0" * 64
    assert all(rows[i].prev_hash == rows[i - 1].entry_hash for i in range(1, 6))


def test_modified_entry_detected(db):
    db.execute(text("UPDATE audit_log SET details='{\"n\": 99}' WHERE id=3"))
    db.commit()
    res = audit.verify_chain(db)
    assert not res["valid"] and res["broken_at_id"] == 3


def test_deleted_entry_detected(db):
    db.execute(text("DELETE FROM audit_log WHERE id=4"))
    db.commit()
    res = audit.verify_chain(db)
    assert not res["valid"] and res["broken_at_id"] == 5


def test_rehashing_one_row_breaks_next_link(db):
    r = db.get(AuditLog, 2)
    r.action = "forged"
    r.entry_hash = audit.compute_hash(r.prev_hash, r.id, r.ts, r.actor_id, r.actor_role, r.action, r.target_type, r.target_id, r.patient_id, r.details)
    db.commit()
    res = audit.verify_chain(db)
    assert not res["valid"] and res["broken_at_id"] == 3
