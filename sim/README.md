# SOS simulation harness

These are local-only fakes for testing the emergency path without the real
Umojee Node backend or AI Concierge.

## Fake AI Concierge

```bash
python sim/fake_ai_concierge.py
```

Endpoints:

- `GET /healthz`
- `POST /api/v1/emergency/context`
- `POST /api/v1/emergency/webhook`

`TEST_PHONE` defaults to `+16293965086` (the Linphone test DID).

## Fake Node.js SOS trigger

```bash
SERVICE_SECRET=... \
EMERGENCY_API_URL=http://127.0.0.1:8023 \
AI_CONCIERGE_URL=http://127.0.0.1:8090 \
node sim/fake_node.js
```

Trigger:

```bash
curl -s -X POST http://127.0.0.1:8091/trigger-sos \
  -H 'content-type: application/json' \
  -d '{"phone":"+16293965086"}'
```

The fake Node signs the request with the same HMAC scheme as the real Node
edge. It does not send WhatsApp or SMS.
