> **Breadcrumbs:** [Book home](README.md) / Appendices

# Appendix A — Glossary

| Term | Meaning |
| --- | --- |
| **Area** | A configured lift or non-lift operating scope with machine tags, positions, and request records. |
| **Channel** | An HTTP connection configuration and its worker queue. The checked-in project uses `Main`. |
| **Core** | Pure Python/Jython business logic that receives plain values and returns state/actions. |
| **Control timer** | The 100 ms `MovuControl` timer that advances all area and health state. |
| **Generation** | A per-run identifier that prevents old/stopping runtime state from processing. |
| **Global store** | `system.util.getGlobals()` state retained between timer runs. |
| **Grant poll** | A pickup/delivery request that asks whether a mission is available. |
| **Journal** | A bounded queue and per-area event dataset used for operational history. |
| **Jython** | The Python dialect/runtime embedded in Ignition; this project targets Jython 2.7. |
| **Leg** | A pickup or delivery state machine that owns a mission phase. |
| **Mission** | Service work assigned to a lift, from grant through pickup/delivery and result. |
| **Poll** | A position-status request; polling requests are not retried by the worker. |
| **Position** | A configured slot/location that may have zone, barcode, stale, and direction behavior. |
| **Requester** | Control/core logic that prepares a request record for the worker. |
| **Request record** | A shared tag UDT-like folder implementing the requester/worker handshake. |
| **Runtime** | Orchestration, lifecycle, tag application, request scheduling, and journal code. |
| **Sequence (`Seq`)** | Requester counter allowing a next request to be submitted on a finished record. |
| **Served sequence (`ServedSeq`)** | Worker-acknowledged request sequence. |
| **Stale gate** | Rules that prevent service/position data from being trusted after restart, communication, heartbeat, or reply failures. |
| **Start ID** | Run identifier used to detect that retained per-area state belongs to a new startup. |
| **Worker** | A per-channel 100 ms process that arbitrates, executes, classifies, and records HTTP work. |
| **Zone** | Conveyor I/O and state surrounding a position, when `HasZone` is true. |

---

Previous: [Chapter 14 — Support concerns](support_concerns.md) · Next: [Appendix B — Decision records](DECISIONS.md)
