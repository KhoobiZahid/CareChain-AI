# CareChain AI - Diagnosis, corrections and Firebase integration report

Base for this work: **the project delivered in the previous turn** (`CareChain_AI_BACKUP_before_firebase.zip` is the untouched backup).
**No separate "updated" files were attached to your message**, so any edits you made on your own PC (for example Gradle changes after the
`compileSdk` error) are not reflected here - see "What I could not inspect" below.

## 1. Current architecture
```
Flutter app (Android/Chrome) --+                                  +--> OCR pipeline (app/ocr) -> lab parser/validation (app/labs)
React dashboard (provider/admin) --+--> FastAPI (app/routers) ---> services (ingest, chain, compare, rag, summary, access, insights, audit)
                                  |         |  verifies Firebase ID tokens (app/firebase_auth.py) or local JWT (app/security.py)
        Firebase Authentication --+         +--> SQLAlchemy -> SQLite (tested) / PostgreSQL (untested)  +  local encrypted file storage
        (email/password, free)                  hash-chained audit_log (SHA-256, unique prev_hash)
```
System of record = backend DB + backend storage. Firebase = identity only.

## 2. Working correctly (tested)
Upload -> OCR -> review -> events/links -> findings -> comparison -> ask-records -> summary; consent request/approve/expire/revoke; provider-only Insights;
admin verification and user management; hash-chained audit log and tamper detection; RBAC; cross-patient isolation (see section 8 for the test record).

## 3. Partially implemented (at the start)
| Item | State | Files |
|---|---|---|
| Firebase | Stub only: `FirebaseStorage` raised NotImplementedError; an untested token-verify function in `deps.py` | `backend/app/deps.py`, `backend/app/storage/__init__.py` |
| Flutter web (Chrome) | Would not work (see section 4) | `flutter_app/lib/screens.dart`, `api.dart` |
| Insights content | Causes + investigations only; no treatment approaches / warning signs / limitations | `backend/app/labs/knowledge.py`, `services/insights.py` |

## 4. Broken or weak (found by inspection and by new tests) - and the fix
| # | Problem (plain language) | Files | Fix |
|---|---|---|---|
| 1 | Flutter upload used `dart:io File` -> crashes in Chrome | `flutter_app/lib/screens.dart`, `api.dart` | Upload from memory bytes (`file_picker withData`, `XFile.readAsBytes`) |
| 2 | Page previews used `Image.network` with auth headers -> unreliable on web | `screens.dart` | Authenticated byte download + `Image.memory` |
| 3 | `main.dart` and `screens.dart` imported each other | both | `showServerDialog` moved to `screens.dart` |
| 4 | Settings called protected `notifyListeners()` from outside | `screens.dart`, `api.dart` | `Api.updateUser()` |
| 5 | Deprecated `withOpacity` | `screens.dart` | `withValues(alpha:)` |
| 6 | Gradle build failed: plugin `file_picker` compiled against SDK 34 but dependency needs 36 (your error) | `pubspec.yaml`, new `tools/patch_android.py` | Plugin version ranges widened; patch script forces `compileSdk 36` on plugin modules + adds permissions. **Not verified against real Gradle** |
| 7 | App had no network-error handling, no token refresh, no password reset | `api.dart`, `main.dart` | Typed errors with actionable text, Firebase token refresh, "Forgot password", "Complete your profile" |
| 8 | **Parser dropped test names written as one letter** ("K 4.2 mmol/L" = potassium) | `backend/app/labs/parser.py` | Fixed (found by a new test) |
| 9 | **Ambiguous abbreviation could be read as the wrong test** ("CA 125 35 U/mL" tumour marker became *Calcium*) | `parser.py` | Short aliases map only if the unit fits; otherwise unmapped + LOW confidence |
| 10 | **Insights interpreted unreviewed medium-confidence rows** (fuzzy-matched names, garbled units, implausible values) | `services/insights.py` | Only reviewed rows or clean high-confidence rows are interpreted; others listed under "not interpreted" with the reason; unrecognised test names never interpreted |
| 11 | No knowledge entry for 4 catalogue tests (monocytes, eosinophils, basophils, reticulocytes) | `labs/knowledge.py` | Added (found by a new consistency test) |
| 12 | Provider "request access" revealed which Patient IDs exist (404 vs 201) | `routers/provider.py` | Same answer for any ID |
| 13 | **File names (can contain patient names) were written to the immutable audit log** | `services/ingest.py` | Only hash and size are logged |
| 14 | Download header built from the file name (header-injection risk) | `routers/documents.py`, `provider.py` | Sanitised + RFC 5987 name |
| 15 | Patient IDs appeared in server access logs | `main.py` | Masked |
| 16 | Audit chain could fork under concurrent writers/multiple workers | `services/audit.py`, `models.py`, migration `0002` | `prev_hash` UNIQUE + retry; tested with 5 concurrent writers |
| 17 | No rate limiting on credential endpoints | `main.py` | Per-IP limiter (in-memory) |
| 18 | CORS blocked Flutter-web/Vite dev origins | `main.py`, `config.py` | Dev regex for `http://localhost:<port>` only; disabled in `prod` |
| 19 | Production could start without storage encryption / JWT secret / with `*` CORS | `config.py` | `validate_production()` refuses unsafe settings |
| 20 | Date of birth not validated | `routers/auth.py` | Rejects future/impossible dates |
| 21 | Missing security headers; failed-login audit stored an e-mail fragment | `main.py`, `routers/auth.py` | Added headers; removed fragment |
| 22 | Documents stuck in "processing" forever after a server restart | `main.py` | Marked failed on start-up (patient can *Reprocess*); tested |
| 23 | Dashboard: no token-expiry handling, no refresh | `web_dashboard/src/App.jsx` | 401 -> sign-out; Firebase token refresh |
| 24 | Unused imports/variables | several | Cleaned (pyflakes clean) |

## 5. Missing features (not done)
*Update: in-app **notifications were added** after this report was first written (see section 11).*
- **Push** notifications (FCM) and e-mail/SMS notifications. In-app notifications now exist (polled every 30 s) - see `docs/NOTIFICATIONS.md`.
- Local-account password reset / e-mail verification (Firebase mode has both).
- Non-English OCR (Urdu), handwriting OCR (hook exists, untested), real provider-licence verification.
- Firestore data (deliberately none), Cloud Storage for Firebase (needs paid plan).
- Flutter UI for **doctors** (they use the dashboard by design).

## 6. Security and privacy - remaining risks
In-memory rate limiter is per process; audit entries written with `commit=False` are not retried on contention; no malware scanning of uploads;
no HTTPS termination or reverse-proxy config shipped; encryption key management is manual; PostgreSQL, load and penetration testing not done; formal privacy/regulatory review required before real patient use.

## 7. Database and storage
Migration `0002` adds `UNIQUE(prev_hash)` to `audit_log` (upgrade/downgrade/upgrade verified on SQLite). Existing databases: `alembic upgrade head`.
Documents stay in backend storage (Firebase Storage needs Blaze). Firestore unused. See `docs/FIREBASE.md`.

## 8. Tests actually performed (this environment)
| Component | What was run | Result |
|---|---|---|
| Backend | `pytest -m "not slow"` | **88 passed** (incl. 11 notification tests) |
| Backend OCR (slow) | scanned PDF, photo, rotated, skewed, blurry, noisy, 3-page scan | **4 passed** (no silent value errors) |
| Firebase auth | 15 tests with **Firebase Auth emulator mode** (unsigned tokens through the real firebase-admin code path): profile-missing, register, idempotence, role-from-DB (token claims ignored), wrong audience/expired/anonymous/garbage tokens, e-mail-verified linking (unverified rejected), mode switches, cert-fetch failure -> 503, disabled user blocked, full patient->doctor workflow | **passed** |
| Live server | `scripts/live_firebase_smoke.py` against a real `uvicorn` process (HTTP): register patient & doctor with Firebase tokens, upload -> OCR (12 rows), review, admin verify, request, **no access before approval**, approve, read, Insights (Hb 8.5 LOW with treatment + warning signs), patient blocked from Insights, audit chain valid, CORS | **21/21 checks passed** (incl. notifications) |
| Migration | Alembic up / down / up on SQLite | passed |
| Dashboard | `vite build`; `vitest` (jsdom, mocked network): local login, wrong password, Firebase sign-in sends ID token, friendly Firebase error, 401 sign-out, token refresh, Insights panel, notification bell (badge, list, mark read, mark all, delete, network failure) | build ok, **10/10 passed** (incl. notification bell) |
| Flutter | `dart format` parse check of all 9 Dart files; **executed** `firebase_rest.dart` (10 checks) and `api.dart` (14 checks + 9 notification checks: login, errors, config, profile-missing flow, no duplicate Firebase account, token refresh, 401 sign-out, multipart upload, session restore) in the Dart VM with `http` from source and the two Flutter-only imports **stubbed** | parse ok; **33/33 checks passed** (24 + 9 notification API checks) |
| Android patcher | run twice on a synthetic copy of the `flutter create` Gradle/manifest files | idempotent, correct output |

### NOT tested (be aware)
`flutter analyze`, `flutter test`, `flutter run` on Chrome and on the emulator (no Flutter SDK here; widgets/screens/navigation are therefore **unexecuted**) · real Gradle build and the compileSdk fix ·
any live Firebase project (emulator-mode only) · PostgreSQL · Firebase service-account actions (disable/revoke) · password-reset/verification e-mails · browsers (Chrome) for the dashboard ·
the Flutter Android camera · the optional LLM.
**Please run on your PC and send me the output:** `flutter analyze`, `flutter test`, and any error from `flutter run`.

## 9. Firebase services integrated
Authentication only (e-mail/password). Setup and decisions: `docs/FIREBASE.md`. Environment variables: `CARECHAIN_AUTH_BACKEND`, `CARECHAIN_FIREBASE_PROJECT_ID`,
`CARECHAIN_FIREBASE_WEB_API_KEY`, `CARECHAIN_REQUIRE_EMAIL_VERIFIED`, `CARECHAIN_FIREBASE_CHECK_REVOKED`, optional `GOOGLE_APPLICATION_CREDENTIALS`, `CARECHAIN_RATE_LIMIT_PER_MIN`.
You must create: a Firebase project (Spark), enable Email/Password, copy the Project ID and Web API key into `backend/.env`. **Never paste a service-account key anywhere.**

## 10. Medical insights changes
New per abnormal, trusted result: **general treatment approaches that depend on the confirmed cause** (no drugs/doses; an automated test fails if a dose or prescription wording appears),
**warning signs / urgency**, patient-context notes (age/sex/pregnancy), global **limitations**, critical-value flag, "accepted despite extraction warnings" note.
Extracted facts and AI text remain in separate objects/panels. Content is general medical knowledge, **not clinician-reviewed or validated**; 52/52 catalogue tests have knowledge entries (tests assert this); treatment text exists for 27 and warning-sign text for 18 of the most common tests (others show causes and investigations only).

## 11. Notifications (added on request)
Backend: table `notifications` (migration `0003`), `services/notify.py`, `routers/notifications.py`, hooks in access/ingest/chain/auth/admin. Flutter: bell + badge + list screen, 30 s polling. Dashboard: bell + dropdown.
Events, privacy rules and limits: `docs/NOTIFICATIONS.md`. Tested: 11 backend tests (events, no medical data in texts, dedupe, isolation, read/delete, purge), 3 dashboard tests, 9 executed Dart checks, live HTTP steps.
Not tested: the Flutter notification screen/bell widgets (no Flutter SDK here), real device behaviour.

## Commands
```bash
# backend
cd backend && python -m venv .venv && .venv\Scripts\activate && pip install -r requirements.txt
copy .env.example .env   # edit: JWT secret, admin e-mail/password, (Firebase values)
alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000
# dashboard
cd web_dashboard && npm install && npm run dev
# flutter
cd flutter_app && flutter create . --platforms=android,web --org com.example && python tools/patch_android.py
flutter pub get && flutter pub upgrade --major-versions && flutter analyze && flutter test && flutter run -d chrome
```

## What I could not inspect
Anything you changed on your PC after downloading the previous zip (including your generated `android/` and `web/` folders and your Gradle edits). If you edited files, send the changed files or a new ZIP (no `.env`, no keys, no build folders) and I will merge them without overwriting.

## Files inspected (97 source/config/doc files that existed before this release; files added since are listed under *created*)
- `README.md`
- `backend/.env.example`
- `backend/alembic.ini`
- `backend/alembic/env.py`
- `backend/alembic/script.py.mako`
- `backend/alembic/versions/0001_initial_schema.py`
- `backend/alembic/versions/0002_audit_prev_hash_unique.py`
- `backend/app/__init__.py`
- `backend/app/config.py`
- `backend/app/db.py`
- `backend/app/deps.py`
- `backend/app/firebase_auth.py`
- `backend/app/labs/__init__.py`
- `backend/app/labs/catalog.py`
- `backend/app/labs/data/lab_catalog.json`
- `backend/app/labs/doc_info.py`
- `backend/app/labs/knowledge.py`
- `backend/app/labs/knowledge_extra.py`
- `backend/app/labs/parser.py`
- `backend/app/labs/status.py`
- `backend/app/main.py`
- `backend/app/models.py`
- `backend/app/ocr/__init__.py`
- `backend/app/ocr/engines.py`
- `backend/app/ocr/layout.py`
- `backend/app/ocr/pipeline.py`
- `backend/app/ocr/preprocess.py`
- `backend/app/ocr/types.py`
- `backend/app/routers/__init__.py`
- `backend/app/routers/access.py`
- `backend/app/routers/admin.py`
- `backend/app/routers/auth.py`
- `backend/app/routers/documents.py`
- `backend/app/routers/provider.py`
- `backend/app/routers/records.py`
- `backend/app/security.py`
- `backend/app/services/__init__.py`
- `backend/app/services/access.py`
- `backend/app/services/audit.py`
- `backend/app/services/chain.py`
- `backend/app/services/compare.py`
- `backend/app/services/ingest.py`
- `backend/app/services/insights.py`
- `backend/app/services/llm.py`
- `backend/app/services/patients.py`
- `backend/app/services/rag.py`
- `backend/app/services/summary.py`
- `backend/app/storage/__init__.py`
- `backend/eval/labqar_eval.py`
- `backend/eval/medlab_ocr_eval.py`
- `backend/eval/ocr_eval.py`
- `backend/eval/pubmedqa_eval.py`
- `backend/eval/summarize.py`
- `backend/requirements-dev.txt`
- `backend/requirements-optional.txt`
- `backend/requirements.txt`
- `backend/scripts/live_firebase_smoke.py`
- `backend/scripts/make_samples.py`
- `backend/tests/.pytest_cache/README.md`
- `backend/tests/conftest.py`
- `backend/tests/pytest.ini`
- `backend/tests/test_api_flow.py`
- `backend/tests/test_audit_chain.py`
- `backend/tests/test_eval_scripts.py`
- `backend/tests/test_firebase_auth.py`
- `backend/tests/test_hardening.py`
- `backend/tests/test_ocr_pipeline.py`
- `backend/tests/test_parser.py`
- `docs/ARCHITECTURE.md`
- `docs/DATASETS.md`
- `docs/FIREBASE.md`
- `docs/OCR_EVAL_SUMMARY.md`
- `docs/TESTING.md`
- `firebase/.firebaserc.example`
- `firebase/firebase.json`
- `firebase/firestore.rules`
- `firebase/storage.rules`
- `flutter_app/analysis_options.yaml`
- `flutter_app/lib/api.dart`
- `flutter_app/lib/firebase_rest.dart`
- `flutter_app/lib/l10n.dart`
- `flutter_app/lib/main.dart`
- `flutter_app/lib/screens.dart`
- `flutter_app/lib/store.dart`
- `flutter_app/pubspec.yaml`
- `flutter_app/test/api_test.dart`
- `flutter_app/test/firebase_rest_test.dart`
- `flutter_app/test/l10n_test.dart`
- `flutter_app/tools/patch_android.py`
- `web_dashboard/index.html`
- `web_dashboard/package.json`
- `web_dashboard/src/App.jsx`
- `web_dashboard/src/App.test.jsx`
- `web_dashboard/src/main.jsx`
- `web_dashboard/src/setupTests.js`
- `web_dashboard/src/styles.css`
- `web_dashboard/vite.config.js`

## Files created (23)
- `backend/alembic/versions/0002_audit_prev_hash_unique.py`
- `backend/alembic/versions/0003_notifications.py`
- `backend/app/firebase_auth.py`
- `backend/app/labs/knowledge_extra.py`
- `backend/app/routers/notifications.py`
- `backend/app/services/notify.py`
- `backend/scripts/live_firebase_smoke.py`
- `backend/tests/test_firebase_auth.py`
- `backend/tests/test_hardening.py`
- `backend/tests/test_notifications.py`
- `docs/DIAGNOSIS_AND_FIREBASE_REPORT.md`
- `docs/NOTIFICATIONS.md`
- `firebase/.firebaserc.example`
- `firebase/firebase.json`
- `firebase/firestore.rules`
- `firebase/storage.rules`
- `flutter_app/lib/firebase_rest.dart`
- `flutter_app/lib/store.dart`
- `flutter_app/test/api_test.dart`
- `flutter_app/test/firebase_rest_test.dart`
- `flutter_app/tools/patch_android.py`
- `web_dashboard/src/App.test.jsx`
- `web_dashboard/src/setupTests.js`

## Files modified (35)
- `README.md`
- `backend/.env.example`
- `backend/app/config.py`
- `backend/app/deps.py`
- `backend/app/labs/knowledge.py`
- `backend/app/labs/parser.py`
- `backend/app/main.py`
- `backend/app/models.py`
- `backend/app/ocr/engines.py`
- `backend/app/ocr/pipeline.py`
- `backend/app/ocr/preprocess.py`
- `backend/app/routers/admin.py`
- `backend/app/routers/auth.py`
- `backend/app/routers/documents.py`
- `backend/app/routers/provider.py`
- `backend/app/routers/records.py`
- `backend/app/services/access.py`
- `backend/app/services/audit.py`
- `backend/app/services/chain.py`
- `backend/app/services/ingest.py`
- `backend/app/services/insights.py`
- `backend/requirements.txt`
- `backend/tests/test_api_flow.py`
- `backend/tests/test_parser.py`
- `docs/FIREBASE.md`
- `docs/TESTING.md`
- `flutter_app/lib/api.dart`
- `flutter_app/lib/l10n.dart`
- `flutter_app/lib/main.dart`
- `flutter_app/lib/screens.dart`
- `flutter_app/pubspec.yaml`
- `web_dashboard/package-lock.json`
- `web_dashboard/package.json`
- `web_dashboard/src/App.jsx`
- `web_dashboard/vite.config.js`

## Files deleted
Only a stray `backend/tests/.pytest_cache/*` (cache, accidentally packaged before).
