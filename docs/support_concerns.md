> **Breadcrumbs:** [Book home](README.md) / Part III — Prove and operate it

# Chapter 14 — Support concerns

## Overall judgment

**Expected access frequency: low and exception-driven during stable operation.**

The Movu-Mechelen project is designed to run continuously without a support engineer accessing the gateway. Most normal recovery is handled by the PLC/operator interface, the request worker's retry logic, or hot-read configuration tags. Gateway access should normally be planned for deployment, commissioning, topology changes, Ignition upgrades, and persistent incidents rather than as a periodic operating task.

This is a code-based judgment, not a measured service-frequency estimate. The repository contains no incident history, production uptime data, or historical gateway logs, so it does not support a claim such as a precise number of visits per month.

## Practical access frequency

| Situation | Expected gateway access | Likely frequency |
| --- | --- | --- |
| Normal operation | Not expected | Rare to none |
| Transient Movu service failure | Not normally required; retries are automatic | Per incident only if the outage persists |
| Lift sequence error, including `CODE_VALIDATION_LIMIT` (9056) | Not normally required; the sequence waits for `OperatorResume` | Operator/HMI action rather than gateway access |
| Change to an existing configuration value | Can be picked up from tags without a code edit; no restart is required by the runtime | Configuration/support workflow dependent |
| Add/remove a channel, area, or position folder | Gateway/project restart or import is likely required because discovered names are cached | Rare planned change |
| Add a new worker channel | Project change and deployment are required; only `Main` currently has a gateway worker timer in this project | Rare planned change |
| Project import, gateway restart, Ignition upgrade, or script deployment | Gateway verification is advisable | Every planned change or recovery |
| Invalid configuration that sets `ConfigValid` false | Gateway/Designer access is needed to identify and correct the bad tags if operational tools do not expose them | Exception-driven |
| Persistent backlog, repeated 5xx/no-response conditions, or stuck state | Gateway logs and runtime tags should be inspected | Exception-driven, highest support priority |
| Startup/timer exception | Gateway logger access is required because script boundaries log the error instead of propagating it | Exception-driven |

## Why routine gateway access should be limited

1. **The control and worker timers are autonomous.**
   - Both [MovuControl](../movu/ignition/projects/Movu-Mechelen/ignition/timer/MovuControl/resource.json) and [MovuWorker_Main](../movu/ignition/projects/Movu-Mechelen/ignition/timer/MovuWorker_Main/resource.json) are enabled, dedicated, fixed-delay 100 ms gateway timers.
   - Timer and startup/shutdown wrappers catch errors and log them, allowing later timer ticks to continue.

2. **Existing configuration is re-read frequently.**
   - `runtime.control.read_config()` reads the `Movu-Mechelen/Config/**` tag values during each control tick.
   - Valid value changes can therefore become effective within roughly the next timer cycle.
   - The configuration is revalidated on every tick and the runtime fails closed while it is invalid.

3. **Network failures have automatic recovery.**
   - HTTP calls have explicit connect, read, and call-watchdog limits.
   - Retryable 5xx and no-response outcomes remain in backoff and retry with a configured interval, factor, and maximum rather than requiring an engineer to clear each request.
   - An interrupted in-flight checkpoint is resent, while an interrupted poll is ended as a failed/no-response poll.

4. **Mission errors are intended for operator recovery.**
   - All sequence error states set `LiftOUT/WaitingForOperator` and wait for `OperatorResume`.
   - Validation failures below the configured limit are retried automatically. The default limit is 3 and the default retry delay is 5 seconds.
   - Once code 9056 is reached, the lift remains in a held error state until an operator reset. A gateway connection is not part of that recovery path.

5. **Diagnostics are mirrored outside the Python implementation.**
   - `Movu-Mechelen/Run/ConfigValid` and `Movu-Mechelen/Run/ConfigErrors` expose configuration health.
   - Alarm, request, channel-health, sequence, status, and event tags are written for operational inspection.
   - Area event journals retain the newest 200 rows, with a dropped-event counter.

## When a support engineer is likely to need the gateway

### 1. Deployment and startup verification

Project startup validates all configuration, clears runtime state, establishes a new generation, and starts processing only after startup completes. Gateway access should be used after:

- a project import or Python change;
- a gateway restart;
- an Ignition/module upgrade; or
- timer enablement or thread-setting changes.

The source is generated for deployment and explicitly says not to edit it on the gateway. Support changes should therefore be made in the source workflow, imported, and then verified at the gateway.

### 2. Configuration or topology changes

The configured values of an existing site, channel, area, or position are read on each control tick, but the **names of folders are cached**. Adding or removing channels, areas, or position slots will not be fully discovered until `refresh_names()` runs again, normally at startup.

Adding a channel also requires a corresponding gateway worker timer. The current project contains one worker timer, `MovuWorker_Main`, so a new channel is not automatically serviced merely by adding its configuration folder.

These are low-frequency but gateway-dependent support events.

### 3. Gateway-specific diagnostics

Some of the most useful failure evidence exists only in the gateway logger:

- startup and timer exceptions;
- tag read/write failures;
- HTTP client construction;
- orphaned in-flight request recovery;
- wall-clock correction;
- exceptions isolated at a channel or area boundary.

The logger is `Movu-Mechelen`, and lines are capped at 1,000 characters. Per-area journals are bounded at 200 rows and queued events are capped at 500. For a persistent or intermittent fault, the gateway logs should be reviewed before restarting because a restart resets active state and can reduce the available forensic evidence.

### 4. Invalid configuration or complete stop

Invalid configuration is intentionally global-fail-closed for this project. When any validated problem exists, control returns after publishing the configuration result and the worker also stops. This makes the following tags the first support triage targets:

- `Movu-Mechelen/Run/ConfigValid`
- `Movu-Mechelen/Run/ConfigErrors`

If operational monitoring does not expose these tags and the journal, a support engineer will need gateway/Designer access to restore service.

## Support concerns

### High priority

- **Global stop on any configuration problem.** A single invalid setting stops the integration, rather than isolating only the affected channel or area.
- **Logger-only failures can otherwise look like silence.** Script wrappers suppress propagation and continue ticking, so a monitoring system should alert on the `Movu-Mechelen` logger, startup failure, timers not running, and `ConfigValid`.
- **State is reset on startup.** Active mission, leg, poll, alarm, and health state is rebuilt. An unnecessary project import or gateway restart can interrupt operations and should be treated as a controlled recovery step.
- **Topology changes require rediscovery and, for channels, code/resource changes.** This should be included in the operational runbook.

### Medium priority

- **Heavy gateway-scope polling.** Each 100 ms control tick reads configuration and runtime data, and each worker tick scans/browses its queue. Tag calls have 5-second timeouts, so resource contention or slow tag access can create gateway load and delayed timers.
- **Bounded observability.** The area journal is intentionally limited to 200 rows, the in-memory queue to 500 events, and log lines to 1,000 characters. Gateway log retention/forwarding is therefore important for incident investigation.
- **Repeated alarms are re-posted at most every 60 seconds.** Monitoring should use held alarm state and counters, not assume every underlying failure produces a separate log event.
- **In-memory state survives project saves until startup clears it.** The design includes generation and orphan recovery, but stale/shared-state behavior should be verified during real project saves and imports.

### Early-life concern

The Python source contains about 110 `ARCHITECT-REVIEW`, `UNVERIFIED`, or similar bench/proof annotations. Several are comments from the design process rather than known defects, but they show that parts of the implementation were still being validated on the 8.3.11 bench when the code was generated. During early production, support should expect more gateway inspection than the steady-state target until:

- the 100 ms timers have been observed at production tag and queue volume;
- project-save/restart and orphan-recovery behavior have been exercised;
- HTTPS, HTTP/2, and production network behavior have been validated if used;
- tag browse behavior and per-area journal writes have been verified in the production gateway;
- topology-change and deployment procedures have been rehearsed.

## Recommended support model

1. **First-line operations should not need direct gateway access.** Provide dashboards/alarms for `ConfigValid`, `ServiceHealthy`, `CommOK`, queue depth/age, worker last-run time, `WaitingForOperator`, alarm state, and journal entries.
2. **Application support should use the gateway for diagnosis, not routine resets.** Prefer an operator reset for a held sequence and avoid a project/gateway restart unless the evidence supports it.
3. **Gateway engineering should be involved for deployment, topology, startup, and persistent infrastructure faults.**
4. **Retain/forward the `Movu-Mechelen` logger.** The bounded tag journal is useful but is not sufficient for all failure classes.
5. **Measure actual incident and access rates during commissioning.** After several months, use gateway logs and tickets to replace the qualitative estimate with an operational baseline.

## Bottom line

For a correctly configured and stable installation, a support engineer should only occasionally need the gateway: primarily for planned changes and persistent faults. A 9056 validation limit, normal communication retry, or lift error is intended to be recovered through the PLC/HMI without gateway access. The highest risk of frequent early-life access comes from configuration/topology work, benchmark items not yet proven in production, and failures whose detailed evidence is only in the gateway logger.

---

Previous: [Chapter 13 — Deployment and rollback](DEPLOYMENT.md) · Next: [Appendix A — Glossary](GLOSSARY.md)
