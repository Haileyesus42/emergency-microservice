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
  with **mock adapters** by default. Real **Telnyx SMS**, **LiveKit/Telnyx SIP
  voice dispatch**, a **separate free-Linphone SIP route**, and an **emergency
  voice-agent worker** are included behind configuration, but they require
  provider credentials for real E2E runs.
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
   ├─ voice adapter (mock or LiveKit/Telnyx SIP)
   └─ final state transitions
             │
             ▼
Emergency voice agent worker
   └─ LiveKit agent + Groq STT/LLM/TTS + AMD, reports via attempt token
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

Returns case state, attempts, media references, the latest optional scene
context, and timestamps. It never returns medical details or call transcripts.

### Add media reference

```http
POST /api/v1/emergency/cases/{case_id}/media
Content-Type: application/json
```

Stores a reference to a frame in object storage. Raw image bytes are never sent
to this service.

```json
{
  "media_id": "media_...",
  "capture_id": "cap_...",
  "object_key": "emergency/emg_.../cap_.../frame-001.jpg",
  "kind": "frame",
  "content_type": "image/jpeg",
  "size_bytes": 84231,
  "captured_at": "2026-12-24T18:00:00Z",
  "width": 640,
  "height": 480
}
```

The media ID is idempotent for the case.

### Add scene context

```http
POST /api/v1/emergency/cases/{case_id}/scene-context
Content-Type: application/json
```

Attaches Vision's structured, optional scene analysis. The `capture_id` is the
idempotency key. `frame_media_ids` must reference media already stored for the
case.

```json
{
  "capture_id": "cap_...",
  "status": "completed",
  "provider": "groq",
  "model": "qwen/qwen3.8-27b",
  "summary": "A person is on the ground near a road.",
  "hazards": ["person_down"],
  "people_count": 1,
  "environment": "outdoor_road",
  "confidence": 0.72,
  "needs_human_review": true,
  "frame_media_ids": ["media_..."],
  "analyzed_at": "2026-12-24T18:00:06Z"
}
```

This is optional enrichment. SOS dispatch never waits for it. The design is
documented in
[docs/SMART_GLASS_SOS_ARCHITECTURE.md](docs/SMART_GLASS_SOS_ARCHITECTURE.md).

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

## Voice and agent integration

The real voice path is included in code but is not enabled by default:

```dotenv
VOICE_ADAPTER_MODE=livekit
LIVEKIT_URL=wss://...
LIVEKIT_API_KEY=
LIVEKIT_API_SECRET=
# PSTN contacts (Telnyx)
LIVEKIT_OUTBOUND_TRUNK_ID=
TELNYX_FROM_NUMBER=
# Optional free-Linphone SIP contacts (sip.linphone.org)
LIVEKIT_LINPHONE_OUTBOUND_TRUNK_ID=
LIVEKIT_LINPHONE_SIP_DOMAIN=sip.linphone.org
EMERGENCY_AGENT_NAME=umojee-emergency-agent
AGENT_CALLBACK_SECRET=
GROQ_API_KEY=
EMERGENCY_API_BASE_URL=http://localhost:8000
```

Start the emergency agent worker separately:

```bash
python -m emergency_service.agent.main start
```

Or use the optional Compose profile:

```bash
docker compose --profile voice up -d --build emergency-agent
```

The worker is named `umojee-emergency-agent`, reports AMD through
`/api/v1/emergency/internal/attempts/{attempt_id}/amd` using a per-attempt token,
and is dispatched only for emergency rooms. The code is present, but real
provider E2E verification needs valid LiveKit/Telnyx trunk and Groq credentials.

### Free-Linphone SIP contacts

A contact can use a free-Linphone SIP URI such as:

```text
sip:haileemergencyp1@sip.linphone.org
```

When `LIVEKIT_LINPHONE_OUTBOUND_TRUNK_ID` is configured, the voice adapter strips
the full URI to the SIP user (`haileemergencyp1`) and uses the dedicated
`sip.linphone.org` outbound trunk. This is separate from the Telnyx PSTN trunk.
SMS is skipped for SIP-only contacts. The free Linphone service is a community
testing endpoint, not a production emergency carrier.

## MVP not included yet

- real-provider end-to-end verification (Telnyx SMS, LiveKit/Telnyx SIP, Groq),
- Node/mobile-app media capture and Vision orchestration integration,
- Vision Groq endpoint and service authentication,
- signature verification on provider webhooks / SMS delivery receipts,
- field-level encryption / KMS,
- retention and audit export,
- rate limiting and abuse protection,
- production metrics/tracing/alerting,
- Node integration client in the main Umojee backend.

These are the next phases. The service boundary, durable outbox, auth,
idempotency, status API, mock workflow, Telnyx SMS adapter, and real voice/agent
code paths are established first.
