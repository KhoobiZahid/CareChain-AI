# CareChain AI

Consent-based patient record organiser: upload medical documents → multi-stage OCR → structured, reviewable
lab/medication/consultation data → care chain, comparison, rule-based findings, "Ask your records",
handoff summary → provider access only after patient approval, with a **tamper-evident hash-chained audit log**.
Adds a **provider-only AI Medical Insights** module (possible causes / differential considerations / suggested investigations).

> **Not a medical device. Not clinically validated.** Synthetic test data only. Insights are decision support for
> qualified clinicians, never diagnoses. See `docs/TESTING.md` for exactly what was and was not tested.

| Part | Path | Status |
|---|---|---|
| Backend (FastAPI, SQLite/PostgreSQL, OCR pipeline, Firebase-token auth) | `backend/` | **Tested** (92 automated tests pass; Firebase tested in emulator mode only) |
| Provider/Admin web dashboard (React + Vite) | `web_dashboard/` | Builds; 10 component tests pass (jsdom); **not browser-tested** |
| Patient app (Flutter, Android + Chrome) | `flutter_app/` | Source parses; app logic executed with stubs (33 checks pass); **`flutter analyze/test/run` NOT run** (no Flutter SDK here) |
| Firebase config/rules | `firebase/`, `docs/FIREBASE.md` | Auth integrated; Firestore/Storage deliberately unused (deny-all rules) |
| Docs | `docs/` | Diagnosis & change report, Firebase setup, architecture, testing, datasets |

Per the proposal: **no blockchain** (audit log is a SHA-256 hash chain, *not* a blockchain). **Firebase Authentication (free Spark plan) is integrated**; medical data and documents stay in the backend (Cloud Storage for Firebase needs the paid Blaze plan - see `docs/FIREBASE.md`). Notifications (in-app, polled; no push): `docs/NOTIFICATIONS.md`. Start with `docs/DIAGNOSIS_AND_FIREBASE_REPORT.md`.

## 1. Requirements
* Python 3.11+ (tested on 3.12), **Tesseract OCR 5** (`sudo apt install tesseract-ocr` / `brew install tesseract`; Windows: UB-Mannheim installer, add to PATH)
* Node 18+ (dashboard only), Flutter 3.22+ / Android SDK (mobile app only)

## 2. Run the backend
```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                       # then edit .env
python -c "import secrets;print(secrets.token_urlsafe(48))" # put the output in CARECHAIN_JWT_SECRET
# set CARECHAIN_BOOTSTRAP_ADMIN_EMAIL / _PASSWORD (min 10 chars, letters+digits) to create the first admin
alembic upgrade head                                       # create the schema (or let the app auto-create in dev)
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
API docs: http://localhost:8000/docs . Health: `/health`.

PostgreSQL: `pip install -r requirements-optional.txt` (psycopg) and set
`CARECHAIN_DATABASE_URL=postgresql+psycopg://user:pw@host/db`, then `alembic upgrade head` (**untested** – SQLite is what the tests ran on).

## 3. Run the provider/admin dashboard
```bash
cd web_dashboard && npm install && npm run dev            # http://localhost:5173 (proxies API to :8000)
npm test                                        # 10 component tests
```
1. Admin signs in with the bootstrap account → *Verify* new providers (simulated verification, as in the proposal MVP).
2. Provider registers/signs in → enters a Patient ID → patient must approve in the mobile app → records open for the approved time.

## 4. Run the Flutter app (Chrome or Android)
```bash
cd flutter_app
flutter create . --platforms=android,web --org com.example   # once: generates android/ and web/
python tools/patch_android.py                                # once: INTERNET/CAMERA permissions, http dev server, compileSdk 36 fix
flutter pub get
flutter pub upgrade --major-versions                         # picks plugin versions built for the newest Android SDK
flutter analyze && flutter test                              # please run both and report any message
flutter run -d chrome                                        # backend at http://localhost:8000 (default in Chrome)
flutter run -d emulator-5554                                 # Android emulator: backend at http://10.0.2.2:8000 (default)
```
Real phone: *Settings → Server address* → `http://<PC-IP>:8000` (same Wi-Fi) or `flutter run --dart-define=API_BASE_URL=http://<PC-IP>:8000`.
Install **Android SDK Platform 36** (Android Studio → SDK Manager) if Gradle asks for it. Chrome note: camera capture opens the file chooser; `flutter_secure_storage` works on `localhost`/https only.

## 5. Tests and evaluation
```bash
cd backend
python scripts/make_samples.py                  # (re)generates synthetic documents + ground truth in sample_docs/
pytest -m "not slow"                            # 88 tests, ~35 s
pytest -m slow                                  # scanned/photo OCR tests, several minutes on one CPU
python eval/ocr_eval.py --out eval/results/ocr_runs && python eval/summarize.py   # OCR accuracy report
python scripts/live_firebase_smoke.py      # needs a server started in Firebase-emulator mode (see docs/FIREBASE.md)
python eval/pubmedqa_eval.py --data eval/datasets/pubmedqa/data/ori_pqal.json --predictor majority
```
Datasets that must be downloaded manually (LabQAR, the Xue et al. lab-report images): `docs/DATASETS.md`.

## 6. Workflow
Upload → identify (PDF/scan/photo/DOCX) → text layer **or** rasterise + preprocess (orientation, deskew, grid-line removal, illumination, denoise, sharpen, threshold) → Tesseract (psm fallbacks, optional PaddleOCR) → independent re-read of every numeric token → line-based parsing (rows never merged) → validation (units, plausibility, printed-flag vs computed status) → **patient review (accept / edit / reject; originals preserved)** → events, proposed links, rule findings → consent-gated provider access → Insights (provider only).

## 7. Configuration
All settings are `CARECHAIN_*` environment variables (`backend/.env.example`). No secrets are hard-coded; production refuses to start without `CARECHAIN_JWT_SECRET`.
Optional: `CARECHAIN_STORAGE_ENCRYPTION_KEY` (Fernet) encrypts stored documents at rest. `CARECHAIN_LLM_PROVIDER=ollama` enables a **free local** LLM for the optional narrative/RAG rephrasing; paid APIs (`openai_compat`) need a key. Without an LLM everything works in deterministic mode.

## 8. Features that need paid/extra services (all optional)
Cloud LLM API · Firebase (free tier exists) · managed PostgreSQL · real provider-licence verification (simulated here) · SMS/e-mail notifications (not implemented).
