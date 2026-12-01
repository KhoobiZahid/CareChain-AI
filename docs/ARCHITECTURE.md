# Architecture and proposal traceability

```
Flutter app (patients) ─┐                       ┌─ OCR pipeline  (app/ocr)      PyMuPDF · pdfplumber · OpenCV · Tesseract
React dashboard (provider/admin) ─┤  REST/JSON  │  Lab parser/validation (app/labs)  catalogue · units · ranges · status
                        └──► FastAPI (app/routers) ─► services (ingest, chain, compare, rag, summary, access, insights, audit)
                                         │            └─ optional LLM adapter (Ollama / OpenAI-compatible)
                      SQLAlchemy ─► SQLite (tested) / PostgreSQL     Storage adapter ─► local files (optionally Fernet-encrypted) / Firebase stub
```

## Proposal requirement → implementation
| Proposal feature | Where | Notes |
|---|---|---|
| Roles patient / provider / admin | `security.ROLE_PERMISSIONS`, `deps.require_perm` | RBAC by permission sets; `GET /admin/roles` |
| Unique Patient ID | `services/patients.py` (`CC-XXXXXXXX`) | ID alone never grants access |
| Upload camera/gallery/PDF, keep original | `routers/documents.py`, Flutter `DocumentsScreen` | SHA-256 recorded; integrity check endpoint |
| Document classification | `labs/doc_info.classify` | keyword scoring (lab / prescription / consultation) |
| OCR + field confidence + accept/edit/reject | `ocr/*`, `ingest.apply_review` | originals never overwritten; only reviewed = verified |
| Structured events + Care Chain + source links | `services/chain.py` | links are *proposals*; patient confirms/rejects |
| Lab comparison previous vs latest (no interpretation) | `services/compare.py`, `GET /labs/compare` | unit-aware, numeric only |
| Rule engine (contradiction, missing link, mismatch) | `chain.run_rules` | worded "Potential …"; dismissable |
| Ask Your Records (grounded) | `services/rag.py` | structured answers + TF-IDF retrieval; "no supporting record"; declines diagnosis/dose questions |
| Handoff summary | `services/summary.py` | template-based, verified data only |
| Consent access flow, temp session, expiry, re-approval | `services/access.py`, `/access/*`, `/provider/*` | expiry enforced on every request |
| Audit trail | `services/audit.py` | **SHA-256 hash chain, previous-hash linking, `/admin/audit/verify` – NOT a blockchain** |
| English + basic Urdu | `flutter_app/lib/l10n.dart` | RTL layout switch; **Urdu OCR is not supported** (Tesseract `eng` only) |
| Flutter Android | `flutter_app/` | untested |
| Firebase Auth/Firestore/Storage | adapters/hooks (`docs/FIREBASE.md`) | stubs; compatibility kept, not implemented |
| **Added:** advanced OCR | `app/ocr` | see below |
| **Added:** AI Medical Insights (provider-only) | `services/insights.py`, `labs/knowledge.py` | see below |

## OCR pipeline (`app/ocr/pipeline.py`)
1. **Identify** by magic bytes (PDF / image / DOCX); per-PDF-page decision: text layer vs scanned vs garbled (→ OCR).
2. **Digital PDF**: PyMuPDF words with coordinates + pdfplumber ruled tables. **DOCX**: paragraphs, tables, headers/footers; embedded images OCR'd. **Scanned/photo**: 300-dpi rasterisation.
3. **Preprocess**: scale normalisation · photo-vs-scan detection, perspective warp/crop · orientation (0/90/180/270 by OCR-confidence scoring) · projection-profile deskew · table grid-line removal · illumination normalisation · noise estimate → median/NL-means · blur → unsharp · CLAHE · adaptive threshold variant.
4. **OCR**: Tesseract (LSTM) on enhanced + binary variants, psm 6 → 4/11/3 fallbacks, optional PaddleOCR fallback, optional TrOCR hook for handwriting (both untested here).
5. **Validation**: every pure-numeric token is re-read in isolation (digit whitelist, two psm) and compared with the main reading and with the second preprocessing variant; disagreements are marked *disputed* with the alternative kept. A re-read that finds a decimal point the main pass lacks (8.5 vs 85) counts as disagreement.
6. **Layout/parsing** (`labs/parser.py`): each line parsed separately (test | result | flag | unit | range, or reference-before-result when the header says so); sex-specific ranges resolved by patient sex; ranges-start-mistaken-for-result guard; letter/digit confusions (`1O.5`) are **not converted** but flagged; unit garbling (`x1043/uL`) normalised **with a warning**; plausibility limits; printed flag vs computed status; generic catalogue range only as labelled fallback.
7. **Output**: pages (text, words with bbox/confidence, tables, preprocessing log), header fields, lab rows with confidence level, unparsed lines, warnings/errors. A document is never reported as successfully processed when it failed (`errors` set, status `failed`).

## AI Medical Insights (provider-only)
Separate sections for **EXTRACTED FACT** and **AI-GENERATED** content. Per abnormal test: what it measures, possible causes (each with *why it may be relevant*), investigations a doctor may consider, patient-context notes (age/sex/pregnancy), uncertainty statement, critical-value flag; cross-test patterns (e.g. microcytic anaemia, cholestatic pattern). Low-confidence unreviewed values are **not interpreted**. Source is a curated knowledge base (`labs/knowledge.py`, 52 catalogue tests) – **not clinically validated**; an optional LLM only adds a narrative summary. Requires provider role **and** an active patient-approved session; patients cannot reach it (tested).

## Database (`app/models.py`, Alembic `0001`)
users · patients · documents · document_pages (text + words/layout) · extracted_fields (data + immutable original + review state) · lab_observations · events · event_links · findings · access_requests · access_sessions · insights · audit_log.

## Security & privacy
bcrypt hashing, JWT (expiry), lock-out after 5 failed logins, RBAC on every route, other-patient access returns 404, provider endpoints return an identical 403 for "no such patient" and "no consent", random storage names, optional encryption at rest, path-traversal guard, size/type validation, `Cache-Control: no-store`, request IDs, all secrets via environment. **Not implemented / required before real use:** HTTPS termination, rate limiting beyond login lock-out, malware scanning, key management for the encryption key, formal privacy/regulatory review (HIPAA/GDPR/local law), penetration test.
