> **Breadcrumbs:** [Book home](README.md) / Part II — Build and change it

# Chapter 7 — Configuration

Runtime configuration is tag-driven under:

```text
[default]Movu-Mechelen/Config/
  Site/
  Channel/<channel>/
  Area/<area>/
  Area/<area>/Pos/<slot>/
```

The path constants and member inventories are centralized in `movulift.runtime.paths`. Configuration defaults and validation rules are defined in `movulift.core.config`.

## Configuration behavior

- Configuration values are re-read by the 100 ms control timer.
- Invalid configuration is global fail-closed.
- Folder names discovered at startup are cached in the control store.
- Adding or removing channel, area, or position folders requires startup rediscovery.
- Adding a channel also requires a new gateway worker timer; adding only tags does not create a worker.

## Site

| Member | Purpose |
| --- | --- |
| `Name` | Site identity; a name beginning with `bench` enables approval for the guarded test levers. |
| `IntegrationHeartbeatMs` | Period for the integration heartbeat output. |
| `LogLevel` | Numeric logging level from 1 through 4. |

## Channel

Every area names one channel. The checked-in channel is `Main`.

| Member | Notes |
| --- | --- |
| `Enabled` | If false, the worker does not run. |
| `Host`, `Port`, `Scheme` | Connection endpoint. Checked-in host and port are placeholders and fail validation/use expectations. |
| `ConnectTimeoutMs`, `ReadTimeoutMs`, `CallWatchdogMs` | Bound connection, read, and complete-call duration. |
| `HttpVersion` | `HTTP_1_1` or `HTTP_2`. |
| `RetryInterval0`, `RetryFactor`, `RetryIntervalMax` | Exponential backoff for retryable non-poll calls. |
| `HealthInterval` | Channel health polling cadence. |
| `UserAgent` | HTTP user-agent, bounded to 40 printable ASCII characters. |
| `LogLevel` | Channel event/log level. |
| `TestMockStatus`, `TestMockRoutes` | Bench-only `X-Mock-Status` lever. Refused unless the site name starts with `bench`. |

Do not enable test levers outside a dedicated bench configuration.

## Area

| Member | Purpose |
| --- | --- |
| `Enabled` | Enables processing for the area. |
| `Kind` | `lift` or `nonlift`; determines machine contract and owned request records. |
| `Channel` | Worker channel used by this area. |
| `LiftId` | Required 12-character identifier for a lift area. |
| `GrantPollInterval` | Pickup/delivery grant-poll cadence. |
| `HeartbeatInterval` | Lift heartbeat cadence. |
| `MoveTimeout`, `LoadTimeout` | Mission movement and loading bounds. |
| `ValidationFailLimit`, `ValidationRetryTime` | Mission-validation retry policy. |
| `PollOccupiedMs`, `PollEmptyMs` | Position polling cadence by state. |
| `PositionCount` | Number of configured position slots. |
| `LogLevel` | Area event/log level. |

Current checked-in areas are:

- `Lift1`: lift, 6 positions, ID `SHLINBLFTIL1`;
- `Lift2`: lift, 6 positions, ID `SHLINBLFTIL2`;
- `Statics`: non-lift, 13 positions.

## Position

Position slots are numbered folders. In tag actions and paths, indexed arrays are emitted as two-digit names such as `Pos_03`; position configuration folders themselves are `Pos/3`.

| Member | Purpose |
| --- | --- |
| `Name` | 18- or 21-character configured position identifier, depending on type. |
| `Level` | Physical/logical level. |
| `Enabled` | Whether this position participates. |
| `HasZone` | Selects conveyor-zone behavior instead of plain status behavior. |
| `StaleOnRestart`, `StaleOnCommLoss`, `StaleOnHeartbeatLoss`, `StaleOnEmptyReply` | Stale-gate policy. |
| `EmptyReplyTimeMs` | Empty-reply stale threshold. |
| `Side`, `DefaultDirection`, `DirChangeAllowed` | Position direction behavior. |
| `Role` | Position role text used by direction/mission logic. |

## Validation and hot changes

At every control tick, runtime code:

1. reads all configured tags;
2. merges them with code defaults;
3. validates names, types, ranges, references, and test levers;
4. writes `Run/ConfigValid` and `Run/ConfigErrors`;
5. continues only when the result is valid.

A normal value change is therefore hot-read. A topology change is not because the channel, area, and slot names are cached.

## Safe change procedure

1. Decide whether the change is a value change or a topology change.
2. Check required ranges and relationships in `movulift.core.config`.
3. For a topology change, verify a matching area/channel tag tree and, if needed, a worker timer.
4. Change the tag resource or upstream generator input, not an ad hoc live tag only.
5. Import/restart in a controlled window if names changed.
6. Confirm `ConfigValid`, `ConfigErrors`, worker run time, and the affected area's journal.
7. Record changes to any unresolved requirement in [Open questions](open_questions.md).

---

Previous: [Chapter 6 — Development workflow](DEVELOPMENT.md) · Next: [Chapter 8 — Tag and data contract](TAG_CONTRACT.md)
