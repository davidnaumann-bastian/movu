> **Breadcrumbs:** [Book home](README.md) / Part III — Prove and operate it

# Chapter 12 — Troubleshooting

Use evidence in this order: configuration, generation/timers, request records, channel/area state, journals, then logger. Avoid restarting first; a restart clears active state and can remove useful evidence.

## 1. Establish the configuration state

Inspect:

```text
[default]Movu-Mechelen/Run/ConfigValid
[default]Movu-Mechelen/Run/ConfigErrors
```

If invalid:

- read the complete `ConfigErrors` text;
- verify folder topology and channel/area relationships;
- verify the channel `Host` and `Port`;
- verify lift identifiers and position names;
- verify ranges and boolean/text types;
- ensure `TestMockStatus` and `TestMockRoutes` are not set outside a `bench` site.

Fix the canonical tag resource/configuration. Value changes are read on the next control tick; name/folder topology needs startup rediscovery.

## 2. Verify runtime ownership

Inspect:

- gateway project enabled state;
- `MovuControl` timer enabled and running;
- `MovuWorker_Main` timer enabled and running;
- `Run/Generation` and `Run/StartId`;
- `Movu-Mechelen` logger.

If generation is absent, stopping, or does not represent the active run, timers should not continue.

## 3. Inspect channel health

Under `Movu-Mechelen/Channel/Main/State`:

| Tag | Meaning |
| --- | --- |
| `Severity` | 0 healthy, 1 warning, 2 failing |
| `CommOK` | false when any request mark is failing |
| `ServiceHealthy` | result of the health poll |
| `QueueDepth` | eligible/active request backlog |
| `OldestAgeMs` | age of the oldest queued work |
| `WorkerLastRunMs` | last completed worker run timestamp |
| `WorkerRunMs` | most recent run duration |
| `ClampIntervalMs` | adjusted timer interval guidance/state |
| `LastServedP1` through `LastServedP5` | round-robin markers |

Interpret these together. A recent worker run with no call may be normal; a stale run indicates a lifecycle/timer/thread problem.

## 4. Trace a request

Find the record under:

```text
Movu-Mechelen/Channel/Main/Requests/<Area>_<role>
```

Inspect:

- requester side: `Priority`, `Method`, `Resource`, `Body`, `Prepared`, `Req`, `Seq`;
- handshake: `State`, `Generation`, `RequestedAt`, `ServedSeq`;
- result: `HttpStatus`, `Class`, `Code`, `Unknown`, `Reply`, `DurationMs`;
- retry: `RetryIntervalMs`, `NotBefore`, `Attempt`, `Failing`, `Warning`, `HoldFailing`.

Useful interpretations:

| State | What to check |
| --- | --- |
| `Idle` | no active requester work |
| `Requested` | waiting for selection, priority, or a prior timer run |
| `InFlight` | HTTP call is active or may be orphaned; compare lease/generation/time |
| `Backoff` | retryable class 5/8; compare `NotBefore` and current time |
| `Done` | request succeeded; requester should release or advance |
| `Error` | final/expected error; inspect class/code/reply |
| `Cancelled` | cancellation completed; requester should release |
| `RequesterFault` | malformed requester ownership/preparation |

## 5. Trace the area

Inspect the area's:

- `Leg/Pickup` and `Leg/Deliver`;
- `Mission`;
- `Status`;
- `Pos` mirrors;
- `LoadMoved`;
- `Events`;
- machine `LiftIN`/`LiftOUT` or `NonLiftIN`/`NonLiftOUT`.

For mission work, confirm that pickup runs before delivery and that operator resume/abort edges are not stuck.

For position polling, distinguish:

- no poll due yet;
- stale gate active;
- poll completed but not consumed;
- service reply unusable;
- zone/barcode mismatch.

## 6. Inspect evidence before restart

Gateway logs can contain:

- startup and timer exceptions;
- tag read/write failures;
- HTTP construction or response errors;
- orphan handling;
- wall-clock correction;
- isolated channel/area errors.

Per-area event journals are bounded, and logger lines are capped. Preserve needed excerpts before a restart or high-volume event flood.

## Symptom guide

### Nothing runs

Check `ConfigValid`, active generation, project state, and timer errors. A globally invalid configuration intentionally stops both control and worker work.

### Worker is running but no HTTP calls occur

Check for eligible `Req=true` or `Seq != ServedSeq`, prepared records, enabled channel/area, priority, `NotBefore`, and current generation.

### Repeated 5xx/no-response events

Expect non-poll requests to enter backoff and retry. Check service reachability, host/port, response latency, `CallWatchdogMs`, and whether the current retry schedule is appropriate for the outage.

### 422 does not clear immediately

The route and state machine decide whether a 422 is expected, held, retried, or operator-recoverable. Trace the record's class/code and the requester core module. Review the heartbeat-related question in [Open questions](open_questions.md).

### Poll appears stale

Check service reply age, position `Enabled`, stale policy, heartbeat/communication state, position-status record, and zone `MovuAlive`/barcode data. Polls are never retried by the worker.

### Request is stuck in flight

Compare generation, start time, call watchdog, lease margin, and timer activity. A real restart may resolve an orphan, but capture the record and log evidence first.

### Configuration tag changed but had no effect

A value change should be hot-read. A folder added or renamed is cached until startup refresh. If a new channel was added, a matching worker timer is also required.

### Held mission error

Validation failures below the configured limit retry automatically. Reaching the limit or another mission hold may intentionally wait for the operator resume path; check the exact leg `Phase`, `Code`, and `WaitingForOperator` state rather than restarting.

## Escalation

Include:

- generation/start ID;
- configuration error or full relevant config;
- request record role and all result fields;
- channel state;
- area state and event journal rows;
- gateway logger excerpt and timestamps;
- whether the fault reproduces with the Mockoon fixtures.

Also consult [Support concerns](support_concerns.md) before choosing a restart as the recovery mechanism.

---

Previous: [Chapter 11 — End-to-end scenarios](SCENARIOS.md) · Next: [Chapter 13 — Deployment and rollback](DEPLOYMENT.md)
