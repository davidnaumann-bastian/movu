> **Breadcrumbs:** [Book home](README.md) / Part III — Prove and operate it

# Chapter 10 — Testing and validation

## Current test assets

The repository provides:

- Docker Compose for Ignition 8.3 and Mockoon;
- Mockoon lift and equipment API definitions;
- a sample `movu_opc_program.csv`;
- generated gateway scripts and tag resources;
- configuration validation at startup and on control ticks.

The repository also contains:

- an Ignition-side `unittest` library at `movulift.tests`;
- side-effect-free unit suites for protocol, configuration, domain guards, and state workflows;
- a live integration suite for the gateway tag model and local Mockoon lift API.

The repository does **not** currently contain:

- a desktop pytest or unittest runner;
- a Python package manifest;
- the upstream source/generator project referenced by generated headers.

Do not claim that desktop Python tests cover Ignition, Jython, Java HTTP, tag quality, or gateway lifecycle behavior unless such infrastructure is added.

## Automated Ignition suites

The test modules are project scripts and must run in gateway scope so Ignition's script loader can resolve `movulift` and
provide `system.*`. Run them from the Gateway Script Console or a gateway-scoped project script:

```python
import movulift.tests.run_tests as tests

tests.run_unit_tests()
tests.run_integration_tests()
tests.run_all_tests()
```

`run_unit_tests()` is side-effect free: it does not call tag, HTTP, PLC, or other external adapters.

### Unit test coverage

| Test area | What is exercised | Why it matters |
| --- | --- | --- |
| Text and JSON handling | JSON escaping, exact int64 text, bounded text, and strict ASCII identifier checks | Prevents malformed API bytes, loss of large mission IDs, unmarked truncation, and locale-dependent identifier acceptance before a request reaches Movu. |
| Request-body construction | Exact key order and values for pickup, delivery, checkpoints, heartbeat, position status, load-moved, and direction-change requests; invalid-input return codes | The API and retained-state logic require deterministic, repeatable payloads. A changed payload or silently accepted bad input can send the wrong operation or make retries differ. |
| Reply parsing | Mission, 422, health, and position-status schemas; required fields, strict types, lengths, and enum mappings | Parsed replies drive mission, alarm, health, and position state. The gateway must not turn partial, malformed, or overlong service data into a valid machine outcome. |
| Reply classification | Classification table coverage, first-match priority, specific HTTP classes, transport outcomes, truncation, parse failure, retry, and unknown flags | Classification determines whether a request completes, retries, or reduces channel communication health. Gaps or a reordered rule can turn a failure into success or leave an input uncovered. |
| Retry and severity policy | Backoff growth/caps, channel offsets, clock-step guards, poll retry exclusion, channel severity, and `CommOK` | These rules prevent retry floods, preserve deterministic scheduling, and ensure only the intended failures remove machine communication permission. |
| Held alarms and events | Alarm hold/repost/clear behavior, 422 hold exceptions, event metadata, log-level filtering, and bounded journal text | They keep faults visible without flooding the journal or logger and ensure a clear outcome cannot be hidden by unrelated failures. |
| Configuration validation | Default merging, slot normalization, duplicate slots, position-name grammar, and bench-only mock levers | Startup must fail closed on ambiguous or unsafe configuration and must never permit mock-response controls outside a dedicated bench site. |
| Mission and destination guards | Structural mission checks, destination decoding, lift identity, configured position selection, delivery/pickup guards, and direction-change decisions | These are safety-significant business rules that decide whether equipment may accept, move, or refuse a load. Pure tests isolate ordering and fail-closed behavior from tag and HTTP timing. |
| Heartbeat and health workflows | Submission, completion, release, 422 alarm handling, build failure, retry/backoff preservation, and `ServiceHealthy` updates | Heartbeat and health records use multi-tick handshakes. Tests verify they do not duplicate requests, release records too early, or falsely clear service health while a call is backing off. |
| Load-moved workflow | Bad-quality waits, refusal paths, one-shot submission, completion, event posting, and record release | This catches operator/PLC handshake regressions that could send duplicate reports, consume a request with unreadable data, or lose a result while `Req` remains held. |

The unit library tests pure behavior with plain dictionaries and returned actions. It deliberately does not prove Ignition
tag quality, Java HTTP behavior, project loading, timer execution, OPC connectivity, or Mockoon availability. Those
boundaries belong to integration or gateway validation.

`run_integration_tests()` reads the deployed tag configuration and sends live calls to the configured Mockoon service.
It skips when the configured site name does not start with `bench`; use this suite only with the Compose bench and never
point it at a production endpoint. It verifies configuration/tag readability, every configured request route, JSON
decoding, reply parsing, and the HTTP classification path.

### Integration test coverage

| Test area | What is exercised | Why it matters |
| --- | --- | --- |
| Deployed configuration and runtime tags | Reads the same merged configuration used by the timers, verifies good-quality reads, and checks `ConfigValid`, `ConfigErrors`, and a positive generation | Unit validation cannot prove that the imported gateway project has the expected folders and tags, nor that startup published a usable configuration. |
| Gateway HTTP client to Mockoon | Runs the real `movulift.io.http` adapter through the channel's configured scheme, host, port, timeouts, and client cache | This proves the Java HTTP client, Docker service networking, route paths, request encoding, and transport outcome mapping work together. A pure unit test or a desktop HTTP client cannot substitute for this boundary. |
| Health response contract | Calls the health route and parses the decoded reply into `ApiStatus` and `Checks` | Confirms that Ignition JSON decoding and the core parser agree on the live service shape before health drives `ServiceHealthy`. |
| All Movu request routes | Sends deterministic valid bodies to pickup, delivery, mission-validation, lift-moved, mission-result, heartbeat, position-status, direction change, and load-moved | Verifies the complete deployed route table, method selection, Mockoon fixture availability, and end-to-end 2xx classification rather than testing only one representative endpoint. |
| Live mission reply | Parses the actual pickup response and checks the mission ID and handling type mapping | A generated fixture can drift from the expected mission schema while the request endpoints still return 200. This checks the reply that feeds the mission state machine. |

Integration tests are intentionally opt-in and read-only from the PLC perspective. They send API calls and read tags, but
they do not write PLC state, operate a real lift, or replace an end-to-end physical equipment scenario. A failed
integration test should be treated as evidence of a boundary problem—gateway configuration, tag import, Docker networking,
Java HTTP behavior, fixture drift, or service contract drift—not worked around by mocking the failing adapter in the test.

Tests use Jython 2.7-compatible syntax and `unittest`. Keep new tests in `movulift.tests`; add their modules to
`movulift.tests.run_tests._unit_test_suite()` or `_integration_test_suite()`. Unit tests should exercise core logic with
plain dictionaries. Integration tests may exercise `system.*` or Mockoon, but must not write production PLC state.

## Baseline validation

From the repository root:

```powershell
docker compose config
docker compose up -d
docker compose ps
docker compose logs --tail=200 movu-ignition
docker compose logs --tail=200 movu-mockoon
```

Then verify in the gateway:

1. startup completed without a `Movu-Mechelen` logger error;
2. `ConfigValid` is true;
3. `ConfigErrors` is empty;
4. both 100 ms timers are enabled;
5. the worker publishes a recent `WorkerLastRunMs`;
6. the expected channels and areas are present.

## JSON/resource validation

Use PowerShell to parse changed JSON files, for example:

```powershell
Get-Content .\movu\ignition\projects\Movu-Mechelen\project.json -Raw |
  ConvertFrom-Json | Out-Null
Get-Content .\movu_mocks\lift.json -Raw |
  ConvertFrom-Json | Out-Null
```

Add each changed JSON file to this type of validation. A syntactically valid JSON file still needs an Ignition or Mockoon import/runtime check.

## Core behavior checks

When changing pure core logic, manually construct representative plain-dictionary states and inputs in the appropriate target runtime. Check at least:

- a normal success transition;
- a retryable communication failure;
- an expected 422/4xx outcome where applicable;
- unreadable or missing tag quality represented as `None`;
- cancellation or operator abort;
- stale/timeout/restart behavior;
- bounded or malformed text;
- a generation/state reset.

Core functions should return the expected new state and ordered action list without performing I/O.

## Request protocol checks

For worker/request changes:

1. confirm requester fields are prepared before `Req`/`Seq`;
2. submit one request and observe the record transition;
3. verify priority and method/resource/body;
4. test a success and a retry/non-retry failure;
5. verify cancellation if the state can be interrupted;
6. verify `ServedSeq`, `Attempt`, `Generation`, duration, reply, and channel metrics;
7. inspect the event journal and `Movu-Mechelen` logger.

## Mock scenarios

The Mockoon lift fixture contains the lift API routes, including health, lift status, position status, mission checkpoints, and direction/state calls. The equipment fixture contains additional equipment-side routes.

The implementation supports the bench-only `X-Mock-Status` header through channel tags:

- `TestMockStatus`: a three-digit 100-599 value;
- `TestMockRoutes`: comma-separated route keys.

The site name must start with `bench`, and production configuration must leave these values empty. Confirm whether each mocked route honors the forced header before relying on a scenario.

## Gateway restart validation

For lifecycle changes:

1. capture active request and generation values;
2. restart/import the project;
3. verify a new positive generation and start ID;
4. verify old state is not reused;
5. verify future timer runs stop on shutdown/stopping;
6. verify orphaned non-poll and poll behavior matches the intended policy.

## Change evidence

A behavior change should include, in the review or handoff:

- configuration used;
- exact route/role and request record;
- expected state sequence;
- observed tag and journal evidence;
- gateway log excerpts needed to prove the result;
- any unresolved behavior linked to [Open questions](open_questions.md).

---

Previous: [Chapter 9 — Movu API contract](API_CONTRACT.md) · Next: [Chapter 11 — End-to-end scenarios](SCENARIOS.md)
