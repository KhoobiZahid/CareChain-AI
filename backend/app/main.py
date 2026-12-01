from __future__ import annotations

import collections
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select

from .config import get_settings
from .db import Base, get_engine, session
from .models import User
from .routers import access, admin, auth, documents, notifications, provider, records
from .security import hash_password, validate_password
from .services import audit, notify

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("carechain")


def recover_interrupted_documents() -> int:
    """OCR runs as an in-process background task. If the server stopped mid-job the document would stay
    'processing' forever, so mark those jobs failed (the patient can press 'reprocess')."""
    from .models import Document
    db = session()
    try:
        stuck = db.execute(select(Document).where(Document.status == "processing")).scalars().all()
        for d in stuck:
            d.status = "failed"
            d.errors = (d.errors or []) + ["Processing was interrupted by a server restart. Use Reprocess to try again."]
            audit.log(db, "document.ocr_interrupted", None, "document", d.id, d.patient_id, commit=False)
        db.commit()
        return len(stuck)
    finally:
        db.close()


def init_db(create_tables: bool = True):
    get_settings().validate_production()
    eng = get_engine()
    if create_tables:  # production should use `alembic upgrade head`
        Base.metadata.create_all(eng)
    recover_interrupted_documents()
    _db = session()
    try:
        notify.purge_old(_db)
    finally:
        _db.close()
    s = get_settings()
    if s.bootstrap_admin_email and s.bootstrap_admin_password:
        db = session()
        try:
            if not db.execute(select(User).where(User.email == s.bootstrap_admin_email.lower())).scalar_one_or_none():
                validate_password(s.bootstrap_admin_password)
                u = User(email=s.bootstrap_admin_email.lower(), password_hash=hash_password(s.bootstrap_admin_password), full_name="Administrator", role="admin", provider_verified=True)
                db.add(u)
                db.commit()
                audit.log(db, "admin.bootstrapped", u, "user", u.id)
        finally:
            db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="CareChain AI", version="1.0.0", lifespan=lifespan,
              description="Consent-based patient record organisation with OCR, care chain and provider-only AI insights.")
_s = get_settings()
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in _s.cors_origins.split(",") if o.strip()],
                   allow_origin_regex=_s.cors_origin_regex if _s.env != "prod" else None,
                   allow_methods=["*"], allow_headers=["*"], allow_credentials=False)

# very small in-memory limiter for credential/consent endpoints (per client IP). Behind a reverse proxy,
# configure the proxy to pass the real client IP, or rate-limit at the proxy instead.
_hits: dict = collections.defaultdict(collections.deque)
_LIMITED = re.compile(r"^/(auth/(login|register|firebase/register)|provider/access-requests)$")
RATE_LIMIT = int(os.environ.get("CARECHAIN_RATE_LIMIT_PER_MIN", "60"))


def _limited(ip: str) -> bool:
    now = time.time()
    q = _hits[ip]
    while q and q[0] < now - 60:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        return True
    q.append(now)
    return False


_ID_IN_PATH = re.compile(r"/patients/[^/]+")


@app.middleware("http")
async def request_log(request: Request, call_next):
    rid = uuid.uuid4().hex[:8]
    t = time.time()
    if request.method == "POST" and _LIMITED.match(request.url.path) and _limited(request.client.host if request.client else "?"):
        return JSONResponse({"detail": "Too many requests. Please wait a minute."}, status_code=429, headers={"Retry-After": "60"})
    try:
        resp = await call_next(request)
    except Exception:
        log.exception("unhandled error rid=%s %s %s", rid, request.method, _ID_IN_PATH.sub("/patients/<id>", request.url.path))
        return JSONResponse({"detail": "Internal server error", "request_id": rid}, status_code=500)
    resp.headers["X-Request-ID"] = rid
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = resp.headers.get("Cache-Control", "no-store")
    log.info("rid=%s %s %s -> %s %.0fms", rid, request.method, _ID_IN_PATH.sub("/patients/<id>", request.url.path), resp.status_code, 1000 * (time.time() - t))
    return resp


for r in (auth.router, documents.router, records.router, access.router, provider.router, admin.router, notifications.router):
    app.include_router(r)


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok", "version": app.version}
