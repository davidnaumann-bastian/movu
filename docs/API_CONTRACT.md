> **Breadcrumbs:** [Book home](README.md) / Part II — Build and change it

# Chapter 9 — Movu API contract

## Route inventory

Every request uses the base path `/movu-api/lift/v1/`.

| Route key | Method | Priority | Poll | Purpose |
| --- | --- | ---: | --- | --- |
| `lift-pickup` | POST | 4 | yes | request a pickup mission |
| `lift-delivery` | POST | 4 | yes | request a delivery mission |
| `mission-validation` | POST | 1 | no | validate a completed PLC operation |
| `lift-moved` | POST | 1 | no | checkpoint that the lift moved |
| `mission-result` | POST | 1 | no | report the mission result |
| `lift-status-update` | POST | 2 | no | publish lift heartbeat/status |
| `health` | GET | 3 | no | read service health |
| `position-status` | POST | 5 | yes | request position state |
| `position-state-changed` | POST | 1 | no | report a position direction/state change |
| `lift-load-moved` | POST | 1 | no | report an operator-requested load move |

The canonical route table is `movulift.core.routes.ROUTES`.

## Request construction

Request bodies are built in `movulift.core.body`. JSON is assembled deterministically and input values are bounded before submission. Important payload families include:

- lift and position identifiers;
- mission identifiers and checkpoints;
- lift status, E-stop, alarm, and message;
- position status, barcode, and message;
- direction and enabled state;
- load-moved barcode, position, and reason.

The code enforces route-specific text limits rather than silently truncating request fields.

## Reply interpretation

`movulift.core.replies` parses and normalizes reply structures. Expected route-specific reply forms are:

- mission grant: mission object;
- checkpoint/status/direction state: empty or route-specific result;
- health: health-check structure;
- position status: disabled flag and optional barcode;
- 422: either a `reason/message` object or a bare JSON string, depending on route.

## Outcome classes

| Class | Condition | Standard effect |
| ---: | --- | --- |
| 1 | 2xx | success |
| 2 | 422 | route-specific expected/error outcome |
| 3 | 400 | error |
| 4 | 404 | error |
| 5 | 5xx | retry non-polls with backoff |
| 6 | transport/unknown | final failure |
| 7 | redirect | route-specific expected/error |
| 8 | no response/watchdog | retry non-polls with backoff |
| 9 | JSON parse failure | final failure |
| 10 | truncated body | final failure |
| 11 | cancelled | completed without HTTP |
| 12 | requester fault | completed as handshake failure |

Grant polls, health/status answers, and other route-specific outcomes may be expected even when the HTTP status is not 2xx. Consult `runtime.worker._expected_outcome_event`.

## Retry policy

Retryable failures are classes 5 and 8. Polls are never retried. Non-polls use:

```text
initial interval = RetryInterval0
next interval    = previous * RetryFactor
maximum interval = RetryIntervalMax
```

Channel folders also contribute a stagger based on sorted channel name. A wall-clock rollback is guarded so `NotBefore` cannot retain an impossible future value.

## Mockoon fixtures

The local API fixtures are:

- `movu_mocks/equipment.json`;
- `movu_mocks/lift.json`.

The channel's test lever can add `X-Mock-Status` for selected routes. It is valid only when the site name starts with `bench`; leave both test tags empty for production.

## Protocol change checklist

1. update route table and limits;
2. update payload builder and reply parser;
3. decide 422 representation;
4. decide retry/poll behavior;
5. update classification expectations and events;
6. update Mockoon fixture;
7. execute each changed success and failure scenario;
8. update this chapter and [Chapter 11](SCENARIOS.md).

---

Previous: [Chapter 8 — Tag and data contract](TAG_CONTRACT.md) · Next: [Chapter 10 — Testing and validation](TESTING.md)
