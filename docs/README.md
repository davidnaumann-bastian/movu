> **Breadcrumbs:** [Knowledge base](README.md)

# Movu-Mechelen developer knowledge base

This knowledge base is the starting point for developers working on the Movu-Mechelen Ignition integration. The project connects PLC and machine tags to the Movu HTTP API through an Ignition gateway.

## Start here

1. Read [Getting started](GETTING_STARTED.md) for the local environment and first successful startup.
2. Use [Repository map](REPOSITORY_MAP.md) to find the correct source or generated artifact.
3. Read [Architecture overview](ARCHITECTURE.md) before changing runtime behavior.
4. Follow [Development workflow](DEVELOPMENT.md) for safe, reviewable changes.
5. Consult [Configuration](CONFIGURATION.md) before changing tags, channels, areas, or positions.

## Reference

- [Runtime model](RUNTIME_MODEL.md): startup, timer, request, state, and I/O ownership.
- [Testing and validation](TESTING.md): practical checks and the current test limitations.
- [Troubleshooting](TROUBLESHOOTING.md): symptoms, evidence, and recovery paths.
- [Support concerns](support_concerns.md): operational risk and expected gateway access.
- [Open questions](open_questions.md): unresolved design and acceptance decisions.

## Important repository facts

- The Ignition project in `movu/ignition/projects/Movu-Mechelen` is generated output. Its own source headers name an upstream `02-Deliverables/src` tree, which is not present in this repository.
- Gateway scripts and application libraries run in Ignition gateway scope under Jython 2.7.
- Business logic is separated from Ignition and HTTP side effects:
  - `movulift.core`: pure state transitions, payload construction, validation, and tables.
  - `movulift.runtime`: orchestration, state retention, tag application, request scheduling, and lifecycle.
  - `movulift.io`: Ignition, HTTP, clock, and logging adapters.
- The repository currently contains no standalone automated test runner, package manifest, or editable generator source. Validate behavior in the Ignition gateway and mocks as documented in [Testing and validation](TESTING.md).

## Most important operational tags

Start an investigation with:

- `Movu-Mechelen/Run/ConfigValid`
- `Movu-Mechelen/Run/ConfigErrors`
- `Movu-Mechelen/Channel/Main/State/Severity`
- `Movu-Mechelen/Channel/Main/State/CommOK`
- `Movu-Mechelen/Channel/Main/State/QueueDepth`
- `Movu-Mechelen/Channel/Main/State/OldestAgeMs`
- the relevant area's `Events` dataset and dropped-event count

See [Troubleshooting](TROUBLESHOOTING.md) for a structured triage sequence.

---

Next: [Getting started](GETTING_STARTED.md) · [Architecture overview](ARCHITECTURE.md)
