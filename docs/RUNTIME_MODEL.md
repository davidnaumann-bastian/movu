> **Breadcrumbs:** [Book home](README.md) / Part I — Understand the system

# Chapter 4 — Runtime model

For diagrams and the complete subsystem walkthrough, start with [Architecture overview](ARCHITECTURE.md). This page is the shorter operational model needed when tracing a code change.

## Execution boundaries

The gateway invokes four thin wrappers:

| Wrapper | Call | Cadence |
| --- | --- | --- |
| startup | `movulift.runtime.lifecycle.on_startup()` | project/gateway startup |
| shutdown | `movulift.runtime.lifecycle.on_shutdown()` | project/gateway shutdown |
| `MovuControl` | `movulift.runtime.control.run()` | dedicated fixed-delay 100 ms |
| `MovuWorker_Main` | `movulift.runtime.worker.run("Main")` | dedicated fixed-delay 100 ms |

The wrappers catch Python and Java exceptions and write them to the `Movu-Mechelen` logger. Monitor that logger because a timer can continue without propagating a failure.

## Startup and generation

Startup:

1. clears remembered control and journal state;
2. discovers channel, area, and position folder names;
3. reads and validates configuration;
4. establishes a positive generation and new start ID;
5. publishes configuration validity;
6. resets alarms and runtime mirrors for a valid configuration.

The in-memory generation is authoritative. Shutdown marks the generation as stopping and writes a negative generation tag. Timers return when they do not own the active positive generation.

## Control timer

`MovuControl` is the only code path that drives area business state. On each tick it:

1. confirms the active generation;
2. reads and validates current configuration;
3. steps channel health;
4. reads each area's machine and request state;
5. steps pickup/delivery legs;
6. steps heartbeat, polling, load-moved, and position direction;
7. applies core actions and mirrors;
8. drains bounded journal events.

State is retained in `system.util.getGlobals()`, not reconstructed from output tags. Those tags are a human/system mirror, while the control store is authoritative between ticks.

## Request handshake

Each area owns requester records by role. The shared health record belongs to the channel.

Requester code:

1. fills method, resource, body, priority, and metadata;
2. sets `Prepared`;
3. raises `Req` or `Seq`.

Worker code:

1. sees the request;
2. validates preparation and request state;
3. writes `InFlight` and acquires a channel lease;
4. sends at most one HTTP request per timer run;
5. classifies the outcome;
6. writes `Done`, `Error`, or `Backoff`;
7. publishes channel metrics and events.

The requester releases the record or submits the next sequence only after consuming the result.

## Worker arbitration

Eligible calls are selected by:

1. request state and elapsed `NotBefore`;
2. numeric priority, lowest first;
3. round-robin record name within a priority.

Priority 1 routes are mission checkpoints, direction changes, and lift-load-moved. Heartbeat is 2, health is 3, grant polls are 4, and position-status is 5.

## Action model

Core step functions return actions rather than performing I/O. `runtime.apply` converts them into:

- tag writes and grouped flushes;
- request submission, release, or cancellation;
- journal events;
- alarm state.

Keep this boundary intact:

- pure validation/state logic belongs in `core`;
- tag and transport decisions belong in `runtime` or `io`;
- path strings belong in `runtime.paths`.

## Failure classification

The worker classifies every HTTP/transport result:

| Class | Meaning | Broad behavior |
| ---: | --- | --- |
| 1 | 2xx success | complete |
| 2 | 422 | route-specific expected or error outcome |
| 3/4 | 400 or 404 | error/expected for selected routes |
| 5 | 5xx | retry with backoff for non-polls |
| 6 | transport/unknown | complete as error |
| 7 | redirect | route-specific expected/error |
| 8 | no response/watchdog | retry for non-polls |
| 9 | JSON parse failure | error |
| 10 | truncated body | error |
| 11 | cancelled | worker-resolved without HTTP |
| 12 | requester fault | invalid request preparation |

Polls are not retried. A failed poll becomes a completed outcome for the poll state machine.

## State and observability

The runtime keeps bounded in-memory state:

- control state per area and channel;
- event queue and journal rings;
- HTTP client and lease entries;
- generation and stopping markers.

Human-observable evidence is mirrored into:

- area `Status`, `Leg`, `Mission`, `LoadMoved`, and `Pos` tags;
- channel state and request records;
- alarm state;
- per-area event journals;
- the `Movu-Mechelen` logger.

Do not infer internal state only from a mirror tag during an active transition. Inspect the full request record, sequence, generation, and timestamps.

---

Previous: [Chapter 3 — Architecture](ARCHITECTURE.md) · Next: [Chapter 5 — Source and build model](SOURCE_AND_BUILD.md)
