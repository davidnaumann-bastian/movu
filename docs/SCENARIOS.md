> **Breadcrumbs:** [Book home](README.md) / Part III — Prove and operate it

# Chapter 11 — End-to-end scenarios

This chapter is a practical trace template. Each scenario should be exercised in the gateway and retained as deployment evidence.

## Scenario A — Healthy startup

1. project startup runs lifecycle initialization;
2. folder names are browsed and configuration is validated;
3. a positive generation and new start ID are written;
4. control and worker timers begin;
5. `ConfigValid=true`;
6. `WorkerLastRunMs` advances;
7. no startup or timer exception appears in the logger.

Evidence: generation, start ID, config tags, timer timestamps, logger.

## Scenario B — Successful pickup grant

1. PLC grant conditions become valid;
2. pickup leg submits `lift-pickup`;
3. the worker selects the record and writes `InFlight`;
4. the service returns a mission;
5. the record becomes `Done`;
6. control parses the mission and claims ownership;
7. the leg advances to validation/movement.

Evidence: pickup request record, body and reply, leg phase, mission owner/ID, event journal.

## Scenario C — Retryable service failure

1. a non-poll request is selected;
2. Mockoon or the service returns 5xx, or the call times out;
3. worker class is 5 or 8;
4. request enters `Backoff`;
5. `NotBefore` is calculated and channel severity changes;
6. a later tick retries the same prepared body;
7. a success clears failing state.

Evidence: attempts, state, class, `NotBefore`, channel severity, duration, journal.

## Scenario D — Position poll and stale gate

1. occupied/empty scheduler decides a poll is due;
2. control submits `position-status`;
3. worker completes it;
4. poll consumes and normalizes the reply;
5. position state, barcode, stale gate, and output tags update;
6. the next position is scheduled.

Include a bad-quality input and an overdue/empty reply scenario. Polls are not retried.

## Scenario E — Operator direction change

1. operator request becomes visible;
2. interlocks and required conveyor/AOR state are evaluated;
3. the position-direction machine reaches send;
4. `position-state-changed` is submitted at priority 1;
5. result is mirrored into send/result/output tags;
6. restore, hold, fault, cancel, and completion paths are visible.

Evidence: PosDir input/output members, request record, operator state, event journal.

## Scenario F — Cancellation

1. identify a requester with active work;
2. core raises `Cancel`;
3. worker resolves an eligible cancellation without starting or completing another HTTP call;
4. record becomes `Cancelled`;
5. requester consumes and releases it;
6. stale cancellation does not consume a newer sequence.

## Scenario G — Project restart with orphan

1. record an active or in-flight request;
2. restart/import the project in a controlled environment;
3. startup establishes a new generation and clears retained control state;
4. confirm old in-flight work is resolved under the orphan policy;
5. confirm non-poll and poll behavior match the documented policy.

Current behavior for an orphaned poll differs from an orphaned non-poll checkpoint; review [Open questions](open_questions.md) before accepting it as the permanent policy.

## Scenario H — Invalid configuration

1. make one setting invalid;
2. wait for a control tick;
3. `ConfigValid=false` and `ConfigErrors` identifies the problem;
4. active control and worker processing stop;
5. correct the value;
6. confirm the normal path resumes without a topology restart when names did not change.

## Scenario evidence template

For every run record:

- code/configuration revision;
- site/channel/area/position;
- starting generation and start ID;
- trigger and expected result;
- actual request record transitions;
- final tags and event rows;
- gateway logger excerpt;
- elapsed time and pass/fail;
- open behavior question, if any.

---

Previous: [Chapter 10 — Testing and validation](TESTING.md) · Next: [Chapter 12 — Troubleshooting](TROUBLESHOOTING.md)
