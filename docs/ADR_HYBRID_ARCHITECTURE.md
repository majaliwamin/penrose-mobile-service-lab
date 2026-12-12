# Architecture Decision Record — Hybrid deployment architecture

- **Status:** Accepted; implementation in progress
- **Decision date:** 2026-12-12
- **Scope:** Penrose Mobile Service Lab only
- **Supersedes:** The assumption that the current single-process modular monolith is the final deployment architecture
- **Does not supersede:** Existing device-safety, consent, authentication, RBAC, audit, evidence and offline-operation requirements

## Decision

Penrose will evolve to a **hybrid architecture**. It will retain modular domain code, but selected capabilities will become independently deployable services. Device operations remain close to the physical workstation and must not require a cloud connection.

The existing repository at this decision point is still a modular monolith: `app/api/server.py` starts one Python HTTP process, `app/api/application.py` composes the domain services in that process, and those services share the configured database. The Android MediaProjection capture agent is a separate Android application component, not yet a general-purpose workstation Device Agent. This ADR records the target; it does not claim that extraction has already happened.

## Target topology

```text
Desktop client / Browser client
          | HTTPS / authenticated local API
          v
Penrose Workstation Device Agent (local computer)
  - USB, ADB, Fastboot and transport discovery
  - local diagnostics and device identity
  - consent-bound screen capture / input
  - controlled repair command gateway
  - offline queue for signed/auditable sync records
          |
          | versioned API; outbound connection only when remote sync is enabled
          v
Penrose Platform API / service gateway
  |          |             |              |
  v          v             v              v
Identity   Case & QA    Firmware       Intelligence
& Email    & Repair     Intelligence   / Notifications
  |          |             |              |
  +----------+-------------+--------------+
                     |
       Domain-owned persistence / event contracts
                     |
     PostgreSQL, object storage, event transport,
     secrets, audit, metrics and tracing
```

The diagram is a logical target, not a claim that these deployed services or infrastructure already exist.

## Placement rules

### Local workstation Device Agent

The Device Agent is installed and runs on the computer that can physically reach the handset. It owns hardware-facing operations and exposes a narrow, authenticated local interface to the desktop/browser clients. It must:

- discover only devices actually enumerated by the local operating system and approved tools;
- use typed command/argument allowlists, bounded timeouts and output limits;
- enforce user authorisation and explicit consent for capture or device modification;
- keep repair modification disabled unless the existing explicit process opt-in and all repair gates pass;
- mask identifiers in logs and responses, and append auditable evidence for privileged actions;
- continue safe local diagnostics when the internet or platform services are unavailable;
- never expose ADB/Fastboot directly to the public internet or accept arbitrary shell commands.

The current Python API owns much of this hardware-facing composition. Extraction must move these responsibilities behind a versioned local-agent contract without changing their safety semantics. The existing Android capture APK remains a handset-side capture component; it is not a substitute for the workstation Device Agent.

### Independently deployable platform services

Extract by bounded context and operational need, not by individual Python package or function:

1. **Identity and Registration:** account lifecycle, email verification, sessions, roles and service-to-service identity.
2. **Case, Quality and Repair Management:** case records, workflow state, technician actions, QA, compliance and evidence metadata. Physical execution remains delegated to the local agent.
3. **Firmware Intelligence:** firmware metadata, integrity, compatibility and repository indexing. Large firmware artefacts belong in object storage; metadata and access policy remain in the service.
4. **Penrose Intelligence:** analysis orchestration and knowledge retrieval, with explicit data minimisation and permission-scoped context.
5. **Notifications:** email and other delivery adapters, retries, delivery status and user preferences.
6. **Security and Audit:** shared identity policy and verifiable audit contracts. Domain services must not bypass authorisation or write another domain's records.

The first service extraction should be Identity/Registration because it has a clear remote boundary and email delivery requirement. The Device Agent boundary is developed in parallel because it is foundational to safe local operation.

## Contracts and data ownership

- Use versioned HTTP APIs for request/response operations and a versioned event envelope for asynchronous facts.
- Every event carries `event_id`, `event_type`, `schema_version`, `occurred_at`, `producer`, `correlation_id` and a minimal payload.
- Consumers must be idempotent; delivery is at-least-once. Do not assume exactly-once delivery.
- Use an outbox/inbox pattern when a database update and event publication must remain consistent.
- Each independently deployed service owns its write model and migrations. No service may directly update another service's tables.
- Share identifiers and contracts, not ORM models or database sessions, across process boundaries.
- Store media, firmware and large evidence objects in object storage; persist metadata, hashes, access policy and references in the owning service.
- Use a supported message transport only when asynchronous workflows require it. Do not introduce a broker merely to satisfy an architectural label.

## Security and availability requirements

- Device Agent listens on loopback by default. Any LAN access requires explicit opt-in, authenticated pairing, TLS, firewall guidance, replay protection and auditable revocation.
- Platform-to-agent communication is initiated outbound by the workstation when remote access is enabled; no public ADB endpoint is permitted.
- Use short-lived, scoped credentials for user and service identities. Secrets are never committed or returned in API responses.
- Local read-only diagnostics and evidence capture must not be blocked by platform outages. Cloud-dependent features must show a clear unavailable/offline state.
- Device-modifying operations remain technician initiated, permission checked, consented, preflighted, explicitly confirmed and audited.
- iOS support, if added, uses its own supported platform integration; Android ADB/MediaProjection assumptions must not be applied to iOS.

## Migration sequence

1. **Boundary inventory and compatibility baseline.** Map every device-facing operation, caller, permission, audit event, persistence dependency and test. Add contract tests before moving code.
2. **Workstation Device Agent extraction.** Create a separate local process/package with health, capability discovery, device discovery and diagnostics endpoints. Move one read-only vertical slice first; preserve the current API as a compatibility adapter until clients migrate.
3. **Identity/Registration extraction.** Define identity tokens, email-verification lifecycle, role/permission claims and service authentication. Move registration and email delivery behind the service contract.
4. **Case and evidence APIs.** Separate case/workflow persistence from physical execution. The agent reports signed/traceable operation outcomes and evidence references.
5. **Firmware and Intelligence extraction.** Introduce service-owned persistence and object-storage references; retain offline/local firmware inspection where needed.
6. **Notifications and operational platform.** Add delivery workers, retries, observability and operational runbooks.
7. **Remove compatibility adapters only after parity.** Require integration, migration, security, offline and physical-device verification before decommissioning old paths.

Each stage is independently reviewable and reversible. Do not perform a big-bang rewrite.

## Acceptance gates

A stage is not complete merely because files have been moved. It must demonstrate:

- separate process startup and shutdown where the boundary requires it;
- versioned request/response and event contract tests;
- explicit authentication, authorisation, tenant/user scoping and audit coverage;
- no cross-service database writes;
- bounded timeouts, retries and idempotency where relevant;
- offline behaviour for local device operations;
- compatibility tests for existing browser and desktop clients;
- unit, integration and migration tests in CI;
- a documented rollback path;
- physical-device evidence for claims about actual USB/ADB/Fastboot/capture behaviour.

## Explicit non-goals

- A microservice for every package or Python module.
- Kubernetes or a service mesh before scale and operational need justify them.
- Cloud-hosted ADB, public device ports or a mandatory internet connection for local diagnostics.
- A shared database in which every service can write every table.
- Replacing working features or changing device-safety policy as part of architectural extraction.
