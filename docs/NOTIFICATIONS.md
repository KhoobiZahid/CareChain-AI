# Notifications

In-app notifications for all three roles. **Delivery = polling** (the apps ask `GET /notifications/unread-count` every 30 s and when opened), so no paid service, device SDK or service-account key is needed.
**Push notifications (Firebase Cloud Messaging) are NOT implemented**: FCM is free but needs the Firebase SDK in Flutter, device-token storage and a service account on the server; it could be added later (the `notifications` table already holds everything a push would send).

## Events
| Who | Type | When |
|---|---|---|
| Patient | `access_requested` | A verified provider requests access (once per pending request) |
| Patient | `document_ready` / `document_failed` | OCR finished / failed |
| Patient | `finding` | The rule engine created new "possible issue" findings (e.g. an ordered test has no report) |
| Patient, Provider | `access_expiring` | Session ends within 10 minutes (once) |
| Provider | `access_approved` / `access_rejected` / `access_revoked` | Patient decision or revocation |
| Provider | `access_expired` | Session expired (once) |
| Provider | `provider_verified` | Administrator verified the account |
| Admin | `provider_pending` | A provider registered and needs verification |

## Privacy rules (tested)
* Texts are fixed templates. They never contain test names/values, file names or patient names; `data` holds ids only.
* Providers see the **Patient ID** (which they typed themselves), patients see the **provider's name** (they must know who is asking).
* Unknown Patient IDs create no notification (no enumeration signal). Each user can read, mark or delete only their own (others get 404).
* Notifications older than 90 days are purged at start-up. Reading/deleting is not written to the audit log.

## API (all roles, bearer token)
`GET /notifications?limit=50&unread_only=false` · `GET /notifications/unread-count` · `POST /notifications/{id}/read` · `POST /notifications/read-all` · `DELETE /notifications/{id}`
Time-based events (`expiring`, `expired`) are created lazily when the user polls, and are de-duplicated with a unique `(user_id, dedupe_key)`.

## Apps
* **Flutter**: bell with unread badge in the app bar → list (unread highlighted, swipe to delete, pull to refresh, "mark all as read"); tapping opens the relevant tab (Access / Records / Care chain). English + Urdu titles.
* **Dashboard**: 🔔 in the header with badge and dropdown (mark read, mark all, delete); tapping a provider notification returns to *Patients*.
* Limitation: with polling, a new notification appears within 30 s (not instantly) and not while the app is closed.

Database: table `notifications` (migration `0003`).
