# Module B Mobile Repair API

## Authentication

Use the existing Django session. Call `GET /api/v1/auth/csrf/`, retain the `csrftoken` cookie, and submit credentials to `POST /api/v1/auth/login/` with that token in `X-CSRFToken`. Preserve both cookies returned by login, including `sessionid`. For later `POST` and `PATCH` requests send the rotated `csrf_token` from the login response as `X-CSRFToken`, with the current cookie jar. Send JSON with `Content-Type: application/json`.

A Customer can access only their own records. A Mitra can access only records assigned to their business. Account identity and role come from the Django session. Numeric Customer and Mitra IDs belong to separate tables. An inactive account cannot use the API.

## Endpoints

All paths below are under `/api/v1/` and end with a slash.

| Method and path | Role | Request | Success |
| --- | --- | --- | --- |
| `GET /repairs/` | Customer or Mitra | No body | `200` with `{"results": [...]}` containing summary objects |
| `POST /repairs/` | Customer | Create JSON and required `Idempotency-Key` header | `201` for creation or `200` for replay, with a detail object |
| `GET /repairs/{id}/` | Owner or assigned Mitra | No body | `200` with a detail object |
| `PATCH /repairs/{id}/` | Owner | Any subset of `item_name` and `description` | `200` with a detail object |
| `POST /repairs/{id}/cancel/` | Owner | Empty body or `{}` | `200` with the cancelled detail object |
| `POST /repairs/{id}/transition/` | Assigned Mitra | `expected_status`, `target_status` and optional `reason` | `200` with the updated detail object |

The legacy request without paging parameters keeps its original `{"results": [...]}` response of up to 50 recent rows. New clients use `GET /repairs/?scope=all` for a first page with `results` and `next_before`. To continue, send the same scope and `before=<next_before>`. A null cursor marks the end. Pages contain at most 50 rows ordered by `created_at` descending and then `id` descending. An invalid or out-of-scope cursor returns `400`.

The server applies ownership and the scope before paging. `pending` selects waiting records. `active` includes waiting, accepted and in-progress records for Customers and accepted and in-progress records for Mitra. `history` covers the remaining statuses. `scope=all` on the first page also returns `preview`, with up to two rows prioritizing open work (waiting first for Mitra), and `counts` for Mitra with exact `pending`, `active` and `history` totals for their assigned records. A direct authorized detail read can retrieve any repair in the caller's scope.

## Create and edit

```http
POST /api/v1/repairs/
Content-Type: application/json
Idempotency-Key: 2ba2e203-2f4b-4c19-93da-ee4a9243f50c

{"category":"gadget","mitra_id":1,"item_name":"Ponsel QA","description":"Layar mati."}
```

- All four fields are required. `category` accepts `gadget`, `elektronik`, `mobil`, `motor`, `sepeda`, `furnitur`, `sepatu`, `pakaian`, `jam`, `perhiasan` and `lainnya`.
- `item_name` is a trimmed nonblank string of at most 150 characters. `description` is a trimmed nonblank string. The model defines it as a text field with no field-level length limit.
- `mitra_id` is the integer PK of an active registered `authentication.MitraReparasi`, such as `id` from `GET /api/v1/locations/mitra/`. The client must keep registered results and external map results separate. Pass a registered ID from the discovery response and never pass an OpenStreetMap or legacy Mitra profile ID. Following the website's existing rule, a registered active Mitra is eligible even when their listed services do not include the selected category.
- Generate one UUID v4 per logical submission and send it as `Idempotency-Key`. Repeat with the same key after a network timeout. The key is scoped to the authenticated Customer and stored using the existing unique submission token. A replay returns the current detail of the original repair with `200` and does not apply the replayed body. A genuinely new request needs a new key. The web token flow remains separate.
- The session supplies the Customer. The server creates the record as `pending` and adds its initial history event in the model transaction.

For editing, submit for example `{"description":"Layar tetap mati."}` to `PATCH /api/v1/repairs/1/`. The server trims supplied values, keeps omitted fields and adds no status event. An empty JSON object is a no-op. Only a pending repair is editable. Ownership, category, assigned Mitra, status, history and timestamps are server-managed and rejected as input.

For cancellation, send `{}`. Only the owner can cancel a pending repair. Cancellation is a recorded status change and the row stays available to both authorized roles.

## Detail and history

A list summary contains these nine fields:

- `id` and `mitra_id` are integers.
- `category`, `item_name`, `description`, `status` and `mitra_name` are strings.
- `created_at` and `updated_at` are ISO 8601 timestamp strings.

The local HTTP smoke test returned this detail immediately after creation:

```json
{
  "id": 1,
  "category": "gadget",
  "item_name": "Ponsel QA",
  "description": "Layar mati.",
  "status": "pending",
  "mitra_id": 1,
  "mitra_name": "Bengkel QA",
  "created_at": "2026-12-07T14:08:08.742804Z",
  "updated_at": "2026-12-07T14:08:08.742818Z",
  "allowed_actions": ["edit", "cancel"],
  "allowed_transitions": ["cancelled"],
  "status_history": [
    {
      "from_status": null,
      "to_status": "pending",
      "occurred_at": "2026-12-07T14:08:08.743786Z",
      "actor_role": "customer",
      "reason": ""
    }
  ]
}
```

- `allowed_actions` uses the keys `edit`, `cancel` and `transition`. For an assigned Mitra viewing a pending request this is `["transition"]` and `allowed_transitions` is `["accepted","rejected"]`. Use these hints for labels and controls. Each write still checks role, ownership and status at the database.
- `status_history` contains actual events in ascending `occurred_at` order, with the event's primary key breaking timestamp ties. `from_status` may be null. `actor_role` is `customer`, `mitra` or null for an event without an actor. `reason` is the stored string, with an empty string if none was recorded. Actor IDs and Customer contact details are absent.
- A legacy record without history returns `[]`. Missing events are never generated on read. The domain rejects a transition if its stored history cannot be continued.

## Status changes

Send the exact `status` last read as `expected_status`. For example:

```json
{"expected_status":"pending","target_status":"rejected","reason":"Suku cadang tidak tersedia."}
```

| Current status | Role | Allowed target |
| --- | --- | --- |
| `pending` | Assigned Mitra | `accepted`, `rejected` |
| `pending` | Owner via `/cancel/` | `cancelled` |
| `accepted` | Assigned Mitra | `in_progress`, `unable_to_repair` |
| `in_progress` | Assigned Mitra | `completed`, `unable_to_repair` |

Terminal statuses are `completed`, `rejected`, `cancelled` and `unable_to_repair`. They return empty action and transition arrays. `reason` is trimmed, is required for `rejected` and `unable_to_repair`, and has a 2,000-character mobile API limit. Other Mitra transitions may omit it. Each successful transition appends one history record atomically.

## Errors and conflicts

| HTTP status | Meaning and JSON |
| --- | --- |
| `400` | Invalid input, e.g. `{"reason":["A reason is required for this outcome."]}` or `{"idempotency_key":["Use a UUID v4 in the Idempotency-Key header."]}`. Domain errors use field arrays or `non_field_errors`. Malformed JSON uses DRF's `detail` message. |
| `403` | Missing session, invalid or missing CSRF on a write, inactive account or wrong role. DRF returns a `detail` message. Login has its existing contract. |
| `404` | Missing or out-of-scope record for the role. The response uses `detail`. |
| `409` | Status changed or the repair is no longer pending, e.g. `{"detail":"The request status changed. Reload and try again.","current_status":"accepted"}`. A rolled-back integrity failure returns a generic `detail` message. |
| `405` | Method unsupported by the endpoint. The response uses `detail`. |

On a `409`, reload detail and replace the available controls with the server response. Repeating a cancel returns `409` without a second history event. Repeating a Mitra transition with its old `expected_status` also returns `409`. An impossible transition using the actual current status returns `400`.

## M4 screen handoff

- **Customer list and Mitra incoming requests.** Render `GET /repairs/` with the existing summary fields. Use each row's `id` to open detail.
- **Submission.** Pass the canonical registered Mitra ID from discovery. Retain the same idempotency UUID across retries and render field errors beside the corresponding input.
- **Customer and Mitra detail.** Render `GET /repairs/{id}/`, including its actual timeline and action hints. Replace the displayed detail with the response after each successful write.
- **Edit and cancel.** Show these controls only when present in `allowed_actions`. Send only changed editable fields. A cancelled repair remains in the list.
- **Mitra status controls.** Offer server-provided transitions and clamp the reason field to the API limit. Submit the last read status with each transition.
- **Impact and review.** A completed repair contributes to `GET /api/v1/impact/`. It becomes eligible in `GET /api/v1/reviews/pending/` for its owner until reviewed. This uses the existing review eligibility and counts on the same Django record. Other statuses do not count.

## Deployment

This implementation uses the existing repair tables and unique submission token. There is no M3 migration or dependency. The target database must already include the existing `repair.0002_repairrequest_submission_token` migration. Apply normal outstanding migrations during the team's deployment workflow if needed. The local tests used SQLite for ordinary behavior and PostgreSQL for concurrent writes.
