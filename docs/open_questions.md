> **Breadcrumbs:** [Knowledge base](README.md) / Open questions

# Open questions

Questions found in the generated Movu-Mechelen project. These are decisions or validations that the current code leaves open; ordinary `unknown` HTTP/status values are not included.

## Priority questions

1. **What should happen to the heartbeat 422 hold after an orphaned/no-response class-8 call?**
   - `outcome_clears_reply_422_hold()` explicitly says class 8 must not clear the hold, but it is not called anywhere.
   - The active status flow clears the hold for any finished `Done` or `Error` record that is not a 422, which includes a class-8 orphan handled by the worker.
   - Decide the required rule and either use the helper or remove/change it.
   - Evidence: `ignition/script-python/movulift/core/alarms/code.py:86`, `core/status/code.py:212`, `runtime/worker/code.py:528`.

2. **Who creates `HoldFailing`, and for what scope should it apply?**
   - The worker honours `HoldFailing`, but this build never writes it.
   - The stated reason is that a single poll record per area cannot inspect all position entries.
   - Confirm whether this behavior is intentionally deferred, should be driven by the poll requester, or should be removed from the active model.
   - Evidence: `ignition/script-python/movulift/runtime/worker/code.py:413`, `runtime/paths/code.py:55`.

3. **Should the deferred direction/position functionality be part of the release?**
   - The mission module leaves out error 9098, error 9094, the pickup target check, and destination checks 9125/9127 because of conflicting or incomplete rulings.
   - Confirm the MVP acceptance boundary and the intended behavior for each omitted check.
   - Evidence: `ignition/script-python/movulift/core/mission/code.py:17`.

4. **What is the required behavior for short `LoadMoved_Decline` pulses?**
   - Decline is detected by polling rather than an edge script, so a pulse shorter than a timer tick can be missed.
   - Decide whether the PLC must latch/hold the pulse or whether the Ignition implementation needs a different event mechanism.
   - Evidence: `ignition/script-python/movulift/core/loadmoved/code.py:148`.

5. **Are multi-tag writes expected to be atomic?**
   - Several protocol state transitions are published through multi-path `writeBlocking`, but the code notes that all-or-nothing behavior is not established in the fact base.
   - Confirm partial-write expectations and the recovery policy when only some tag writes succeed.
   - Evidence: `ignition/script-python/movulift/io/tagio/code.py:54`.

## Timing and bench validation

6. **What final tag read/write timeout values should be used?**
   - Both are currently 5,000 ms as initial bench values rather than requirements.
   - Validate these against normal gateway load and the timer/lease recovery windows.
   - Evidence: `ignition/script-python/movulift/io/tagio/code.py:13`.

7. **Is the 5,000 ms lease margin sufficient?**
   - The worker treats a lease as abandoned after `CallWatchdogMs + 5,000 ms`, with no supported design value.
   - Confirm the strict bound for pre-call and post-call tag publication under worst-case latency.
   - Evidence: `ignition/script-python/movulift/runtime/worker/code.py:22`.

8. **Is 1,000 ms the correct cancellation acknowledgement wait?**
   - A leg keeps a cancelled record for up to 1,000 ms to give the worker time to observe `Cancel`.
   - Confirm this assumption for overloaded timers and slow tag writes.
   - Evidence: `ignition/script-python/movulift/core/steps/code.py:96`.

9. **Are the direction-change repeat and conveyor-clear defaults correct?**
   - Defaults are 5,000 ms and 3,000 ms, sourced from unverified build/configuration notes.
   - `0` currently means "use the fallback" for unreadable or not-yet-configured memory tags.
   - Evidence: `ignition/script-python/movulift/core/posdir/code.py:71`, `core/posdir/code.py:847`.

10. **Should an automatic direction restore arm after one empty poll or after two?**
    - The implementation uses two empty position-status replies.
    - The comment says the Set A card remains open and describes restoration after one.
    - Evidence: `ignition/script-python/movulift/core/posdir/code.py:64`.

## Ignition/runtime facts to prove

11. **Does `system.tag.browse()` reliably return the expected direct-child names in the target gateway?**
    - Dynamic channel and request discovery depends on `browse()` and the returned `name` field.
    - The code explicitly requires a bench proof.
    - Evidence: `ignition/script-python/movulift/io/tagio/code.py:116`, `runtime/worker/code.py:250`.

12. **Is `system.dataset.toDataSet()` available and compatible with the journal data in the target gateway/Jython runtime?**
    - Journal dataset construction is marked unverified.
    - Evidence: `ignition/script-python/movulift/io/tagio/code.py:186`.

13. **Is alphabetical folder order an acceptable channel configuration order?**
    - Retry offsets use the sorted folder names because no explicit channel index exists.
    - Confirm that changing/adding a folder is acceptable as a way to change retry staggering.
    - Evidence: `ignition/script-python/movulift/runtime/worker/code.py:190`.

14. **Is the current restart behavior for operator direction changes acceptable?**
    - Restart initializes direction state from `MOV_State` and can write the configured default direction over an earlier operator flip.
    - Rebuilding an in-progress operator change after restart is marked open.
    - Evidence: `ignition/script-python/movulift/core/posdir/code.py:340`, `core/posdir/code.py:370`.

## Data model and interface decisions

15. **Should the selected configuration defaults and ranges be ratified?**
    - The chosen defaults include enabled channels/areas, `HasZone=False`, and several sanity-bounded timing/range values where the design gave no value.
    - Evidence: `ignition/script-python/movulift/core/config/code.py:42`, `core/config/code.py:107`.

16. **Are the numeric request-state and channel-state encodings now part of the external contract?**
    - `Idle..RequesterFault` are encoded as 0..7 by this build.
    - `LastServedP1..P5` use record-name text rather than the integer-per-priority form described elsewhere.
    - Evidence: `ignition/script-python/movulift/runtime/paths/code.py:50`, `runtime/paths/code.py:65`, `runtime/paths/code.py:79`.

17. **Should `RequestedAt` and the additional leg/mission trace members be added to the formal tag/UDT design?**
    - `RequestedAt` is needed for queue age.
    - Additional leg state and mission fields are currently required to retain state and trace information but were not in the original member list.
    - Evidence: `ignition/script-python/movulift/runtime/paths/code.py:50`, `core/steps/code.py:121`, `core/steps/code.py:165`.

18. **Should hidden operator-edge state be visible in tags?**
    - `ResumeArmed` and `AbortArmed` are retained in runtime memory but omitted from the leg UDT.
    - Confirm whether operators/support need to inspect these values after a restart or held-input situation.
    - Evidence: `ignition/script-python/movulift/core/steps/code.py:156`.

19. **Are the added request/action-model extensions approved?**
    - The implementation adds `submit_next`, channel-level application, and a public event helper beyond the original section-4 action model.
    - Evidence: `ignition/script-python/movulift/runtime/apply/code.py:29`.

20. **Should the event catalog severities and identifiers be formalized?**
    - Reset/manual events 9-11 have no source severity and are assigned Info.
    - A grant-hold event uses catalog kind 16 while the order appears to say 17.
    - Evidence: `ignition/script-python/movulift/core/codes/code.py:182`, `runtime/worker/code.py:806`.

21. **Are the unimplemented channel health metrics required?**
    - `UtilPct`, `SecondsInError`, and per-endpoint counters are not built in wave 1.
    - Confirm whether they are intentionally excluded or required before production acceptance.
    - Evidence: `ignition/script-python/movulift/runtime/paths/code.py:79`.

22. **What is the canonical wire contract for optional/converted fields?**
    - An empty checkpoint failure message omits the `message` key, though the referenced sketch showed an empty string.
    - `build_position_state_changed()` accepts either numeric direction codes or direction words, although the design does not choose one.
    - Confirm service compatibility and make the canonical caller contract explicit.
    - Evidence: `ignition/script-python/movulift/core/body/code.py:229`, `core/body/code.py:367`.

23. **Is strict destination rejection intended where it differs from the PLC build?**
    - Destination slots are matched by full configured name rather than decoded level/number.
    - A non-lift destination kind is rejected with 9122 although the PLC build previously decoded and passed it.
    - Evidence: `ignition/script-python/movulift/core/mission/code.py:241`.

24. **How should non-lift positions track service-side `disabled` changes?**
    - Lift positions write/read `MOV_Disable`; non-lift positions instead compare against sender memory.
    - The non-lift design is marked open, so the persistence/restart semantics need confirmation.
    - Evidence: `ignition/script-python/movulift/core/posdir/code.py:455`.

25. **Are direction groups in scope?**
    - Direction-change step handling is implemented without a group key; the design notes that `DS-IGN-03` provides none.
    - Confirm whether independent per-position operation is sufficient or group synchronization must be added.
    - Evidence: `ignition/script-python/movulift/core/posdir/code.py:870`, `core/posdir/code.py:1198`.

26. **Should configuration alarms encode the number of problems as the event code and only the first problem as text?**
    - This is the current local convention, but it is flagged as an architecture choice.
    - Confirm how operators should correlate a multi-error configuration event with the full `ConfigErrors` text.
    - Evidence: `ignition/script-python/movulift/runtime/control/code.py:171`.

27. **Should orphaned non-poll requests be resent automatically, while orphaned polls become class-8 failures?**
    - The current policy assumes the checkpoint may be idempotent and retries with the same body, while polls are ended as no-response.
    - Confirm this policy for every checkpoint route and any service without idempotency protection.
    - Evidence: `ignition/script-python/movulift/runtime/worker/code.py:515`.

28. **Is generation rollover/reset behavior acceptable?**
    - The running generation tag is made positive during a run and negative at shutdown; the next start uses its absolute value plus one. An unreadable value resets to 1.
    - Confirm that wrap/diagnostic behavior and cross-project namespace behavior are accepted for operation.
    - Evidence: `ignition/script-python/movulift/runtime/lifecycle/code.py:15`.

---

Previous: [Support concerns](support_concerns.md) · Home: [Knowledge base](README.md)
