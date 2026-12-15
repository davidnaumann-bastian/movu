> **Breadcrumbs:** [Book home](README.md) / Part III — Prove and operate it

# Chapter 10 — Testing and validation

## Current test assets

The repository provides:

- Docker Compose for Ignition 8.3 and Mockoon;
- Mockoon lift and equipment API definitions;
- a sample `movu_opc_program.csv`;
- generated gateway scripts and tag resources;
- configuration validation at startup and on control ticks.

The repository does **not** currently contain:

- a standalone unit-test runner;
- a Python package manifest;
- automated tests in a discoverable test directory;
- the upstream source/generator project referenced by generated headers.

Do not claim that desktop Python tests cover Ignition, Jython, Java HTTP, tag quality, or gateway lifecycle behavior unless such infrastructure is added.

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
