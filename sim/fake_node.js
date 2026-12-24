#!/usr/bin/env node
/**
 * Fake Node.js public edge for local SOS simulation.
 *
 * POST /trigger-sos
 *   1. reads emergency context from the fake AI Concierge
 *   2. builds an emergency case payload
 *   3. signs a request to the emergency microservice
 *   4. returns the emergency service's response
 *
 * No authentication/user database is needed; this is only a test harness.
 */

const http = require("node:http");
const crypto = require("node:crypto");

const PORT = Number(process.env.FAKE_NODE_PORT || 8091);
const EMERGENCY_API_URL = (process.env.EMERGENCY_API_URL || "http://127.0.0.1:8023").replace(/\/$/, "");
const AI_CONCIERGE_URL = (process.env.AI_CONCIERGE_URL || "http://127.0.0.1:8090").replace(/\/$/, "");
const SERVICE_ID = process.env.SERVICE_ID || "umojee-node";
const SERVICE_SECRET = process.env.SERVICE_SECRET || "";
const TEST_PHONE = process.env.TEST_PHONE || "+16293965086";

function signServiceRequest({ method, path, body, timestamp }) {
  const bodyHash = crypto.createHash("sha256").update(body).digest("hex");
  const message = `${SERVICE_ID}.${timestamp}.${method.toUpperCase()}.${path}.${bodyHash}`;
  return crypto.createHmac("sha256", SERVICE_SECRET).update(message).digest("hex");
}

async function readJson(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  if (!chunks.length) return {};
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

async function triggerSos(input) {
  if (!SERVICE_SECRET) throw new Error("SERVICE_SECRET is required");
  const userId = input.user_id || "sim-user";
  const type = input.type || "sos";

  const contextResponse = await fetch(`${AI_CONCIERGE_URL}/api/v1/emergency/context`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ user_id: userId, signal_type: type }),
  });
  if (!contextResponse.ok) {
    throw new Error(`Fake AI context failed: HTTP ${contextResponse.status}`);
  }
  const context = await contextResponse.json();
  const phone = input.phone || context.contacts?.[0]?.phone || TEST_PHONE;
  const contacts = (context.contacts || [{ id: "sim-contact-1", name: "Test Contact", phone, priority: 1 }]).map(
    (contact) => ({ ...contact, phone: input.phone || contact.phone || phone })
  );
  const payload = {
    type,
    user_id: String(context.user?.id || userId),
    user: { name: context.user?.name || "Simulated Traveler" },
    contacts,
    medical: context.medical || {},
    coordinates: context.location?.coordinates || null,
    location_label: context.location?.label || "Simulated location",
    notify_contacts: input.notify_contacts ?? true,
    notify_authorities: input.notify_authorities ?? false,
    include_location: input.include_location ?? true,
    voice_dispatch: input.voice_dispatch ?? true,
  };

  // Mirrors Node's WhatsApp/AI notification call. The fake AI only acknowledges.
  await fetch(`${AI_CONCIERGE_URL}/api/v1/emergency/webhook`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ ...payload, voice_dispatch: false }),
  });

  const path = "/api/v1/emergency/cases";
  const body = Buffer.from(JSON.stringify(payload), "utf8");
  const timestamp = String(Math.floor(Date.now() / 1000));
  const headers = {
    "content-type": "application/json",
    "idempotency-key": input.idempotency_key || crypto.randomUUID(),
    "x-service-id": SERVICE_ID,
    "x-timestamp": timestamp,
    "x-signature": signServiceRequest({ method: "POST", path, body, timestamp }),
  };
  const response = await fetch(`${EMERGENCY_API_URL}${path}`, { method: "POST", headers, body });
  const result = await response.json().catch(() => ({}));
  return { statusCode: response.status, result, sent_payload: payload };
}

const server = http.createServer(async (req, res) => {
  try {
    if (req.method === "GET" && req.url === "/healthz") {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ status: "ok", service: "fake-node", emergency_api: EMERGENCY_API_URL, ai_concierge: AI_CONCIERGE_URL }));
      return;
    }
    if (req.method === "POST" && req.url === "/trigger-sos") {
      const input = await readJson(req);
      const result = await triggerSos(input);
      res.writeHead(result.statusCode, { "content-type": "application/json" });
      res.end(JSON.stringify(result));
      return;
    }
    res.writeHead(404, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: "not found" }));
  } catch (error) {
    res.writeHead(500, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: error.message }));
  }
});

server.listen(PORT, "0.0.0.0", () => {
  console.log(`fake-node listening on http://0.0.0.0:${PORT}`);
});
