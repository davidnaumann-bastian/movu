> **Breadcrumbs:** [Book home](README.md) / Appendices

# Appendix B — Decision records

## Purpose

Architecture decision records preserve why the system behaves a certain way. [Open questions](open_questions.md) is for unresolved behavior; this appendix is for accepted choices and their consequences.

## ADR format

```text
## ADR-N — title

Status: Proposed | Accepted | Superseded
Date: YYYY-MM-DD
Context:
Decision:
Consequences:
Verification:
```

## ADR-1 — Separate pure core behavior from gateway I/O

**Status:** Accepted  
**Date:** 2026-12-12

**Context:** Ignition, tags, HTTP, Java, and timer behavior are difficult to test independently.

**Decision:** `movulift.core` receives plain values, returns state/actions, and performs no tag or HTTP I/O. `runtime` applies actions, and `io` owns Ignition/HTTP adapters.

**Consequences:** Business transitions are easier to review, but input and action shapes must be maintained as explicit contracts.

**Verification:** Review for `system.*`, HTTP, or tag access in core modules.

## ADR-2 — One worker call per channel timer run

**Status:** Accepted

**Context:** Gateway timer threads must remain bounded and cannot wait indefinitely on HTTP.

**Decision:** Each worker run sends at most one HTTP request using a lease and call watchdog.

**Consequences:** Throughput is bounded; priority and fairness behavior become operationally important.

**Verification:** Worker call-count, queue age, and worst-case latency scenarios.

## ADR-3 — Centralize tag paths

**Status:** Accepted

**Context:** The integration has a large and evolving tag contract.

**Decision:** `movulift.runtime.paths` is the only code layer that spells tag paths and member inventories.

**Consequences:** Refactoring is centralized; path contract changes require coordinated resource/source updates.

**Verification:** Search for duplicated tag-path literals outside the path module.

## ADR-4 — Fail closed on configuration

**Status:** Accepted

**Context:** Partial processing with incomplete channel, identifier, position, or topology data may be unsafe.

**Decision:** Any configuration validation problem publishes `ConfigValid=false` and prevents control/worker processing.

**Consequences:** A localized configuration error stops the integration globally but is easier to detect.

**Verification:** Chapter 11 invalid-configuration scenario.

## ADRs still needed

Create records as the following are accepted:

- orphan recovery for polls versus checkpoints;
- multi-tag write atomicity expectation;
- requester state numeric encodings;
- `LastServedP1..P5` representation;
- polling/retry timing defaults;
- project-generation rollover;
- production use of HTTP/2 and TLS;
- hidden operator state visibility.

---

Previous: [Appendix A — Glossary](GLOSSARY.md) · Next: [Open questions](open_questions.md)
