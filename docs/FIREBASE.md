# Firebase in CareChain AI (free Spark plan only)

## What is used, what is not (decisions)
| Firebase service | Used? | Why |
|---|---|---|
| **Authentication** (e-mail/password) | **Yes** | Free on Spark. Gives hosted password storage, password-reset and verification e-mails. The backend verifies Firebase ID tokens; **role, permissions, consent and activation stay in the CareChain database**. |
| **Cloud Firestore** | **No (deny-all rules shipped)** | All medical data is relational (documents ↔ fields ↔ events ↔ consent sessions ↔ hash-chained audit) and already lives in the backend DB. Mirroring it in Firestore would create duplicate/inconsistent copies and put PHI into a second system with its own rules. Free quota (1 GiB, 50k reads / 20k writes per day) would be enough for non-medical data, but there is none worth moving today. |
| **Cloud Storage for Firebase** | **No** | Google now requires the **paid Blaze plan** for Cloud Storage buckets (checked in the Firebase pricing/FAQ pages). Documents therefore stay in the backend's own storage (random file names, optional Fernet encryption at rest, access only through authorised API calls). |
| Security rules | **Yes (defence in depth)** | `firebase/firestore.rules` and `firebase/storage.rules` deny **all** client access, so enabling those products later cannot expose patient data by accident. |

No Blaze plan, billing account, paid API or service-account key is required.

## How sign-in works
```
App/Dashboard --(email+password)--> Firebase Identity Toolkit REST  --> ID token (1 h) + refresh token
App/Dashboard --(Authorization: Bearer <ID token>)--> CareChain API
CareChain: verify signature/audience/issuer/expiry (public Google certs, needs only the project id)
         -> look up users.external_uid -> role/permissions/is_active from the CareChain DB
```
* First-time users: the app creates the Firebase account, then calls `POST /auth/firebase/register` (profile + role `patient`/`provider`). If that second step fails (offline), the next sign-in shows **"Complete your profile"**; no duplicate Firebase account is created.
* `admin` can never be self-registered. The bootstrap admin (env vars) is linked to its Firebase account on first sign-in **only if the Firebase e-mail is verified** (prevents takeover of an e-mail address by someone who merely signs up with it).
* Providers still need administrator verification before they can request patient access, and patients must approve every access (consent sessions are unchanged).
* Disabling a user in the admin page sets `is_active=false` (enforced on every request) and, if a service account is configured, also disables the Firebase user and revokes refresh tokens.
* Modes: `CARECHAIN_AUTH_BACKEND=local` (default, old behaviour), `firebase`, or `both` (migration friendly; local accounts keep working).
* The Firebase **web API key is public by design** (it only identifies the project). It is served to the apps by `GET /auth/config`, so it is not hard-coded in Flutter/React. Restrict it in Google Cloud console (APIs & Services → Credentials: limit to *Identity Toolkit API* + *Token Service API*, and add HTTP-referrer / Android-app restrictions for release builds).

## One-time setup (≈10 minutes, no payment)
1. https://console.firebase.google.com → **Add project** (name e.g. `carechain-ai`). Decline Google Analytics. Stay on the **Spark (no-cost)** plan - do not click *Upgrade*.
2. **Project settings (gear) → General**: copy **Project ID** and (under *Your apps → Web app* — create a web app named "carechain-web" if none exists, no hosting) the **apiKey** value. Also available as *Web API Key* in *Project settings → General*.
3. **Build → Authentication → Get started → Sign-in method → Email/Password → Enable** (leave *Email link* off).
4. *(Recommended)* Authentication → Settings → **User actions**: keep e-mail enumeration protection **on**.
5. Put the two public values in `backend/.env`:
   ```
   CARECHAIN_AUTH_BACKEND=both            # or firebase
   CARECHAIN_FIREBASE_PROJECT_ID=your-project-id
   CARECHAIN_FIREBASE_WEB_API_KEY=your-web-api-key
   ```
   Restart the backend. `GET http://localhost:8000/auth/config` must now show `"firebase_enabled": true`.
6. Create the first admin: set `CARECHAIN_BOOTSTRAP_ADMIN_EMAIL/PASSWORD`, start the backend, then in the dashboard either sign in with the server password (mode `both`) or register that same e-mail in Firebase, click the verification e-mail link, and sign in.
7. *(Optional, only for \"disable user also in Firebase\" and `CHECK_REVOKED`)* Project settings → Service accounts → **Generate new private key**. Save the JSON **outside** the project folder (e.g. `C:\secrets\carechain-sa.json`), then set the environment variable `GOOGLE_APPLICATION_CREDENTIALS` to that path. Never commit it, never paste it in chat, never put it in Flutter/React code. If it ever leaks, delete the key in the console and create a new one.
8. *(Optional)* To apply the deny-all rules: `npm i -g firebase-tools`, `cd firebase`, copy `.firebaserc.example` to `.firebaserc` with your project id, `firebase login`, `firebase deploy --only firestore:rules` (only after you create a Firestore database; otherwise skip).

## Testing without a Firebase project
`firebase-admin` has an Auth **emulator mode**: with `FIREBASE_AUTH_EMULATOR_HOST` set it accepts unsigned tokens. The automated tests (`backend/tests/test_firebase_auth.py`) and `backend/scripts/live_firebase_smoke.py` use this. **Not tested against a live Firebase project** (none exists in the build environment) - do the checklist below after setup.

### Live checklist (please run once)
1. `curl localhost:8000/auth/config` → `firebase_enabled: true`.
2. Dashboard or app: Register → check that the Firebase console *Authentication → Users* shows the new user and that `users` in the CareChain DB has the same e-mail with `external_uid` filled.
3. Sign out/in; "Forgot password?" sends an e-mail; wrong password shows "Incorrect e-mail or password."
4. Turn Wi-Fi off during sign-in → clear "Could not reach Firebase" message.

## Troubleshooting
| Symptom | Cause / fix |
|---|---|
| `OPERATION_NOT_ALLOWED` message | Enable Email/Password in step 3. |
| `API key not valid` | Wrong key in `.env`, or key restrictions exclude *Identity Toolkit API*. |
| Backend `503 Authentication service temporarily unavailable` | The server cannot download Google's public certificates (no internet/firewall). |
| `403 profile_missing` | Firebase account exists without CareChain profile → the app shows *Complete your profile*. |
| `409 account with this e-mail already exists` | A local account has that e-mail; verify the e-mail in Firebase (link in the verification mail) and sign in again to link. |
| Chrome: CORS error | Backend must run in `CARECHAIN_ENV=dev` (allows any `http://localhost:<port>`) or list the origin in `CARECHAIN_CORS_ORIGINS`. |
