> **Breadcrumbs:** [Book home](README.md) / Part I — Understand the system

# Chapter 3 — Architecture

## Purpose and scope

The `Movu-Mechelen` Ignition project is the gateway integration layer between Movu lift/position PLC tags and the Movu HTTP service. It runs in gateway scope under Ignition 8.3 and is organized around:

- pure Python/Jython business logic in `movulift.core`;
- runtime orchestration and side effects in `movulift.runtime`;
- Ignition, clock, logging, and HTTP adapters in `movulift.io`;
- gateway Startup, Shutdown, and 100 ms Timer event scripts.

The exported project files are generated artifacts. The headers in the event and script modules identify the upstream `02-Deliverables/src` sources as the edit source.

## System context

```mermaid
flowchart LR
    PLC[PLC and machine tags] <--> MOVU_TAGS[Movu tag hierarchy]
    MOVU_TAGS --> CONTROL[MovuControl timer]
    CONTROL --> TAGS[Tag writes and request records]
    TAGS --> WORKER[MovuWorker per channel]
    WORKER <--> HTTP[Movu HTTP service]
    WORKER --> TAGS
    TAGS --> PLC

    START[Gateway Startup] --> LIFE[Runtime lifecycle]
    STOP[Gateway Shutdown] --> LIFE
    LIFE --> CONTROL
    LIFE --> WORKER

    CONTROL --> JOURNAL[Event journal]
    WORKER --> JOURNAL
    JOURNAL --> LOG[Gateway logger]
    JOURNAL --> EVENT_TAGS[Per-area Events tags]
```

## Package boundaries

```mermaid
flowchart TB
    subgraph Events["Ignition gateway events"]
        STARTUP[Startup]
        SHUTDOWN[Shutdown]
        CONTROL_TIMER[MovuControl timer]
        WORKER_TIMER[MovuWorker_Main timer]
    end

    subgraph Runtime["runtime: state, orchestration, side effects"]
        LIFECYCLE[lifecycle]
        CONTROL[control]
        APPLY[apply]
        REQUESTS[requests]
        WORKER[worker]
        JOURNAL[journal]
        PATHS[paths]
    end

    subgraph Core["core: pure logic and tables"]
        LEGS[legs and steps]
        POLL[poll]
        STATUS[status]
        LOADMOVED[loadmoved]
        POSDIR[posdir]
        CONFIG[config]
        BODY[body and jtext]
        MISSION[mission and replies]
        CLASSIFY[classify and retry]
        SEVERITY[severity and alarms]
        ROUTES[routes, codes, events]
    end

    subgraph IO["io: external adapters"]
        TAGIO[tagio]
        HTTPIO[http]
        CLOCK[clock]
        LOG[log]
    end

    STARTUP --> LIFECYCLE
    SHUTDOWN --> LIFECYCLE
    CONTROL_TIMER --> CONTROL
    WORKER_TIMER --> WORKER

    CONTROL --> LEGS
    CONTROL --> POLL
    CONTROL --> STATUS
    CONTROL --> LOADMOVED
    CONTROL --> POSDIR
    CONTROL --> CONFIG
    CONTROL --> APPLY
    CONTROL --> JOURNAL

    LEGS --> BODY
    LEGS --> MISSION
    LEGS --> ROUTES
    POLL --> BODY
    POLL --> MISSION
    STATUS --> BODY
    POSDIR --> BODY
    LOADMOVED --> BODY

    APPLY --> REQUESTS
    APPLY --> JOURNAL
    REQUESTS --> ROUTES
    WORKER --> CLASSIFY
    WORKER --> RETRY[retry]
    WORKER --> SEVERITY
    WORKER --> HTTPIO
    WORKER --> JOURNAL

    Runtime --> PATHS
    Runtime --> TAGIO
    IO --> Ignition[Ignition system APIs]
```

### Dependency rule

The core layer does not read or write tags and does not make HTTP calls. Core step functions receive plain dictionaries, return new state, and return an ordered action list. Runtime modules perform all external I/O.

The action model returned by core functions is:

- `("write", relative_path, value)`
- `("flush",)`
- `("submit", role, route_key, body_text, position_index)`
- `("submit_next", role, route_key, body_text, position_index)`
- `("cancel", role)`
- `("release", role)`
- `("event", kind_name, code, text, position_index[, severity_override])`
- `("alarm", alarm_name, "fail"|"ok", code)`

`runtime.apply` converts those actions into tag writes, request-record operations, alarm updates, and journal events.

## Gateway event entry points

| Entry point | Schedule | Runtime function | Responsibility |
|---|---:|---|---|
| Startup | Gateway project startup/import | `runtime.lifecycle.on_startup()` | Validate configuration, create a generation, reset state, enable timers |
| Shutdown | Gateway/project shutdown | `runtime.lifecycle.on_shutdown()` | Mark the generation stopping and negate the generation tag |
| `MovuControl` | Dedicated, fixed-delay 100 ms | `runtime.control.run()` | Step all channels/areas and drain events |
| `MovuWorker_Main` | Dedicated, fixed-delay 100 ms | `runtime.worker.run("Main")` | Serve at most one request for channel `Main` |

All generated event wrappers catch Python and Java exceptions, log them to the project logger, and do not propagate them to Ignition.

## Lifecycle and generation guard

```mermaid
sequenceDiagram
    participant G as Ignition Gateway
    participant S as Lifecycle
    participant T as Tags
    participant GL as getGlobals
    participant C as MovuControl
    participant W as MovuWorker

    G->>S: Startup
    S->>GL: remove generation and stopping keys
    S->>GL: clear control state store
    S->>T: browse/read config
    S->>S: validate config and classifier coverage
    S->>T: write StartId and positive Generation
    S->>T: write ConfigValid and ConfigErrors
    alt configuration valid
        S->>T: reset alarms, status, legs, mission
    end
    S->>GL: set running generation
    par timers
        C->>GL: running_generation()
        C->>T: verify Run.Generation and StartId
    and
        W->>GL: running_generation()
        W->>T: verify ConfigValid and channel config
    end

    G->>S: Shutdown
    S->>GL: set stopping generation
    S->>T: negate Run.Generation
    C-->>C: future runs return
    W-->>W: future runs return
```

The positive generation tag is persistent and human-readable. The in-memory generation key is the authoritative run guard. This prevents timer runs while startup is incomplete, after shutdown, or after a JVM restart that has not run Startup.

## MovuControl timer

```mermaid
flowchart TD
    RUN[run tick] --> GEN{running generation and tag agree?}
    GEN -->|no| RETURN[return]
    GEN -->|yes| CFG[read and merge configuration]
    CFG --> VAL{configuration valid?}
    VAL -->|no| PUB[write ConfigValid/Errors]
    PUB --> DRAIN1[drain journal]
    VAL -->|yes| LEVELS[cache event log levels]
    LEVELS --> CHANNELS[run each enabled channel health]
    CHANNELS --> STATES[read channel Severity and clamp interval]
    STATES --> AREAS[run each enabled area]
    AREAS --> DRAIN2[drain bounded journal batch]
```

### One area tick

```mermaid
flowchart TD
    A[area tick] --> READ[read area tags and all owned request records]
    READ --> HEALTHOUT[write CommOK, ServiceHealthy, and heartbeat outputs]
    HEALTHOUT --> KIND{area kind}
    KIND -->|lift| LEGS[pickup leg then deliver leg]
    LEGS --> STATUS[lift heartbeat]
    STATUS --> POLL[position-status poll]
    KIND -->|nonlift| POLL
    POLL --> LOAD{lift?}
    LOAD -->|yes| LOADMOVED[lift-load-moved requester]
    LOAD -->|no| POSDIR
    LOADMOVED --> POSDIR[position direction sender]
    POSDIR --> DONE[area state retained for next tick]
```

Pickup runs before delivery so delivery sees any mission ownership written by pickup in the same tick. Poll runs before position-direction handling because direction synchronization consumes the poll result from that tick.

## State ownership

```mermaid
flowchart LR
    CORE[Core state machine] -->|returns new state and actions| CTRL[Control runtime]
    CTRL --> GS[getGlobals control store]
    CTRL --> MIRROR[mirrored status and position tags]
    CTRL --> APPLY[apply actions]

    WORKER[Worker] --> REQ[request worker members]
    REQ --> REQUESTER[Requester control logic]
    REQUESTER --> REQ_FIELDS[request requester members]

    JOURNAL[Journal] --> JSTORE[getGlobals journal store]
    JSTORE -->|bounded drain| LOGS[logger and Events datasets]
```

The control store survives library reloads but is cleared on every startup generation. It retains:

- pickup and delivery leg state;
- heartbeat state and mirror;
- channel health state and published counters;
- poll scheduler and per-position state;
- load-moved state and mirror;
- position-direction and operator-change state;
- heartbeat toggle times.

Human-observable state is selectively mirrored into `Status`, `Leg`, `Mission`, `LoadMoved`, `Pos`, and machine output tags. Runtime state is authoritative across control ticks; it is not reconstructed by rereading those mirror tags.

## Pickup and delivery mission flow

The pickup and delivery legs are table-driven state machines. Positive steps perform work; negative steps represent error/hold states with reset targets. A comm loss on a mission step routes to a generated comm-hold row.

```mermaid
stateDiagram-v2
    [*] --> Init
    Init --> Idle
    Idle --> GrantPoll: PLC grant conditions
    GrantPoll --> GrantHold: service 422
    GrantHold --> Idle: poll interval
    GrantPoll --> Validate: mission returned
    Validate --> ValidationCall
    ValidationCall --> ValidationFailed: failure
    ValidationFailed --> RetryDelay: below limit
    RetryDelay --> Idle
    ValidationFailed --> ValidationLimit: limit reached
    ValidationLimit --> Idle: operator reset
    ValidationCall --> Move: success
    Move --> MoveWait
    MoveWait --> MovedCheckpoint
    MovedCheckpoint --> LoadWait
    LoadWait --> DoneWait
    DoneWait --> ResultCheckpoint
    ResultCheckpoint --> Done
    Done --> Init

    state "Any mission-active step" as Active
    state "Comm hold" as CommHold
    Active --> CommHold: CommOK false
    CommHold --> Active: operator reset
    Active --> Init: operator abort
```

For the pickup leg, successful completion leaves the mission owned and marked `LoadOnLift` for delivery. For the delivery leg, completion clears the mission record.

### Leg call sequence

```mermaid
sequenceDiagram
    participant PLC as LiftIN / PLC
    participant LEG as Core leg state machine
    participant REC as Request record
    participant WK as Channel worker
    participant API as Movu API

    loop each 100 ms control tick
        PLC->>LEG: levels and mission state
        REC->>LEG: normalized request result
        LEG->>LEG: enter/step current row
        LEG->>REC: submit, cancel, or release action
        LEG->>PLC: Phase, destination, and state actions
    end

    WK->>REC: read requester fields
    WK->>API: execute selected request
    API-->>WK: status/body or transport failure
    WK->>REC: State, class, code, reply, duration
```

## Request record protocol

Each area role owns a request record under the channel:

- pickup;
- deliver;
- status;
- poll;
- loadmoved;
- posdir.

Channel health uses the shared `Channel_health` record.

Requester code owns call fields, `Req`, and `Cancel`. Worker code owns state, timing, result, retry, and `ServedSeq` fields.

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Requested: requester writes call fields then Req=true
    Requested --> InFlight: worker selects and publishes InFlight
    InFlight --> Done: class 1
    InFlight --> Error: non-retried failure
    InFlight --> Backoff: retried class 5 or 8
    Backoff --> Requested: NotBefore reached
    Requested --> Cancelled: requester Cancel
    InFlight --> Cancelled: next worker handling of Cancel
    Error --> Cancelled: Cancel on a finished record
    Done --> Idle: requester releases Req=false
    Error --> Idle: requester releases Req=false
    Cancelled --> Idle: requester releases Req=false
    RequesterFault --> Idle: requester releases Req=false
```

Polls use `Seq`/`ServedSeq` to submit the next position directly on a finished record, avoiding a release/Idle round trip. `submit_next` writes all call fields first and raises `Seq` last.

## Channel worker

```mermaid
flowchart TD
    TICK[worker timer tick] --> GUARD{generation, ConfigValid, channel enabled?}
    GUARD -->|no| END[return]
    GUARD -->|yes| LEASE{live lease?}
    LEASE -->|yes| END
    LEASE -->|no| READ[read all request records and channel state]
    READ --> ADVANCE[advance request handshakes]
    ADVANCE --> ORPHANS[resolve InFlight orphans]
    ORPHANS --> PICK[pick one eligible record]
    PICK -->|none| PUBLISH[publish channel metrics]
    PICK -->|record| CANCEL{Cancel set?}
    CANCEL -->|yes| FINISH_CANCEL[end as Cancelled without HTTP]
    CANCEL -->|no| PREPARED{Prepared?}
    PREPARED -->|no| FINISH_FAULT[end as RequesterFault]
    PREPARED -->|yes| INFLIGHT[write InFlight, set lease]
    INFLIGHT --> HTTP[send bounded HTTP call]
    HTTP --> CLASSIFY[classify response]
    CLASSIFY --> RETRY{retry class and not poll?}
    RETRY -->|yes| BACKOFF[Backoff and NotBefore]
    RETRY -->|no| FINAL[Done or Error]
    FINAL --> PUBLISH
    BACKOFF --> PUBLISH
    FINISH_CANCEL --> PUBLISH
    FINISH_FAULT --> PUBLISH
    PUBLISH --> SEV[recompute channel severity and CommOK]
    SEV --> EVENTS[post queued request/channel events]
```

Selection is by:

1. `Req=true` and state `Requested`/`Backoff`;
2. `NotBefore` elapsed unless cancelled;
3. lowest priority number;
4. alphabetical round-robin within that priority using `LastServedP1` through `LastServedP5`.

One worker timer sends at most one HTTP request per run.

### API route priorities

| Priority | Routes |
|---:|---|
| 1 | mission validation, moved/result checkpoints, position-state-changed, lift-load-moved |
| 2 | lift-status-update heartbeat |
| 3 | health |
| 4 | lift-pickup/lift-delivery grant polls |
| 5 | position-status |

### Reply classification

```mermaid
flowchart LR
    RESULT[HTTP outcome] --> TABLE[ordered CLASS_ROWS table]
    TABLE --> S1[1: 2xx success]
    TABLE --> S2[2: 422 unprocessable]
    TABLE --> S3[3/4: 400 or 404]
    TABLE --> S5[5: 5xx]
    TABLE --> S6[6: transport/unknown]
    TABLE --> S7[7: redirect]
    TABLE --> S8[8: no response/watchdog]
    TABLE --> S9[9: JSON parse failure]
    TABLE --> S10[10: truncated reply]

    S5 --> BACKOFF[retry with exponential backoff]
    S8 --> BACKOFF
    S1 --> DONE[Done]
    S2 --> ERROR[Error or route-expected outcome]
    S3 --> ERROR
    S6 --> ERROR
    S7 --> ERROR
    S9 --> ERROR
    S10 --> ERROR
```

Channel severity is derived from request marks:

- any `Failing` record => severity 2, `CommOK=false`;
- otherwise any heartbeat `Warning` => severity 1, `CommOK=true`;
- otherwise severity 0.

## Specialized area functions

### Position polling

```mermaid
flowchart TD
    START[poll step] --> RESULT[consume finished poll reply]
    RESULT --> POSITIONS[step each enabled position]
    POSITIONS --> TYPE{HasZone?}
    TYPE -->|yes| ZONE[settle zone state, track liveness, stale gate, barcode compare]
    TYPE -->|no| PLAIN[read PositionStatus and barcode]
    ZONE --> OUTPUTS[publish zone and machine outputs]
    PLAIN --> OUTPUTS
    OUTPUTS --> SCHEDULE[round-robin due position]
    SCHEDULE --> SEND{new poll due?}
    SEND -->|finished record available| NEXT[submit_next]
    SEND -->|Idle record available| SUBMIT[submit]
    SEND -->|no| RELEASE[release completed record]
```

The poller never retries a position-status call. It tracks:

- last valid service reply and reply age;
- occupied/empty/faulted/mismatch state;
- stale gates for restart, communication loss, heartbeat loss, or empty reply;
- zone conveyor state, liveness, reset acknowledgements, orphan data, and barcode mismatch;
- per-position poll schedule and late events.

### Heartbeat and channel health

```mermaid
flowchart LR
    subgraph Area["Per lift area"]
        HB_IN[LiftStatus, EStop, Alarm] --> BODY[build status body]
        BODY --> HB_REQ[status request record]
        HB_REQ --> HB_RESULT[Done/Error]
        HB_RESULT --> HB_STATE[heartbeat counters and held alarms]
    end

    subgraph Channel["Per HTTP channel"]
        TIMER[HealthInterval] --> HEALTH_REQ[GET health record]
        HEALTH_REQ --> HEALTH_RESULT[2xx or completed failure]
        HEALTH_RESULT --> SERVICE[ServiceHealthy and counters]
    end

    SERVICE --> OUT[all area OUT.ServiceHealthy]
    CH_SEV[worker channel severity] --> COMM[all area OUT.CommOK]
```

### Load-moved requester

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Prompt: AutoMode lift moved and safe gate
    Prompt --> Requested: operator request, valid barcode/reason, no mission
    Requested --> Result: record finishes
    Result --> Idle: set Done/Failure, release record
    Idle --> Idle: refusal or invalid gate
```

### Position-direction sender

```mermaid
flowchart TD
    POSDIR[start/tick] --> INIT[initialize readable direction positions]
    INIT --> COMM[detect CommOK return]
    COMM --> FINISH[consume finished position-state-changed]
    FINISH --> TRIGGERS[sync, restore, reset, disable, service-side change]
    TRIGGERS --> OP[operator direction state machine]
    OP --> PICK[round-robin one pending position]
    PICK --> SUBMIT[build and submit position-state-changed]
    SUBMIT --> MIRROR[mirror Current/Target/Operator/SyncFault]
```

The operator change has explicit initialize, idle, requested, hold, drain, group-wait, flip, done, fault, and abort states. It requests use of the same one-at-a-time position-direction sender rather than performing HTTP independently.

## Event and journal flow

```mermaid
sequenceDiagram
    participant CORE as Core/control/worker
    participant EV as core.events
    participant J as runtime.journal
    participant Q as bounded queue in getGlobals
    participant C as MovuControl
    participant L as gateway logger
    participant T as area Events tags

    CORE->>EV: make_event(kind, code, text, area, position)
    EV-->>CORE: normalized event record
    CORE->>J: post(event, optional channel)
    J->>J: effective level = area > channel > site
    alt event passes gate and queue is not full
        J->>Q: append event
    else suppressed or queue full
        J->>Q: increment dropped count
    end
    C->>J: drain()
    J->>L: log up to 50 events
    J->>T: append newest rows, retain 200
    J->>T: publish Dropped counters
```

The event catalog has 33 named kinds covering missions, requests, communication, configuration, polling, zones, load movement, and direction changes. Error events always pass the severity gate. Log text is capped at 200 characters, the in-memory queue at 500 events, and each drain at 50 events.

## Tag and I/O path authority

`runtime.paths` is the only module that constructs tag paths. `io.tagio` is the only adapter around blocking Ignition tag operations. This centralizes:

- path layout for config, run, channel, request, area, mission, leg, status, position, alarm, and event tags;
- `Good` quality handling;
- grouped `readBlocking` and `writeBlocking` calls;
- folder browsing;
- global store access;
- creation of journal datasets.

For a control tick, unreadable inputs are represented as `None` and core logic treats them as fail-closed/unknown rather than as false. Tag writes are grouped, and request call fields are published before the requester raises the final `Req` or `Seq` trigger.

## Failure and recovery properties

- Invalid config stops control and worker behavior while allowing journal output.
- Startup validates the classifier table before enabling a generation.
- Each channel and area has a control-side boundary so one failure does not stop the others.
- A worker run catches its own boundary errors; one failed tick does not intentionally stop the timer.
- HTTP is asynchronous under a call watchdog and never leaves the timer waiting indefinitely.
- A 5xx or no-response failure backs off and retries the identical prepared request.
- Poll requests are not retried.
- Request records left `InFlight` after a restart are treated as having an unknown outcome.
- Channel `Failing` records drive `CommOK=false`; mission steps that require communications enter a comm hold.
- Position and mission state reset on a new generation/`StartId`.
- A wall-clock rollback is guarded by correcting impossible `NotBefore` values.
- Event and reply storage are bounded to avoid unbounded gateway work or memory use.

## Main module map

| Module | Principal functions |
|---|---|
| `core.steps` | Pickup/delivery transition tables and shared mission/leg constants |
| `core.legs` | One pure step of a pickup or delivery leg |
| `core.mission` | Decode, validate, and authorize a returned mission |
| `core.body` | Build exact JSON bodies for service routes |
| `core.replies` | Validate and normalize service replies |
| `core.poll` | Position scheduling, zone handling, stale gating, barcode comparison |
| `core.status` | Lift heartbeat and channel health requester |
| `core.loadmoved` | PLC operator-requested lift-load-moved handshake |
| `core.posdir` | Position direction synchronization and operator direction changes |
| `core.classify` | First-match HTTP/transport classification |
| `core.retry` | Exponential retry and clock guard rules |
| `core.severity` | Channel severity, `CommOK`, and severity transitions |
| `core.events` / `core.codes` | Event construction and canonical catalogs |
| `runtime.lifecycle` | Startup, shutdown, generation, and reset behavior |
| `runtime.control` | 100 ms control orchestration and in-memory state |
| `runtime.apply` | Action execution and write ordering |
| `runtime.requests` | Requester-side queue handshake |
| `runtime.worker` | Selection, HTTP execution, retry, metrics, and request results |
| `runtime.journal` | Event gating, bounded queue, logs, and area datasets |
| `runtime.paths` | Single authority for tag paths and request member lists |
| `io.tagio` | Ignition tag I/O, browsing, globals, and datasets |
| `io.http` | Reusable bounded HTTP clients and response transport |
| `io.clock` / `io.log` | Wall clock and boundary-aware logging |

---

Previous: [Chapter 2 — Repository map](REPOSITORY_MAP.md) · Next: [Chapter 4 — Runtime model](RUNTIME_MODEL.md)

