> **Breadcrumbs:** [Book home](README.md) / Part II — Build and change it

# Chapter 5 — Source and build model

## The current source situation

The Ignition Python and event files are generated artifacts. Their headers refer to:

- canonical project sources under `02-Deliverables/src`;
- a generator at `04-Generators-and-Tooling/ignpkg.py`;
- an upstream Movu handoff/design set.

None of those canonical inputs is present in this repository. This is the largest maintainability gap in the codebase.

## What must be treated as generated

- `movu/ignition/projects/Movu-Mechelen/ignition/script-python/**`;
- project startup, shutdown, and timer wrappers;
- exported tag definitions under `movu/ignition/config/resources/**`;
- other Ignition resource exports.

A generated file may be changed temporarily for local investigation, but the change is not durable until it is also made in the canonical source and regenerated.

## Ignition Data Types

1. Load movu_udts and then movu_tags
2. In movu tags change strings marked as CHANGE
    1. Config/Channel/Main/Host and Config/Channel/Main/Port (ex. Host=localhost,port=3006 would be http://localhost:3006)
    2. Config/PLC/Device and Config/PLC/IP (ex. MovuMichelenPLC and 192.168.254.1)

## Required future build workflow

The team should add:

1. the canonical source tree or a versioned reference to it;
2. the generator and its dependencies;
3. the exact regeneration command;
4. generated-file determinism checks;
5. a validation step that rejects hand edits to generated output;
6. version information for the Ignition exporter, Jython target, and design baseline.

Until that exists, every source change must record:

- the generated file changed;
- the intended canonical source location;
- why the canonical change could not be made;
- who owns the later reconciliation;
- the deployment artifact used for the change.

## Safe edit procedure

1. Confirm that the canonical source is unavailable or identify it.
2. Modify canonical source first when possible.
3. Run the generator.
4. Review the generated diff, including resource metadata.
5. Validate JSON and import into a controlled Ignition gateway.
6. Run the relevant scenarios from [Chapter 11](SCENARIOS.md).
7. Record the generator input revision and generated output revision in the change.

## Build artifacts and live state

Do not confuse:

- **source**: editable design/generator input;
- **generated export**: files under `movu/`;
- **gateway state**: live projects, tags, memory values, and globals;
- **deployment evidence**: import, smoke-test, and rollback records.

A live gateway edit is not a source change.

---

Previous: [Chapter 4 — Runtime model](RUNTIME_MODEL.md) · Next: [Chapter 6 — Development workflow](DEVELOPMENT.md)
