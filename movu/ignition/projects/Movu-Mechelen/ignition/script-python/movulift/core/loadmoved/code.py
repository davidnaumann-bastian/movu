"""
movulift.core.loadmoved: the lift-load-moved requester of one lift area (prompt, send gate, result handshake).

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 D3 (levels re-read every tick, no tag change scripts), D13 (requester writes call fields and Req;
the worker writes results); Set B how-to/routes/lift-load-moved.md (pin 6bf2802); port of the PLC build's
_040_LoadMoved (movugen.py loadmoved_routine). Write order and texts are the build's (user ruling 2026-12-11).
Used by: movulift.runtime.control (one call per lift area per control tick).
Tags read/written: none (pure logic). It returns actions; movulift.runtime.apply writes them.

INPUT SHAPES (this module defines them; runtime.control must build them; see 03-Design-History/WO_MVP_POLL_FACTS.md)

area_config (dict): LiftId (12-character lift identifier), LoadMovedReasons (dict code -> text up to 32 characters;
    optional, default {1: "ManualMove"}).
inputs (dict): lift_in (dict with AutoMode, LoadPresent, LoadCurrentPosition, LoadCurrentBarcode, LoadLastSentPosition,
    LoadLastSentBarcode, LoadMoved_Req, LoadMoved_Decline, LoadMoved_ReasonCode; a value that is None means "tag quality
    not Good"), lift_out (read-back of LoadMovedPrompt, LoadMoved_Done, LoadMoved_Failure), mission_owner (text, "" = free),
    request (dict of the area's role "loadmoved" record: State as text, Class, HttpStatus).
Actions returned: write, flush, submit, release, event (DS-IGN-03 section 4, paths relative to Movu/<area>/).
"""

ROLE_LOAD_MOVED = "loadmoved"
ROUTE_LIFT_LOAD_MOVED = "lift-load-moved"

REQUEST_IDLE = "Idle"
REQUEST_DONE = "Done"
FINISHED_REQUEST_STATES = ("Done", "Error", "Cancelled", "RequesterFault")

PHASE_IDLE = "idle"
PHASE_REQUESTED = "requested"
PHASE_RESULT = "result"

# Reply classes (core.codes.CLASS_ROWS): 1 = 200, 2 = 422, 3 = 400 or another 4xx.
CLASS_OK = 1
CLASS_REFUSED_BY_SERVICE = (2, 3)

DEFAULT_LOAD_MOVED_REASONS = {1: "ManualMove"}  # Set B lift-load-moved configuration row [CFG:22]
REASON_CODE_MAX = 15  # build REASON_MAX; spec reason text at most 32 characters

# Texts the build writes to LiftOUT.LoadMoved_Error (movugen.py CONSTANTS LMTXT_*, byte for byte). 9057 = core.codes LMINPUT.
TEXT_REFUSED_MISSION_ACTIVE = "9057: lift-load-moved refused: a mission is active"
TEXT_REFUSED_BARCODE_EMPTY = "9057: lift-load-moved refused: barcode empty"
TEXT_REFUSED_REASON = "9057: lift-load-moved refused: reason code not configured"
TEXT_NOT_BUILT = "lift-load-moved request not built (9057 input or 9041 body)"
TEXT_REJECTED = "lift-load-moved refused by the service (400 or 422)"
TEXT_FAILED = "lift-load-moved failed (a class not retried, see the event journal)"

# Gate inputs that must have Good quality before the requester acts (Set B steps 2 to 4).
PROMPT_GATE_KEYS = ("AutoMode", "LoadPresent", "LoadCurrentPosition", "LoadCurrentBarcode", "LoadLastSentPosition",
                    "LoadLastSentBarcode", "LoadMoved_Decline")
SEND_GATE_KEYS = ("LoadMoved_Req", "LoadCurrentPosition", "LoadCurrentBarcode", "LoadMoved_ReasonCode")


def initial_load_moved_state():
    """
    Give the requester state before the first tick.

    Args: none.

    Returns:
        dict: initialised (False), phase ("idle"), auto_prev, decline_prev, inputs_seen, request_handled (False).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D4 (a restart starts from scratch); Set B load-moved state diagram Idle/Requested/Result.
    """
    return {"initialised": False, "phase": PHASE_IDLE, "auto_prev": False, "decline_prev": False,
            "inputs_seen": False, "request_handled": False}


def step_load_moved(lm_state, inputs, area_config, now_ms):
    """
    Run one control tick of the load-moved requester.

    Args:
        lm_state (dict): state from the last tick (initial_load_moved_state() on the first).
        inputs (dict): see the module docstring.
        area_config (dict): LiftId, LoadMovedReasons.
        now_ms (int): wall clock, epoch milliseconds (unused today; kept for the common step signature).

    Returns:
        tuple (new_state, actions). Inputs are not modified.

    Side effects: none.  Tags written: none here; actions write LiftOUT/LoadMovedPrompt, LoadMoved_Done,
        LoadMoved_Failure, LoadMoved_Error.
    Errors: none raised; values with None (quality not Good) make the gate wait.
    Design: Set B lift-load-moved "Trigger and gating", "Handle each outcome"; build _040_LoadMoved steps 10 to 40.
    """
    state = dict(lm_state) if lm_state else initial_load_moved_state()
    lift_in = inputs.get("lift_in") or {}
    lift_out = inputs.get("lift_out") or {}
    request = inputs.get("request") or {}
    actions = []
    if not state["initialised"]:
        # A restart while the PLC still holds Req after a result must not send a second report (Set B step 3).
        state["initialised"] = True
        state["request_handled"] = bool(lift_in.get("LoadMoved_Req")) and bool(
            lift_out.get("LoadMoved_Done") or lift_out.get("LoadMoved_Failure"))
    if state["phase"] == PHASE_REQUESTED:
        _collect_result(state, request, actions)
    elif request.get("State") in FINISHED_REQUEST_STATES:
        actions.append(("release", ROLE_LOAD_MOVED))  # a record left finished by an earlier run
    _update_prompt(state, lift_in, lift_out, inputs.get("mission_owner", ""), actions)
    if state["phase"] != PHASE_REQUESTED:
        _handle_request_level(state, lift_in, lift_out, inputs, area_config, actions)
    return state, actions


def _all_present(values, keys):
    """
    Check that every named input exists and is not None (None = quality not Good).

    Args:
        values (dict): lift_in.
        keys (tuple): names to check.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B lift-load-moved step 4 (a value whose quality is not Good is not trusted).
    """
    for key in keys:
        if values.get(key) is None:
            return False
    return True


def _update_prompt(state, lift_in, lift_out, mission_owner, actions):
    """
    Raise the operator prompt on manual-to-automatic with a load the service did not move; drop it on decline or mission.

    Args:
        state (dict): auto_prev, decline_prev updated.
        lift_in (dict): LiftIN inputs.
        lift_out (dict): read-back of LoadMovedPrompt.
        mission_owner (text): "" when no mission is active.
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: LiftOUT/LoadMovedPrompt (only when it differs from read-back).
    Errors: none.
    Design: Set A lift-load-moved "When to call it"; build step INPUTS (prompt on AutoMode rising edge; cleared on the
        Decline edge, and while a mission is active or the barcode is empty). Edges are found by comparing with the
        previous tick (D3: no tag change scripts; a Decline pulse shorter than the tick can be missed, OPEN).
    """
    if not _all_present(lift_in, PROMPT_GATE_KEYS):
        return  # keep the previous edge memory: the gate waits for good data (Set B step 4)
    auto_edge = bool(lift_in["AutoMode"]) and not state["auto_prev"]
    decline_edge = bool(lift_in["LoadMoved_Decline"]) and not state["decline_prev"]
    inputs_seen_before = state["inputs_seen"]
    state["auto_prev"] = bool(lift_in["AutoMode"])
    state["decline_prev"] = bool(lift_in["LoadMoved_Decline"])
    state["inputs_seen"] = True
    if not inputs_seen_before:
        auto_edge = False  # initialChange: the first value seen is not an edge (Set B negative control)
        decline_edge = False
    mission_active = mission_owner != ""
    barcode_empty = lift_in["LoadCurrentBarcode"] == ""
    differs = (lift_in["LoadCurrentPosition"] != lift_in["LoadLastSentPosition"]
               or lift_in["LoadCurrentBarcode"] != lift_in["LoadLastSentBarcode"])
    prompt = bool(lift_out.get("LoadMovedPrompt"))
    if auto_edge and lift_in["LoadPresent"] and lift_in["LoadCurrentPosition"] != "" and differs \
            and not mission_active and not barcode_empty:
        prompt = True
    if decline_edge or mission_active or barcode_empty:
        prompt = False  # the clear wins in the same scan, as in the build
    if prompt != bool(lift_out.get("LoadMovedPrompt")):
        actions.append(("write", "LiftOUT/LoadMovedPrompt", prompt))


def _refusal_text(lift_in, mission_owner, reasons):
    """
    Decide whether the send gate refuses (9057) and with which text.

    Args:
        lift_in (dict): LoadCurrentBarcode, LoadMoved_ReasonCode.
        mission_owner (text): "" when free.
        reasons (dict): code -> reason text.

    Returns:
        text or None: the LoadMoved_Error text, None when the report may be sent.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: build refusals Bad 1..3: mission active, barcode empty, reason code 0 / above 15 / without text.
    """
    if mission_owner != "":
        return TEXT_REFUSED_MISSION_ACTIVE
    if lift_in["LoadCurrentBarcode"] == "":
        return TEXT_REFUSED_BARCODE_EMPTY
    reason_code = lift_in["LoadMoved_ReasonCode"]
    if not isinstance(reason_code, int) or reason_code < 1 or reason_code > REASON_CODE_MAX or not reasons.get(reason_code):
        return TEXT_REFUSED_REASON
    return None


def _handle_request_level(state, lift_in, lift_out, inputs, area_config, actions):
    """
    React to the held LoadMoved_Req level: drop result bits when it falls, send (or refuse) once when it is new.

    Args:
        state (dict): request_handled, phase modified.
        lift_in (dict): LiftIN inputs.
        lift_out (dict): read-back of the result bits.
        inputs (dict): mission_owner, request.
        area_config (dict): LiftId, LoadMovedReasons.
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.
    Tags written: LiftOUT/LoadMoved_Done, LoadMoved_Failure, LoadMoved_Error (clear or refusal); the "submit" action
        fills the load-moved record (priority from core.routes).
    Errors: a refusal (9057) or an unbuildable body ends the handshake with Failure and a text, nothing is sent.
    Design: Set B steps 3 and 4; build step 10 (results held until Req drops; a Req edge is refused or sent).
    """
    if lift_in.get("LoadMoved_Req") is None:
        return
    if not lift_in["LoadMoved_Req"]:
        state["request_handled"] = False
        state["phase"] = PHASE_IDLE
        if lift_out.get("LoadMoved_Done") or lift_out.get("LoadMoved_Failure"):
            actions.append(("write", "LiftOUT/LoadMoved_Done", False))
            actions.append(("write", "LiftOUT/LoadMoved_Failure", False))
            actions.append(("flush",))
        return
    if state["request_handled"] or (inputs.get("request") or {}).get("State") != REQUEST_IDLE:
        return
    if not _all_present(lift_in, SEND_GATE_KEYS):
        return  # wait and read again at the next tick while Req is held
    mission_owner = inputs.get("mission_owner", "")
    reasons = area_config.get("LoadMovedReasons") or DEFAULT_LOAD_MOVED_REASONS
    state["request_handled"] = True
    actions.append(("write", "LiftOUT/LoadMoved_Done", False))
    actions.append(("write", "LiftOUT/LoadMoved_Failure", False))
    actions.append(("write", "LiftOUT/LoadMoved_Error", ""))
    actions.append(("flush",))
    refusal = _refusal_text(lift_in, mission_owner, reasons)
    if refusal is not None:
        _write_failure(refusal, actions)
        state["phase"] = PHASE_RESULT
        return
    body_text, error_code = movulift.core.body.build_lift_load_moved(
        lift_in["LoadCurrentBarcode"], lift_in["LoadCurrentPosition"], reasons[lift_in["LoadMoved_ReasonCode"]],
        area_config.get("LiftId", ""))
    if error_code:
        _write_failure(TEXT_NOT_BUILT, actions)
        state["phase"] = PHASE_RESULT
        return
    actions.append(("submit", ROLE_LOAD_MOVED, ROUTE_LIFT_LOAD_MOVED, body_text, -1))
    state["phase"] = PHASE_REQUESTED


def _write_failure(error_text, actions):
    """
    Append the Failure pair: LoadMoved_Failure first, then LoadMoved_Error (the build's order).

    Args:
        error_text (text): what the operator screen shows.
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: LiftOUT/LoadMoved_Failure, LiftOUT/LoadMoved_Error.
    Errors: none.
    Design: Set B "Write order: the build is the rule" (Failure = 1 first, then Error; two writeBlocking calls).
    """
    actions.append(("write", "LiftOUT/LoadMoved_Failure", True))
    actions.append(("flush",))
    actions.append(("write", "LiftOUT/LoadMoved_Error", error_text))
    actions.append(("flush",))


def _collect_result(state, request, actions):
    """
    Turn a finished load-moved call into the result bits, the event and the record release.

    Args:
        state (dict): phase modified (result).
        request (dict): State, Class, HttpStatus of the record.
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.
    Tags written: LiftOUT/LoadMoved_Done then LoadMovedPrompt (200); LoadMoved_Failure then LoadMoved_Error (other end).
    Errors: none; a retried class (5xx, no reply) never reaches here, the worker repeats it (State stays Backoff).
    Design: Set B outcome table; build step 30 (200: Done then prompt off; 400/422: rejected text; any other: failed text;
        event load.moved.sent on every completed call, code = HTTP status, 0 when none arrived).
    """
    if request.get("State") not in FINISHED_REQUEST_STATES:
        return  # still requested, in flight or in backoff
    reply_class = request.get("Class")
    if request.get("State") == REQUEST_DONE and reply_class == CLASS_OK:
        actions.append(("write", "LiftOUT/LoadMoved_Done", True))
        actions.append(("flush",))
        actions.append(("write", "LiftOUT/LoadMovedPrompt", False))
        actions.append(("flush",))
    elif reply_class in CLASS_REFUSED_BY_SERVICE:
        _write_failure(TEXT_REJECTED, actions)
    else:
        _write_failure(TEXT_FAILED, actions)
    http_status = request.get("HttpStatus") or 0
    actions.append(("event", "load.moved.sent", http_status, "", -1))
    actions.append(("release", ROLE_LOAD_MOVED))
    state["phase"] = PHASE_RESULT
