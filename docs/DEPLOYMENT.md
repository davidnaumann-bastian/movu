> **Breadcrumbs:** [Book home](README.md) / Part III — Prove and operate it

# Chapter 13 — Deployment and rollback

## Deployment principle

Treat a deployment as a controlled replacement of generated Ignition/configuration artifacts, not as an ad hoc Designer edit.

## Before deployment

1. identify the canonical source and generator revision;
2. review the generated diff;
3. validate Compose and changed JSON resources;
4. back up the gateway/project/tag configuration;
5. capture active generation, queues, alarms, and known missions;
6. choose a window in which resetting retained state is acceptable;
7. verify rollback artifacts and credentials are available.

## Import and configuration

1. Stop or isolate the active operating path as required by site procedure.
2. Import the generated project/resource package.
3. Restore or apply the intended channel/site/area/position values.
4. Verify placeholder values do not remain:
   - channel `Host`;
   - channel `Port`;
   - required lift IDs and position names.
5. Verify each enabled channel has a worker timer.
6. Allow Startup to complete.

## Smoke test

Confirm:

- `ConfigValid=true`;
- `ConfigErrors` is empty;
- a positive new generation/start ID exists;
- both control and required worker timers are enabled;
- `WorkerLastRunMs` advances;
- channel health and service health match expectations;
- no project startup exception appears;
- a safe health/poll route completes;
- the PLC/operator interface receives the expected communication outputs.

Continue with the affected scenarios from [Chapter 11](SCENARIOS.md).

## Backup and evidence

Retain:

- deployed artifact/version;
- project/config resource backup;
- configuration export or reviewed values;
- gateway and project versions;
- deployment operator and time;
- before/after generation values;
- smoke-test and scenario results;
- logger excerpts for any warnings.

## Rollback

Roll back when:

- the configuration cannot become valid;
- timers fail or generation never advances;
- requests repeatedly fault outside the accepted policy;
- machine ownership or state transitions are unsafe;
- the new version cannot communicate with the intended service.

Rollback procedure:

1. stop further operating triggers if safety permits;
2. preserve request, channel, journal, and logger evidence;
3. restore the previous tested project/configuration backup;
4. do not restore an arbitrary live state snapshot into a different code revision;
5. allow Startup to establish a fresh generation and reset state;
6. repeat the smoke tests;
7. reconcile interrupted missions/requests through the documented operator/process recovery.

## Controlled restart warning

A gateway or project restart:

- clears control and journal state;
- establishes a new generation;
- resets active mission, leg, poll, alarm, and health state;
- leaves orphan resolution to startup/worker policy;
- can reduce forensic evidence.

Do not use restart as the first response to an incident.

---

Previous: [Chapter 12 — Troubleshooting](TROUBLESHOOTING.md) · Next: [Chapter 14 — Support concerns](support_concerns.md)
