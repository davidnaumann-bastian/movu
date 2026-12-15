> **Breadcrumbs:** [Book home](README.md)

# The Movu-Mechelen developer handbook

## Preface

This handbook explains the Movu-Mechelen Ignition integration as a complete system: how it is configured, how gateway timers coordinate PLC data and HTTP requests, how a developer changes it safely, and how a support engineer diagnoses it.

The chapters can be read independently, but a new developer should follow the order below.

## Part I — Understand the system

1. [Chapter 1 — Getting started](GETTING_STARTED.md) — launch the local Ignition and Mockoon stack.
2. [Chapter 2 — Repository map](REPOSITORY_MAP.md) — learn where source, configuration, and generated artifacts live.
3. [Chapter 3 — Architecture](ARCHITECTURE.md) — understand package boundaries and the complete runtime design.
4. [Chapter 4 — Runtime model](RUNTIME_MODEL.md) — trace startup, timers, state, request records, and recovery.

## Part II — Build and change it

5. [Chapter 5 — Source and build model](SOURCE_AND_BUILD.md) — distinguish canonical source from generated Ignition output.
6. [Chapter 6 — Development workflow](DEVELOPMENT.md) — make a safe, reviewable change.
7. [Chapter 7 — Configuration](CONFIGURATION.md) — configure sites, channels, areas, and positions.
8. [Chapter 8 — Tag and data contract](TAG_CONTRACT.md) — understand tag ownership, state encodings, and quality rules.
9. [Chapter 9 — Movu API contract](API_CONTRACT.md) — map routes, priorities, payloads, replies, and failure classes.

## Part III — Prove and operate it

10. [Chapter 10 — Testing and validation](TESTING.md) — validate core, gateway, HTTP, restart, and failure behavior.
11. [Chapter 11 — End-to-end scenarios](SCENARIOS.md) — follow representative behavior from input to observable result.
12. [Chapter 12 — Troubleshooting](TROUBLESHOOTING.md) — diagnose a broken system without destroying evidence.
13. [Chapter 13 — Deployment and rollback](DEPLOYMENT.md) — import, verify, back out, and recover safely.
14. [Chapter 14 — Support concerns](support_concerns.md) — understand expected operational access and risk.

## Appendices

- [Glossary](GLOSSARY.md)
- [Decision records](DECISIONS.md)
- [Open questions](open_questions.md)

## The one-paragraph mental model

`MovuControl` reads PLC and integration tags, advances pure business state machines, and writes requester records. One worker per channel arbitrates those records, makes at most one HTTP call per worker tick, and publishes classified results. Requesters consume those results and continue their state machines. Tags are the machine-facing and human-visible contract; retained gateway globals are the authoritative state between timer ticks.

## Non-negotiable repository facts

- `movu/ignition/projects/Movu-Mechelen` is generated Ignition output.
- Its headers reference canonical `02-Deliverables/src` sources and an `ignpkg.py` generator that are not present in this repository.
- Gateway code targets Ignition 8.3 and Jython 2.7.
- Core state logic must not perform Ignition or HTTP I/O.
- Invalid configuration globally stops active processing.
- A new channel requires a gateway worker timer.
- Adding folders is a topology change and requires startup rediscovery.

## How to use this handbook

Start with [Chapter 1: Getting started](GETTING_STARTED.md). When investigating a symptom, begin with [Chapter 12: Troubleshooting](TROUBLESHOOTING.md) and branch to the named contract or architecture chapter.

---

Begin: [Chapter 1 — Getting started](GETTING_STARTED.md)
