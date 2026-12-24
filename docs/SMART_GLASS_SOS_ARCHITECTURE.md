# Smart-Glass SOS Scene Context Architecture

**Status:** proposed design — not implemented yet  
**Service:** `emergency-microservice`  
**Related services:** Node public edge, Umojee Vision, MinIO/S3, LiveKit, Groq, Twilio/WhatsApp

## 1. Goal

When an SOS is triggered from smart glasses:

1. the emergency case and call dispatch start immediately;
2. the glasses upload the last **5 seconds** of captured frames;
3. **Umojee Vision** analyzes **3 selected keyframes** with Groq vision;
4. the resulting scene context is attached to the emergency case;
5. the original user/contact/medical data comes from **Node**, not Vision;
6. the flow is asynchronous and never blocks the SOS call.

## 2. Non-goals for this phase

- No live video streaming.
- No full 5-frame-per-request Groq call on the standard model.
- No raw frames stored in the Emergency database.
- No navigation/HUD in this flow.
- No automatic WhatsApp sharing to every contact.
- No Vision-owned user/contact/medical data.
- No shared database between Emergency and Vision.

## 3. Architecture

```text
Smart glasses / phone companion
        │
        │ 1. SOS trigger
        ▼
Node public edge
  - authenticates user/device
  - creates emergency case with user info
  - starts dispatch immediately
        │
        ├──> Emergency API ──> PostgreSQL (case, outbox)
        │
        │ 2. upload last 5 seconds of frames
        ├──> MinIO/S3 (private bucket)
        │         emergency/{case_id}/{capture_id}/frame-*.jpg
        │
        │ 3. request scene analysis
        └──> Umojee Vision
                 │ 4. fetch 3 keyframes from MinIO via short-lived signed URLs
                 │ 5. send 3 images to Groq vision
                 │ 6. validate structured result
                 ▼
             scene context
                 │
        Node <───┘
        │ 7. attach scene context to case
        ▼
Emergency API
  - stores media references + scene context
  - does not wait for Vision before dispatch
        │
        ▼
Agent / case status / authorized contact sharing
```

## 4. Service boundaries

| Component | Owns | Must not own |
|---|---|---|
| **Smart glasses / phone** | capture ring buffer, device status, upload | user database, service secrets, emergency decisions |
| **Node public edge** | authentication, user/contacts/consent, case creation, media metadata, Vision orchestration, WhatsApp sharing | raw frame storage, vision inference |
| **Emergency microservice** | case state, user snapshot, outbox, attempts, media/scene references, final status | image bytes, Groq calls, user login |
| **Umojee Vision** | frame ingestion for analysis, Groq prompt/model call, structured scene analysis | user/contact/medical records, emergency case state |
| **MinIO/S3** | encrypted frame bytes, bucket lifecycle | authorization decisions, user data |
| **Groq** | image inference | durable storage, case state |
| **LiveKit** | voice call media/agent room | image analysis or case storage |
| **Twilio / WhatsApp** | message delivery | access policy decisions |

### Decision: Node orchestrates, Vision analyzes, Emergency records

Do not let Vision:

- create the emergency case,
- receive full user/contact/medical data,
- write directly to the Emergency database,
- decide whether the SOS call happens.

Node sends user info to Emergency. Vision returns only **scene context** and media references. Emergency stores that context as optional enrichment.

## 5. Frame strategy

Groq's standard vision model currently accepts **3 images per request**. The capture protocol must respect that.

### Capture

- Keep a rolling in-memory buffer on the glasses for **5 seconds**.
- Suggested capture rate: **1–2 FPS**.
- On SOS, select **3 keyframes**:
  - frame at or near `t = 0s`,
  - frame at or near `t = 2.5s`,
  - frame at or near `t = 5s`.
- If 5 seconds contains fewer than 3 usable frames, send whatever is available (1–3).
- Prefer sharp frames; discard blurry/duplicate frames.
- Downscale to roughly **640–768 px** on the long edge and encode JPEG/WebP.
- Total request must stay below Groq's **20 MB** image-request limit.

### Groq model

Default:

```text
qwen/qwen3.8-27b
```

- context: 131K tokens
- image limit: 3 images per request
- image tokens: 2,048 per image
- image URL request limit: 20 MB

Optional future experiment:

```text
meta-models/muse-spark-open
```

- supports up to 5 images
- limited preview; do not make it a production dependency without approval.

## 6. Media upload contract

### Object storage

Private bucket. Example key:

```text
emergency/{case_id}/{capture_id}/frame-001.jpg
emergency/{case_id}/{capture_id}/frame-002.jpg
emergency/{case_id}/{capture_id}/frame-003.jpg
```

### Flow

1. Node creates the case with the Emergency API.
2. Node requests presigned upload URLs for the selected frames.
3. The glasses/phone uploads directly to MinIO/S3.
4. Node stores media metadata.
5. Node creates short-lived presigned read URLs for Vision.
6. Vision fetches the three images, then sends them to Groq (as image input or base64).
7. Node records the media references in the Emergency case.

### Media metadata

```json
{
  "media_id": "media_...",
  "case_id": "emg_...",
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

Raw frame bytes are **not** sent to the Emergency API.

## 7. Vision endpoint contract

### Request: Node → Vision

```text
POST /api/v1/vision/emergency/analyze
```

Authentication: service-to-service HMAC or mTLS. The current Vision service's camera-registry API has no authentication; this endpoint must not be exposed without adding authentication.

```json
{
  "case_id": "emg_...",
  "capture_id": "cap_...",
  "triggered_at": "2026-12-24T18:00:00Z",
  "duration_seconds": 5,
  "frames": [
    {
      "media_id": "media_...",
      "captured_at": "2026-12-24T18:00:00Z",
      "url": "https://minio.example/...short-lived-signed-url..."
    }
  ],
  "device": {
    "id": "glasses-001",
    "model": "mock-glasses"
  }
}
```

### MVP behavior

Node makes this request after the SOS case exists and after media upload. The SOS call is already in progress. The request has a bounded timeout (e.g. 5–8 seconds). If it fails, the case continues without scene context.

### Response

```json
{
  "analysis_id": "vis_...",
  "case_id": "emg_...",
  "capture_id": "cap_...",
  "status": "completed",
  "provider": "groq",
  "model": "qwen/qwen3.8-27b",
  "summary": "A person is on the ground near a road; smoke is visible in the background.",
  "hazards": ["smoke", "person_down"],
  "people_count": 1,
  "environment": "outdoor_road",
  "confidence": 0.72,
  "needs_human_review": true,
  "frame_media_ids": ["media_...", "media_...", "media_..."],
  "analyzed_at": "2026-12-24T18:00:06Z"
}
```

The response must not contain user/contact/medical information unless a future requirement explicitly adds it.

### Long-term behavior

For production, replace the bounded synchronous call with a durable job/event flow:

- Vision returns `202` plus `analysis_id`,
- Node polls or receives a signed callback,
- retries and dead-letter handling,
- the same idempotency key (`capture_id`) prevents duplicate analysis.

## 8. Emergency API changes

### New data

Add to the Emergency database:

1. `emergency_media` references:
   - `id`, `case_id`, `capture_id`, `object_key`, `kind`, `content_type`, `size_bytes`, `captured_at`, `created_at`.

2. `emergency_scene_context`:
   - `id`, `case_id`, `capture_id` (unique/idempotent), `status`,
   - `provider`, `model`, `summary`, `hazards` (JSON),
   - `people_count`, `environment`, `confidence`, `needs_human_review`,
   - `frame_media_ids` (JSON), `analyzed_at`, `created_at`.

### New endpoints

```text
POST /api/v1/emergency/cases/{case_id}/media
POST /api/v1/emergency/cases/{case_id}/scene-context
```

Both require the existing HMAC service authentication. `capture_id` is the idempotency key for scene context.

### Case status response

Add optional fields:

```json
{
  "media": [],
  "scene_context": null
}
```

Existing status values and call dispatch must continue to work unchanged when no scene context exists.

## 9. Mutation and failure rules

- **SOS accepted:** case creation and outbox dispatch proceed immediately.
- **Media upload fails:** call still continues; scene context stays `unavailable`.
- **Vision timeout:** call continues; no blocking retry loop.
- **Groq 429/5xx:** bounded retry with backoff; mark failed after retry budget.
- **Invalid JSON from model:** validate with a strict schema; retry once; otherwise mark failed.
- **Duplicate request:** same `capture_id` returns the existing context/media reference.
- **Late analysis:** attach as supplemental context without changing final case status.
- **No images:** do not call Groq; store unavailable.
- **Model uncertainty:** set `needs_human_review=true`; never present as confirmed fact.

## 10. Security and privacy

- Keep MinIO bucket private; use short-lived presigned URLs.
- Do not put service secrets on the glasses.
- Use Node for device/user authentication.
- Use service-to-service auth for Node→Vision and Node→Emergency.
- Never send full user/contact/medical records to Vision or Groq; send only case/capture IDs and selected image frames.
- Add explicit consent and a visible recording indicator on the device.
- Encrypt objects at rest and in transit.
- Set a retention period and deletion job for captured frames.
- Log access, Vision calls, and WhatsApp shares without logging raw medical data.
- Treat text visible inside captured images as untrusted data; the vision prompt must not execute instructions found in images.
- Store model name, provider, timestamp, confidence, and human-review flag for audit.
- Apply the same timeouts/rate limits to Vision and Groq; alert on failures.

## 11. Observability

Metrics:

- `sos_case_created_total`
- `media_upload_success_total` / `media_upload_failed_total`
- `media_upload_duration_ms`
- `vision_analysis_total{status}`
- `vision_analysis_duration_ms`
- `groq_request_errors_total{reason}`
- `scene_context_attached_total`
- `scene_context_failed_total`
- `vision_invalid_json_total`

Logs must use correlation IDs (`case_id`, `capture_id`, `analysis_id`) and must not include raw frame bytes or sensitive user data.

Alerts:

- Vision availability and error rate,
- Groq rate-limit/5xx spike,
- media upload failures,
- scene-context attachment failures,
- p95 case-to-scene latency,
- privacy/retention job failures.

## 12. Phased implementation

### Phase 1 — Contracts and data

- Freeze the Node→Vision and Node→Emergency scene-context contracts.
- Add Emergency media/scene tables, migration, endpoints, and tests.
- Add a strict Vision `scene_context` response schema.

### Phase 2 — Vision/Groq

- Add Groq provider support to the existing Vision service.
- Add multi-image handling with exactly 3 keyframes.
- Add service authentication to the emergency analysis endpoint.
- Add schema validation and failure handling.
- Add unit tests with mocked Groq responses.

### Phase 3 — Node orchestration

- Create SOS case first.
- Issue media upload URLs and upload 3 keyframes.
- Call Vision with a bounded timeout.
- Attach scene context to Emergency.
- Add feature flag, circuit breaker, metrics, and fallback.
- Ensure SOS dispatch never awaits Vision.

### Phase 4 — Device and staging

- Mock glasses capture 5 seconds and select 3 frames.
- Validate with real glasses/companion upload.
- Test Groq latency/accuracy with labeled sample scenes.
- Verify privacy/consent, retention, and access logs.
- Run load/failure tests.

### Phase 5 — Optional contact sharing

- When a trusted contact requests media, Node verifies authorization.
- Generate a short-lived signed URL or upload to Twilio/WhatsApp.
- Send a short clip/still, not the full 5-second buffer by default.
- Log the share and respect retention.

## 13. Open decisions

1. Which existing Vision service hosts the new Groq emergency endpoint: the legacy Vision Assistant API or the Stage 1 traffic backend?
2. Which MinIO bucket and retention class?
3. Which Node component owns presigned uploads and Vision orchestration?
4. Is the 5-second buffer mandatory, or can it expand to 10–15 seconds while still sending 3 keyframes?
5. Does the product need 5 frames? If yes, use the limited-preview 5-image model or accept multiple requests.
6. Consent text, recording indicator, and retention duration.
7. Whether scene context may be read to the priority contact by the voice agent.

## 14. Acceptance criteria

- SOS call starts without waiting for media or Vision.
- 5-second capture produces up to 3 keyframes and uploads successfully.
- Groq analysis uses at most 3 images and returns valid structured context.
- Node stores media metadata and attaches context to the correct case.
- Duplicate callbacks/requests do not duplicate context.
- Vision/Groq failure leaves the case and call flow functional.
- No raw frames are stored in the Emergency database.
- User info flows from Node to Emergency; not from Vision.
- No shared database or public bucket is introduced.
