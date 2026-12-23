# Umojee Emergency Microservice

Safety-critical SOS intake, durable orchestration, contact notification, and
emergency voice dispatch for Umojee.

This is the first MVP slice. It is intentionally a separate service from AI
Concierge, Unity, and Umojee Vision.

## Scope

- Node is the public edge. It owns users, contacts, consent, and medical data.
- This service owns an SOS **case**, its contact snapshots, attempt state,
  durable outbox work, and final outcome.
- Digital notifications and voice dispatch are provider adapters. The MVP ships
  with **mock adapters** by default. A real **Telnyx SMS** adapter is available
  behind `ADAPTER_MODE=telnyx`.
- The service is not publicly exposed. Node authenticates to it with an HMAC
  service signature.

## Architecture

```text
Node public edge
   │ signed request + Idempotency-Key
   ▼
Emergency API
   ├─ validates case and snapshots contacts/location/medical data
   ├─ creates case + durable outbox actions
   └─ returns 202 + case_id
             │
             ▼
Durable outbox worker
   ├─ SMS adapter (Telnyx or mock)
   ├─ voice / authority adapters (mock in MVP)
   └─ final state transitions
             │
             ▼
Emergency voice agent (future real LiveKit/Telnyx adapter)
   └─ reports AMD / call outcome against an attempt token
```

### Important design decisions

- **Postgres is the source of truth.** The MVP uses a Postgres-compatible SQL
  outbox with leases. Redis is not in the critical path.
- **No work starts in an API request.** The API persists the case and returns
  `202`; a worker executes queued actions.
- **Idempotency.** The `Idempotency-Key` header is required for case creation.
- **Service auth.** Node signs `service_id`, timestamp, method, path, body hash.
- **Per-attempt callbacks.** Voice-agent callbacks use an attempt token derived
  from the attempt ID, not a global static bearer token.
- **No medical details in SMS.** Digital alerts contain traveler name,
  alert type, optional location, and case ID. Telnyx is the messaging/carrier
  provider; WhatsApp is not included because it is a separate channel from
  Telnyx SMS/voice and would require a separate provider integration.
- **Location preference is respected.** `include_location=false` removes
  location from outbound message content.
- **Final status is explicit.** Cases end as `human_reached`,
  `no_human_reached`, `notified`, or `cancelled`.

## API

All case APIs require:

```http
X-Service-Id: umojee-node
X-Timestamp: <unix-seconds>
X-Signature: <hex HMAC-SHA256>
```

Signature input:

```text
<service_id>.<timestamp>.<METHOD>.<path>.<sha256(raw_body_hex)>
```

The body must be signed before/with the exact bytes sent. Timestamp tolerance is
5 minutes.

### Create case

```http
POST /api/v1/emergency/cases
Idempotency-Key: <unique-key>
Content-Type: application/json
```

```json
{
  "type": "sos",
  "user_id": "user-123",
  "user": {"name": "Test Traveler"},
  "contacts": [
    {
      "id": "contact-1",
      "name": "Emergency Contact",
      "phone": "+251900000000",
      "relationship": "sister",
      "priority": 1
    }
  ],
  "medical": {
    "blood_type": "O+",
    "allergies": ["penicillin"],
    "medications": [],
    "conditions": [],
    "emergency_notes": ""
  },
  "coordinates": {
    "latitude": 9.03,
    "longitude": 38.74,
    "accuracy_meters": 20
  },
  "location_label": "Bole, Addis Ababa",
  "include_location": true,
  "notify_contacts": true,
  "notify_authorities": false,
  "voice_dispatch": true
}
```

Response: `202 Accepted`.

```json
{
  "case_id": "emg_...",
  "status": "accepted",
  "status_url": "/api/v1/emergency/cases/emg_...",
  "duplicate": false
}
```

### Get status

```http
GET /api/v1/emergency/cases/{case_id}
```

Returns case state, attempts, and timestamps. It never returns medical details
or call transcripts.

### Cancel

```http
POST /api/v1/emergency/cases/{case_id}/cancel
```

### Agent AMD callback

```http
POST /api/v1/emergency/internal/attempts/{attempt_id}/amd
X-Attempt-Token: <attempt token>
```

```json
{
  "category": "human",
  "reason": "Answering-machine detection",
  "transcript": null
}
```

`category=human` finalizes the case as `human_reached`. Other categories
machine/uncertain/no-answer advance to the next contact attempt.

**MVP limitation:** the callback endpoint accepts `human` and machine-style
categories; real AMD integration and providers are future work.

### Health

```http
GET /healthz
```

## Local run

```bash
cp .env.example .env
# Set SERVICE_SECRET and AGENT_CALLBACK_SECRET in .env

docker compose up --build
```

Or run directly:

```bash
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
psql "$DATABASE_URL" -c 'select 1'
alembic upgrade head
uvicorn emergency_service.main:app --reload
.venv/bin/python -m emergency_service.worker
```

For local development `AUTO_CREATE_TABLES=true` can create tables on startup.
Production should set it to `false` and use Alembic migrations.

## Tests

```bash
pytest -q
```

Tests use SQLite in-memory and mock adapters. No external provider credentials
are required.

## MVP not included yet

- real LiveKit/Telnyx SIP voice dispatch,
- real emergency agent worker,
- signature verification on provider webhooks,
- field-level encryption / KMS,
- retention and audit export,
- rate limiting and abuse protection,
- production metrics/tracing/alerting.

These are the next phases. The service boundary, durable outbox, auth,
idempotency, status API, and mock workflow are established first.
