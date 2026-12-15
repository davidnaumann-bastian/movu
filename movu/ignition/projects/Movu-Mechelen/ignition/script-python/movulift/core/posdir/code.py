"""
movulift.core.posdir: the direction sender of one area (position-state-changed) and the operator direction change.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 D2 (core returns actions), D12 (direction sender in scope, built last), section 3 (Pos config Side,
        DefaultDirection, DirChangeAllowed, Role); Set B how-to/routes/position-state-changed.md and Set A
        reference/routes/position-state-changed.md, reference/direction-change.md (pin 6bf2802). Port of the PLC build:
        MovuLift movugen.py posdir_routine (_030_PosDir) and posdirop_routine / pda_rungs (_035_PosDirOp,
        AOI_Movu_PosDirection Rev 1.1), working tree read 2026-12-12.
Used by: movulift.runtime.control (one call per area per control tick, after core.poll).
Tags read/written: none (pure logic). It returns actions; movulift.runtime.apply writes them.

WHAT IT DOES
One sender per area (request role "posdir", priority 1) sends one position-state-changed at a time, positions round-robin.
Kinds of send (Set A "When to call it"): sync (start, CommOK return, a disable bit change, a change of the service-side
`disabled`, a zone reset while MOV_SyncFault is set), restore (MOV_RestoreState becomes 2), request (a requester holds
MOV_SendReq with MOV_SendDirection). For one position a request goes before a restore, a restore before a sync.
The operator change (Set A direction-change.md section 6) runs for every position with DirChangeAllowed; it is a requester
of this sender through MOV_SendReq, exactly as the build's AOI is a requester of _030_PosDir.
It writes only MOV_* members of PosDir (and the MOV_To_CNV / MOV_To_AOR blocks), Pos/<k>/{CurrentDirection, TargetDirection,
OperatorDirection, SyncFault} and, on lift areas only, MOV_Disable. It NEVER writes Zone/<k>/MOV/ResetAck: it keeps its own
last-seen CNV.ResetSeq per position (Set A "Not written"; the position state step in core.poll is the one writer of the echo).

INPUT SHAPES (this module defines them; runtime.control builds them)
area_config (dict): Kind ("lift" or "nonlift"), Positions (list, index = slot k; each with Name, Enabled, DefaultDirection
    (0 none, 1 Inbound, 2 Outbound), DirChangeAllowed). A position takes part only when is_direction_position() is true.
inputs (dict): start_id (Movu/Run/StartId), comm_ok (the channel's CommOK), request (the area's "posdir" record: State as text
    Idle/Requested/InFlight/Backoff/Done/Error/Cancelled/RequesterFault, Req, Class, HttpStatus, Reply = the decoded JSON reply),
    positions (list, index k, one dict each): posdir (dict PosDir member -> value, POSDIR members of runtime.paths, None when
    not Good), reset_seq (Zone/<k>/CNV/ResetSeq or None), service_disabled (the `disabled` of the last used position-status
    200, None before the first), position_status (the status core.poll computes now, 1..4 or 0), poll_reply_ms (time of the
    last used position-status 200, 0 before the first).
Actions returned (DS-IGN-03 section 4, paths relative to Movu/<area>/): write, flush, submit, release, event.
"""

ROLE_POSDIR = "posdir"
ROUTE_POSITION_STATE_CHANGED = "position-state-changed"

# Kinds of send (build POSDIR_KIND, movugen.py :4807).
KIND_SYNC = 1
KIND_RESTORE = 2
KIND_REQUEST = 3

# MOV_SendResult coding (build POSDIR_RESULT, movugen.py :4808; UDT_Movu_PosDir.MOV_SendResult).
RESULT_ACKNOWLEDGED = 1
RESULT_HOLD = 2
RESULT_REFUSED = 3
RESULT_NOT_BUILT = 4

# Reply classes used here (core.codes.CLASS_ROWS): 1 = 2xx, 2 = 422 (the reason decides Hold for a request).
CLASS_OK = 1
CLASS_UNPROCESSABLE = 2

# Request record states (Movu_Request.State names; runtime.paths.STATE_NAMES).
REQUEST_IDLE = "Idle"
REQUEST_DONE = "Done"
FINISHED_REQUEST_STATES = ("Done", "Error", "Cancelled", "RequesterFault")

# Directions (UDT_Movu_PosDir: 1 Inbound, 2 Outbound; 0 = not configured).
DIRECTIONS = (1, 2)

# MOV_RestoreState: 1 armed (after an automatic change), 2 restore now (build posdir_routine :4979-5005).
RESTORE_ARMED = 1
RESTORE_NOW = 2
# Successful position-status replies with status Empty, after Occupied, that turn an armed restore into "restore now"
# (build POSDIR_EMPTY_POLLS = 2, movugen.py :4809; DS-22 restores after one: OPEN on the Set A card).
RESTORE_EMPTY_POLLS = 2
STATUS_EMPTY = 1
STATUS_OCCUPIED = 2

# Operator change timing defaults (DS-22 2.8 via build POSDIR_KEYS, movugen.py :2175; both UNVERIFIED, Set B :301). Used
# when the PosDir CFG_ member is 0 or unreadable (ARCHITECT-REVIEW: the bench memory tags start at 0).
DEFAULT_REPEAT_MS = 5000
DEFAULT_CNV_CLEAR_MS = 3000
# AOR handshake (build PDA_AOR_HOLD, PDA_AOR_RELEASE, movugen.py :9294): 99 counts only after 90 was seen.
AOR_STATUS_HOLD = 90
AOR_STATUS_RELEASE = 99

# Operator change steps (Set A direction-change.md section 6; build PDA_STEPS, movugen.py :9291) and MOV_StateText texts
# (build PDSTEP_*, movugen.py :587-590).
STEP_INITIALIZE = 0
STEP_IDLE = 10
STEP_REQUESTED = 20
STEP_HOLD = 30
STEP_DRAIN = 40
STEP_GROUP_WAIT = 50
STEP_FLIP = 60
STEP_DONE = 70
STEP_FAULT = 90
STEP_ABORT = 95
STEP_TEXT = {0: "Initialize", 10: "Idle", 20: "Requested", 30: "Hold (conveyor and AOR)",
             40: "Drain (service, conveyor, AOR)", 50: "Group wait", 60: "Flip", 70: "Done: clear HMI_Request",
             90: "Fault: Zone reset", 95: "Abort: restoring the original direction"}
CANCEL_STEPS = (20, 30, 40, 50)  # build pda_rungs cancel rung: HMI_Cancel in steps 20 to 50 leads to 95

# MOV_ErrorText texts (build CONSTANTS, movugen.py :577, :579, :583-586, :553).
TEXT_NOT_BUILT = "9058: position-state-changed not built (position name or direction)"
TEXT_SYNC_REFUSED = "9072: position-state-changed refused (400, 422 or not retried): position Faulted"
OPERATOR_TEXT = {
    "none": "",
    "target": "direction change refused: HMI_Target is not 1 Inbound or 2 Outbound",
    "notallowed": "direction change refused: the position may not change (CFG_DirChgAllowed)",
    "same": "direction change refused: the target equals the current direction",
    "busy": "9097: position busy: direction change, restore or request pending",
    "refused": "9096: direction change refused by the service (not 200, not 422 Hold)",
}
# Error codes (core.codes.ERROR_CODES) used as event codes.
CODE_DIRECTION_BUSY = 9097
CODE_OPERATOR_REFUSED = 9096

# PosDir members that must be readable (quality Good) before a position takes part in a run: a value that is not Good
# "should not be trusted" (Set B gate step 2, edge case "Machine tags of bad quality").
REQUIRED_MEMBERS = ("HMI_Disable", "CNV_Disable", "AOR_Disable", "MOV_SendReq", "MOV_SendDone", "MOV_SendDirection",
                    "MOV_RestoreState", "MOV_SyncFault", "MOV_CurrentDirection", "MOV_SetDirection", "MOV_TargetDirection",
                    "MOV_RequestActive")


# ---------------------------------------------------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------------------------------------------------
def is_direction_position(position_config):
    """
    Tell whether a configured position takes part in direction handling.

    Args:
        position_config (dict): one Positions entry (Enabled, DefaultDirection).
    Returns:
        bool: True when the position is enabled and has a default direction 1 or 2.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A position-state-changed "When to call it" row 3 (configured for direction handling: default direction, role,
            can change). ARCHITECT-REVIEW: Enabled false also leaves the position out (Set A does not say).
    """
    return bool(position_config.get("Enabled", False)) and position_config.get("DefaultDirection") in DIRECTIONS


def initial_posdir_state():
    """
    Give the sender state of one area before the first tick.

    Args: none.
    Returns:
        dict: started False, seen_start_id None, comm_prev None, inflight None, last_served -1, positions {} (slot -> dict).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D4 (nothing runtime survives a restart; a new StartId starts from scratch).
    """
    return {"started": False, "seen_start_id": None, "comm_prev": None, "inflight": None, "last_served": -1,
            "positions": {}}


def _initial_operator_state():
    """
    Give the operator change state of one position before the first run (step 0 is entered on the first run).

    Args: none.
    Returns:
        dict (plain values).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: build pda_rungs locals (MyReq, SendNow, SvcOK, CnvOK, Aor90, AorOK, Restoring, ResetSeen, TextIdx).
    """
    return {"step": STEP_INITIALIZE, "next": STEP_INITIALIZE, "entered": False, "my_request": False, "send_now": False,
            "service_ok": False, "conveyor_ok": False, "clear_since_ms": None, "aor_hold_seen": False, "aor_ok": False,
            "restoring": False, "fault_reset_seen": None, "text_key": "none", "text_written": "none",
            "request_ms": None, "repeat_from_ms": None, "elapsed_written": None}


def _initial_position_state():
    """
    Give the sender state of one position before its first readable run.

    Args: none.
    Returns:
        dict (plain values): pending sync, last values seen, own last-seen ResetSeq, armed reset, restore counters, mirror.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: build _030_PosDir tags (Pend, PrevHMI/CNV/AOR, RstSeen, RstArm, RsPrev, RsOcc, RsCnt, RsUs).
    """
    return {"initialised": False, "pending_sync": False, "previous_disables": None, "reset_seen": None,
            "reset_armed": False, "restore_previous": 0, "restore_occupied": False, "restore_empty_count": 0,
            "restore_reply_ms": 0, "disabled_seen": None, "mirror": {}, "operator": _initial_operator_state()}


def _copy(value):
    """
    Deep-copy a state value made of dicts, lists and plain values.

    Args:
        value (object): dict, list or plain value.
    Returns:
        object: a copy that shares nothing mutable with value.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core step functions never change their inputs (DS-IGN-03 D2).
    """
    if isinstance(value, dict):
        return dict((key, _copy(item)) for key, item in value.items())
    if isinstance(value, list):
        return [_copy(item) for item in value]
    return value


# ---------------------------------------------------------------------------------------------------------------------
# The step
# ---------------------------------------------------------------------------------------------------------------------
def step_posdir(posdir_state, inputs, area_config, now_ms):
    """
    Run one control tick of the area's direction sender and of its operator changes.

    Args:
        posdir_state (dict): state from the last tick (initial_posdir_state() on the first).
        inputs (dict): see the module docstring.
        area_config (dict): see the module docstring.
        now_ms (int): wall clock, epoch milliseconds.
    Returns:
        tuple (new_state, actions). Inputs are not modified.

    Side effects: none.  Tags written: none here; actions write <IN>/Pos[k]/PosDir/MOV_* (MOV_Disable on lift areas only),
        Pos/<k>/{CurrentDirection, TargetDirection, OperatorDirection, SyncFault}; submit/release on the posdir record.
    Errors: none raised for missing inputs (a position whose required members are unreadable sits out the run).
    Design: Set A reference algorithm (steps 1-8); Set B "Trigger and gating", "Handle each outcome"; build _030_PosDir and
            _035_PosDirOp. Order in one tick: start, CommOK return, finished send, triggers, operator changes, pick and send,
            mirror.
    """
    state = _copy(posdir_state) if posdir_state else initial_posdir_state()
    actions = []
    if not state["started"] or state["seen_start_id"] != inputs.get("start_id"):
        # Start or restart (stale trigger R): fresh state; every position is initialised at its first readable run.
        state = initial_posdir_state()
        state["started"] = True
        state["seen_start_id"] = inputs.get("start_id")
    contexts = _position_contexts(state, inputs, area_config)
    for context in contexts:
        if context["readable"] and not context["position"]["initialised"]:
            _initialise_position(context, actions)
    _note_comm_return(state, contexts, inputs)
    _handle_finished_send(state, contexts, inputs, now_ms, actions)
    for context in contexts:
        if context["readable"]:
            _collect_triggers(context, actions)
    for context in contexts:
        if context["readable"] and context["config"].get("DirChangeAllowed"):
            _step_operator_change(context, now_ms, actions)
    _pick_and_send(state, contexts, inputs, actions)
    for context in contexts:
        _mirror_position(context, actions)
    return state, actions


def _position_contexts(state, inputs, area_config):
    """
    Build one working context per direction position: its config, its kept state and an in-tick copy of its PosDir values.

    Args:
        state (dict): sender state (positions get an entry when missing).
        inputs (dict): step inputs.
        area_config (dict): Kind, Positions.
    Returns:
        list of dict {slot, config, position, values, readable, base, is_lift, reset_seq, service_disabled, position_status,
        poll_reply_ms}, by slot.

    Side effects: none outside state.  Tags written: none.
    Errors: none.
    Design: Set B gate step 2 (any value not Good closes the gate for that position this run); "values" is the read-back the
            writes are compared with, updated by every write so later parts of the tick see it (one tick = one PLC scan).
    """
    is_lift = area_config.get("Kind") == "lift"
    in_folder = "LiftIN" if is_lift else "NonLiftIN"
    input_positions = inputs.get("positions") or []
    contexts = []
    for slot, position_config in enumerate(area_config.get("Positions") or []):
        if not is_direction_position(position_config):
            continue
        position_input = input_positions[slot] if slot < len(input_positions) and input_positions[slot] else {}
        values = dict(position_input.get("posdir") or {})
        if slot not in state["positions"]:
            state["positions"][slot] = _initial_position_state()
        contexts.append({
            "slot": slot, "config": position_config, "position": state["positions"][slot], "values": values,
            "readable": all(values.get(member) is not None for member in REQUIRED_MEMBERS),
            "base": "{0}/Pos[{1}]/PosDir/".format(in_folder, slot), "is_lift": is_lift,
            "reset_seq": position_input.get("reset_seq"), "service_disabled": position_input.get("service_disabled"),
            "position_status": position_input.get("position_status") or 0,
            "poll_reply_ms": position_input.get("poll_reply_ms") or 0})
    return contexts


def _set(context, member, value, actions):
    """
    Append a write of one PosDir member when the value differs from the read-back, and remember the new value.

    Args:
        context (dict): position context ("values" updated).
        member (str): PosDir member, e.g. "MOV_SyncFault" or "MOV_To_CNV/Release".
        value (object): value to write.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: <IN>/Pos[k]/PosDir/<member> (as an action).
    Errors: none.
    Design: Set B "Every write": a write that was not Good is repeated at the next run; comparing with the read-back gives
            exactly that, and keeps a quiet tick free of writes.
    """
    if context["values"].get(member) != value:
        actions.append(("write", context["base"] + member, value))
        context["values"][member] = value


def _set_position(context, member, value, actions):
    """
    Append a write of one Pos/<k>/ member (Movu_PositionState) and record it in the mirror.

    Args:
        context (dict): position context.
        member (str): CurrentDirection, TargetDirection, OperatorDirection or SyncFault.
        value (object): value to write.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: Pos/<k>/<member> (as an action).
    Errors: none.
    Design: Set B Prerequisites (the sender is the one writer of both copies and writes them in the same call).
    """
    mirror = context["position"]["mirror"]
    if mirror.get(member) != value:
        actions.append(("write", "Pos/{0}/{1}".format(context["slot"], member), value))
        mirror[member] = value


def _initialise_position(context, actions):
    """
    First readable run of a position after a start: the build's first-scan block (S:FS) of _030_PosDir.

    Args:
        context (dict): position context.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.
    Tags written: PosDir/MOV_CurrentDirection and MOV_SetDirection (= DefaultDirection, not while MOV_RequestActive: Q2),
        MOV_AutoChanged false, MOV_RestoreState 0, MOV_SendDone false. MOV_SyncFault is kept (never written false at start).
    Errors: none.
    Design: build posdir_routine :4918-4944 (S:FS); Set B "Restart" row (read MOV_SyncFault back, never write it false at start);
            Set A edge case "Integration layer restarts" (every position syncs). ARCHITECT-REVIEW: as built, a start writes the
            default direction back over an operator's earlier flip; on a gateway every project save is such a start.
    """
    position = context["position"]
    values = context["values"]
    default_direction = context["config"].get("DefaultDirection")
    if not values.get("MOV_RequestActive"):
        _set(context, "MOV_CurrentDirection", default_direction, actions)
        _set(context, "MOV_SetDirection", default_direction, actions)
    _set(context, "MOV_AutoChanged", False, actions)
    _set(context, "MOV_RestoreState", 0, actions)
    _set(context, "MOV_SendDone", False, actions)
    position["reset_seen"] = context["reset_seq"]  # a restart is not a reset (build :4940)
    position["previous_disables"] = _disables(values)
    position["pending_sync"] = True
    position["initialised"] = True
    # The build keeps its AOI local Restoring over a restart; here it is rebuilt from the step left in MOV_State.
    # ARCHITECT-REVIEW (Set B OPEN, T-61): rebuild of an operator change after a gateway restart.
    position["operator"]["restoring"] = values.get("MOV_State") == STEP_ABORT


def _disables(values):
    """
    Give the three machine-side disable bits of a position as a tuple of bools.

    Args:
        values (dict): PosDir values.
    Returns:
        tuple (HMI_Disable, CNV_Disable, AOR_Disable).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A request table, field enabled.
    """
    return (bool(values.get("HMI_Disable")), bool(values.get("CNV_Disable")), bool(values.get("AOR_Disable")))


def _note_comm_return(state, contexts, inputs):
    """
    Mark every direction position for a sync when CommOK returns (false at the last run, true now).

    Args:
        state (dict): comm_prev updated.
        contexts (list): position contexts.
        inputs (dict): comm_ok.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: Set A "When to call it" (sync for all positions when CommOK returns); build posdir_routine :4945-4950.
    """
    comm_ok = bool(inputs.get("comm_ok"))
    if state["comm_prev"] is False and comm_ok:
        for context in contexts:
            context["position"]["pending_sync"] = True
    state["comm_prev"] = comm_ok


# ---------------------------------------------------------------------------------------------------------------------
# Triggers
# ---------------------------------------------------------------------------------------------------------------------
def _collect_triggers(context, actions):
    """
    Turn this run's values into pending work: disable change, service-side disabled, zone reset, restore, handshake.

    Args:
        context (dict): readable position context.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_Disable (lift only), MOV_RestoreState (1 -> 2),
        MOV_SendDone (dropped when MOV_SendReq is off).
    Errors: none.
    Design: Set B "Turn the triggers into pending work"; build posdir_routine :4951-5010.
    """
    position = context["position"]
    values = context["values"]
    disables = _disables(values)
    if disables != position["previous_disables"]:
        position["pending_sync"] = True
    position["previous_disables"] = disables
    _note_service_disabled(context, actions)
    reset_seq = context["reset_seq"]
    if reset_seq is not None:
        if position["reset_seen"] is None:
            position["reset_seen"] = reset_seq
        elif reset_seq != position["reset_seen"]:
            # The sender's own last-seen copy (never MOV/ResetAck): a zone reset re-sends only while the sync fault is set.
            position["reset_seen"] = reset_seq
            if values.get("MOV_SyncFault"):
                position["reset_armed"] = True
                position["pending_sync"] = True
    _step_restore_arm(context, actions)
    if not values.get("MOV_SendReq") and values.get("MOV_SendDone"):
        _set(context, "MOV_SendDone", False, actions)  # Set A: hold MOV_SendDone until the requester drops MOV_SendReq


def _note_service_disabled(context, actions):
    """
    Acknowledge a change of the service-side `disabled` flag: write MOV_Disable (lift slots only) and queue a sync.

    Args:
        context (dict): readable position context.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_Disable (lift areas only).
    Errors: none.
    Design: Set A "When to call it" (sync when the reply's disabled differs from MOV_Disable); Set B Prerequisites (MOV_Disable
            is written by the sender, lift slots only, as built _030_PosDir :4965-4969 and :5126-5128). A non-lift area has
            no MOV_Disable writer: the sender compares with its own last-seen value instead (ARCHITECT-REVIEW: Set A OPEN,
            non-lift positions).
    """
    service_disabled = context["service_disabled"]
    if service_disabled is None:
        return  # no used position-status 200 yet
    service_disabled = bool(service_disabled)
    position = context["position"]
    if context["is_lift"]:
        if service_disabled != bool(context["values"].get("MOV_Disable")):
            _set(context, "MOV_Disable", service_disabled, actions)
            position["pending_sync"] = True
        return
    previous = position["disabled_seen"]
    if (previous is None and service_disabled) or (previous is not None and previous != service_disabled):
        position["pending_sync"] = True
    position["disabled_seen"] = service_disabled


def _step_restore_arm(context, actions):
    """
    Restore arming: MOV_RestoreState 1 becomes 2 after Occupied and then two new position-status replies while Empty; a change
    to 2 queues the restore send.

    Args:
        context (dict): readable position context.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_RestoreState (2).
    Errors: none.
    Design: build posdir_routine :4979-5005 (RsOcc, RsCnt, RsUs, RsPrev); Set A open item "restore trigger" (DS-22 restores
            after one Empty, the build after two: the build is followed).
    """
    position = context["position"]
    restore_state = context["values"].get("MOV_RestoreState")
    if restore_state == RESTORE_ARMED:
        if context["position_status"] == STATUS_OCCUPIED:
            position["restore_occupied"] = True
            position["restore_empty_count"] = 0
        elif position["restore_occupied"] and context["position_status"] == STATUS_EMPTY:
            if context["poll_reply_ms"] != position["restore_reply_ms"]:
                position["restore_empty_count"] += 1  # a new used 200 while Empty is sent
        else:
            position["restore_empty_count"] = 0
        if position["restore_empty_count"] >= RESTORE_EMPTY_POLLS:
            _set(context, "MOV_RestoreState", RESTORE_NOW, actions)
            restore_state = RESTORE_NOW
    else:
        position["restore_occupied"] = False
        position["restore_empty_count"] = 0
    position["restore_reply_ms"] = context["poll_reply_ms"]
    if restore_state == RESTORE_NOW and position["restore_previous"] != RESTORE_NOW:
        position["pending_sync"] = True  # the build's Pend; the pick turns it into a restore while RestoreState is 2
    position["restore_previous"] = restore_state


# ---------------------------------------------------------------------------------------------------------------------
# The finished send and its write-back
# ---------------------------------------------------------------------------------------------------------------------
def _handle_finished_send(state, contexts, inputs, now_ms, actions):
    """
    Consume a finished send of the area's record: write back by kind, post position.state.sent on a 200, release the record.

    Args:
        state (dict): inflight, last_served updated.
        contexts (list): position contexts.
        inputs (dict): request record.
        now_ms (int): clock (unused today; kept for the signature of the other handlers).
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: see _write_request_result and _write_sync_result; the "release"
        action clears Req (D13) after the write-back.
    Errors: none.
    Design: Set B "Handle each outcome and write back" (table :155-161); a 5xx or no reply never reaches here (the worker keeps
            the record in Backoff). A record found Idle with Req off while a send is recorded was refused at submit: the work
            stays pending and is picked again.
    """
    request = inputs.get("request") or {}
    request_state = request.get("State")
    inflight = state["inflight"]
    if inflight is not None and request_state == REQUEST_IDLE and request.get("Req") is False:
        # The submit did not land (record busy): nothing was sent. A request is still pending through MOV_SendReq; a sync or
        # restore is queued again.
        if inflight["kind"] != KIND_REQUEST and inflight["slot"] in state["positions"]:
            state["positions"][inflight["slot"]]["pending_sync"] = True
        state["inflight"] = None
        return
    if request_state not in FINISHED_REQUEST_STATES:
        return
    context = None
    if inflight is not None:
        for candidate in contexts:
            if candidate["slot"] == inflight["slot"]:
                context = candidate
    if context is not None:
        succeeded = request_state == REQUEST_DONE and request.get("Class") == CLASS_OK
        http_status = request.get("HttpStatus") or 0
        if inflight["kind"] == KIND_REQUEST:
            _write_request_result(context, _request_result(request, succeeded), http_status, actions)
        else:
            _write_sync_result(context, inflight["kind"], succeeded, actions)
        if succeeded:
            actions.append(("event", "position.state.sent", http_status, "", context["slot"]))
        state["last_served"] = context["slot"]
    state["inflight"] = None
    actions.append(("release", ROLE_POSDIR))  # after the write-back (Set B: write by kind, then clear Req)


def _request_result(request, succeeded):
    """
    Give MOV_SendResult of a finished requested send: 1 acknowledged, 2 Hold, 3 refused.

    Args:
        request (dict): finished record (Class, Reply = decoded JSON).
        succeeded (bool): Done with class 1.
    Returns:
        int.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A reply table (422 Hold -> 2; 422 Fault, an unreadable 422 and any other non-200 -> 3); DISC:72 (the 422 reason
            is read only to tell Hold from the rest; the class stays 2); build posdir_routine :5101-5104, :5130-5140.
    """
    if succeeded:
        return RESULT_ACKNOWLEDGED
    if request.get("Class") == CLASS_UNPROCESSABLE and _is_hold(request.get("Reply")):
        return RESULT_HOLD
    return RESULT_REFUSED


def _is_hold(reply):
    """
    Tell whether a decoded 422 reply carries reason Hold.

    Args:
        reply (object): decoded JSON (a dict for the object form) or None.
    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core.replies.parse_unprocessable (object form for this route); core.routes.UNPROCESSABLE_REASON_CODE.
    """
    fields, error_code = movulift.core.replies.parse_unprocessable(reply, ROUTE_POSITION_STATE_CHANGED)
    return error_code == 0 and fields.get("Reason") == movulift.core.routes.UNPROCESSABLE_REASON_CODE["Hold"]


def _write_request_result(context, result, http_status, actions):
    """
    Write the result of a requested send: MOV_SendResult and MOV_SendHttpStatus, then MOV_SendDone (flag last).

    Args:
        context (dict): position context.
        result (int): RESULT_* value.
        http_status (int): HTTP status, 0 when none arrived.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_SendResult, MOV_SendHttpStatus, then MOV_SendDone.
    Errors: none.
    Design: Set A "Requested send"; Set B write order (each "then" a separate write group). The sender does not change the
            direction on a request: the requester acts on the result.
    """
    _set(context, "MOV_SendResult", result, actions)
    _set(context, "MOV_SendHttpStatus", http_status, actions)
    actions.append(("flush",))
    _set(context, "MOV_SendDone", True, actions)
    actions.append(("flush",))


def _write_sync_result(context, kind, succeeded, actions):
    """
    Write the result of a sync or restore send.

    Args:
        context (dict): position context (reset_armed updated).
        kind (int): KIND_SYNC or KIND_RESTORE.
        succeeded (bool): Done with class 1 (a 200).
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.
    Tags written: 200 with the reset armed: MOV_ErrorText "", then MOV_SyncFault false with Pos/<k>/SyncFault; a restore 200:
        MOV_CurrentDirection = MOV_SetDirection (and Pos/<k>/CurrentDirection), then MOV_AutoChanged false and MOV_RestoreState 0;
        anything else: the sync fault 9072.
    Errors: none.
    Design: Set B table :157-159 and :163 (a 200 of an ordinary sync does not clear a sync fault; a refusal disarms); build
            posdir_routine :5142-5160.
    """
    position = context["position"]
    if not succeeded:
        _raise_sync_fault(context, TEXT_SYNC_REFUSED, actions)
        return
    if position["reset_armed"]:
        _set(context, "MOV_ErrorText", "", actions)
        actions.append(("flush",))
        _set(context, "MOV_SyncFault", False, actions)
        _set_position(context, "SyncFault", False, actions)
        actions.append(("flush",))
        position["reset_armed"] = False
    if kind == KIND_RESTORE:
        restored_direction = context["values"].get("MOV_SetDirection")
        _set(context, "MOV_CurrentDirection", restored_direction, actions)
        _set_position(context, "CurrentDirection", restored_direction, actions)
        actions.append(("flush",))
        _set(context, "MOV_AutoChanged", False, actions)
        _set(context, "MOV_RestoreState", 0, actions)
        actions.append(("flush",))


def _raise_sync_fault(context, text, actions):
    """
    Set the sync fault of a position: the error text first, then MOV_SyncFault with its Pos/<k>/SyncFault copy; disarm.

    Args:
        context (dict): position context (reset_armed cleared).
        text (str): TEXT_SYNC_REFUSED (9072) or TEXT_NOT_BUILT (9058).
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_ErrorText, then MOV_SyncFault and Pos/<k>/SyncFault.
    Errors: none.
    Design: Set B :158-163 (the error text before the flag; only the next zone reset arms the re-send again).
    """
    _set(context, "MOV_ErrorText", text, actions)
    actions.append(("flush",))
    _set(context, "MOV_SyncFault", True, actions)
    _set_position(context, "SyncFault", True, actions)
    actions.append(("flush",))
    context["position"]["reset_armed"] = False


# ---------------------------------------------------------------------------------------------------------------------
# Pick and send
# ---------------------------------------------------------------------------------------------------------------------
def _pick_and_send(state, contexts, inputs, actions):
    """
    Pick the next position with work (round-robin after the last one served) and raise its send, or write "not built".

    Args:
        state (dict): inflight, last_served updated.
        contexts (list): position contexts.
        inputs (dict): comm_ok, request.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none on a send (the "submit" action fills the record); the
        "not built" results otherwise.
    Errors: none.
    Design: Set B gate (CommOK true, record Idle and Req false, nothing of this area in flight; pending work is kept while the
            gate is closed); Set A reference algorithm step 3 (request, then restore, then sync); build steps 10 and 20.
    """
    request = inputs.get("request") or {}
    if not inputs.get("comm_ok") or state["inflight"] is not None:
        return
    if request.get("State") != REQUEST_IDLE or request.get("Req") is not False:
        return
    candidates = [context for context in contexts if context["readable"] and _has_work(context)]
    if not candidates:
        return
    slot_count = max(context["slot"] for context in contexts) + 1
    chosen = min(candidates, key=lambda context: (context["slot"] - state["last_served"] - 1) % slot_count)
    state["last_served"] = chosen["slot"]
    kind, direction = _kind_and_direction(chosen)
    values = chosen["values"]
    enabled = not (values.get("HMI_Disable") or values.get("CNV_Disable") or values.get("AOR_Disable"))
    body_text, error_code = movulift.core.body.build_position_state_changed(chosen["config"].get("Name"), direction,
                                                                            enabled, "")
    if error_code:
        # Not built (9058): no call; the result is written at once (Set A reply table row "Not built").
        if kind == KIND_REQUEST:
            _write_request_result(chosen, RESULT_NOT_BUILT, 0, actions)
        else:
            _raise_sync_fault(chosen, TEXT_NOT_BUILT, actions)
        return
    state["inflight"] = {"slot": chosen["slot"], "kind": kind}
    actions.append(("submit", ROLE_POSDIR, ROUTE_POSITION_STATE_CHANGED, body_text, chosen["slot"]))


def _has_work(context):
    """
    Tell whether a position has a send waiting: a request (MOV_SendReq on, MOV_SendDone off) or a pending sync/restore.

    Args:
        context (dict): position context.
    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: build posdir_routine :5010 (ReqP) and :5031 (Pend OR ReqP).
    """
    values = context["values"]
    return bool(values.get("MOV_SendReq") and not values.get("MOV_SendDone")) or context["position"]["pending_sync"]


def _kind_and_direction(context):
    """
    Decide the kind of the send for a picked position and the direction it carries; clear the pending sync for a sync or restore.

    Args:
        context (dict): picked position context (pending_sync updated).
    Returns:
        tuple (kind, direction).

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: Set A kinds table (request: MOV_SendDirection; restore: MOV_SetDirection; sync: MOV_CurrentDirection, or the target
            while an operator change runs: proposal Q1, as built :5072-5074). A request leaves a pending sync pending; a change
            during the call sets it again (build :5042-5048).
    """
    values = context["values"]
    position = context["position"]
    if values.get("MOV_SendReq") and not values.get("MOV_SendDone"):
        return KIND_REQUEST, values.get("MOV_SendDirection")
    position["pending_sync"] = False
    if values.get("MOV_RestoreState") == RESTORE_NOW:
        return KIND_RESTORE, values.get("MOV_SetDirection")
    if values.get("MOV_RequestActive") and values.get("MOV_TargetDirection"):
        return KIND_SYNC, values.get("MOV_TargetDirection")
    return KIND_SYNC, values.get("MOV_CurrentDirection")


def _mirror_position(context, actions):
    """
    Mirror the direction record into Pos/<k>/ (CurrentDirection, TargetDirection, OperatorDirection, SyncFault), changes only.

    Args:
        context (dict): position context.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: Pos/<k>/{CurrentDirection, TargetDirection, OperatorDirection,
        SyncFault}. An unreadable value is not mirrored. After a start the copy is rebuilt from MOV_SyncFault (never written
        false at start unless MOV_SyncFault reads false).
    Errors: none.
    Design: Set B Prerequisites and "Restart" row; tag model Movu_PositionState :239.
    """
    values = context["values"]
    for member, source in (("CurrentDirection", "MOV_CurrentDirection"), ("TargetDirection", "MOV_TargetDirection"),
                           ("OperatorDirection", "MOV_SetDirection"), ("SyncFault", "MOV_SyncFault")):
        value = values.get(source)
        if value is None:
            continue
        _set_position(context, member, bool(value) if member == "SyncFault" else value, actions)


# ---------------------------------------------------------------------------------------------------------------------
# Operator direction change (AOI_Movu_PosDirection, one per position with DirChangeAllowed; no groups in the MVP)
# ---------------------------------------------------------------------------------------------------------------------
def _interval_passed(since_ms, interval_ms, now_ms):
    """
    Tell whether a wall-clock interval has passed, with the clock step guard.

    Args:
        since_ms (int or None): start of the interval; None = not running.
        interval_ms (int): length.
        now_ms (int): clock.
    Returns:
        bool: True when now - since >= interval, or when since lies more than interval in the future (a clock step back).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B edge case "Clock step (DP-21)" (an end time more than its interval in the future counts as passed).
    """
    if since_ms is None:
        return False
    return now_ms - since_ms >= interval_ms or since_ms - now_ms > interval_ms


def _timing(values):
    """
    Give the repeat interval and the conveyor clear time of a position in ms, with the defaults for 0 or unreadable.

    Args:
        values (dict): PosDir values (CFG_RepeatSec, CFG_CnvClearMs).
    Returns:
        tuple (repeat_ms, clear_ms).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A direction-change.md section 7 (repeat interval 5.0 s, conveyor clear time 3000 ms; UNVERIFIED).
            ARCHITECT-REVIEW: CFG_ members are written by the site configuration; 0 means "not written" here.
    """
    repeat_sec = values.get("CFG_RepeatSec")
    clear_ms = values.get("CFG_CnvClearMs")
    repeat_ms = int(round(float(repeat_sec) * 1000)) if repeat_sec else DEFAULT_REPEAT_MS
    clear_ms = int(clear_ms) if clear_ms else DEFAULT_CNV_CLEAR_MS
    return repeat_ms, clear_ms


def _step_operator_change(context, now_ms, actions):
    """
    Run one step of the operator direction change of a position (engine, step handler, cancel, outputs).

    Args:
        context (dict): readable position context with DirChangeAllowed.
        now_ms (int): clock.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.
    Tags written: PosDir/MOV_State, MOV_StateText, MOV_Registered, MOV_ElapsedSec, MOV_Wait_SVC/CNV/AOR, MOV_ErrorText (on a
        text change), and what the step handlers write (MOV_SendReq, MOV_SendDirection, MOV_TargetDirection, MOV_RequestActive,
        MOV_Ack, MOV_Fault, MOV_CurrentDirection, MOV_SetDirection, MOV_To_CNV/*, MOV_To_AOR/Direction).
    Errors: none.
    Design: Set A direction-change.md section 6; build pda_rungs (engine: the next step is applied at the next run; a step
            outside the table restarts at 0; cancel in 20-50 wins over the step exits). Groups (DS-22 2.4) are not built:
            DS-IGN-03 has no group key (ARCHITECT-REVIEW).
    """
    operator = context["position"]["operator"]
    if operator["next"] is not None:
        operator["step"] = operator["next"]
        operator["next"] = None
        operator["entered"] = True
        operator["my_request"] = False  # build: an older request still in MOV_SendReq is not this step's
    if operator["step"] not in STEP_TEXT:
        operator["next"] = STEP_INITIALIZE
        return
    values = context["values"]
    _set(context, "MOV_State", operator["step"], actions)
    _set(context, "MOV_StateText", STEP_TEXT[operator["step"]], actions)
    _set(context, "MOV_Registered", True, actions)
    _operator_handler(operator["step"])(context, now_ms, actions)
    if operator["step"] in CANCEL_STEPS and values.get("HMI_Cancel"):
        operator["next"] = STEP_ABORT  # any cancel in steps 20 to 50 (build cancel rung, after the step rungs)
    _operator_outputs(context, now_ms, actions)
    operator["entered"] = False


def _operator_handler(step):
    """
    Give the handler function of an operator change step.

    Args:
        step (int): a step of STEP_TEXT.
    Returns:
        function (context, now_ms, actions).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: one function per step, as the steps of Set A direction-change.md section 6.
    """
    handlers = {STEP_INITIALIZE: _op_initialize, STEP_IDLE: _op_idle, STEP_REQUESTED: _op_requested, STEP_HOLD: _op_hold,
                STEP_DRAIN: _op_drain, STEP_GROUP_WAIT: _op_group_wait, STEP_FLIP: _op_flip, STEP_DONE: _op_done,
                STEP_FAULT: _op_fault, STEP_ABORT: _op_abort}
    return handlers[step]


def _operator_outputs(context, now_ms, actions):
    """
    Write the operator change outputs every run: wait flags, elapsed seconds, and the result text on a change.

    Args:
        context (dict): position context.
        now_ms (int): clock.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_Wait_SVC, MOV_Wait_CNV, MOV_Wait_AOR, MOV_ElapsedSec
        (whole seconds while MOV_RequestActive), MOV_ErrorText (only when the text changes: build _035_PosDirOp PUBLISH).
    Errors: none.
    Design: build pda_rungs WAIT and ELAPSED rungs; posdirop_routine :5282-5290. ARCHITECT-REVIEW: MOV_ErrorText has two
            writers as built (this text and the sync fault text of the sender); the text here is written only on a change.
    """
    operator = context["position"]["operator"]
    values = context["values"]
    step = operator["step"]
    sending = step in (STEP_DRAIN, STEP_ABORT)
    _set(context, "MOV_Wait_SVC", sending and not operator["service_ok"], actions)
    _set(context, "MOV_Wait_CNV", step == STEP_DRAIN and bool(values.get("CFG_Require_CNV")) and not operator["conveyor_ok"],
         actions)
    _set(context, "MOV_Wait_AOR", sending and bool(values.get("CFG_Require_AOR")) and not operator["aor_ok"], actions)
    if values.get("MOV_RequestActive") and operator["request_ms"] is not None:
        elapsed_sec = float(max(0, now_ms - operator["request_ms"]) // 1000)
        if elapsed_sec != operator["elapsed_written"]:
            actions.append(("write", context["base"] + "MOV_ElapsedSec", elapsed_sec))
            operator["elapsed_written"] = elapsed_sec
    if operator["text_key"] != operator["text_written"]:
        operator["text_written"] = operator["text_key"]
        actions.append(("write", context["base"] + "MOV_ErrorText", OPERATOR_TEXT[operator["text_key"]]))
        context["values"]["MOV_ErrorText"] = OPERATOR_TEXT[operator["text_key"]]


def _op_initialize(context, now_ms, actions):
    """
    Step 0 Initialize: drop a request left from before the start; resume a running change, or go to Idle / Done.

    Args:
        context (dict): position context.
        now_ms (int): clock.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_SendReq (false).
    Errors: none.
    Design: Set A step 0 (resume by re-sending the target); build pda_rungs step 0 (a fault resumes at 90, an abort at 95, a
            change at 40; HMI_Request still on without a change: 70).
    """
    operator = context["position"]["operator"]
    values = context["values"]
    _set(context, "MOV_SendReq", False, actions)
    operator["service_ok"] = False
    if values.get("MOV_RequestActive"):
        if operator["request_ms"] is None:
            operator["request_ms"] = now_ms  # MOV_RequestTime is not a tag (TALUS type): elapsed restarts at a resume
        if values.get("MOV_Fault"):
            operator["next"] = STEP_FAULT
        else:
            operator["send_now"] = True
            operator["next"] = STEP_ABORT if operator["restoring"] else STEP_DRAIN
    elif values.get("HMI_Request"):
        operator["next"] = STEP_DONE
    else:
        operator["next"] = STEP_IDLE


def _op_idle(context, now_ms, actions):
    """
    Step 10 Idle: keep the AOR direction at the current direction; an operator request goes to 20.

    Args:
        context (dict): position context.
        now_ms (int): clock (unused).
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_To_AOR/Direction (when CFG_Require_AOR).
    Errors: none.
    Design: build pda_rungs step 10 (group fan-out not built).
    """
    values = context["values"]
    if values.get("CFG_Require_AOR"):
        _set(context, "MOV_To_AOR/Direction", values.get("MOV_CurrentDirection"), actions)
    if values.get("HMI_Request"):
        context["position"]["operator"]["next"] = STEP_REQUESTED


def _op_requested(context, now_ms, actions):
    """
    Step 20 Requested: refuse with a text (target invalid, not allowed, same direction, busy 9097) or accept the target.

    Args:
        context (dict): position context.
        now_ms (int): clock (request time).
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: on accept PosDir/MOV_TargetDirection, MOV_RequestActive (true),
        MOV_Ack (false), MOV_Fault (false).
    Errors: none.
    Design: Set A step 20 (9097 when a change, restore or request is pending); build pda_rungs step 20. A cancel in step 20 is
            handled by the cancel rule (nothing here runs while HMI_Cancel is on).
    """
    operator = context["position"]["operator"]
    values = context["values"]
    if values.get("HMI_Cancel"):
        return
    target = values.get("HMI_Target")
    refusal = None
    if target not in DIRECTIONS:
        refusal = "target"
    elif not context["config"].get("DirChangeAllowed"):
        refusal = "notallowed"
    elif target == values.get("MOV_CurrentDirection"):
        refusal = "same"
    elif values.get("MOV_RestoreState") or values.get("MOV_SendReq"):
        refusal = "busy"
    if refusal is not None:
        operator["text_key"] = refusal
        operator["next"] = STEP_DONE
        if refusal == "busy":
            actions.append(("event", "dir.change.failed", CODE_DIRECTION_BUSY, OPERATOR_TEXT["busy"], context["slot"]))
        return
    _set(context, "MOV_TargetDirection", target, actions)
    _set(context, "MOV_RequestActive", True, actions)
    _set(context, "MOV_Ack", False, actions)
    _set(context, "MOV_Fault", False, actions)
    operator["request_ms"] = now_ms
    operator["elapsed_written"] = None
    operator["text_key"] = "none"
    operator["next"] = STEP_HOLD
    actions.append(("event", "dir.change.requested", target, "", context["slot"]))


def _op_hold(context, now_ms, actions):
    """
    Step 30 Hold: clear the results; ask the conveyor to hold with the target; AOR direction = target; go to Drain.

    Args:
        context (dict): position context.
        now_ms (int): clock (unused).
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_To_CNV/RequestActive (true), Release (false),
        TargetDirection; MOV_To_AOR/Direction (when CFG_Require_AOR).
    Errors: none.
    Design: Set A step 30; build pda_rungs step 30.
    """
    operator = context["position"]["operator"]
    values = context["values"]
    for flag in ("service_ok", "conveyor_ok", "aor_hold_seen", "aor_ok", "restoring"):
        operator[flag] = False
    operator["clear_since_ms"] = None
    operator["send_now"] = True
    target = values.get("MOV_TargetDirection")
    _set(context, "MOV_To_CNV/RequestActive", True, actions)
    _set(context, "MOV_To_CNV/Release", False, actions)
    _set(context, "MOV_To_CNV/TargetDirection", target, actions)
    if values.get("CFG_Require_AOR"):
        _set(context, "MOV_To_AOR/Direction", target, actions)
    operator["next"] = STEP_DRAIN


def _op_send_and_read(context, direction, now_ms, actions):
    """
    Steps 40 and 95: send the direction through the sender's request handshake (at once, then every CFG_RepeatSec until a 200),
    read the result, drop MOV_SendReq; track the AOR 90/99 handshake.

    Args:
        context (dict): position context.
        direction (int): the target (step 40) or the original direction (step 95).
        now_ms (int): clock.
        actions (list): appended.
    Returns:
        int or None: MOV_SendResult of this step's own request read this run, else None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_SendDirection, MOV_SendReq.
    Errors: none.
    Design: Set A step 40 (422 Hold keeps waiting, no timeout); build pda_rungs send, SERVICE 200, HANDSHAKE, REPEAT, AOR rungs.
    """
    operator = context["position"]["operator"]
    values = context["values"]
    repeat_ms, _clear_ms = _timing(values)
    result = None
    if (not operator["service_ok"] and not values.get("MOV_SendReq") and not values.get("MOV_SendDone")
            and (operator["send_now"] or _interval_passed(operator["repeat_from_ms"], repeat_ms, now_ms))):
        _set(context, "MOV_SendDirection", direction, actions)
        actions.append(("flush",))  # data first: the direction before the request flag
        _set(context, "MOV_SendReq", True, actions)
        operator["my_request"] = True
        operator["send_now"] = False
    if values.get("MOV_SendReq") and values.get("MOV_SendDone"):
        if operator["my_request"]:
            result = values.get("MOV_SendResult")
            if result == RESULT_ACKNOWLEDGED:
                operator["service_ok"] = True
        _set(context, "MOV_SendReq", False, actions)  # the result is read; the sender then drops MOV_SendDone
        operator["my_request"] = False
    if not operator["service_ok"] and not values.get("MOV_SendReq") and not operator["send_now"]:
        if operator["repeat_from_ms"] is None:
            operator["repeat_from_ms"] = now_ms  # the repeat interval runs from the end of the last answer
    else:
        operator["repeat_from_ms"] = None
    if values.get("CFG_Require_AOR"):
        aor_status = values.get("AOR_To_MOV/Status")
        if aor_status == AOR_STATUS_HOLD:
            operator["aor_hold_seen"] = True
        if operator["aor_hold_seen"] and aor_status == AOR_STATUS_RELEASE:
            operator["aor_ok"] = True  # 99 counts only after 90 (user ruling)
    return result


def _op_drain(context, now_ms, actions):
    """
    Step 40 Drain: service 200, conveyor clear held for CFG_CnvClearMs, AOR 90 then 99 (each only when required); any answer
    other than 200 and 422 Hold is the fault 9096.

    Args:
        context (dict): position context.
        now_ms (int): clock.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_Fault (true on 9096) and those of _op_send_and_read.
    Errors: none.
    Design: Set A step 40 (no timeout); clear timing user ruling 2026-12-11 (the integration layer holds the main clear timer:
            CNV_To_MOV.Clear is accepted only after it has been on for CFG_CnvClearMs, only when CFG_Require_CNV); build pda_rungs.
    """
    operator = context["position"]["operator"]
    values = context["values"]
    result = _op_send_and_read(context, values.get("MOV_TargetDirection"), now_ms, actions)
    if result == RESULT_ACKNOWLEDGED:
        actions.append(("event", "dir.change.service.done", values.get("MOV_TargetDirection"), "", context["slot"]))
    elif result is not None and result >= RESULT_REFUSED:
        operator["text_key"] = "refused"
        _set(context, "MOV_Fault", True, actions)
        operator["next"] = STEP_FAULT
        actions.append(("event", "dir.change.failed", CODE_OPERATOR_REFUSED, OPERATOR_TEXT["refused"], context["slot"]))
        return
    _repeat_ms, clear_ms = _timing(values)
    if values.get("CFG_Require_CNV") and not operator["conveyor_ok"]:
        if values.get("CNV_To_MOV/Clear"):
            if operator["clear_since_ms"] is None:
                operator["clear_since_ms"] = now_ms
            if _interval_passed(operator["clear_since_ms"], clear_ms, now_ms):
                operator["conveyor_ok"] = True
        else:
            operator["clear_since_ms"] = None  # the clear must be on without a break for the whole time
    conveyor_done = operator["conveyor_ok"] or not values.get("CFG_Require_CNV")
    aor_done = operator["aor_ok"] or not values.get("CFG_Require_AOR")
    if operator["service_ok"] and conveyor_done and aor_done:
        operator["next"] = STEP_GROUP_WAIT
        actions.append(("event", "dir.change.acked", values.get("MOV_TargetDirection"), "", context["slot"]))


def _op_group_wait(context, now_ms, actions):
    """
    Step 50 Group wait: alone (no groups in the MVP), go on to the flip.

    Args:
        context (dict): position context.
        now_ms (int): clock (unused).
        actions (list): unused.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: Set A step 50; ARCHITECT-REVIEW (no group key in DS-IGN-03 section 3).
    """
    context["position"]["operator"]["next"] = STEP_FLIP


def _op_flip(context, now_ms, actions):
    """
    Step 60 Flip: current and operator direction = target; release the conveyor; end the request; acknowledge.

    Args:
        context (dict): position context.
        now_ms (int): clock (unused).
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_CurrentDirection, MOV_SetDirection, MOV_To_CNV/
        TargetDirection, then MOV_To_CNV/RequestActive (false), Release (true), MOV_RequestActive (false), MOV_TargetDirection (0),
        MOV_Ack (true).
    Errors: none.
    Design: Set A step 60; build pda_rungs step 60 (data first, then the flags).
    """
    target = context["values"].get("MOV_TargetDirection")
    _set(context, "MOV_CurrentDirection", target, actions)
    _set(context, "MOV_SetDirection", target, actions)
    _set(context, "MOV_To_CNV/TargetDirection", target, actions)
    actions.append(("flush",))
    _set(context, "MOV_To_CNV/RequestActive", False, actions)
    _set(context, "MOV_To_CNV/Release", True, actions)
    _set(context, "MOV_RequestActive", False, actions)
    _set(context, "MOV_TargetDirection", 0, actions)
    _set(context, "MOV_Ack", True, actions)
    actions.append(("flush",))
    context["position"]["operator"]["next"] = STEP_DONE


def _op_done(context, now_ms, actions):
    """
    Step 70 Done: hold MOV_Ack (or the refusal text) until the HMI clears HMI_Request, then Idle.

    Args:
        context (dict): position context.
        now_ms (int): clock (unused).
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: PosDir/MOV_Ack (false).
    Errors: none.
    Design: Set A step 70; build pda_rungs step 70.
    """
    if not context["values"].get("HMI_Request"):
        _set(context, "MOV_Ack", False, actions)
        context["position"]["operator"]["next"] = STEP_IDLE


def _op_fault(context, now_ms, actions):
    """
    Step 90 Fault: wait for the zone reset (CNV.ResetSeq changed since the step was entered), then Abort / restore.

    Args:
        context (dict): position context.
        now_ms (int): clock (unused).
        actions (list): unused.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none (never MOV/ResetAck).
    Errors: none.
    Design: Set A step 90 and section 4 (resets come from the zone; no HMI reset); build pda_rungs step 90.
    """
    operator = context["position"]["operator"]
    reset_seq = context["reset_seq"]
    if operator["entered"] or operator["fault_reset_seen"] is None:
        operator["fault_reset_seen"] = reset_seq  # the count at entry: a restart is not a reset
        return
    if reset_seq is not None and reset_seq != operator["fault_reset_seen"]:
        operator["fault_reset_seen"] = reset_seq
        operator["next"] = STEP_ABORT


def _op_abort(context, now_ms, actions):
    """
    Step 95 Abort / restore: send the original direction until 200 (and AOR 90 then 99 when required), release the conveyor,
    end the request, then Done.

    Args:
        context (dict): position context.
        now_ms (int): clock.
        actions (list): appended.
    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: on entry PosDir/MOV_TargetDirection (= current), MOV_To_AOR/
        Direction; at the end MOV_To_CNV/TargetDirection, RequestActive (false), Release (true), MOV_RequestActive (false),
        MOV_Fault (false), MOV_TargetDirection (0).
    Errors: none.
    Design: Set A step 95; build pda_rungs step 95 (the text stays; 70 waits for HMI_Request off).
    """
    operator = context["position"]["operator"]
    values = context["values"]
    current = values.get("MOV_CurrentDirection")
    if operator["entered"]:
        for flag in ("service_ok", "aor_hold_seen", "aor_ok"):
            operator[flag] = False
        operator["send_now"] = True
        operator["restoring"] = True
        _set(context, "MOV_TargetDirection", current, actions)
        if values.get("CFG_Require_AOR"):
            _set(context, "MOV_To_AOR/Direction", current, actions)
    _op_send_and_read(context, current, now_ms, actions)
    if operator["service_ok"] and (operator["aor_ok"] or not values.get("CFG_Require_AOR")):
        _set(context, "MOV_To_CNV/TargetDirection", current, actions)
        actions.append(("flush",))
        _set(context, "MOV_To_CNV/RequestActive", False, actions)
        _set(context, "MOV_To_CNV/Release", True, actions)
        _set(context, "MOV_RequestActive", False, actions)
        _set(context, "MOV_Fault", False, actions)
        _set(context, "MOV_TargetDirection", 0, actions)
        actions.append(("flush",))
        operator["restoring"] = False
        operator["next"] = STEP_DONE
