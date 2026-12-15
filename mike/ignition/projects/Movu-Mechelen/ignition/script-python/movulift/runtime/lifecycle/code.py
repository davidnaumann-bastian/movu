"""
movulift.runtime.lifecycle: gateway Startup and Shutdown script bodies.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 D3 (Startup and Shutdown scripts), D4 (a start marks every position stale: new StartId), section 3 (Movu/Run);
        Set B how-to/manage-configuration.md and reference/configuration-resources.md :106 (validate at start-up),
        how-to/classify-replies-from-a-table.md step 1 (coverage check at start-up), how-to/alarms-with-flood-control.md step 7
        (a restart starts with every hold clear), how-to/build-the-request-queue-and-worker.md :142 (reload guard by generation).
Used by: gateway event scripts Startup -> on_startup(), Shutdown -> on_shutdown(); runtime.worker and runtime.control
        (running_generation).
Tags written (one writer): Movu/Run/{StartId, Generation, ConfigValid, ConfigErrors}, Movu/<area>/Alarms/*/{Active, Code, LastPostTime},
        Movu/<area>/Status/*, Movu/<area>/Leg/{Pickup,Deliver}/*, Movu/<area>/Mission/* (reset to initial values at Startup only;
        during a run the legs write Leg/* and Mission/*).
Idempotent: a project import runs Startup twice; each run just takes a new generation (S0 spike note).
Generation coding (ARCHITECT-REVIEW; WO_MVP_INTEGRATE item 4, one rule for worker and control):
    - Movu/Run/Generation (tag, for humans and for the next start) is a positive number while a generation runs; on_shutdown writes
      its negative, so the next start still counts up from the same number.
    - getGlobals key movulift.generation (runtime.paths.GLOBAL_GENERATION) holds the running generation. on_startup removes it first
      and sets it only when Startup has finished, so the worker and control timers wait while Startup runs.
    - getGlobals key movulift.stopping (GLOBAL_STOPPING) is set to the generation by on_shutdown; a run of that generation returns.
    - running_generation() is the one test both timers use. A JVM restart empties the globals: nothing runs until Startup ran.
"""

HELD_ALARM_NAMES = ("HbBuild", "HbReply422", "HealthBuild")  # DS-IGN-03 section 3
CONTROL_STORE_NAME = "control"  # runtime.control's shared store (step states): emptied at every start (a restart is trigger R)


def running_generation():
    """
    Return the generation the timers may run for, or None while Startup runs, after Shutdown, or after a JVM restart.

    Args: none.
    Returns:
        int or None: getGlobals movulift.generation, unless it is missing or movulift.stopping equals it.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B build-the-request-queue-and-worker.md :142-145 (reload guard: return at once when the generation is missing
            or stopping); WO_MVP_INTEGRATE item 4 (worker and control use the same keys and the same rule).
    """
    globals_dict = movulift.io.tagio.get_globals()
    generation = globals_dict.get(movulift.runtime.paths.GLOBAL_GENERATION)
    if generation is None or globals_dict.get(movulift.runtime.paths.GLOBAL_STOPPING) == generation:
        return None
    return generation


def _next_generation():
    """
    Read Movu/Run/Generation and return the number for the new generation (absolute value + 1; 1 when unreadable).

    Args: none.
    Returns:
        int.

    Side effects: one tag read.  Tags written: none.
    Errors: none.
    Design: see the generation coding in the module doc.
    """
    value, is_good = movulift.io.tagio.read_values([movulift.runtime.paths.run_member("Generation")])[0]
    if is_good and type(value).__name__ in ("int", "long"):
        return abs(value) + 1
    return 1


def _reset_area_state(area_name, area_config):
    """
    Return the writes that put one area's held alarms, heartbeat state, legs and mission back to their start values.

    Args:
        area_name (str): area folder name.
        area_config (dict): merged area config.
    Returns:
        list of (tag path, value).

    Side effects: none.  Tags written: none here (the caller writes).
    Errors: none.
    Design: Set B alarms step 7 (holds clear after a restart); DS-IGN-03 D4 (legs start at step 0 rules, the mission is free).
            Counts are kept.
    """
    paths = movulift.runtime.paths
    pairs = []
    for alarm_name in HELD_ALARM_NAMES:
        pairs.extend([(paths.alarm(area_name, alarm_name, "Active"), False), (paths.alarm(area_name, alarm_name, "Code"), 0),
                      (paths.alarm(area_name, alarm_name, "LastPostTime"), 0)])
    if area_config["Kind"] == "lift":
        for key, value in sorted(movulift.core.status.initial_status_state().items()):
            pairs.append((paths.status(area_name, key), value))
        # Only the members that are tags (LEG_STATE_FIELDS); the arming flags of core.legs live in the control store.
        for leg_kind in ("pickup", "deliver"):
            for key, value in movulift.core.steps.LEG_STATE_FIELDS:
                pairs.append((paths.leg(area_name, leg_kind, key), value))
        # STATUS not-done 3: the mission record starts free (Owner "") so a leg never resumes a mission of the last run.
        for key, value in movulift.core.steps.MISSION_FIELDS:
            pairs.append((paths.mission(area_name, key), value))
    return pairs


def on_startup():
    """
    Gateway Startup: validate the configuration, start a new generation and StartId, reset held alarms and area state.

    Args: none.
    Returns:
        bool: True when the configuration is valid (channels may run).

    Side effects: browse and tag reads and writes; journal post when invalid; empties the control store; removes, then sets the
    globals key movulift.generation (timers wait while it is missing).
    Tags written: see the module doc.
    Errors: none raised for bad configuration (it is reported and control stays stopped).
    Design: DS-IGN-03 section 2 runtime.lifecycle; Set B configuration-resources.md :106 and classify step 1 (a failed table check
            stops the channel and posts config.alarm); generation coding in the module doc.
    """
    paths = movulift.runtime.paths
    globals_dict = movulift.io.tagio.get_globals()
    globals_dict.pop(paths.GLOBAL_GENERATION, None)  # worker and control wait until this start has finished
    globals_dict.pop(paths.GLOBAL_STOPPING, None)
    now_ms = movulift.io.clock.now_ms()
    # Drop leg, poll, load-moved, heartbeat, health and toggle state of the previous run (a restart is trigger R, D4).
    movulift.io.tagio.shared_store(paths.global_store_key(CONTROL_STORE_NAME)).clear()
    movulift.runtime.control.refresh_names()
    config = movulift.runtime.control.read_config()
    problems = list(movulift.core.config.validate_config(config))
    problems.extend("classify table: " + text for text in movulift.core.classify.check_coverage())
    generation = _next_generation()
    if not problems:
        movulift.runtime.journal.set_levels(config)  # log-level gate from the first event on (WO_MVP_FIX2 item 2)
    movulift.io.tagio.write_values([(paths.run_member("StartId"), now_ms), (paths.run_member("Generation"), generation)])
    movulift.runtime.control.publish_config_result(problems, now_ms, True)
    pairs = []
    for area_name in sorted(config["Area"].keys()):
        if config["Area"][area_name]["Enabled"] is True and not problems:
            pairs.extend(_reset_area_state(area_name, config["Area"][area_name]))
    if pairs:
        movulift.io.tagio.write_values(pairs)
    globals_dict[paths.GLOBAL_GENERATION] = generation  # the timers may run now
    movulift.io.log.log("info", "startup: generation {0}, config {1}".format(generation, "valid" if not problems else "INVALID"))
    return not problems


def on_shutdown():
    """
    Gateway Shutdown: mark the running generation as stopping so worker and control runs of this generation return.

    Args: none.
    Returns:
        None.

    Side effects: one tag read and one write; sets the globals key movulift.stopping.  Tags written: Movu/Run/Generation (negated).
    Errors: none.
    Design: Set B build-the-request-queue-and-worker.md :142-145 (Shutdown marks the generation stopping); module doc.
    """
    paths = movulift.runtime.paths
    globals_dict = movulift.io.tagio.get_globals()
    if globals_dict.get(paths.GLOBAL_GENERATION) is not None:
        globals_dict[paths.GLOBAL_STOPPING] = globals_dict[paths.GLOBAL_GENERATION]
    value, is_good = movulift.io.tagio.read_values([paths.run_member("Generation")])[0]
    if is_good and type(value).__name__ in ("int", "long") and value > 0:
        movulift.io.tagio.write_values([(paths.run_member("Generation"), -value)])
    movulift.io.log.log("info", "shutdown: generation marked stopping")
