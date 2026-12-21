# Backend Architecture — Distributed Tourism Marketplace (Nigeria, Diaspora-Funded)

**Document:** ARCH-TOUR-001
**Version:** 1.0
**Status:** For engineering review
**Contract:** Designed against `reports/requirements.md` (SRD-TOUR-001 v1.1). Every decision is traceable to a `req_id`.
**Posture:** Multi-state, regulation-adaptive, event-driven microservices on NestJS. No state-specific business logic in application code (NFR-REG-001).

---

## 0. Baseline & design stance

The PRD defines ~15 bounded contexts (§5) with explicitly different consistency requirements, a strong-consistency **eligibility gate** that booking and payout must call (§12 principle 1), a **data-layer expiry gate** (§12 principle 2), a **jurisdiction-first** model where all 36 states + FCT are addressable from day one (Rev 1.1 §1.1), an **append-only ledger** (§12 principle 6), and a **no-wallet** money model (C-003, FR-PAY-002).

We therefore choose a **modular-microservice, event-driven architecture**: each bounded context is a deployable NestJS service owning its own store (database-per-service), communicating through a durable event bus with an outbox pattern (FR-BKG-004). Strong-consistency contexts (provider/licence, availability, booking, payments/ledger, audit) are not split into sharded shards; they are single-owner services with strong internal consistency and synchronous eligibility/availability calls where the PRD demands it. Eventual-consistency contexts (search, notifications, reviews) consume events and tolerate staleness.

**Why not a modular monolith?** The PRD's independent consistency boundaries, independent scaling targets (NFR-PERF-003), independent regulatory change cadence (NFR-REG-002 — rule-set activation must be an operational action, not a deploy), and data-residency segregation (NFR-SEC-001) justify independent deployment. We keep service count bounded and pragmatic; we do not split for splitting's sake.

**What we intentionally do not optimize for:** we do not optimise for sub-millisecond cross-service latency (the PRD budgets 800 ms search / 1.5 s eligibility, NFR-PERF-001/002); we do not build the curation/bundle saga in MVP (FR-CUR is "Could"); we do not build transport/security verticals (Phase 2/4).

---

## 1. System architecture diagram (ASCII)

All components are **containerised** (Docker images, orchestrated on Kubernetes; see §7).

```
                          +-------------------------------------------------------------+
                          |                        CLIENTS                             |
                          |  Web (responsive)  |  Provider mobile-web  |  Admin console  |
                          +-----------------------------+-----------------------------+
                                                       |  HTTPS / TLS (NFR-SEC-001)
                                                       v
        +-----------------------------------------------------------------------------+
        |                         API GATEWAY / BFF  (gateway-service)                |
        |   authN edge, rate-limit, request-id/correlation, routing, BFF aggregation   |
        |   (FR-ID-003, NFR-SEC-003, NFR-OPS-001)                                     |
        +-----------------+------------------+--------------------+-------------------+
                          |                  |                    |
        +-----------------v----+  +----------v---------+  +-------v-------------+   +-------------------+
        |  identity-service    |  | verification-service|  |  jurisdiction-service|   |  admin-service     |
        |  (Identity & Access) |  | (KYC/KYB, sanctions)|  | (State rule sets)    |   |  (Back office)     |
        |  PostgreSQL          |  | PostgreSQL + KMS/    |  |  PostgreSQL          |   |  PostgreSQL        |
        |                      |  |  Restricted obj store|  |                      |   |                     |
        +----------+-----------+  +---------+-----------+  +---------+-----------+   +---------+---------+
                   |                    |                         |                       |
   +----------------+-------------------+-------------------------+-----------------------+----------------+
   |                              EVENT BUS  —  RabbitMQ (durable, outbox-backed)                                |
   |   exchanges: verification / provider / jurisdiction / catalogue / booking / payment / review / ts / ntf / audit |
   +----+--------+--------+--------+--------+--------+--------+--------+--------+--------+--------+--------+------+
        |        |        |        |        |        |        |        |        |        |        |
        v        v        v        v        v        v        v        v        v        v        v
  +--------+ +--------+ +--------+ +--------+ +--------+ +--------+ +--------+ +--------+ +--------+ +--------+
  |catalogue| |location| | search | |availab-| | booking| | payment| | payout | |review  | |trust-  | |compli-|
  | service | | service | | service| | ility  | | service| | service| | service| |service | |safety | | ance  |
  |PostgreSQL| |PostGIS | |OpenSearch| |PostgreSQL| |PostgreSQL| |PostgreSQL| |PostgreSQL| |PostgreSQL| |PostgreSQL|
  |         | |+Redis  | |(derived)| |+Redis   | |(+outbox)| |(+outbox, | |         | |         | |(+outbox)|
  |         | |         | |         | |         | |  ledger)| |          | |         | |         | |         |
  +----+----+ +----+----+ +----+----+ +----+----+ +----+----+ +----+----+ +----+----+ +----+----+ +----+----+
       |           |           |           |           |           |           |           |           |
       +-----------+-----------+-----------+-----------+-----------+-----------+-----------+-----------+
                          |
                          v
        +-------------------------------------------------------------+
        |  audit-service  (append-only, immutable)  +  notification-service (at-least-once)  |
        |  PostgreSQL (WORM) / object store                  PostgreSQL                       |
        +-------------------------------------------------------------+

   EXTERNAL SYSTEMS (adapters behind each service, NFR-REL-005 circuit-breakers):
   +----------------+   +----------------+   +--------------------+   +-------------------+
   | BVN/NIN (INT-001)|  | CAC lookup     |  | Sanctions/PEP/AM   |  | CBN-licensed       |
   | (async, tokenised)|  | (INT-002)      |  | vendor (INT-003)   |  | payment partner    |
   +----------------+   +----------------+   +--------------------+  | (INT-004, IMTO/PSSP)|
   +----------------+   +----------------+                            +-------------------+
   | Maps/geocode   |  | Doc storage    |  | Email/SMS (INT-007)    |  | Tax export (INT-008)|
   | (INT-005)       |  | (INT-006, KMS) |  |                        |  |                   |
   +----------------+   +----------------+   +------------------------+  +-------------------+

   NOTE: Every box above is a containerised workload. Stateful stores (PostgreSQL/PostGIS/
   OpenSearch/Redis/RabbitMQ) run as managed or stateful-set workloads with persistence.
   Provider/licence, availability, booking, payment/ledger and audit are STRONG consistency;
   search, notifications and reviews are EVENTUAL consistency (PRD §5).
```

---

## 2. Technology stack

| Concern | Choice | Rationale / req trace |
|---|---|---|
| Language / runtime | **Node.js 20 LTS + TypeScript 5** | Required NestJS runtime; strong typing for money/eligibility invariants (NFR-AUD). |
| Framework | **NestJS 10 (modular, DI, guards/pipes/interceptors/filters)** | Per-service application logic; lifecycle primitives for cross-cutting concerns. |
| API style | **REST (OpenAPI 3.1)** for all public + admin APIs; **internal gRPC** for hot eligibility/availability calls | REST for BFF/mobile; gRPC for low-latency strong-consistency calls (NFR-PERF-002). |
| Primary DB | **PostgreSQL 16** (per service, database-per-service) | Strong consistency, transactions, append-only ledger via triggers (FR-PAY-005, NFR-AUD-002). |
| Geospatial store | **PostgreSQL + PostGIS** (authoritative) | FR-LOC-004 authoritative geometry; FR-LOC-002 coarse/precise separation; NFR-PERF-004 indexed geo. |
| Search index | **OpenSearch / Elasticsearch** (derived) | FR-SRCH-001/002; eventual consistency; FR-SRCH-003 degraded fallback. |
| Cache / holds | **Redis 7** | Soft holds with TTL (FR-AVL-003); eligibility read-cache with strong invalidation (see §3.4). |
| Message queue | **RabbitMQ 3.13** (durable exchanges, confirm/publish, manual ack) | Outbox pattern (FR-BKG-004); at-least-once (FR-NTF-002); saga choreography. |
| Object storage | **Encrypted object store, region-pinned, KMS-backed** (S3-compatible) | KYC docs / precise location (NFR-SEC-001, FR-PROV-003, FR-LOC-005). |
| Secrets / crypto | **KMS + Vault** | Tokenise BVN/NIN (FR-KYC-003), encrypt at rest (NFR-SEC-001). |
| Observability | **OpenTelemetry → Prometheus + Grafana + Loki/Tempo** | NFR-OPS-001 logs/metrics/traces; alert on eligibility-bypass attempts. |
| Deploy / orchestration | **Kubernetes + Helm; blue/green** | NFR-OPS-003 zero-downtime; NFR-OPS-002 env parity. |
| CI/CD | **GitOps (ArgoCD) + container image provenance** | NFR-OPS-003; supply-chain controls. |
| Config | **Feature flags + versioned rule sets** | FR-ADM-003, NFR-REG-002 (rule-set activation is operational, not a deploy). |

---

## 3. Database schema design (per-service; key tables)

Database-per-service (each service owns its writes; cross-service reads via events/queries, §5).

### 3.1 identity-service
- `users(id, type[customer|provider_applicant|staff], country_of_residence, phone_cc, status, created_at)` — FR-DIA-001.
- `staff_roles(id, user_id, role, scope, mfa_required)` — FR-ID-002.
- `sessions(id, user_id, token_ref, expires_at, revoked_at)` — FR-ID-003.
- `authz_decisions(id, actor, action, resource, timestamp, decision, correlation_id)` — FR-ID-004.

### 3.2 verification-service
- `verification_records(id, subject_type, subject_id, method, vendor, reviewer, timestamp, outcome, risk_tier, evidence_ref)` — FR-KYC-008.
- `kyc_documents(id, subject_id, doc_type, object_ref, checksum, retention_date, classification=RESTRICTED)` — FR-KYC-003, NFR-SEC-001.
- `sanctions_screenings(id, subject_id, vendor, run_at, result, evidence_ref)` — FR-KYC-004.
- `risk_tiers(id, vertical, default_tier, config_json)` — FR-KYC-005.
- BVN/NIN stored only as **token/hash + vault ref** (FR-KYC-003); raw values transient.

### 3.3 provider-service (gating authority)
- `providers(id, user_id, legal_name, trading_name, type[individual|business], jurisdiction, status)` — FR-PROV.
- `provider_principals(id, provider_id, role, verified, screened_at)` — FR-KYC-002, FR-PROV-005.
- `provider_verticals(id, provider_id, vertical, state, lga, rule_set_version, risk_tier, status, re_evaluation_required)` — FR-JUR-004, C-007, FR-LIC-008.
- `licences(id, provider_vertical_id, type, authority, jurisdiction, number, issue_date, expiry_date, status)` — FR-LIC-001; **status is the gate, not the date** (FR-LIC-002).
- `insurance_policies(..., status, expiry_date)` — FR-LIC-001/006.
- `payout_accounts(id, provider_id, name, token_ref, ownership_verified, verified_at)` — FR-PROV-007, FR-PAY-009.
- `eligibility_cache` (Redis-backed, see §3.4).
- **Data-layer gate:** a Postgres trigger / scheduled job flips `licences.status = EXPIRED` at midnight on `expiry_date`; eligibility reads `status` only (FR-LIC-002, §12 principle 2).

### 3.4 jurisdiction-service (state rule sets)
- `state_rule_sets(id, state, vertical, provider_type, version, status[DRAFT→IN_REVIEW→ACTIVE→SUPERSEDED→RETIRED], effective_from, author, reviewer, approved_at, rationale)` — FR-JUR-002, C-009.
- `rule_set_licences(id, rule_set_id, licence_type, authority, insurance_required)` — FR-JUR-001, FR-PROV-001/002.
- `rule_set_tax_config(id, rule_set_id, tax_name, basis, rate, remitting_authority, remitter[platform|provider], verticals[])` — FR-JUR-007, FR-PAY-011/012.
- `rule_set_lga_levies(id, rule_set_id, lga, reference, note)` — FR-JUR-008.
- `jurisdiction_changes(id, source, summary, affected_states, affected_verticals, rule_set_version, reviewer, activated_at)` — FR-JUR-006, FR-ADM-007.
- **Eligibility read-cache strategy (NFR-REG-003):** eligibility is computed in provider-service and cached in Redis with a **short TTL + event-driven invalidation** on `LicenceExpired`, `RuleSetActivated`, `ProviderVerified`. Strong consistency is preserved because the gate reads `status`/`re_evaluation_required` from the authoritative store on cache miss, and the midnight job emits `LicenceExpired` to invalidate. No stale cache can authorise a booking (FR-LIC-002 acceptance).

### 3.5 catalogue-service
- `listings(id, provider_vertical_id, rule_set_version, vertical, pricing_mode, currency, cancellation_policy_ref, capacity, status, compliance_flags, content_i18n_json)` — FR-LST-001/003/004/005, FR-PAY-011 (pinned rule-set version).
- Publishing gated on `is_eligible(...)` true (FR-LST-002).

### 3.6 location-service
- `service_locations(id, owner_type, owner_id, jurisdiction(country,state,lga), coarse_geometry(geohash/radius), precise_geometry, classification=RESTRICTED, access_policy)` — FR-LOC-001/002/005/007.
- PostGIS GIST index on `coarse_geometry` for search; `precise_geometry` in a restricted column/table with separate access policy (NFR-SEC-001).

### 3.7 availability-service
- `availability(id, listing_id, type[calendar|capacity], resource_key, holds[], capacity)` — FR-AVL-001/002.
- `holds(id, booking_id, resource_key, expires_at, status)` — FR-AVL-003; Redis TTL enforces expiry; **serialised via DB row lock / optimistic version** to prevent double-booking (FR-AVL-004, NFR-REL-003).

### 3.8 booking-service
- `bookings(id, idempotency_key UNIQUE, state[DRAFT→HELD→PENDING_PAYMENT→CONFIRMED→IN_PROGRESS→COMPLETED|CANCELLED|EXPIRED|COMPENSATED], provider_vertical_id, rule_set_version_snapshot, price_snapshot, terms_snapshot, licence_state_snapshot, created_at)` — FR-BKG-001/003/007.
- `saga_steps(id, booking_id, step, status, compensation_ref)` — FR-BKG-002.
- `outbox(id, aggregate, event_type, payload, published_at)` — FR-BKG-004.

### 3.9 payment-service (ledger)
- `payments(id, idempotency_key, booking_id, state[PENDING|AUTHORIZED|CAPTURED|FAILED|REVERSED|REFUNDED], collection_currency, fx_rate, fx_source, partner_ref, wdt_vat_fields)` — FR-PAY-001/004/006/008/010.
- `ledger_entries(id, type[collection|fee|payout|refund|chargeback], amount, currency, partner_ref, tax_lines_json, created_at, prev_hash)` — **append-only, no UPDATE/DELETE (DB trigger enforced)**, FR-PAY-005, NFR-AUD-002.
- `chargeback_evidence(id, payment_id, booking_terms_ref, delivery_ref, comms_ref)` — FR-PAY-007.

### 3.10 payout-service
- `payouts(id, idempotency_key, booking_id, provider_id, state[PENDING→ELIGIBLE_CHECKED→SUBMITTED→PAID|FAILED|REVERSED], payout_currency=NGN, eligibility_check_ref, partner_ref)` — FR-PAY-003/009.

### 3.11 review-service / trust-safety-service / notification-service / compliance-service / audit-service
- `reviews(id, booking_id UNIQUE, customer_id, dimensions_json, status)` — FR-REV-001/002.
- `incidents(id, type, evidence_refs, status, escalation_contact)` — FR-TS-001/002.
- `disputes(id, booking_id, evidence_refs, outcome, refund_ref)` — FR-TS-003.
- `notification_tasks(id, key UNIQUE, channel, payload, attempts, status)` — FR-NTF-001/002 (idempotent per key).
- `obligations(id, clock[anniversary|financial_year|rule_set], trigger, owner, evidence_ref, status, due_date)` — FR-CAL-001/002/003/004/005/007/008.
- `audit_log(id, actor, action, resource, before, after, timestamp, correlation_id)` — **append-only immutable**, NFR-AUD-001/003.

---

## 4. API endpoints (REST, OpenAPI; internal gRPC where noted)

### 4.1 identity-service
- `POST /v1/auth/register` (customer|provider_applicant) — FR-ID-001, FR-DIA-001.
- `POST /v1/auth/verify-email`, `POST /v1/auth/verify-phone` — FR-ID-001.
- `POST /v1/auth/login`, `POST /v1/auth/mfa/verify`, `POST /v1/auth/password/reset` — FR-ID-002/003.
- `GET /v1/auth/session`, `DELETE /v1/auth/session` — FR-ID-003.

### 4.2 verification-service
- `POST /v1/verification/kyc` (async, returns PENDING) — FR-KYC-001/006.
- `POST /v1/verification/kyb` — FR-KYC-002.
- `GET /v1/verification/{subjectId}/status` — FR-KYC-006/008.
- `POST /v1/verification/{id}/rescreen` — FR-KYC-004/007.

### 4.3 provider-service (gating authority)
- `POST /v1/providers/{id}/verticals` (selects vertical+state) — FR-PROV-002/004.
- `POST /v1/providers/{id}/licences`, `POST /v1/providers/{id}/insurance` — FR-LIC-001.
- `POST /v1/providers/{id}/payout-accounts` (name-match/micro-deposit) — FR-PROV-007.
- `GET /v1/providers/{id}/dashboard` (status + expiry countdowns) — FR-PROV-008.
- **gRPC** `EligibilityService.is_eligible(provider_vertical, rule_set_version, action) → {eligible, reasons[]}` — FR-LIC-005/006/008/009, C-008. **The single authoritative gate; booking & payout MUST call it.**

### 4.4 jurisdiction-service
- `POST /v1/rule-sets` (draft), `POST /v1/rule-sets/{id}/review`, `POST /v1/rule-sets/{id}/activate` (four-eyes) — FR-JUR-002, FR-ADM-005.
- `GET /v1/rule-sets?state=&vertical=` — FR-JUR-001.
- `GET /v1/rule-sets/{id}/diff` — FR-ADM-008.
- `GET /v1/rule-sets/{id}/affected-providers` — FR-ADM-006.
- `POST /v1/jurisdiction/resolve` (country→state→LGA) — FR-JUR-003.

### 4.5 catalogue / location / search
- `POST /v1/listings` (gated on eligibility) — FR-LST-002/003.
- `GET /v1/listings/{id}` (coarse location only) — FR-LOC-003.
- `POST /v1/search` (location/vertical/date/price/capacity; degraded fallback) — FR-SRCH-001/002/003.
- `GET /v1/bookings/{id}/location` (precise, confirmed participants only) — FR-LOC-003.

### 4.6 booking / payment / payout
- `POST /v1/bookings` (idempotency-key, saga) — FR-BKG-001/002/003.
- `POST /v1/bookings/{id}/cancel` (refund allocation) — FR-BKG-006.
- `POST /v1/payments` (idempotent, partner) — FR-PAY-001/006.
- `GET /v1/payments/{id}/status` — FR-PAY-004.
- `POST /v1/payouts` (idempotent, eligibility-gated) — FR-PAY-003/009.

### 4.7 review / trust-safety / notification / compliance / admin
- `POST /v1/reviews` (COMPLETED booking only) — FR-REV-001.
- `POST /v1/incidents`, `POST /v1/disputes`, `POST /v1/providers/{id}/suspend` — FR-TS-001/002/003.
- `GET /v1/compliance/obligations` (two-clock dashboard) — FR-CAL-006.
- `GET /v1/admin/queues/{type}`, `GET /v1/admin/audit` — FR-ADM-001/004.

---

## 5. Authentication & authorization

- **Edge authN** at gateway-service: OAuth2/OIDC + session tokens; **MFA mandatory for staff** (FR-ID-002).
- **Session management + ATO protection** (FR-ID-003): token rotation, anomaly detection, revocation.
- **Authorization = RBAC + ABAC** via NestJS **Guards** per service; staff roles least-privilege (FR-ID-002).
- **Every authz decision logged** to audit-service (FR-ID-004, NFR-AUD-001).
- **Eligibility is authorization for booking/payout**, enforced by the provider-service gate, not by client checks (FR-LIC-005, §12 principle 1).
- **Data-class access policies** (Public/Internal/Confidential/Restricted) enforced at the store layer for KYC docs and precise location (NFR-SEC-001/004).
- **Diaspora proportionate KYC** (FR-DIA-004): no BVN/NIN for foreign customers unless regulation demands.

---

## 6. Security considerations

- **TLS in transit everywhere; encryption at rest** (NFR-SEC-001).
- **Segregated stores + separate access policies** for Restricted data: BVN/NIN tokens, ID docs, PHS, precise location, bank details (NFR-SEC-001, FR-KYC-003, FR-LOC-005).
- **PII minimisation; no sensitive PII in logs** (NFR-SEC-002); structured logging redacts.
- **Least-privilege + time-boxed staff access** to KYC docs, audited (NFR-SEC-003).
- **Data classification + retention + verifiable deletion** (soft-delete + purge job with evidence) (NFR-SEC-004/005).
- **Cross-border transfer mechanism** for any data leaving Nigeria; DPO reporting path + breach workflow (NFR-SEC-006/007).
- **Circuit breakers + retries with jitter + fallback** for BVN/NIN, CAC, sanctions, payment partner, maps (NFR-REL-005, INT-001..007).
- **Idempotency keys** on all money and booking commands (FR-BKG-003, FR-PAY-006, FR-NTF-002).
- **No funds held** — collection/payout via CBN-licensed partner; ledger append-only (C-003, FR-PAY-002/005).

---

## 7. Scalability patterns

- **Horizontal scaling** of read/search/notification paths (stateless NestJS replicas behind gateway) (NFR-PERF-003).
- **Load balancing** at gateway + per-service; sticky only where session state demands.
- **Database-per-service** isolates write contention; strong-consistency services (availability, ledger) are single-writer with read replicas.
- **Redis** for soft holds (FR-AVL-003) and eligibility cache with event-driven invalidation (NFR-REG-003).
- **Outbox pattern** decouples state change from event delivery; consumers idempotent (FR-BKG-004, FR-NTF-002).
- **Backpressure**: bounded queues, rate-limiting, overload shedding; reject/pause rather than unbounded growth.
- **Blue/green deploy** for booking-critical paths; graceful drain on shutdown (NFR-OPS-003).
- **RPO ≤ 5 min, RTO ≤ 1h** for booking/ledger via replicated stores + WAL shipping (NFR-REL-007).
- **Geospatial indexed** (PostGIS GIST) to avoid full-table scans (NFR-PERF-004).

---

## 8. Folder structure & module organization (per NestJS service)

Each service is a NestJS app in a **pnpm/Nx monorepo** (`apps/<service>`), feature-module organized, hexagonal-leaning:

```
apps/
  gateway-service/
  identity-service/
  verification-service/
  provider-service/
  jurisdiction-service/
  catalogue-service/
  location-service/
  search-service/
  availability-service/
  booking-service/
  payment-service/
  payout-service/
  review-service/
  trust-safety-service/
  notification-service/
  compliance-service/
  audit-service/
libs/
  common/            (audit interceptor, outbox, idempotency, error taxonomy, config)
  contracts/         (OpenAPI + gRPC proto + event schemas, shared)
  eligibility-port/  (consumer-side port for the eligibility gate — FR-LIC-005)
  rule-set-port/     (consumer-side port for jurisdiction resolution — FR-JUR-003)
  events/            (typed domain events, versioned)
  observability/     (OTel, structured logging, redaction)
```

**Per-service module layout (feature modules, dependency-inversion):**
```
<service>/src/
  main.ts / app.module.ts        (composition root)
  <feature>/
    *.controller.ts              (transport adapter: validate, auth, map)
    *.application.service.ts     (use-case orchestration, transaction intent)
    domain/                      (entities, value objects, invariants — no NestJS/ORM imports)
    ports/                       (interfaces: eligibility, rule-set, payment-partner, kyc-vendor)
    adapters/                    (infra: Postgres/PostGIS, RabbitMQ, KMS, external SDKs)
    *.module.ts                  (wires ports → adapters; exports minimal public API)
  *.e2e-spec.ts
```

**Boundary rules (from PRD §12 principles):**
- Domain code imports no NestJS/ORM/transport (dependency inversion).
- Each module exports a small public API; eligibility & rule-set are **ports** consumed by booking/payout/catalogue (no module infers bookability itself — §12 principle 1).
- **No `if (state === 'Lagos')` anywhere** (NFR-REG-001); state behaviour is rule-set config.
- Outbox + audit interceptor applied uniformly (FR-BKG-004, NFR-AUD-001).
- Cycles are design feedback; no `forwardRef` by default.

---

## 9. Event catalogue (RabbitMQ, outbox-backed)

| Event | Publisher | Consumers | req |
|---|---|---|---|
| `ProviderVerified` | verification-service | provider-service, catalogue-service, notification-service | FR-KYC-006 |
| `ProviderVerticalEligibilityChanged` | provider-service | catalogue-service, search-service, notification-service | FR-LIC-005 |
| `LicenceExpired` | provider-service | catalogue-service, payout-service, notification-service | FR-LIC-002/004 |
| `RuleSetActivated` | jurisdiction-service | provider-service, compliance-service, notification-service | FR-JUR-005 |
| `ListingPublished` | catalogue-service | search-service, location-service | FR-LST-002 |
| `AvailabilityUpdated` | availability-service | search-service | FR-AVL-001 |
| `BookingHeld` / `BookingConfirmed` / `BookingCompensated` | booking-service | payment-service, notification-service, ledger, search-service | FR-BKG-001/002/004 |
| `PaymentCaptured` / `PaymentFailed` / `PaymentReversed` | payment-service | booking-service, notification-service | FR-PAY-004 |
| `PayoutReleased` / `PayoutFailed` | payout-service | notification-service | FR-PAY-003 |
| `ReviewCreated` | review-service | search-service | FR-REV-001 |
| `IncidentRaised` / `ProviderSuspended` | trust-safety-service | notification-service, audit-service | FR-TS-001/002 |
| `ObligationDue` | compliance-service | notification-service | FR-CAL-003/004/008 |

---

## 10. Decision log (traceable to req_ids)

1. **Microservices over modular monolith** — independent consistency/scaling/regulatory-cadence/residency boundaries (PRD §5, NFR-PERF-003, NFR-REG-002, NFR-SEC-001). [req: NFR-PERF-003, NFR-REG-002, NFR-SEC-001]
2. **Eligibility is a standalone gate service (provider-service) with its own store + Redis cache** — answers PRD §15 open Q1; strong consistency via status reads + event invalidation. [req: FR-LIC-005, FR-LIC-002, NFR-REG-003, C-008]
3. **Data-layer expiry gate (DB trigger + scheduled job, status not date)** — §12 principle 2. [req: FR-LIC-002, FR-LIC-004]
4. **Outbox pattern + RabbitMQ event bus** — reliable delivery, saga, at-least-once. [req: FR-BKG-004, FR-NTF-002]
5. **Database-per-service** — isolation + residency segregation. [req: NFR-SEC-001, NFR-REL-007]
6. **Postgres + PostGIS authoritative geo; OpenSearch derived** — search never authoritative. [req: FR-LOC-004, FR-AVL-001, FR-SRCH-003]
7. **Append-only ledger via DB triggers; corrections = compensating entries** — §12 principle 6. [req: FR-PAY-005, NFR-AUD-002]
8. **Jurisdiction-first, versioned rule sets as config; no state code paths** — Rev 1.1. [req: C-006, C-007, NFR-REG-001, NFR-REG-002, FR-JUR-001..008]
9. **gRPC for hot eligibility/availability; REST for BFF/mobile** — latency budget. [req: NFR-PERF-002, NFR-REG-003]
10. **Idempotency keys + circuit breakers on all money/booking/external calls** — reliability. [req: FR-BKG-003, FR-PAY-006, NFR-REL-005]
11. **Segregated Restricted stores + KMS tokenisation of BVN/NIN** — NDPA. [req: FR-KYC-003, NFR-SEC-001/002/006]
12. **Feature flags for vertical/state enablement** — phased release. [req: FR-ADM-003, §13]

---

## 11. Validation / test strategy

- **Expiry gating tests**: clock injection + synthetic expiries; assert `is_eligible` returns `false` with reason and no booking/payout (FR-LIC-002 acceptance, §15 Q8).
- **Double-booking concurrency test** at peak: assert zero double-bookings (NFR-REL-003).
- **Idempotency tests**: duplicate booking/payment/payout/notification produce one effect (FR-BKG-003, FR-PAY-006, FR-NTF-002).
- **Rule-set propagation test**: activate new version → affected `provider_vertical` flagged `RE_EVALUATION_REQUIRED`, no silent inheritance (FR-JUR-005, C-007).
- **Jurisdiction resolution test**: Oyo accommodation resolves Oyo rule set + 5% Oyo tax, not Lagos HORC (FR-JUR-003 acceptance).
- **Ledger immutability test**: UPDATE/DELETE on `ledger_entries` rejected (NFR-AUD-002).
- **Degraded search test**: index down → fallback result set, not hard failure (FR-SRCH-003).
- **Eligibility-bypass guardrail test**: no module can confirm a booking without a successful gate call (§14 risk 1).
- **Load tests**: p95 search < 800 ms, eligibility+hold < 1.5 s (NFR-PERF-001/002).

---

*This architecture is a design proposal against SRD-TOUR-001 v1.1; regulatory thresholds and licence scope must be validated with Nigerian counsel before commitment (PRD §16 caveat).*
