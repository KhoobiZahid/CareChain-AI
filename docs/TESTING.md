# What was tested – and what was not

Environment: Ubuntu, Python 3.12, Tesseract 5.3.4 (`eng` only), **1 CPU / 4 GB**, no GPU, no LLM, no Flutter SDK, no browser.

## Update after the Firebase/hardening release
See `docs/DIAGNOSIS_AND_FIREBASE_REPORT.md` §8 for the complete, current test record (81 backend tests, 7 dashboard tests, 24 executed Dart checks, 16-step live HTTP workflow). The older section below is kept for the OCR numbers.

## Automated tests (`backend/tests`) – originally 51 tests, now 81, all passing
| Area | Tests | Result |
|---|---|---|
| Lab parser (8.5 vs 85 vs 18.5, `1O.5`, range-start-as-result, sex-specific ranges, units/conversion, critical values, reverse columns, row isolation, fallback ranges) | 14 | pass |
| Hash-chained audit log (valid chain, modified entry, deleted entry, re-hashed entry) | 4 | pass |
| OCR pipeline – digital/multi-page/ruled/reverse-column PDFs, DOCX, corrupt & unsupported files, prescription/consultation extraction | 7 | pass |
| OCR pipeline (slow) – scanned PDF, photo, rotated 90/180, skewed, blurry, noisy "difficult", 3-page scanned PDF: **no silent value errors** + minimum correct counts | 4 | pass |
| API end-to-end – registration/login/lock-out/password policy, upload→OCR→review (edit/accept/reject)→events/links→rule findings (missing record, contradiction)→comparison→Ask-records→summary→consent request/approve/expire/revoke/reject→provider read→Insights (provider-only; patients blocked)→audit trail + tamper detection→admin user mgmt→cross-patient isolation→delete | 20 | pass |
| Dataset-script mechanics on synthetic fixtures (LabQAR-style CSV, PubMedQA JSON, medlab folder layout) | 3 | pass |

A live `uvicorn` server was also exercised with `curl` (register → upload PDF → background OCR → `needs_review`; admin login; audit verify; 40 API paths in OpenAPI).
The Alembic migration was verified (`upgrade head` creates all 13 tables, `downgrade base` succeeds) on SQLite.

## OCR accuracy (synthetic documents, `docs/OCR_EVAL_SUMMARY.md`)
| Category | Lab rows | Values exactly correct | Silent errors | Flagged errors |
|---|---|---|---|---|
| Digital PDF / DOCX (text layer) | 116 | 116 (100%) | 0 | 0 |
| Scanned PDF (rasterised + OCR) | 39 | 34 (87.2%) | 0 | 5 |
| Photos / rotated / skewed / blurry / low-res / noisy | 92 | 80 (87.0%) | 0 | 20 |
| **All 19 documents** | **247** | **230 (93.1%)** | **0** | **25** |

Mean text-token recall: digital 1.00 · scanned 0.85 · images 0.80 (i.e. roughly one token in five on degraded images is not recovered exactly; superscript units like `x10^3/µL` are the usual casualty).
"Silent error" = wrong value/unit/range/status shown with *high* confidence and no disputed reading. **0 of 17 wrong values were silent** – all were flagged medium/low or *disputed* and sent to manual review (e.g. `0.9` read as `09`, `4.2` as `42` → flagged LOW confidence; missing result cell → "no result value found", not a guess).

### Honest limitations of this evaluation
* **Synthetic only**: 19 documents generated from one font (Helvetica) and a handful of layouts; degradations (blur, noise, perspective, lighting) are simulated. This does **not** predict accuracy on real laboratory reports, other fonts, stamps, handwriting, coloured backgrounds, creased phone photos or other languages.
* Failure cases found and **not** fixed: heavily noisy/low-contrast photo (7/12 values; 120 s on 1 CPU), blurry photo (8/12), photographed ruled table (5/8; `HbA1c` row missed, two decimals dropped → flagged). Dropped decimal points are the main risk; they are detected by re-read/plausibility/flag checks but detection is not guaranteed (e.g. a misread that stays plausible and matches the printed flag would pass).
* The independent re-read uses the same engine family (Tesseract), so errors that are *systematic* are not independent.
* No real patient data, no DICOM/HL7, no inter-annotator comparison, no clinician review.

## AI Medical Insights – tested vs not
Tested: provider-only access, session gating, separation of facts/AI content, unreviewed low-confidence values skipped, patterns, presence of expected causes/investigations for haemoglobin (`test_api_flow`), no insight text leaking into patient endpoints.
**Not tested / not possible here:** clinical correctness of the knowledge base (written from general medical knowledge, **unreviewed by a clinician**), the optional LLM narrative, any accuracy claim. Treat as an unvalidated aid.

## Not tested at all
Flutter app (not compiled) · React dashboard in a browser (it builds with Vite only) · PostgreSQL · Firebase adapters · PaddleOCR and TrOCR (handwriting) fallbacks · Fernet-encrypted storage path · Ollama/OpenAI-compatible LLM calls · Android camera capture · Urdu UI rendering · Urdu/Arabic-script OCR (unsupported) · real LabQAR / Xue et al. datasets · concurrency/load · HTTPS deployment.
