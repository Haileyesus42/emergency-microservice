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

`TEST_PHONE` defaults to `sip:haileemergencyp1@sip.linphone.org` (the verified free Linphone test account).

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
  -d '{"phone":"sip:haileemergencyp1@sip.linphone.org"}'
```

The fake Node signs the request with the same HMAC scheme as the real Node
edge. It does not send WhatsApp or SMS.

Case status through the fake Node:

```bash
curl -s http://127.0.0.1:8091/case/<case_id>
```

## Test console

Serve the static console on port 8092:

```bash
python -m http.server 8092 --directory sim/frontend
```

Then open `http://127.0.0.1:8092`. The page shows live `/healthz` status for
the Emergency API, fake AI Concierge, and fake Node. The fake Node must be
running with the same `SERVICE_SECRET` used by the Emergency API and the
`TEST_PHONE=sip:haileemergencyp1@sip.linphone.org` setting.

The test console and test API allow local browser origins through the
`CORS_ALLOW_ORIGINS` setting. Keep this permissive only for local test.
