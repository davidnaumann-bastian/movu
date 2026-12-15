> **Breadcrumbs:** [Book home](README.md) / Part II — Build and change it

# Chapter 8 — Tag and data contract

## Root layout

The default provider uses:

```text
Movu-Mechelen/
  Config/
    Site/
    Channel/<channel>/
    Area/<area>/
    Area/<area>/Pos/<slot>/
  Run/
  Channel/<channel>/State/
  Channel/<channel>/Requests/
  <area>/
```

All tag paths are centralized in `movulift.runtime.paths`.

## Ownership rules

| Data | Writer | Reader |
| --- | --- | --- |
| `Config/**` | Commissioning/configuration workflow | control, lifecycle, worker |
| `Run/ConfigValid`, `ConfigErrors` | control/lifecycle | control, worker, operators |
| `Run/Generation`, `StartId` | lifecycle | control, worker |
| channel `Requests/*` requester members | requesters in control | worker and control |
| channel `Requests/*` worker members | worker | control/requesters |
| area `Mission`, `Leg`, `Status`, `Pos` | control through core actions/mirrors | operators and PLC-side systems |
| machine `...IN` | PLC/machine | control |
| machine `...OUT` | control | PLC/machine |
| `Events` and dropped counters | journal drain | operations/support |

Never give two owners permission to write the same record member without an explicit handoff protocol.

## Request record contract

Requester-owned members are:

- `Priority`
- `PositionIdx`
- `Method`
- `Resource`
- `Body`
- `Prepared`
- `Req`
- `Cancel`
- `Seq`

Worker-owned members include state, timing, retry, generation, result, and `ServedSeq`.

Publication order matters:

1. write call fields and `Prepared`;
2. raise `Req`, or write call fields and raise `Seq`;
3. never leave a trigger active before its call fields are complete.

## Request states

| Value | Name | Meaning |
| ---: | --- | --- |
| 0 | Idle | available |
| 1 | Requested | waiting for worker selection |
| 2 | InFlight | selected and being called |
| 3 | Backoff | retry delay active |
| 4 | Done | successful completion |
| 5 | Error | final or non-retryable failure |
| 6 | Cancelled | cancellation completed |
| 7 | RequesterFault | request preparation/handshake invalid |

These numbers are a local implementation contract and are listed as an unresolved external-contract question.

## Priority and fairness

Priorities are:

1. checkpoints, direction changes, and lift-load-moved;
2. heartbeat;
3. health;
4. grant polls;
5. position status.

Within a priority, the worker uses alphabetical round-robin record selection.

## Tag quality

Unreadable values are represented as `None` by the Ignition adapter. Core logic must not interpret an unreadable boolean as `false` and must fail closed when the missing data is required.

For troubleshooting, inspect:

- quality, not only displayed value;
- timestamp and `Generation`;
- trigger and sequence relationship;
- state owner and intended next transition.

## Array naming

Actions use logical notation such as `Member[k]` or `Pos[k]`. `runtime.paths.indexed_name()` converts that notation:

```text
Member[3] -> Member_03
Pos[3]    -> Pos_03
```

Configuration position folders remain numeric folders such as `Area/Lift1/Pos/3`.

## Important observability tags

- `Run/ConfigValid`
- `Run/ConfigErrors`
- `Channel/<ch>/State/Severity`
- `Channel/<ch>/State/CommOK`
- `Channel/<ch>/State/ServiceHealthy`
- `Channel/<ch>/State/QueueDepth`
- `Channel/<ch>/State/OldestAgeMs`
- `Channel/<ch>/State/WorkerLastRunMs`
- `<area>/Events`
- `<area>/Events/Dropped`

## Contract change checklist

A tag change is complete only when all relevant surfaces are updated:

1. canonical configuration/source;
2. exported tag definition;
3. `runtime.paths`;
4. core input/output shape;
5. runtime reader/writer;
6. startup reset/mirror behavior;
7. mock or gateway scenario;
8. contract documentation.

---

Previous: [Chapter 7 — Configuration](CONFIGURATION.md) · Next: [Chapter 9 — Movu API contract](API_CONTRACT.md)
