"""
movulift.core.status: the lift heartbeat (lift-status-update) and the channel health poll as pure step functions.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu.
Design: DS-IGN-03 D2 (core returns actions), D9 (health is channel-level, heartbeat is per lift area), section 4 (action model);
        MovuLift sequences.json routine _500_SQ_Status (steps 0-50); Set B how-to/publish-health.md steps 1-3, how-to/alarms-with-flood-control.md.
Used by: movulift.runtime.control (one call per area per tick for step_status, one per channel per tick for step_health).
Tags read/written: none (pure logic). The state dicts are kept by the runtime in Movu/<area>/Status (heartbeat) and in a shared
    store (health); the inputs are plain dicts built by the runtime.

Input dict shape (both functions):
    inputs["IN"]       dict of the area's LiftIN members: LiftStatus (int), EStopPulled (bool), AlarmActive (bool)   [step_status only]
    inputs["requests"] dict role -> request record result: {"State": name, "Class": int, "HttpStatus": int, "Code": int, "Reply": text}
                       State is the Set B name: Idle, Requested, InFlight, Backoff, Done, Error, Cancelled, RequesterFault.
                       step_status reads requests["status"]; step_health reads requests["health"].
Action shapes returned are the DS-IGN-03 section 4 tuples. step_health returns only ("submit", ...) and ("release", ...) because
the health record belongs to the channel, not to an area: runtime.control applies them to the channel record, and writes the
ServiceHealthy value found in the returned state to every area OUT of the channel (D9).
"""

# Request record State names (Set B tag-and-data-model.md, Movu_Request State; the runtime converts numbers to these names).
STATE_IDLE = "Idle"
STATE_REQUESTED = "Requested"
STATE_IN_FLIGHT = "InFlight"
STATE_BACKOFF = "Backoff"
STATE_DONE = "Done"
STATE_ERROR = "Error"
STATE_CANCELLED = "Cancelled"
STATE_REQUESTER_FAULT = "RequesterFault"
FINISHED_STATES = (STATE_DONE, STATE_ERROR, STATE_CANCELLED, STATE_REQUESTER_FAULT)

# Reply class numbers (Set B how-to/classify-replies-from-a-table.md rows OK2XX = 1, HTTP422 = 2).
CLASS_SUCCESS = 1
CLASS_UNPROCESSABLE = 2

# Phases of the requester side of one record (this module's own bookkeeping; Set A steps 10/20/30 and 10/40/50).
PHASE_IDLE = "idle"
PHASE_WAITING = "waiting"
PHASE_RELEASING = "releasing"

# Route keys as named in movulift.core.routes.ROUTES (CORE-B). ARCHITECT-REVIEW: keys taken from WO_MVP_BUILD_WAVE1 (CORE-B route list).
ROUTE_KEY_STATUS = "lift-status-update"
ROUTE_KEY_HEALTH = "health"

# Request roles (DS-IGN-03 section 3).
ROLE_STATUS = "status"
ROLE_HEALTH = "health"

# Held alarm names under Movu/<area>/Alarms (DS-IGN-03 section 3).
ALARM_HEARTBEAT_BUILD = "HbBuild"
ALARM_HEARTBEAT_REPLY_422 = "HbReply422"

# Error code for a heartbeat whose lift status is not 1, 2 or 3 (Set B how-to/alarms-with-flood-control.md :46, test T-48).
HEARTBEAT_STATUS_ERROR_CODE = 9043

NO_POSITION = -1  # Set B: "no position" in a request record (tag-and-data-model.md, PositionIdx)


def initial_status_state():
    """
    Return the starting state of one area's heartbeat (what Set A step 0 "Init" leaves).

    Args: none.
    Returns:
        dict: Phase, NextHeartbeatMs, HbCount, HbFailCount, HbConsecFails, HbBuildHeld, HbReply422Held.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: MovuLift sequences.json _500_SQ_Status step 0 (counters to 0, holds cleared); DS-IGN-03 D4 (restart starts clean).
    """
    return {
        "Phase": PHASE_IDLE,
        "NextHeartbeatMs": 0,  # 0 = a heartbeat is due as soon as the record is free
        "HbCount": 0,
        "HbFailCount": 0,
        "HbConsecFails": 0,
        "HbBuildHeld": False,
        "HbReply422Held": False,
    }


def initial_health_state():
    """
    Return the starting state of one channel's health poll.

    Args: none.
    Returns:
        dict: Phase, NextHealthMs, HealthCount, HealthFailCount, ServiceHealthy (None until a health call has ended).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: MovuLift sequences.json _500_SQ_Status step 0; DS-IGN-03 D9.
    """
    return {
        "Phase": PHASE_IDLE,
        "NextHealthMs": 0,
        "HealthCount": 0,
        "HealthFailCount": 0,
        "ServiceHealthy": None,
    }


def _with_defaults(state, defaults):
    """
    Return a new dict holding every default key, overridden by the value in state.

    Args:
        state (dict or None): state read from the runtime (may be empty or miss keys).
        defaults (dict): initial state.
    Returns:
        dict (new object).
    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D4 (memory tags can be empty after a restart).
    """
    merged = dict(defaults)
    if isinstance(state, dict):
        for key, value in state.items():
            if key in defaults:
                merged[key] = value
    return merged


def _record_for(inputs, role):
    """
    Return the request record result for a role, or an Idle placeholder when the runtime gave none.

    Args:
        inputs (dict): step inputs.
        role (str): request role.
    Returns:
        dict with at least State, Class, HttpStatus, Code.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 4 (inputs carry request results by role).
    """
    records = inputs.get("requests") if isinstance(inputs, dict) else None
    record = records.get(role) if isinstance(records, dict) else None
    if not isinstance(record, dict):
        return {"State": STATE_IDLE, "Class": 0, "HttpStatus": 0, "Code": 0}
    return record


def _interval_ms(area_or_channel_config, key):
    """
    Read an interval setting, never below 1 ms (the PLC clamps a smaller value to 1).

    Args:
        area_or_channel_config (dict): config section.
        key (str): setting name, for example HeartbeatInterval.
    Returns:
        int.

    Side effects: none.  Tags written: none.
    Errors: none (a missing key reads as 1 so the caller is never blocked; config validation catches it at start-up).
    Design: MovuLift sequences.json _500_SQ_Status always-rungs 0 and 1 (LT interval 1 -> PRE 1).
    """
    value = area_or_channel_config.get(key, 1)
    return value if value >= 1 else 1


def _release_if_needed(state, record, actions):
    """
    Handle the Releasing phase and stale finished records: ask the worker to free the record until it reads Idle.

    Args:
        state (dict): working copy of the state; Phase may change to idle.
        record (dict): request record result.
        actions (list): appended to.
    Returns:
        bool: True when this tick has been used up by the release logic (caller returns).

    Side effects: changes state and actions.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D13 (requester releases a finished record by writing Req false; the worker then sets State Idle).
    """
    if state["Phase"] == PHASE_RELEASING:
        if record.get("State") == STATE_IDLE:
            state["Phase"] = PHASE_IDLE
        elif record.get("State") in FINISHED_STATES:
            actions.append(("release", ROLE_STATUS))  # repeated until the worker has seen it (the write may have been lost)
        return True
    return False


def _finish_heartbeat(state, record, area_config, actions):
    """
    Process one finished heartbeat call: count it, hold or clear the 422 alarm, release the record.

    Args:
        state (dict): working copy of the heartbeat state (counters, holds, Phase).
        record (dict): the finished record result (State Done/Error/Cancelled/RequesterFault, Class, HttpStatus).
        area_config (dict): area config (unused today; kept so every step function has the same shape).
        actions (list): appended to.
    Returns:
        None.

    Side effects: changes state and actions.  Tags written: none (the runtime writes the state and applies the actions).
    Errors: none.
    Design: _500_SQ_Status step 30: success resets HbConsecFails; Error adds to HbFailCount and HbConsecFails; class 422 holds a
            config.alarm (code = HTTP status) and any other completed class clears the hold; a failed heartbeat is only a
            Warning for the channel (worker side, Set B severity rule 2).
    """
    failed = record.get("State") != STATE_DONE
    state["HbCount"] += 1
    if failed:
        state["HbFailCount"] += 1
        state["HbConsecFails"] += 1
    else:
        state["HbConsecFails"] = 0
    if record.get("State") == STATE_ERROR and record.get("Class") == CLASS_UNPROCESSABLE:
        # Held-alarm rule: every failure is sent so the Count keeps counting; the 60 s re-post is decided by core.alarms.
        actions.append(("alarm", ALARM_HEARTBEAT_REPLY_422, "fail", record.get("HttpStatus", 0)))
        state["HbReply422Held"] = True
    elif record.get("State") in (STATE_DONE, STATE_ERROR) and state["HbReply422Held"]:
        # Any completed call that is not a 422 clears the hold (a 5xx never ends a call here: it stays in backoff).
        actions.append(("alarm", ALARM_HEARTBEAT_REPLY_422, "ok", 0))
        state["HbReply422Held"] = False
    actions.append(("release", ROLE_STATUS))
    state["Phase"] = PHASE_RELEASING


def _try_submit_heartbeat(state, inputs, area_config, now_ms, actions):
    """
    Start one heartbeat: build the body and submit it, or count a build failure and hold the build alarm.

    Args:
        state (dict): working copy of the heartbeat state.
        inputs (dict): step inputs; inputs["IN"] holds LiftStatus, EStopPulled, AlarmActive.
        area_config (dict): area config (LiftId, HeartbeatInterval).
        now_ms (int): wall clock, epoch milliseconds.
        actions (list): appended to.
    Returns:
        None.

    Side effects: changes state and actions.  Tags written: none.
    Errors: none.
    Design: _500_SQ_Status step 20: the interval timer is reset at the trigger; a failed build adds to HbFailCount and
            HbConsecFails (not HbCount), posts config.alarm held (flood rule, code = the build error); an OK build clears the hold.
            Lift status 0 (or any value outside 1..3) is unbuildable: code 9043, no call (WO STATUS; Set B alarms T-48).
    """
    state["NextHeartbeatMs"] = now_ms + _interval_ms(area_config, "HeartbeatInterval")
    members = inputs.get("IN", {})
    lift_status = members.get("LiftStatus")
    status_text = movulift.core.routes.STATUS_TEXT.get(lift_status) if lift_status is not None else None
    if status_text is None:
        body_text, error_code = "", HEARTBEAT_STATUS_ERROR_CODE
    else:
        body_text, error_code = movulift.core.body.build_lift_status_update(
            area_config.get("LiftId", ""), status_text, bool(members.get("EStopPulled")), bool(members.get("AlarmActive")), "")
    if error_code != 0:
        state["HbFailCount"] += 1
        state["HbConsecFails"] += 1
        actions.append(("alarm", ALARM_HEARTBEAT_BUILD, "fail", error_code))
        state["HbBuildHeld"] = True
        return
    if state["HbBuildHeld"]:
        actions.append(("alarm", ALARM_HEARTBEAT_BUILD, "ok", 0))
        state["HbBuildHeld"] = False
    actions.append(("submit", ROLE_STATUS, ROUTE_KEY_STATUS, body_text, NO_POSITION))
    state["Phase"] = PHASE_WAITING


def step_status(status_state, inputs, area_config, now_ms):
    """
    Advance one lift area's heartbeat by one tick.

    Args:
        status_state (dict): heartbeat state (see initial_status_state); missing keys take their initial value.
        inputs (dict): {"IN": {LiftStatus, EStopPulled, AlarmActive}, "requests": {"status": record result}}.
        area_config (dict): merged area config: LiftId, HeartbeatInterval (ms).
        now_ms (int): wall clock, epoch milliseconds.
    Returns:
        tuple (new_state dict, actions list): actions are ("submit", ...), ("release", "status"), ("alarm", name, "fail"|"ok", code).

    Side effects: none.  Tags written: none (the runtime writes the state to Movu/<area>/Status).
    Errors: none.
    Design: DS-IGN-03 section 2 core.status; _500_SQ_Status steps 10-30; Set B publish-health.md (heartbeat via role status).
    """
    state = _with_defaults(status_state, initial_status_state())
    record = _record_for(inputs, ROLE_STATUS)
    actions = []
    record_state = record.get("State")
    if _release_if_needed(state, record, actions):
        return state, actions
    if state["Phase"] == PHASE_WAITING:
        if record_state in (STATE_DONE, STATE_ERROR, STATE_CANCELLED, STATE_REQUESTER_FAULT):
            _finish_heartbeat(state, record, area_config, actions)
        elif record_state == STATE_IDLE:
            state["Phase"] = PHASE_IDLE  # the record was reset under us (worker restart): start again
        return state, actions
    # Phase idle.
    if record_state in FINISHED_STATES:
        actions.append(("release", ROLE_STATUS))  # a finished record left over from before a restart
        state["Phase"] = PHASE_RELEASING
    elif record_state == STATE_IDLE and now_ms >= state["NextHeartbeatMs"]:
        _try_submit_heartbeat(state, inputs, area_config, now_ms, actions)
    return state, actions


def step_health(health_state, inputs, channel_config, now_ms):
    """
    Advance one channel's health poll by one tick (GET health every HealthInterval through the channel health record).

    Args:
        health_state (dict): health state (see initial_health_state); missing keys take their initial value.
        inputs (dict): {"requests": {"health": record result}}.
        channel_config (dict): merged channel config: HealthInterval (ms).
        now_ms (int): wall clock, epoch milliseconds.
    Returns:
        tuple (new_state dict, actions list): actions are ("submit", "health", "health", "", -1) and ("release", "health").
        new_state["ServiceHealthy"] is True after a 2xx, False after any other completed ending, unchanged (None or the last
        value) while a call is in backoff or has not been made (the runtime writes it to every area OUT of the channel).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D9; _500_SQ_Status steps 40-50 and Set B publish-health.md step 1: 2xx = healthy, other completed ending =
            not healthy, 5xx or no reply never ends the call (it backs off, the value keeps its last state, only CommOK drops).
            GET health has no body, so no build failure can occur (no HealthBuild alarm from here).
    """
    state = _with_defaults(health_state, initial_health_state())
    record = _record_for(inputs, ROLE_HEALTH)
    actions = []
    record_state = record.get("State")
    if state["Phase"] == PHASE_RELEASING:
        if record_state == STATE_IDLE:
            state["Phase"] = PHASE_IDLE
        elif record_state in FINISHED_STATES:
            actions.append(("release", ROLE_HEALTH))
        return state, actions
    if state["Phase"] == PHASE_WAITING:
        if record_state in (STATE_DONE, STATE_ERROR):
            state["HealthCount"] += 1
            if record_state == STATE_DONE and record.get("Class") == CLASS_SUCCESS:
                state["ServiceHealthy"] = True
            else:
                state["HealthFailCount"] += 1
                state["ServiceHealthy"] = False
            actions.append(("release", ROLE_HEALTH))
            state["Phase"] = PHASE_RELEASING
        elif record_state in (STATE_CANCELLED, STATE_REQUESTER_FAULT):
            actions.append(("release", ROLE_HEALTH))  # not a completed call: the value is left as it was
            state["Phase"] = PHASE_RELEASING
        elif record_state == STATE_IDLE:
            state["Phase"] = PHASE_IDLE
        return state, actions
    if record_state in FINISHED_STATES:
        actions.append(("release", ROLE_HEALTH))
        state["Phase"] = PHASE_RELEASING
    elif record_state == STATE_IDLE and now_ms >= state["NextHealthMs"]:
        state["NextHealthMs"] = now_ms + _interval_ms(channel_config, "HealthInterval")
        actions.append(("submit", ROLE_HEALTH, ROUTE_KEY_HEALTH, "", NO_POSITION))
        state["Phase"] = PHASE_WAITING
    return state, actions
