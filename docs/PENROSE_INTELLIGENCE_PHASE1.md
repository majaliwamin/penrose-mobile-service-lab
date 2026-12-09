# Penrose Intelligence — Phase 1

## Scope
Phase 1 introduces a hybrid AI foundation in the existing service-lab API:
local specialist triage is always available; an OpenAI-compatible cloud
reasoner is optional and is activated only when all three environment settings
are configured:

- `PENROSE_AI_BASE_URL` — HTTPS base URL for a compatible chat-completions API
  (HTTP is permitted only for localhost).
- `PENROSE_AI_MODEL` — model identifier.
- `PENROSE_AI_API_KEY` — secret, supplied only through the process environment.

The key is never accepted from the browser, persisted in the database, or
returned by the API. Cloud reasoning is not enabled by default. If the provider
is unavailable, the assistant falls back to local specialist analysis.

## Specialists
- Connectivity specialist: USB/ADB/Wi-Fi states and authorisation workflow.
- Firmware specialist: model/build identity and evidence-led compatibility.
- Repair-safety specialist: preflight, permission and confirmation boundaries.
- Technical triage: general symptom classification and evidence gaps.

## API
- `POST /api/intelligence/chat` — requires the existing `diagnostics.view`
  permission after authentication is configured.
- Request fields: `message`, optional bounded `history`, optional allowlisted
  `context`.
- Response identifies provider, specialist set, local analysis and execution
  mode. Phase 1 is analysis-only and never runs commands.

## Security and privacy
- Message limit: 4,000 characters; bounded conversation history and context.
- Context keys are allowlisted; arbitrary fields such as passwords are dropped.
- Per-actor request limit: 20 messages/minute.
- No device identifiers, logs, secrets or diagnostic payloads are automatically
  uploaded. Context must be deliberately supplied by the user.
- Existing session-token authentication and RBAC are enforced server-side.
- No pairing, connection, shell, firmware flashing, reset, lock bypass or repair
  execution is exposed to the model.

## Next phases
2. Read-only diagnostic context adapters and explainable evidence correlation.
3. Retrieval over approved manuals, firmware metadata and verified repair cases.
4. Proposal-only repair plans mapped to the existing Phase 9 workflow, with
   existing permissions, typed confirmation and preflight gates retained.
5. Outcome verification, feedback capture and multi-agent evaluation.

The phrase "expert-level" describes the target architecture, not a claim that
Phase 1 has autonomous general intelligence or validated repair accuracy.
