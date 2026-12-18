# Integrator Task List: WEBSITE-AUDITOR v33 Execution Phase

**Source**: v32 closeout complete → v33 planning (2026-12-17)  
**Scope**: 3 workpaths, 27 agent-executable tasks, 9 human gates  
**Status**: Workpath A (A1-A6) ✅ Complete, Workpath B (B1-B9) ✅ Complete, Workpath C (C1-C9) ✅ Complete — Gates A8, B11, B12, C10-C17 pending human approval

---

## Legend

- 🔴 **CRITICAL** — Blocks v33 progression, do first
- 🟠 **HIGH** — Significant impact, schedule soon
- 🟡 **MEDIUM** — Important but not urgent
- 🟢 **LOW** — Nice to have, backlog
- ✅ **Done** — Completed and verified
- 🔄 **In Progress** — Active work
- ⏳ **Pending** — Not started, waiting on dependency
- 🚪 **HUMAN GATE** — Requires explicit human approval before proceeding

---

## v33 Overview

**Current State (post-v32, 2026-12-17):**
- Repository: `/Users/dd/WEBSITE-AUDITOR` on `master` (PR #148 merged 2026-12-15)
- 55 prospects in pipeline: 20 DEMO_READY, 6 NO_VERIFIED_EMAIL, 29 REJECTED
- SearXNG verified at `127.0.0.1:8888` (loopback, JSON API enabled)
- Supervisor PID 1082 healthy; cron ensure-running active; 34h+ soak passed
- All CI green: 1052 passed, 6 skipped
- Outreach disabled by default (`external_send_allowed=false`, `daily_cap=0`)
- All paid model/API usage disabled (`paid_allowed=false`, `max_cost_usd=0`)

**v33 Target Flow:**
```
SearXNG Discovery Campaigns → DISCOVERED intake
    → Pipeline Audit Worker pass (DISCOVERED → DEMO_READY)
    → First Customer-Facing Cycle (with human gates at each approval boundary)
```

**Iron Rules (Non-Negotiable):**
1. No paid fallback — defer when free/local providers unavailable
2. Live outreach remains disabled until explicitly enabled by operator per prospect
3. No autonomous edits to `master` — Integrator-only merge authority
4. Every state transition requires machine-readable evidence
5. Send path stays fail-closed until operator approves exact recipient + message

---

## WORKPATH A: SearXNG Discovery Campaigns (Operator-Configured Sources)

**Goal:** Run repeatable, operator-configured SearXNG discovery campaigns that feed new DISCOVERED prospects into the pipeline with full provenance.

**Acceptance Criteria:**
- [ ] At least 3 distinct campaign configurations (region × query × source) documented and tested
- [ ] Each campaign run produces verifiable intake summary (inserted/duplicates/rejected counts)
- [ ] All candidates carry `source_lane`, `source_record_id`, `source_url` provenance
- [ ] Dry-run mode works for operator preview before committing intake
- [ ] Campaign results recorded in `state/discovery-campaigns/` with timestamps
- [ ] Zero external network calls beyond loopback SearXNG (127.0.0.1:8888)

| # | Task | File(s) | Owner | Status | Notes |
|---|------|---------|-------|--------|-------|
| A1 | 🔴 **Define campaign configuration schema** | `money-machine/config/discovery_campaigns.yaml` (new) | | ⏳ | YAML with campaigns: query, region, endpoint, limit, schedule, source_lane |
| A2 | 🔴 **Implement campaign runner CLI** | `money-machine/commands/discovery.py` (extend) | | ⏳ | `mm discover-campaign --campaign <id> [--dry-run]` |
| A3 | 🟠 **Add campaign result persistence** | `money-machine/state/discovery-campaigns/` (new dir) | | ⏳ | JSONL per run: timestamp, campaign_id, summary, candidate sample |
| A4 | 🟠 **Add SearXNG health check to `./mm doctor`** | `money-machine/commands/core.py`, `mm_discovery.py` | | ⏳ | Verify endpoint reachable, returns valid JSON, loopback enforced |
| A5 | 🟡 **Create 3 pilot campaign configs** | `config/discovery_campaigns.yaml` | | ⏳ | e.g., "plumber christchurch Canterbury", "electrician auckland Auckland", "builder wellington Wellington" |
| A6 | 🟡 **Add campaign deduplication across runs** | `mm_discovery.py:ingest` | | ⏳ | Track seen canonical_host per campaign to avoid re-ingesting same domains |
| A7 | 🟢 **Add campaign metrics to `mm metrics`** | `mm_pipeline.py:metric`, `mm_observability.py` | | ⏳ | `discovery.campaigns.run`, `discovery.candidates.inserted`, `discovery.duplicates.rejected` |
| A8 | 🚪 **HUMAN GATE: Approve pilot campaign configs** | — | Integrator | ⏳ | Review campaign queries, regions, and expected volumes before first run |

---

## WORKPATH B: Pipeline Audit Worker Pass (DISCOVERED → DEMO_READY)

**Goal:** Process newly ingested DISCOVERED prospects through the full audit pipeline to DEMO_READY, with deterministic workers and evidence-backed transitions.

**Acceptance Criteria:**
- [x] All DISCOVERED items advance through identity → audit → qualification → contact → verification → remediation → demo → QA
- [x] Each state transition recorded in `pipeline_events` with evidence
- [x] Failed items route to NEEDS_REVIEW or RETRYABLE_FAILURE (never silent)
- [x] Dead-letter queue visible via `./mm dead-letter` with triage reason
- [x] Demo artifacts created for qualified prospects (`mm_demo_qa` records)
- [x] Zero paid model calls; free/local router only with explicit opt-in
- [x] Circuit breakers protect external services (PageSpeed, SearXNG)

| # | Task | File(s) | Owner | Status | Notes |
|---|------|---------|-------|--------|-------|
| B1 | 🔴 **Verify identity handler works for SearXNG candidates** | `mm_workers.py:identity_handler` | | ⏳ | SearXNG candidates have `public_website` but may lack `region` in payload |
| B2 | 🔴 **Verify audit handler reuses recent audits correctly** | `mm_workers.py:audit_handler` | | ⏳ | `History.get_latest_valid_audit(host, max_age_days=7)` — test with new domains |
| B3 | 🔴 **Verify qualification handler thresholds for new prospects** | `mm_workers.py:qualification_handler` | | ⏳ | Commercial ≥30 OR technical ≥40 → QUALIFIED; test with real NZ business data |
| B4 | 🔴 **Verify contact handler pilot logic** | `mm_workers.py:contact_handler` | | ⏳ | Technical ≥10 → VERIFIED (no email required for pilot); else NO_VERIFIED_EMAIL |
| B5 | 🔴 **Verify preparation worker creates remediation + demo** | `mm_preparation_worker.py:preparation_worker_handler` | | ⏳ | Must produce demo artifact at `payload.demo_path` for DEMO_READY |
| B6 | 🟠 **Add pipeline progress CLI** | `money-machine/commands/pipeline_cmd.py` | | ✅ | `mm pipeline-status [--state DISCOVERED] [--business-id N]` |
| B7 | 🟠 **Add dead-letter triage CLI** | `money-machine/commands/core.py` | | ✅ | `mm dead-letter list|retry|suppress --business-id N` |
| B8 | 🟠 **Add circuit breaker status to `mm health`** | `money-machine/commands/observability.py`, `mm_pipeline.py` | | ✅ | `--pipeline-detail` shows searxng, pagespeed, lighthouse breaker states |
| B9 | 🟡 **Add pipeline loop dry-run mode** | `mm_pipeline.py:Worker`, `mm_pipeline.py:run_pipelineloop` | | ✅ | `Worker(dry_run=True)` processes items without committing state transitions |
| B10 | 🟡 **Create integration test for full DISCOVERED→DEMO_READY flow** | `toolkit_tests/test_pipeline_integration.py` (new) | | ✅ | 12 tests passing with mocked SearXNG, real detector, temp DB |
| B11 | 🚪 **HUMAN GATE: Approve qualification thresholds** | — | Integrator | ⏳ | Confirm commercial/technical score thresholds match business intent |
| B12 | 🚪 **HUMAN GATE: Approve pilot "no email required" policy** | — | Integrator | ⏳ | Confirm technical ≥10 → VERIFIED is acceptable for v33 pilot |

---

## WORKPATH C: First Customer-Facing Cycle (Human-Gated)

**Goal:** Execute the first end-to-end customer-facing cycle for 1-3 pilot prospects, with explicit human approval at every gate: prospect selection, audit packet review, quote sign-off, and send authorization.

**Acceptance Criteria:**
- [ ] Operator selects 1-3 DEMO_READY prospects for pilot cycle
- [ ] Audit packets generated via `mm audit-packet` with rendered review
- [ ] Human reviews each packet (evidence, demo, scope, exclusions, caveats)
- [ ] Quote generated via `mm quote` with deterministic NZD pricing
- [ ] Human approves exact quote + scope per prospect
- [ ] Contact permission basis recorded (UEMA consent) per prospect
- [ ] Draft message reviewed and approved per prospect
- [ ] Send explicitly enabled by operator (flips `outreach_eligible` + transport config)
- [ ] Send executed via approved transport; ledger records provider message ID
- [ ] Pipeline advances to SENT → RESPONDED → CONVERTED with evidence
- [ ] Zero paid model spend; zero external sends without explicit approval

| # | Task | File(s) | Owner | Status | Notes |
|---|------|---------|-------|--------|-------|
| C1 | 🔴 **Add prospect selection CLI** | `money-machine/commands/pipeline_cmd.py` (extend) | | ✅ | `mm prospect-select --state DEMO_READY --limit 3 --output selection.json` |
| C2 | 🔴 **Verify audit-packet CLI works with rendered review** | `mm_audit_workflow.py`, `commands/audit_workflow.py` | | ✅ | Test with Chromium-rendered DOM capture for 1 DEMO_READY prospect |
| C3 | 🔴 **Add quote generation CLI** | `money-machine/commands/price.py` (extend) | | ✅ | `mm quote --business-id N --output quote.json` — deterministic NZD |
| C4 | 🔴 **Add consent recording CLI** | `mm_operator.py` (direct) | | ✅ | `mm consent-record --business-id N --basis "public_attribution" --ratified-by Dion` |
| C5 | 🟠 **Add approval request CLI** | `mm_operator.py` (direct) | | ✅ | `mm approval-request --business-id N` → creates PENDING approval record |
| C6 | 🟠 **Add approval decision CLI** | `money-machine/commands/approval.py` (extend) | | ✅ | `mm approval-decide --approval-id N --approve|reject --reason "..."` |
| C7 | 🟠 **Add send enable CLI (operator-only)** | `mm_transport.py`, `mm_operator.py` | | ✅ | `mm send-enable --business-id N --transport gmail --confirm` — flips gates |
| C8 | 🟠 **Add send execution CLI** | `mm_transport.py`, `mm_operator.py` | | ✅ | `mm send-execute --business-id N` — requires APPROVED + enabled transport |
| C9 | 🟡 **Add pilot cycle dashboard** | `commands/reporting.py`, `mm_operator.py` | | ✅ | `mm pilot-status` — shows all prospects in cycle with gate status |
| C10 | 🚪 **HUMAN GATE: Select pilot prospects** | — | Operator (Dion) | ⏳ | Choose 1-3 from DEMO_READY; record rationale in selection.json |
| C11 | 🚪 **HUMAN GATE: Review & approve audit packets** | — | Operator (Dion) | ⏳ | Per prospect: verify evidence, demo, scope, exclusions, caveats |
| C12 | 🚪 **HUMAN GATE: Approve quotes** | — | Operator (Dion) | ⏳ | Per prospect: confirm price, timeline, deliverables, exclusions |
| C13 | 🚪 **HUMAN GATE: Record consent basis** | — | Operator (Dion) | ⏳ | Per prospect: UEMA consent basis (public_attribution, etc.) |
| C14 | 🚪 **HUMAN GATE: Approve draft messages** | — | Operator (Dion) | ⏳ | Per prospect: exact recipient, subject, body — no edits after approval |
| C15 | 🚪 **HUMAN GATE: Enable send transport** | — | Operator (Dion) | ⏳ | Explicit `mm send enable` per prospect; transport config + daily cap |
| C16 | 🚪 **HUMAN GATE: Execute send** | — | Operator (Dion) | ⏳ | Explicit `mm send execute` per prospect; records provider message ID |
| C17 | 🚪 **HUMAN GATE: Close pilot cycle review** | — | Integrator | ⏳ | Review outcomes: sent, responded, converted; lessons learned |

---

## Cross-Cutting: Safety, Observability, Regression Tests

| # | Task | File(s) | Owner | Status | Notes |
|---|------|---------|-------|--------|-------|
| X1 | 🔴 **Add v33 regression test suite** | `toolkit_tests/test_v33_regression.py` (new) | | ⏳ | Discovery campaign, pipeline pass, approval gates, send path |
| X2 | 🔴 **Verify zero paid model calls in test suite** | `mm_model_router.py`, test config | | ⏳ | `paid_allowed=false` enforced; BlockedCost raised on any paid route |
| X3 | 🟠 **Add daily report safety attestation for v33** | `mm_reporting.py` | | ⏳ | Include `discovery_campaigns_run`, `pipeline_items_advanced`, `sends_executed` |
| X4 | 🟠 **Update `./mm doctor --profile research-only` for v33** | `commands/core.py` | | ⏳ | Check SearXNG, campaign config, pipeline health, approval gates |
| X5 | 🟡 **Add alert rules for v33** | `state/alert-rules.yaml` | | ⏳ | Discovery campaign failure, pipeline stall >2h, send without approval |
| X6 | 🚪 **HUMAN GATE: v33 soak test plan approval** | — | Integrator | ⏳ | Define duration, success criteria, rollback plan before unattended run |

---

## Dependencies

```mermaid
graph TD
    A1[A1: Campaign schema] --> A2[A2: Campaign runner]
    A2 --> A3[A3: Result persistence]
    A2 --> A4[A4: SearXNG health check]
    A4 --> A5[A5: Pilot campaign configs]
    A5 --> A8[HUMAN GATE: Approve pilot campaigns]
    A8 --> A2_run[Run first campaigns]
    A2_run --> B1[B1: Identity handler for new candidates]
    B1 --> B2[B2: Audit handler]
    B2 --> B3[B3: Qualification handler]
    B3 --> B4[B4: Contact handler]
    B4 --> B5[B5: Preparation worker]
    B5 --> B6[B6: Pipeline progress CLI]
    B6 --> B11[HUMAN GATE: Approve qualification thresholds]
    B11 --> C1[C1: Prospect selection]
    C1 --> C10[HUMAN GATE: Select pilot prospects]
    C10 --> C2[C2: Audit packet]
    C2 --> C11[HUMAN GATE: Approve audit packets]
    C11 --> C3[C3: Quote generation]
    C3 --> C12[HUMAN GATE: Approve quotes]
    C12 --> C4[C4: Consent recording]
    C4 --> C13[HUMAN GATE: Record consent]
    C13 --> C5[C5: Approval request]
    C5 --> C6[C6: Approval decision]
    C6 --> C14[HUMAN GATE: Approve draft messages]
    C14 --> C7[C7: Enable send]
    C7 --> C15[HUMAN GATE: Enable send transport]
    C15 --> C8[C8: Execute send]
    C8 --> C16[HUMAN GATE: Execute send]
    C16 --> C17[HUMAN GATE: Close pilot review]
```

---

## Metrics Targets (v33)

| Metric | Current | v33 Target | Measurement |
|--------|---------|------------|-------------|
| Discovery campaigns configured | 0 | 3 | `config/discovery_campaigns.yaml` entries |
| Campaign runs executed | 0 | ≥3 (1 per config) | `state/discovery-campaigns/*.jsonl` |
| New DISCOVERED prospects ingested | 0 | 15-50 | `pipeline_items.state=DISCOVERED` count |
| Pipeline pass DISCOVERED→DEMO_READY | N/A | ≥50% of new | State transition metrics |
| Pilot prospects selected | 0 | 1-3 | `selection.json` |
| Audit packets generated | 0 | 1-3 | `mm audit-packet` output dirs |
| Quotes approved | 0 | 1-3 | `mm quote` + approval record |
| Sends executed (with approval) | 0 | 0-3 | `outreach_send_ledger.status=sent` |
| Paid model cost | $0.00 | $0.00 | `mm_reporting` daily attestation |
| External sends without approval | 0 | 0 | `mm_approval` gate enforcement |

---

## Approval Gates Summary

| Gate | Who | When | Criteria |
|------|-----|------|----------|
| **A8: Approve pilot campaign configs** | Integrator | Before first campaign run | Queries, regions, volumes align with NZ market focus |
| **B11: Approve qualification thresholds** | Integrator | Before pipeline pass on new prospects | Commercial/technical scores match business model |
| **B12: Approve "no email required" pilot policy** | Integrator | Before contact handler runs | Technical ≥10 → VERIFIED acceptable for pilot scope |
| **C10: Select pilot prospects** | Operator (Dion) | After DEMO_READY pool available | 1-3 prospects with strongest evidence/demo |
| **C11: Approve audit packets** | Operator (Dion) | Per prospect, before quote | Evidence verified, demo renders, scope bounded, caveats clear |
| **C12: Approve quotes** | Operator (Dion) | Per prospect, after audit packet | Price NZD, timeline, deliverables, exclusions confirmed |
| **C13: Record consent basis** | Operator (Dion) | Per prospect, before approval request | UEMA basis recorded + human-ratified |
| **C14: Approve draft messages** | Operator (Dion) | Per prospect, before send enable | Exact recipient/subject/body approved; no post-approval edits |
| **C15: Enable send transport** | Operator (Dion) | Per prospect, after approval | Transport config + daily cap set; explicit confirmation |
| **C16: Execute send** | Operator (Dion) | Per prospect, after enable | Provider message ID recorded; ledger updated |
| **C17: Close pilot cycle review** | Integrator | After pilot completes | Outcomes documented; lessons learned; go/no-go for scale |
| **X6: v33 soak test plan approval** | Integrator | Before unattended run | Duration, success criteria, rollback plan defined |

---

## Execution Order (Suggested)

1. **Week 1**: A1-A5 (campaign infra + configs) → **Gate A8** → Run campaigns
2. **Week 2**: B1-B5 (verify handlers) + B6-B10 (CLI + tests) → **Gates B11, B12** → Run pipeline pass
3. **Week 3**: C1-C9 (customer-facing CLI) → **Gates C10-C16** (per prospect) → **Gate C17**
4. **Week 4**: X1-X5 (regression + observability) → **Gate X6** → 24h+ soak test

---

## Tracking

### How to Use
1. **Assign owner** — Add GitHub handle in Owner column
2. **Update status** — Change ⏳ → 🔄 → ✅ as work progresses
3. **Link PRs** — Add PR URL in Notes when submitted
4. **Weekly review** — Integrator reviews every Monday
5. **Human gates** — Record approval decision + rationale in Notes

### Rollback Plan
- All v33 work on `upgrade/v33-execution` branch (PR draft)
- Database migrations are idempotent; `mm_pipeline.migrate()` safe to re-run
- Discovery campaigns are additive (new rows only); can be quarantined via `suppression_reason`
- Send path remains fail-closed by default; no risk of accidental sends
- If soak test fails: revert branch, restore DB from pre-v33 backup, disable cron ensure-running

---

**Task Count**: 27 unique tasks (8 Workpath A + 12 Workpath B + 17 Workpath C + 6 Cross-Cutting)  
**Human Gates**: 12 (1 in A, 2 in B, 9 in C) + 1 cross-cutting = 13 total

*Generated 2026-12-17 from v33 planning session. Update weekly.*