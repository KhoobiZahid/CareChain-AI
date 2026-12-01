"""Tamper-evident audit log: SHA-256 hash chain with previous-hash linking.

IMPORTANT: this is NOT a blockchain. There is no consensus, replication or
distributed ledger. It is an append-only database table in which every row
stores the hash of the previous row, so any later modification, deletion or
re-ordering of rows is detectable by `verify_chain` (until an attacker with
full DB write access recomputes the entire chain; periodically exporting the
head hash to an external system anchors it).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import threading
import time

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import AuditLog

GENESIS = "0" * 64
_lock = threading.Lock()


def _canon(details: dict) -> str:
    return json.dumps(details or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def compute_hash(prev_hash: str, row_id: int, ts: str, actor_id, actor_role, action, target_type, target_id, patient_id, details) -> str:
    payload = "|".join([prev_hash, str(row_id), ts, str(actor_id), str(actor_role), action, str(target_type), str(target_id),
                        str(patient_id), _canon(details)])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def log(db: Session, action: str, actor=None, target_type=None, target_id=None, patient_id=None, details=None, commit=True):
    """Append an entry. `actor` is a User (or None for system events).

    `prev_hash` is UNIQUE in the database, so two concurrent writers (e.g. several server workers) cannot both
    extend the same head: the loser gets an IntegrityError and retries on the new head.
    """
    for attempt in range(8):
        with _lock:
            last = db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(1)).scalar_one_or_none()
            prev = last.entry_hash if last else GENESIS
            next_id = (last.id + 1) if last else 1
            ts = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            actor_id = getattr(actor, "id", None)
            actor_role = getattr(actor, "role", None)
            tid = None if target_id is None else str(target_id)
            h = compute_hash(prev, next_id, ts, actor_id, actor_role, action, target_type, tid, patient_id, details or {})
            row = AuditLog(id=next_id, ts=ts, actor_id=actor_id, actor_role=actor_role, action=action, target_type=target_type,
                           target_id=tid, patient_id=patient_id, details=details or {}, prev_hash=prev, entry_hash=h)
            db.add(row)
            try:
                if commit:
                    db.commit()
                else:
                    db.flush()
                return row
            except IntegrityError:
                db.rollback()  # another writer extended the chain first; retry on the new head
                time.sleep(0.01 * (attempt + 1))
    raise RuntimeError("could not append to the audit chain (contention)")


def verify_chain(db: Session) -> dict:
    rows = db.execute(select(AuditLog).order_by(AuditLog.id)).scalars().all()
    prev = GENESIS
    expected_id = 1
    for r in rows:
        if r.id != expected_id:
            return {"valid": False, "entries": len(rows), "broken_at_id": r.id,
                    "reason": f"gap or re-ordering: expected id {expected_id}, found {r.id} (entry deleted?)", "head_hash": None}
        if r.prev_hash != prev:
            return {"valid": False, "entries": len(rows), "broken_at_id": r.id,
                    "reason": "previous-hash link does not match the preceding entry", "head_hash": None}
        h = compute_hash(r.prev_hash, r.id, r.ts, r.actor_id, r.actor_role, r.action, r.target_type, r.target_id, r.patient_id, r.details)
        if h != r.entry_hash:
            return {"valid": False, "entries": len(rows), "broken_at_id": r.id,
                    "reason": "entry content does not match its stored hash (modified?)", "head_hash": None}
        prev = r.entry_hash
        expected_id += 1
    return {"valid": True, "entries": len(rows), "broken_at_id": None, "reason": None, "head_hash": prev if rows else GENESIS,
            "note": "Tamper-evident hash chain. Not a blockchain: no consensus or distributed ledger."}
