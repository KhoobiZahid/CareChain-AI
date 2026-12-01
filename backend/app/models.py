"""Relational schema. JSON columns keep SQLite and PostgreSQL both usable."""
from __future__ import annotations

import datetime as dt
from typing import Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), index=True)  # patient | provider | admin
    language: Mapped[str] = mapped_column(String(5), default="en")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    provider_verified: Mapped[bool] = mapped_column(Boolean, default=False)  # simulated verification
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    external_uid: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, unique=True)  # Firebase UID hook


class Patient(Base):
    __tablename__ = "patients"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    patient_code: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # CareChain Patient ID
    date_of_birth: Mapped[Optional[dt.date]] = mapped_column(nullable=True)
    sex: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    pregnant: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    user: Mapped[User] = relationship()


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(100))
    storage_key: Mapped[str] = mapped_column(String(255))
    preview_prefix: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="uploaded", index=True)
    # uploaded | processing | needs_review | reviewed | failed
    doc_type: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    source_kind: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    overall_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    document_date: Mapped[Optional[dt.date]] = mapped_column(nullable=True)
    extracted_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    header_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    warnings: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    errors: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    uploaded_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    reviewed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    pages: Mapped[list["DocumentPage"]] = relationship(cascade="all, delete-orphan", order_by="DocumentPage.page_no")


class DocumentPage(Base):
    __tablename__ = "document_pages"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_no: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(20))
    engine: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    warnings: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    layout_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)  # words/lines/tables/preprocessing
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)


class ExtractedField(Base):
    """Every reviewable extraction (lab row, medication, header item)."""
    __tablename__ = "extracted_fields"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # lab | medication | header | test_order | followup
    page: Mapped[int] = mapped_column(Integer, default=1)
    data: Mapped[dict] = mapped_column(JSON)  # current (possibly corrected) values
    original: Mapped[dict] = mapped_column(JSON)  # as extracted, never overwritten
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    confidence_level: Mapped[str] = mapped_column(String(10), default="low")
    review_status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|accepted|edited|rejected
    reviewed_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class LabObservation(Base):
    """Normalised laboratory value. Created only from accepted/edited fields."""
    __tablename__ = "lab_observations"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    field_id: Mapped[int] = mapped_column(ForeignKey("extracted_fields.id", ondelete="CASCADE"), unique=True)
    test_code: Mapped[Optional[str]] = mapped_column(String(20), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    canonical_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ref_low: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ref_high: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ref_source: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="UNKNOWN")
    critical: Mapped[bool] = mapped_column(Boolean, default=False)
    observed_on: Mapped[Optional[dt.date]] = mapped_column(nullable=True, index=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=True)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    document_id: Mapped[Optional[int]] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=True)
    type: Mapped[str] = mapped_column(String(20), index=True)
    # consultation | test_order | lab_report | prescription | follow_up
    event_date: Mapped[Optional[dt.date]] = mapped_column(nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(255))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)


class EventLink(Base):
    __tablename__ = "event_links"
    __table_args__ = (UniqueConstraint("from_event", "to_event", "relation"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    from_event: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    to_event: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    relation: Mapped[str] = mapped_column(String(30))
    score: Mapped[float] = mapped_column(Float, default=0.0)
    basis: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="proposed")  # proposed | confirmed | rejected


class Finding(Base):
    """Rule-engine output: potential inconsistencies, never proof of error."""
    __tablename__ = "findings"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # potential_contradiction | missing_link | test_report_mismatch
    message: Mapped[str] = mapped_column(Text)
    event_ids: Mapped[list] = mapped_column(JSON, default=list)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open | dismissed | resolved
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class AccessRequest(Base):
    __tablename__ = "access_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|approved|rejected|cancelled
    message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    requested_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    decided_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class AccessSession(Base):
    __tablename__ = "access_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("access_requests.id"), unique=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime)
    revoked_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    expiry_logged: Mapped[bool] = mapped_column(Boolean, default=False)


class Insight(Base):
    """AI Medical Insights (provider-only). Stored for audit; never shown to patients."""
    __tablename__ = "insights"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    generated_for: Mapped[int] = mapped_column(ForeignKey("users.id"))
    generated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    engine: Mapped[str] = mapped_column(String(40))
    content: Mapped[dict] = mapped_column(JSON)


class Notification(Base):
    """In-app notification. Text is generated from fixed templates and must contain NO medical data
    (no test names/values, no file names, no patient names)."""
    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("user_id", "dedupe_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(300))
    data: Mapped[dict] = mapped_column(JSON, default=dict)  # ids only, used by the apps for navigation
    dedupe_key: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, index=True)
    read_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class AuditLog(Base):
    """Hash-chained, tamper-evident audit log (NOT a blockchain)."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ts: Mapped[str] = mapped_column(String(40))
    actor_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    actor_role: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    action: Mapped[str] = mapped_column(String(60), index=True)
    target_type: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    target_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    patient_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), unique=True)  # unique => two writers cannot fork the chain
    entry_hash: Mapped[str] = mapped_column(String(64), unique=True)
