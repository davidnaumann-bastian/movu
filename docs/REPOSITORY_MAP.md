> **Breadcrumbs:** [Book home](README.md) / Part I — Understand the system

# Chapter 2 — Repository map

## Top-level layout

```text
.
|-- compose.yaml
|-- docs/
|-- movu/
|   `-- ignition/
|       |-- config/
|       `-- projects/
`-- movu_mocks/
    |-- equipment.json
    |-- lift.json
    `-- movu_opc_program.csv
```

## Where to look

| Path | Purpose | Editing guidance |
| --- | --- | --- |
| `compose.yaml` | Starts Ignition and Mockoon with bind mounts | Safe to edit when changing local infrastructure. |
| `docs/` | Developer and support documentation | Edit directly; keep breadcrumbs and links working. |
| `movu_mocks/` | Mockoon API definitions and sample Movu OPC data | Edit fixture routes intentionally and review resulting API behavior. |
| `movu/ignition/config/resources/core/com.inductiveautomation.opcua/device/` | OPC UA device configuration | Gateway/site configuration; sensitive topology changes. |
| `movu/ignition/config/resources/core/ignition/tag-definition/default/Movu-Mechelen/` | Exported tag definitions and default values | Generated/gateway configuration; distinguish defaults from live values. |
| `movu/ignition/projects/Movu-Mechelen/` | Ignition project export | Generated artifact; event files say to regenerate from upstream source. |
| `.../ignition/script-python/movulift/core/` | Pure business logic and data tables | Best location for state-machine behavior, validation, and protocol construction. |
| `.../ignition/script-python/movulift/runtime/` | Gateway orchestration and side effects | Changes here affect timers, tags, request records, lifecycle, and journals. |
| `.../ignition/script-python/movulift/io/` | Ignition, HTTP, clock, global-store, and log adapters | Keep external dependencies isolated here. |
| `.../ignition/startup/` | Gateway project startup wrapper | Thin boundary; do not add business logic. |
| `.../ignition/shutdown/` | Gateway project shutdown wrapper | Thin boundary; do not add business logic. |
| `.../ignition/timer/` | 100 ms control and worker wrappers | One worker timer is present for channel `Main`. |

## Source package responsibilities

### `movulift.core`

Contains state machines and deterministic helpers:

- `legs` and `steps`: pickup/delivery mission progression;
- `status`: lift heartbeat and channel health;
- `poll`: position-status scheduling and zone/barcode state;
- `loadmoved`: operator-requested lift-load-moved flow;
- `posdir`: position direction synchronization;
- `body` and `replies`: JSON request/reply handling;
- `routes`, `classify`, `retry`, `severity`, `codes`, `events`: protocol and event tables;
- `config`: configuration defaults and validation.

Core code should not read tags, call HTTP, or depend on Ignition APIs.

### `movulift.runtime`

Coordinates state and side effects:

- `lifecycle`: startup, generation, resets, and shutdown;
- `control`: the main 100 ms area/state-machine loop;
- `worker`: selects and executes queued HTTP work for a channel;
- `requests`: request-record handshake;
- `apply`: converts core actions into tag and event effects;
- `journal`: bounded event queues and per-area datasets;
- `paths`: the single tag-path authority.

### `movulift.io`

Owns external boundaries:

- `tagio`: tag reads/writes, browsing, globals, and datasets;
- `http`: Java HTTP client creation and request execution;
- `clock`: monotonic/epoch time access used by runtime code;
- `log`: project logging and boundary exception types.

## Generated-source warning

The event scripts and Python modules identify an upstream generator layout (`04-Generators-and-Tooling/ignpkg.py` and `02-Deliverables/src`), but those files are not in this workspace. Therefore:

1. Treat direct edits in `movu/ignition/projects` as deployment/export edits.
2. Before editing, check whether a generator source package is available to the team.
3. If direct edits are unavoidable, record that the generated copy and upstream source must be reconciled.
4. Never perform routine business-logic edits in Gateway Designer only; they will be lost on the next import.

## Current topology

The checked-in tag configuration defines:

| Area | Kind | Positions | Channel |
| --- | --- | ---: | --- |
| `Lift1` | lift | 6 | `Main` |
| `Lift2` | lift | 6 | `Main` |
| `Statics` | non-lift | 13 | `Main` |

Only one gateway worker timer exists: `MovuWorker_Main`.

---

Previous: [Chapter 1 — Getting started](GETTING_STARTED.md) · Next: [Chapter 3 — Architecture](ARCHITECTURE.md)
