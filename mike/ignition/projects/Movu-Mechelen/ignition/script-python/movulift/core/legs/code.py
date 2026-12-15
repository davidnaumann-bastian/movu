"""
movulift.core.legs: the pickup and deliver legs, one step per timer run, as a dispatch table of small handlers.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 D2 (core returns actions), D4, D13 (request handshake), section 4 (action model), section 5 (behaviour);
	MovuLift sequences.json _100_SQ_Pickup / _300_SQ_Deliver (tables in movulift.core.steps) and the PLC engine
	movugen.py sequence_rungs / mgmt_rungs (abort, reset, comm hold, grant rules); DS-11 (D1, D2, R5-R8, R17, A1, A2,
	A11, A12); DS-27 (Phase stays 4 after a reset). Set B how-to/routes/lift-pickup.md, lift-delivery.md,
	mission-validation.md (write order, outcomes). Set A reference/commok-and-channel-severity.md (pin 6bf2802).
Used by: movulift.runtime.control (once per area and leg per MovuControl run).
Tags read/written: none (pure logic). It returns actions; the runtime reads the tags and applies the actions.

How one run works (step_leg)
----------------------------
0. An OperatorResume or OperatorAbort that reads exactly false re-arms its edge guard (ResumeArmed, AbortArmed).
1. A step whose entry actions have not run yet (first run after a restart) is entered.
2. OperatorAbort (a level, held by the lift) moves any step except 0 to step 0, posts `abort` and cancels the record,
   once per rise: it acts again only after it has read false (AbortArmed).
3. Outside a WAIT step the leg tends its request record: it cancels a call still pending and releases a finished one.
4. A comm-hold step with CommOK not true goes to its error twin -step (code 9055).
5. Otherwise the step's handler runs. A handler returns an exit label or None (stay). On an exit the target step is
   entered at once (its entry actions run in the same run); the target's handler runs at the next run.
6. Every changed leg-state member of LEG_STATE_FIELDS is written to Leg/<Pickup|Deliver>/<member> (LEG_MEMORY_FIELDS are not).
The leg acts on input LEVELS: the lift holds its *_Req/_Failure/_Error until Phase changes (DS-11 D2). The two operator
inputs are the exception: an error step's reset acts once per OperatorResume rise (ResumeArmed, WO_MVP_INTEGRATE item 5).
The caller keeps the returned state (all members, LEG_MEMORY_FIELDS included) and passes it back on the next run.

Inputs (a plain dict built by the runtime each run; ARCHITECT-REVIEW, DS-IGN-03 section 4 names the content, not the keys)
    "LiftIN":   LiftIN member -> value (None when the quality is not Good: a None never satisfies a condition).
    "CommOK":   the channel's CommOK (bool).
    "Mission":  Movu/<area>/Mission member -> value (keys of movulift.core.steps.MISSION_FIELDS).
    "requests": role -> request record dict {State, Req, Class, HttpStatus, Code, Reply}; Reply is the decoded JSON
		(dict, list, text) of the last reply. State is a name or its index in core.steps.REQUEST_STATES.
    "legs":     leg kind -> leg-state dict of BOTH legs as read this run (the grant rules look at the other leg).
Area config keys used: LiftId, GrantPollInterval, MoveTimeout, LoadTimeout, ValidationFailLimit, ValidationRetryTime,
and Positions (passed on to movulift.core.mission).
"""

# Event severity 2 = Warning (core.events SEVERITY_NAMES; Set B post-events page: 1 Error, 2 Warning, 3 Info, 4 Trace). Used
# as the severity_override of error.entered after a validation failure below the limit: the PLC build posts it as a Warning
# (MovuLift sequences.json _100 step 85 / _300 step 65; LEGS review item 6, WO_MVP_FIX2 item 3).
SEVERITY_WARNING = 2


# ---------------------------------------------------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------------------------------------------------
def initial_leg_state(leg_kind):
    """
    Give the state of a leg that has not run yet: step 0, entry actions still to run.

    Args:
	leg_kind (str): "pickup" or "deliver".

    Returns:
	dict: every member of movulift.core.steps.LEG_STATE_FIELDS and LEG_MEMORY_FIELDS with its default value.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError for an unknown leg kind.
    Design: DS-IGN-03 D4 (a restart starts every leg at step 0).
    """
    _check_leg_kind(leg_kind)
    leg_state = {}
    for member_name, default_value in movulift.core.steps.LEG_STATE_FIELDS + movulift.core.steps.LEG_MEMORY_FIELDS:
	leg_state[member_name] = default_value
    return leg_state


def step_leg(leg_kind, leg_state, inputs, area_config, now_ms):
    """
    Run one step of one leg and return its new state and the actions for the runtime.

    Args:
	leg_kind (str): "pickup" or "deliver".
	leg_state (dict): the state this function returned on the last run (the runtime keeps it; missing members take
	    their defaults, so initial_leg_state() or an empty dict starts the leg at step 0).
	inputs (dict): see the module docstring (LiftIN, CommOK, Mission, requests, legs).
	area_config (dict): the area's configuration (see the module docstring).
	now_ms (int): wall clock, epoch milliseconds.

    Returns:
	tuple (new_leg_state, actions): actions is a list of DS-IGN-03 section 4 tuples, in the order to apply.

    Side effects: none.  Tags written: none (returns write actions for LiftOUT/*, Mission/*, Leg/<Kind>/*).
    Errors: raises ValueError for an unknown leg kind or a step that is not in the table (a corrupt Step tag).
    Design: module docstring "How one run works"; movugen.py sequence_rungs (engine order: abort, steps, comm hold last).
    """
    context = _new_context(leg_kind, leg_state, inputs, area_config, now_ms)
    state = context["state"]
    _rearm_operator_inputs(context)
    if not state["StepEntered"]:
	_enter_step(context, state["Step"])
    elif (_is_true(_lift_input(context, "OperatorAbort")) and state["AbortArmed"]
	  and state["Step"] != movulift.core.steps.STEP_INIT):
	state["AbortArmed"] = False  # edge guard: the next abort needs the input to drop first
	_abort(context)
    else:
	row = _row(context, state["Step"])
	if row["kind"] != "WAIT":
	    _tend_record(context)  # only a WAIT step consumes a result; elsewhere a held record is cancelled or released
	if row["comm_hold"] and inputs.get("CommOK") is not True:
	    # DS-11 R8: hold on NOT CommOK while a mission is active; only the operator reset leaves the hold.
	    state["CommHold"] = True
	    _enter_step(context, -state["Step"])
	else:
	    run_function = HANDLERS[row["handler"]][1]
	    exit_label = run_function(context, row)
	    if exit_label is not None:
		_enter_step(context, row["exits"][exit_label])
    _write_state_changes(context, leg_state)
    return state, context["actions"]


# ---------------------------------------------------------------------------------------------------------------------
# Engine helpers: context, entering a step, abort, record tending, state writes
# ---------------------------------------------------------------------------------------------------------------------
def _check_leg_kind(leg_kind):
    """
    Refuse a leg kind that is not pickup or deliver.

    Args:
	leg_kind (str): the leg kind to check.

    Returns:
	None.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError for any other value (a caller bug).
    Design: DS-IGN-03 section 2 (core.legs leg kinds).
    """
    if leg_kind not in movulift.core.steps.LEG_KINDS:
	raise ValueError("leg_kind must be pickup or deliver, not " + repr(leg_kind))


def _new_context(leg_kind, leg_state, inputs, area_config, now_ms):
    """
    Collect everything one run needs into one dict, with a fresh copy of the leg state.

    Args:
	leg_kind (str): "pickup" or "deliver".
	leg_state (dict): leg state as read; missing members take their defaults.
	inputs (dict): run inputs (module docstring).
	area_config (dict): area configuration.
	now_ms (int): wall clock, epoch ms.

    Returns:
	dict with keys kind, state (a new dict), inputs, config, now, actions (empty list), steps (the leg's table).

    Side effects: none.  Tags written: none.
    Errors: raises ValueError for an unknown leg kind.
    Design: D2 (core is pure: the caller's dict is never changed).
    """
    state = initial_leg_state(leg_kind)
    for member_name in state:
	if leg_state is not None and member_name in leg_state and leg_state[member_name] is not None:
	    state[member_name] = leg_state[member_name]
    return {"kind": leg_kind, "state": state, "inputs": inputs or {}, "config": area_config or {},
	    "now": now_ms, "actions": [], "steps": movulift.core.steps.STEPS[leg_kind]}


def _row(context, step):
    """
    Look up the table row of a step of this leg.

    Args:
	context (dict): run context.
	step (int): step number.

    Returns:
	dict: the row.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError when the step is not in the table (a corrupt Leg/<Kind>/Step value).
    Design: movulift.core.steps tables.
    """
    if step not in context["steps"]:
	raise ValueError("{0} leg: step {1} is not in the step table".format(context["kind"], step))
    return context["steps"][step]


def _enter_step(context, step):
    """
    Make step the current step and run its entry actions.

    Args:
	context (dict): run context.
	step (int): the step to enter.

    Returns:
	None.

    Side effects: changes context state (Step, StepEnterMs, StepEntered) and appends the step's entry actions.
    Tags written: none (actions only).
    Errors: raises ValueError for a step not in the table.
    Design: the build's engine rung (NextStep -> SeqStep, watchdog and step timers restart on a step change).
    """
    row = _row(context, step)
    state = context["state"]
    state["Step"] = step
    state["StepEnterMs"] = context["now"]  # DELAY and LIFT_WAIT timers count from here
    state["StepEntered"] = True
    enter_function = HANDLERS[row["handler"]][0]
    if enter_function is not None:
	enter_function(context, row)


def _rearm_operator_inputs(context):
    """
    Re-arm the operator edge guard of each operator input that reads exactly false this run.

    Args:
	context (dict): run context.

    Returns:
	None.

    Side effects: may set ResumeArmed / AbortArmed true in the context state.  Tags written: none.
    Errors: none.
    Design: WO_MVP_INTEGRATE item 5 (core.steps.LEG_MEMORY_FIELDS). A None input (quality not Good) does not re-arm.
    """
    state = context["state"]
    if _is_false(_lift_input(context, "OperatorResume")):
	state["ResumeArmed"] = True
    if _is_false(_lift_input(context, "OperatorAbort")):
	state["AbortArmed"] = True


def _abort(context):
    """
    OperatorAbort: post `abort`, cancel the leg's record and go to step 0 (Init).

    Args:
	context (dict): run context.

    Returns:
	None.

    Side effects: appends an event and a cancel action; enters step 0.  Tags written: none (actions only).
    Errors: none.
    Design: sequences.json engine.abort (kind abort, code SEQABORT 9054); DS-11 R13; DS-IGN-03 section 5: the abort
	    cancels the leg's record so a grant failure's Failing mark is cleared (Q47: A4, cancel clears Failing).
    """
    steps = movulift.core.steps
    state = context["state"]
    _event(context, "abort", steps.CODE_ABORT, "")
    context["actions"].append(("cancel", context["kind"]))
    state["RecordHeld"] = True  # step 0 releases it once the worker has had time to see the cancel
    state["CancelSent"] = True
    state["CancelSentMs"] = context["now"]
    _enter_step(context, steps.STEP_INIT)


def _tend_record(context):
    """
    Outside a WAIT step: cancel a call that is still pending, release a record that has finished.

    Args:
	context (dict): run context.

    Returns:
	None.

    Side effects: may append a cancel or release action and update RecordHeld, CancelSent.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D13 (the requester releases with Req false); Set B worker "Who writes what" (Cancel keeps Req set
	    until the Cancelled result is read); movugen.py comm hold (the hold releases the mailbox). After an abort
	    cancel a finished record is kept up to CANCEL_ACK_WAIT_MS so the worker sees the Cancel (ARCHITECT-REVIEW).
    """
    steps = movulift.core.steps
    state = context["state"]
    if not state["RecordHeld"]:
	return
    record = _record(context)
    record_state = _record_state(record)
    call_pending = record_state in steps.REQUEST_ACTIVE_STATES or (record_state == "Idle" and _is_true(record.get("Req")))
    if call_pending:
	if not state["CancelSent"]:
	    context["actions"].append(("cancel", context["kind"]))
	    state["CancelSent"] = True
	    state["CancelSentMs"] = context["now"]
	return  # wait for the worker to finish or cancel the call
    waited_ms = context["now"] - state["CancelSentMs"]
    if state["CancelSent"] and record_state != "Cancelled" and waited_ms < steps.CANCEL_ACK_WAIT_MS:
	return
    _release(context)


def _release(context):
    """
    Release the leg's request record (Req, Cancel and Prepared false) and forget it.

    Args:
	context (dict): run context.

    Returns:
	None.

    Side effects: appends a release action; clears RecordHeld and CancelSent.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D13; Set B lift-pickup.md:148 (the leg releases the record after it has read the result).
    """
    context["actions"].append(("release", context["kind"]))
    context["state"]["RecordHeld"] = False
    context["state"]["CancelSent"] = False


def _write_state_changes(context, old_state):
    """
    Append one write per leg-state member that changed in this run, then end the write group.

    Args:
	context (dict): run context (state = the new state).
	old_state (dict): the leg state the run started from (a missing member counts as changed).

    Returns:
	None.

    Side effects: appends write actions and a flush.  Tags written: none (writes Leg/<Pickup|Deliver>/<member>).
    Errors: none.
    Design: DS-IGN-03 D4 (state a human watches lives in memory tags); one writer: only this module writes Leg/*.
    """
    folder = movulift.core.steps.LEG_FOLDER[context["kind"]]
    changed = False
    for member_name, _default in movulift.core.steps.LEG_STATE_FIELDS:
	new_value = context["state"][member_name]
	if old_state is None or member_name not in old_state or old_state[member_name] != new_value:
	    context["actions"].append(("write", folder + "/" + member_name, new_value))
	    changed = True
    if changed:
	context["actions"].append(("flush",))


# ---------------------------------------------------------------------------------------------------------------------
# Small readers and writers
# ---------------------------------------------------------------------------------------------------------------------
def _is_true(value):
    """
    Tell whether an input is exactly true (None, a bad quality read, counts as false).

    Args:
	value (object): an input value.

    Returns:
	bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B lift-pickup.md:104 (a value whose quality is not Good closes the gate).
    """
    return value is True or (isinstance(value, int) and not isinstance(value, bool) and value == 1)


def _is_false(value):
    """
    Tell whether an input is exactly false (None, a bad quality read, is neither true nor false).

    Args:
	value (object): an input value.

    Returns:
	bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B lift-pickup.md:104 (a value whose quality is not Good closes the gate).
    """
    return value is False or (isinstance(value, int) and not isinstance(value, bool) and value == 0)


def _lift_input(context, member_name):
    """
    Read one LiftIN member from the run inputs.

    Args:
	context (dict): run context.
	member_name (str): LiftIN member name.

    Returns:
	object: the value, or None when absent or not Good.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 4 (inputs are plain dicts).
    """
    return (context["inputs"].get("LiftIN") or {}).get(member_name)


def _mission(context):
    """
    Give the Mission record as read this run.

    Args:
	context (dict): run context.

    Returns:
	dict (empty when absent).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 3 Movu/<area>/Mission.
    """
    return context["inputs"].get("Mission") or {}


def _mission_owner(context):
    """
    Give Mission/Owner as text ("" when free or unknown).

    Args:
	context (dict): run context.

    Returns:
	str: "pickup", "deliver" or "".

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 6 (Owner coding as text); DS-11 D7 (one owner at a time).
    """
    owner = _mission(context).get("Owner")
    return owner if owner else movulift.core.steps.OWNER_NONE


def _record(context):
    """
    Give the leg's request record (role = leg kind) as read this run.

    Args:
	context (dict): run context.

    Returns:
	dict (empty when absent).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 3 Requests/<area>_<role>; LEGS order: roles pickup / deliver.
    """
    return (context["inputs"].get("requests") or {}).get(context["kind"]) or {}


def _record_state(record):
    """
    Give the State of a request record as a name of core.steps.REQUEST_STATES.

    Args:
	record (dict): request record.

    Returns:
	str or None: the state name; None when the state is absent or unknown.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B Movu_Request.State names. ARCHITECT-REVIEW: an integer is read as the index into REQUEST_STATES
	    because the integer coding is the worker order's choice.
    """
    names = movulift.core.steps.REQUEST_STATES
    value = record.get("State")
    if isinstance(value, bool):
	return None
    if isinstance(value, int) and 0 <= value < len(names):
	return names[value]
    if value in names:
	return value
    return None


def _event(context, kind_name, code, text, severity_override=None):
    """
    Append one event action (no position: index -1).

    Args:
	context (dict): run context.
	kind_name (str): event catalog name.
	code (int): event code.
	text (str): event text, may be "".
	severity_override (int or None): None = the catalog severity; else 1..4, added as the action's 6th element.

    Returns:
	None.

    Side effects: appends an event action.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 4 ("event", kind_name, code, text, position_index), with the optional severity_override of
	    WO_MVP_FIX2 item 3 (the build posts error.entered of step 85/65 as a Warning).
    """
    if severity_override is None:
	context["actions"].append(("event", kind_name, code, text, -1))
    else:
	context["actions"].append(("event", kind_name, code, text, -1, severity_override))


def _write(context, relative_path, value):
    """
    Append one write action (path relative to Movu/<area>/).

    Args:
	context (dict): run context.
	relative_path (str): e.g. "LiftOUT/Phase".
	value (object): the value.

    Returns:
	None.

    Side effects: appends a write action.  Tags written: none (the runtime writes relative_path).
    Errors: none.
    Design: DS-IGN-03 section 4.
    """
    context["actions"].append(("write", relative_path, value))


def _flush(context):
    """
    End the current write group (the runtime makes one tag write call per group).

    Args:
	context (dict): run context.

    Returns:
	None.

    Side effects: appends a flush action.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 4 (data group before the MissionReady/Phase group).
    """
    context["actions"].append(("flush",))


def _release_mission(context):
    """
    Free the Mission record (Owner "", TaskType 0) when this leg owns it.

    Args:
	context (dict): run context.

    Returns:
	None.

    Side effects: may append writes and a flush.  Tags written: none (writes Mission/Owner, Mission/TaskType).
    Errors: none.
    Design: sequences.json step 0 / 85 / 65 / 170 "release Movu_ActiveMission only if this sequence owns it" (the
	    build clears Active, Owner, TaskType and keeps the mission texts).
    """
    if _mission_owner(context) != context["kind"]:
	return
    _write(context, "Mission/Owner", movulift.core.steps.OWNER_NONE)
    _write(context, "Mission/TaskType", 0)
    _flush(context)


def _coded_text(code, text):
    """
    Give a failure text in the "<code>: <text>" form the checkpoint message uses (no double prefix).

    Args:
	code (int): the error code.
	text (str): the text, with or without the code prefix.

    Returns:
	str.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B mission-validation.md:113 (the message already starts with the code).
    """
    prefix = str(code) + ": "
    text = text or ""
    if text.startswith(prefix):
	return text
    return prefix + text


def _elapsed_at_least(context, config_key):
    """
    Tell whether the current step has lasted at least the configured time (at least 1 ms).

    Args:
	context (dict): run context.
	config_key (str): area config key holding milliseconds.

    Returns:
	bool.

    Side effects: none.  Tags written: none.
    Errors: raises KeyError when the key is missing from the area config (config validation guarantees it).
    Design: movugen.py step timer "preset at least 1".
    """
    preset_ms = max(1, int(context["config"][config_key]))
    return context["now"] - context["state"]["StepEnterMs"] >= preset_ms


# ---------------------------------------------------------------------------------------------------------------------
# Handlers. Each handler is a pair (enter, run): enter runs once when the step is entered (may be None), run runs at
# every later timer run and returns an exit label of the row or None (stay in the step).
# ---------------------------------------------------------------------------------------------------------------------
def _enter_init(context, row):
    """
    INIT entry: clear the command and the destination, free the mission if held, clear the leg's results.

    Implements sequences.json _100_SQ_Pickup step 0 and _300_SQ_Deliver step 0 (Init).

    Args:
	context (dict): run context.
	row (dict): the step row (phase = PHASE_IDLE).

    Returns:
	None.

    Side effects: appends writes; resets result members of the state.
    Tags written: none (writes LiftOUT/MissionReady, Phase, WaitingForOperator, then LiftOUT/Dest*; Mission/Owner).
    Errors: none.
    Design: step 0 "do"; Set B lift-pickup.md:164 (command group first, then the Dest* group); DS-11 R7 (an abort out of
	    an error step drops WaitingForOperator). The pickup keeps the mission when it handed the load to the deliver
	    leg (LoadOnLift).
    """
    state = context["state"]
    _write(context, "LiftOUT/MissionReady", False)
    _write(context, "LiftOUT/Phase", row["phase"])
    _write(context, "LiftOUT/WaitingForOperator", False)
    _flush(context)
    for member_name, cleared_value in movulift.core.steps.DESTINATION_CLEARED:
	_write(context, "LiftOUT/" + member_name, cleared_value)
    _flush(context)
    if not state["LoadOnLift"]:
	_release_mission(context)
    for member_name in ("MoveFail", "MoveTimedOut", "ResFail", "LoadTimedOut", "ValAlarm", "CommHold"):
	state[member_name] = False
    state["ValidationFailures"] = 0


def _run_init(context, row):
    """
    INIT run: wait until the abort input is gone and the request record is free, then go to Idle.

    Implements sequences.json _100 / _300 step 0 exit "ok" (not abort, mailbox drained).

    Args:
	context (dict): run context.
	row (dict): the step row.

    Returns:
	"ok" or None.

    Side effects: none (record tending ran before).  Tags written: none.
    Errors: none.
    Design: step 0 exit "XIO Inp_Abort, mailbox not Busy/Grant/Done/Error".
    """
    if _is_true(_lift_input(context, "OperatorAbort")) or context["state"]["RecordHeld"]:
	return None
    if _record_state(_record(context)) != "Idle":
	return None
    return "ok"


def _run_idle(context, row):
    """
    IDLE run: wait for the start conditions of this leg (the build's _080_SQ_Mgmt grant).

    Implements sequences.json _100 step 10 and _300 step 10 (exit "grant").

    Args:
	context (dict): run context.
	row (dict): the step row.

    Returns:
	"grant" or None.

    Side effects: the pickup leg drops LoadOnLift once the mission is no longer its own.  Tags written: none.
    Errors: none.
    Design: movugen.py mgmt_rungs (DS-11 D6, A11); pickup step 10 "do" (LoadOnLift drops when the record is not Pickup's).
    """
    steps = movulift.core.steps
    state = context["state"]
    if context["kind"] == steps.LEG_PICKUP and _mission_owner(context) != steps.LEG_PICKUP:
	state["LoadOnLift"] = False
    if _grant_allowed(context):
	return "grant"
    return None


def _grant_allowed(context):
    """
    Evaluate the start conditions of this leg (each value must be exactly true or the expected value).

    Args:
	context (dict): run context.

    Returns:
	bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: movugen.py mgmt_rungs. Pickup: AutoMode, not ManualMode, ReadyForPickup, not LoadPresent, mission free,
	    CommOK, LiftStatus Idle, deliver leg in step 10. Deliver: AutoMode, not ManualMode, (LoadPresent and mission
	    free) or (pickup LoadOnLift and mission owned by pickup), CommOK, LiftStatus Idle, pickup leg in step 10.
    """
    steps = movulift.core.steps
    legs = context["inputs"].get("legs") or {}
    common = (_is_true(_lift_input(context, "AutoMode")) and _is_false(_lift_input(context, "ManualMode"))
	      and context["inputs"].get("CommOK") is True
	      and _lift_input(context, "LiftStatus") == steps.LIFT_STATUS_IDLE)
    if not common:
	return False
    owner = _mission_owner(context)
    if context["kind"] == steps.LEG_PICKUP:
	other_step = (legs.get(steps.LEG_DELIVER) or {}).get("Step", steps.STEP_IDLE)
	return (_is_true(_lift_input(context, "ReadyForPickup")) and _is_false(_lift_input(context, "LoadPresent"))
		and owner == steps.OWNER_NONE and other_step == steps.STEP_IDLE)
    pickup_state = legs.get(steps.LEG_PICKUP) or {}
    direct_start = _is_true(_lift_input(context, "LoadPresent")) and owner == steps.OWNER_NONE
    after_pickup = _is_true(pickup_state.get("LoadOnLift")) and owner == steps.LEG_PICKUP
    return (direct_start or after_pickup) and pickup_state.get("Step", steps.STEP_IDLE) == steps.STEP_IDLE


def _run_grant_trig(context, row):
    """
    TRIG run for the grant call: build the lift-pickup / lift-delivery body and raise the request.

    Implements sequences.json _100 step 20 (Grant trig, lift-pickup) and _300 step 20 (Delivery trig, lift-delivery).

    Args:
	context (dict): run context.
	row (dict): the step row (call "grant").

    Returns:
	"ok" when raised, "fail" when the body cannot be built (code in CallCode), None while the record is busy.

    Side effects: appends a submit action; sets RecordHeld.  Tags written: none.
    Errors: none.
    Design: DS-11 R2 (pickup barcode ""), R16 (delivery barcode = LiftIN.LoadBarcode, read at every send); Set B
	    lift-delivery.md:125 (a body that cannot be built goes to the error step with its code, no request).
    """
    steps = movulift.core.steps
    if not _record_free(context):
	return None
    lift_id = context["config"].get("LiftId", "")
    if context["kind"] == steps.LEG_PICKUP:
	body_text, build_code = movulift.core.body.build_lift_pickup(lift_id)
    else:
	body_text, build_code = movulift.core.body.build_lift_delivery(lift_id, _lift_input(context, "LoadBarcode"))
    return _submit_or_fail(context, row, body_text, build_code)


def _record_free(context):
    """
    Tell whether the leg may raise a new request: it holds no record and the worker has returned it to Idle.

    Args:
	context (dict): run context.

    Returns:
	bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B lift-pickup.md:102 (record State Idle: the previous request is finished and cleared); D13.
    """
    record = _record(context)
    return (not context["state"]["RecordHeld"] and _record_state(record) == "Idle"
	    and not _is_true(record.get("Req")))


def _submit_or_fail(context, row, body_text, build_code):
    """
    Raise the request of a TRIG step, or report that its body could not be built.

    Args:
	context (dict): run context.
	row (dict): the TRIG row (call names the route).
	body_text (str): the body built by movulift.core.body.
	build_code (int): 0, or the builder's error code (9042).

    Returns:
	"ok" or "fail".

    Side effects: appends a submit action (role, route_key, body, position -1); sets RecordHeld or CallCode.
    Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 4 ("submit", role, route_key, body_text, position_index); priority comes from ROUTES.
    """
    state = context["state"]
    if build_code != 0:
	state["CallCode"] = build_code
	return "fail"
    route_key = movulift.core.steps.CALLS[context["kind"]][row["call"]]
    context["actions"].append(("submit", context["kind"], route_key, body_text, -1))
    state["RecordHeld"] = True
    state["CancelSent"] = False
    return "ok"


def _finished_record(context):
    """
    Give the leg's record when its call has finished, else None (the WAIT step keeps waiting).

    Args:
	context (dict): run context.

    Returns:
	tuple (record, state_name) or None.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B worker: Done, Error, Cancelled, RequesterFault are final; Backoff is a checkpoint being retried by the
	    worker (same body), so the WAIT step keeps waiting (DS-IGN-03 section 5).
    """
    record = _record(context)
    record_state = _record_state(record)
    if record_state not in movulift.core.steps.REQUEST_FINAL_STATES:
	return None
    return record, record_state


def _run_grant_wait(context, row):
    """
    WAIT run for the grant call: 200 = take the mission; 422 = ask again after the poll gap; anything else = fail.

    Implements sequences.json _100 step 30 (Grant wait) and _300 step 30 (Delivery wait).

    Args:
	context (dict): run context.
	row (dict): the step row (exits mission, poll, fail).

    Returns:
	"mission", "poll", "fail" or None.

    Side effects: appends Mission writes, LiftOUT LastMessage/LastReason writes, events and a release.
    Tags written: none (writes Mission/*, LiftOUT/LastMessage, LiftOUT/LastReason).
    Errors: none.
    Design: step 30 outcomes; Set A commok page route x outcome (every 422 is an expected answer, poll again); user
	    ruling 2026-12-11 (any other grant failure goes to the error step); FAILCKP R2 (an unreadable 422 body also
	    posts request.failed code 9).
    """
    steps = movulift.core.steps
    finished = _finished_record(context)
    if finished is None:
	return None
    record, record_state = finished
    _release(context)
    record_class = record.get("Class")
    if record_state == "Done":
	mission_fields, parse_code = movulift.core.replies.parse_mission(record.get("Reply"))
	if parse_code != 0:
	    context["state"]["CallCode"] = steps.CLASS_PARSE  # a 200 that cannot be read (Set B: class 9)
	    return "fail"
	_take_mission(context, mission_fields)
	return "mission"
    if record_class == steps.CLASS_UNPROCESSABLE:
	_write_refusal(context, record)
	return "poll"
    context["state"]["CallCode"] = record_class if record_class else 0
    return "fail"


def _take_mission(context, mission_fields):
    """
    Store a granted mission in Mission/* and make this leg its owner.

    Args:
	context (dict): run context.
	mission_fields (dict): from movulift.core.replies.parse_mission (MissionId, Destination, IntendedDelivery,
	    HandlingType).

    Returns:
	None.

    Side effects: appends Mission writes, a flush and the mission.started event.  Tags written: none (Mission/*).
    Errors: none.
    Design: step 30 outcome "take ownership (Owner, TaskType), LastCheckpoint 0, Received, LastCheckpointAt"; deliver
	    keeps the barcode it sent (trace); Set B lift-pickup.md:154 (data first, then Owner).
    """
    steps = movulift.core.steps
    barcode = ""
    if context["kind"] == steps.LEG_DELIVER:
	barcode = _lift_input(context, "LoadBarcode") or ""
    for member_name in ("MissionId", "Destination", "IntendedDelivery", "HandlingType"):
	_write(context, "Mission/" + member_name, mission_fields.get(member_name))
    _write(context, "Mission/LastCheckpoint", 0)
    _write(context, "Mission/ReceivedMs", context["now"])
    _write(context, "Mission/LastCheckpointAtMs", context["now"])
    _write(context, "Mission/Position", "")
    _write(context, "Mission/Barcode", barcode)
    _flush(context)
    _write(context, "Mission/Owner", context["kind"])
    _write(context, "Mission/TaskType", steps.TASK_TYPE[context["kind"]])
    _flush(context)
    _event(context, "mission.started", 0, mission_fields.get("MissionId") or "")


def _write_refusal(context, record):
    """
    Write the reason and message of a grant 422 to LiftOUT (message first, then reason, each its own write call).

    Args:
	context (dict): run context.
	record (dict): the finished record (Reply = the decoded 422 body).

    Returns:
	None.

    Side effects: appends writes, flushes and, for an unreadable body, a request.failed event.
    Tags written: none (writes LiftOUT/LastMessage, LiftOUT/LastReason).
    Errors: none.
    Design: step 30 outcome (ParseUnprocessable -> LastMessage, LastReason); Set B lift-pickup.md:156-157 (an unreadable
	    body writes reason 0 and message "", PROPOSED) and FAILCKP R2 (request.failed, code 9, text = call name).
    """
    steps = movulift.core.steps
    route_key = steps.CALLS[context["kind"]]["grant"]
    refusal_fields, parse_code = movulift.core.replies.parse_unprocessable(record.get("Reply"), route_key)
    if parse_code != 0:
	refusal_fields = {"Reason": 0, "Message": ""}
	_event(context, "request.failed", steps.CLASS_PARSE, route_key)
    _write(context, "LiftOUT/LastMessage", refusal_fields.get("Message") or "")
    _flush(context)
    _write(context, "LiftOUT/LastReason", refusal_fields.get("Reason") or 0)
    _flush(context)


def _run_delay(context, row):
    """
    DELAY run: wait the configured time, then leave.

    Implements sequences.json _100 steps 35 (Poll gap, GrantPollInterval) and 87 (Retry delay, ValidationRetryTime);
    _300 steps 25 and 67.

    Args:
	context (dict): run context.
	row (dict): the step row (delay_key).

    Returns:
	"ok" or None.

    Side effects: none.  Tags written: none.
    Errors: KeyError when the config key is missing.
    Design: DS11-1b DELAY kind; DS-11 R5 (retry time), DS-02 grant poll interval.
    """
    if _elapsed_at_least(context, row["delay_key"]):
	return "ok"
    return None


def _run_validate(context, row):
    """
    ACT run of the Validate step: check the mission (no HTTP) and keep the result for the validation report.

    Implements sequences.json _100 step 60 and _300 step 40 (Validate).

    Args:
	context (dict): run context.
	row (dict): the step row.

    Returns:
	"ok".

    Side effects: sets ValOk, ValCode, ValText; appends validation.ok or validation.failed.  Tags written: none.
    Errors: none.
    Design: step 60 "do" (func_MovuLift_ValidateMission + MissionGuard) via movulift.core.mission.validate_mission;
	    events validation.ok (code 0, text missionId) / validation.failed (code ValCode).
    """
    state = context["state"]
    mission_fields = _mission(context)
    lift_inputs = context["inputs"].get("LiftIN") or {}
    is_ok, code, reason_text = movulift.core.mission.validate_mission(mission_fields, context["kind"],
								       context["config"], lift_inputs)
    state["ValOk"] = bool(is_ok)
    state["ValCode"] = 0 if is_ok else code
    state["ValText"] = "" if is_ok else _coded_text(code, reason_text)
    if is_ok:
	_event(context, "validation.ok", 0, mission_fields.get("MissionId") or "")
    else:
	_event(context, "validation.failed", code, "")
    return "ok"


def _checkpoint_report(context, call_name):
    """
    Give the result, code and message a checkpoint call reports, from the leg state.

    Args:
	context (dict): run context.
	call_name (str): "validation", "moved" or "result".

    Returns:
	tuple (is_success, error_code, error_message).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: calls.validation (ValOK, ValCode, ValTxt), calls.moved (MoveFail, MoveCode, MoveTxt), calls.result (ResFail,
	    ResCode, ResTxt) of sequences.json.
    """
    state = context["state"]
    if call_name == "validation":
	return state["ValOk"], state["ValCode"], state["ValText"]
    if call_name == "moved":
	return not state["MoveFail"], state["MoveCode"], state["MoveText"]
    return not state["ResFail"], state["ResCode"], state["ResText"]


def _run_checkpoint_trig(context, row):
    """
    TRIG run of a checkpoint: build mission-validation / lift-moved / mission-result and raise the request.

    Implements sequences.json _100 steps 70, 110, 170 and _300 steps 50, 90, 150.

    Args:
	context (dict): run context.
	row (dict): the step row (call validation, moved or result).

    Returns:
	"ok", "fail" (body not built: the error step of the wait) or None while the record is busy.

    Side effects: appends a Mission/Position trace write and a submit action.  Tags written: none (Mission/Position).
    Errors: none.
    Design: BuildCheckpoint calls of sequences.json (position = the mission Destination, LiftName = LiftId); the same
	    body is rebuilt byte for byte after a reset (Set B T-7).
    """
    routes = movulift.core.routes
    if not _record_free(context):
	return None
    mission_fields = _mission(context)
    is_success, error_code, error_message = _checkpoint_report(context, row["call"])
    result_text = routes.RESULT_SUCCESS if is_success else routes.RESULT_FAILURE
    body_text, build_code = movulift.core.body.build_checkpoint(
	mission_fields.get("MissionId"), context["config"].get("LiftId", ""), mission_fields.get("Destination") or "",
	result_text, 0 if is_success else error_code, "" if is_success else error_message)
    exit_label = _submit_or_fail(context, row, body_text, build_code)
    if exit_label == "ok":
	_write(context, "Mission/Position", mission_fields.get("Destination") or "")  # trace of the position sent
	_flush(context)
    return exit_label


def _run_checkpoint_wait(context, row):
    """
    WAIT run of a checkpoint: a 200 records the checkpoint; then Success goes on, a reported Failure goes to its step;
    any other ending of the call goes to the error step.

    Implements sequences.json _100 steps 80, 120, 180 and _300 steps 60, 100, 160.

    Args:
	context (dict): run context.
	row (dict): the step row (checkpoint, event_code; exits success, failure_reported, fail).

    Returns:
	"success", "failure_reported", "fail" or None.

    Side effects: appends Mission writes, checkpoint.ok / checkpoint.failed and a release.
    Tags written: none (writes Mission/LastCheckpoint, Mission/LastCheckpointAtMs).
    Errors: none.
    Design: WAIT outcomes "XIO MB.Error -> LastCheckpoint"; Set A commok page (a 400, 404, 3xx, any 422 = error step);
	    a 5xx or no reply is retried by the worker with the same body (Backoff: keep waiting; DS-IGN-03 section 5).
    """
    state = context["state"]
    finished = _finished_record(context)
    if finished is None:
	return None
    record, record_state = finished
    _release(context)
    if record_state != "Done":
	state["CallCode"] = record.get("Class") or 0
	_event(context, "checkpoint.failed", row["event_code"], "")
	return "fail"
    _write(context, "Mission/LastCheckpoint", row["checkpoint"])
    _write(context, "Mission/LastCheckpointAtMs", context["now"])
    _flush(context)
    _event(context, "checkpoint.ok", row["event_code"], "")
    is_success = _checkpoint_report(context, row["call"])[0]
    if not is_success:
	return "failure_reported"
    if row["call"] == "validation":
	state["ValidationFailures"] = 0  # DS-11 R5: a success resets the counter and the alarm
	state["ValAlarm"] = False
    return "success"


def _run_validation_fail(context, row):
    """
    ACT run after a reported validation Failure: count it, raise the alarm, free the mission, then retry or fault.

    Implements sequences.json _100 step 85 and _300 step 65 (Validation fail).

    Args:
	context (dict): run context.
	row (dict): the step row (exits below_limit, limit).

    Returns:
	"below_limit" or "limit".

    Side effects: changes ValidationFailures, ValAlarm; appends Mission writes and, below the limit, error.entered.
    Tags written: none (writes Mission/Owner, Mission/TaskType).
    Errors: KeyError when ValidationFailLimit is missing from the area config.
    Design: DS-11 R5, R15 (limit 3 by default); step 85 event error.entered (Warning in the build) code ValCode;
	    at the limit the error step posts VALLIMIT .
    """
    state = context["state"]
    state["ValidationFailures"] = state["ValidationFailures"] + 1
    state["ValAlarm"] = True
    _release_mission(context)
    if state["ValidationFailures"] < int(context["config"]["ValidationFailLimit"]):
	# The PLC build posts this error.entered as a Warning (the leg retries by itself below the limit; WO_MVP_FIX2 item 3).
	_event(context, "error.entered", state["ValCode"], "", SEVERITY_WARNING)
	return "below_limit"
    return "limit"


def _enter_lift_cmd(context, row):
    """
    LIFT_CMD entry: command the lift (Phase). The move step first publishes the mission data and destination.

    Implements sequences.json _100 steps 90 (Move, Phase 1) and 130 (Load on, Phase 2); _300 steps 70 (Move, Phase 1)
    and 110 (Load off, Phase 3).

    Args:
	context (dict): run context.
	row (dict): the step row (phase, publish, reset_clears).

    Returns:
	None.

    Side effects: appends LiftOUT writes in two groups (data, then MissionReady + Phase); a load step clears the result
    state. Tags written: none (writes LiftOUT/MissionId, Destination, IntendedDelivery, HandlingType, Dest*,
    MissionReady, Phase).
    Errors: none.
    Design: step 90 "do"; user ruling 2026-12-11 (data members first, MissionReady and Phase last; Set B
	    lift-pickup.md:162); step 130 "the mission-result state starts clean"; destination from
	    movulift.core.mission.destination_target.
    """
    state = context["state"]
    if row["publish"]:
	mission_fields = _mission(context)
	for member_name in ("MissionId", "Destination", "IntendedDelivery", "HandlingType"):
	    _write(context, "LiftOUT/" + member_name, mission_fields.get(member_name))
	target = movulift.core.mission.destination_target(mission_fields, context["config"])
	for member_name, cleared_value in movulift.core.steps.DESTINATION_CLEARED:
	    _write(context, "LiftOUT/" + member_name, target.get(member_name, cleared_value))
	_flush(context)
	_write(context, "LiftOUT/MissionReady", True)
    if row["reset_clears"] == "result":
	state["ResFail"] = False
	state["LoadTimedOut"] = False
	state["ResCode"] = 0
	state["ResText"] = ""
    _write(context, "LiftOUT/Phase", row["phase"])
    _flush(context)


def _run_lift_cmd(context, row):
    """
    LIFT_CMD run: the command was written at entry; go on to the wait.

    Implements the "ok" exit of _100 steps 90, 130 and _300 steps 70, 110.

    Args:
	context (dict): run context.
	row (dict): the step row.

    Returns:
	"ok".

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: sequences.json LIFT_CMD exits.
    """
    return "ok"


def _run_lift_wait(context, row):
    """
    LIFT_WAIT run: wait for the lift's held <signal>_Req (level); record a Failure or a timeout; then go on.

    Implements sequences.json _100 steps 100 (MovedToPosition, MoveTimeout), 140 (LoadReceived, LoadTimeout),
    150 (MissionDone, no timeout); _300 steps 80 (MovedToPosition), 120 (LoadSent), 130 (MissionDone).

    Args:
	context (dict): run context.
	row (dict): the step row (signal, timeout_key, slot; exits ok, fail, timeout).

    Returns:
	"ok", "fail", "timeout" or None.

    Side effects: fills the move or result failure members of the state.  Tags written: none.
    Errors: KeyError when the timeout key is missing from the area config.
    Design: DS-11 D2 (level, held until Phase changes), R3, R17; LIFT_WAIT timeout "XIO <signal>_Req" + timer done;
	    9052 with the timeout text, 9053 with the lift's own _Error text.
    """
    signal = row["signal"]
    if _is_true(_lift_input(context, signal + "_Req")):
	if _is_true(_lift_input(context, signal + "_Failure")):
	    lift_text = _lift_input(context, signal + "_Error") or ""
	    _record_lift_failure(context, row["slot"], movulift.core.steps.CODE_LIFT_FAILURE, lift_text, False)
	    return "fail"
	_record_lift_success(context, row["slot"])
	return "ok"
    if row["timeout_key"] is not None and _elapsed_at_least(context, row["timeout_key"]):
	steps = movulift.core.steps
	_record_lift_failure(context, row["slot"], steps.CODE_SEQ_TIMEOUT, steps.TEXT_SEQ_TIMEOUT, True)
	return "timeout"
    return None


def _record_lift_success(context, slot):
    """
    Record a lift wait that ended with Success.

    Args:
	context (dict): run context.
	slot (str): "move" (the move result is replaced) or "result" (only the load timeout flag drops).

    Returns:
	None.

    Side effects: changes MoveFail, MoveTimedOut, MoveCode, MoveText or LoadTimedOut.  Tags written: none.
    Errors: none.
    Design: step 100 exit ok "do" (clear MoveFail, MoveTmo, MoveCode, MoveTxt); step 140 exit ok (OTU LoadTmo);
	    a result failure stays (the first failure is the one reported).
    """
    state = context["state"]
    if slot == "move":
	state["MoveFail"] = False
	state["MoveTimedOut"] = False
	state["MoveCode"] = 0
	state["MoveText"] = ""
    else:
	state["LoadTimedOut"] = False


def _record_lift_failure(context, slot, code, text, timed_out):
    """
    Record a lift wait that ended with a Failure or a timeout.

    Args:
	context (dict): run context.
	slot (str): "move" or "result".
	code (int): 9053 lift Failure or 9052 timeout.
	text (str): the lift's _Error text, or the timeout text.
	timed_out (bool): True for a timeout.

    Returns:
	None.

    Side effects: changes the move members, or the result members (only the FIRST result failure keeps its code and
    text: ResFail already set leaves ResCode and ResText).  Tags written: none.
    Errors: none.
    Design: steps 100, 140, 150 exit fail / timeout "do" of sequences.json.
    """
    state = context["state"]
    if slot == "move":
	state["MoveFail"] = True
	state["MoveTimedOut"] = timed_out
	state["MoveCode"] = code
	state["MoveText"] = text
	return
    state["LoadTimedOut"] = timed_out
    if not state["ResFail"]:
	state["ResCode"] = code
	state["ResText"] = text
    state["ResFail"] = True


def _enter_error(context, row):
    """
    ERROR entry: hold the lift (Phase 4), ask for the operator, post error.entered with the step's code.

    Implements every error step of sequences.json _100 and _300 (table steps and the generated comm-hold steps).

    Args:
	context (dict): run context.
	row (dict): the ERROR row (phase 4, error_code).

    Returns:
	None.

    Side effects: appends one write group and the event; sets LastCode, LastText.
    Tags written: none (writes LiftOUT/Phase, LiftOUT/WaitingForOperator).
    Errors: none.
    Design: DS-11 section 8 A2 (every error step writes Phase 4), DS-01 row 15 (WaitingForOperator); a comm hold posts
	    COMMHOLD 9055 in any error step it reaches (movugen.py events(), CommHold variant).
    """
    state = context["state"]
    code = _error_code(context, row)
    _write(context, "LiftOUT/Phase", row["phase"])
    _write(context, "LiftOUT/WaitingForOperator", True)
    _flush(context)
    state["LastCode"] = code
    state["LastText"] = "{0} {1}: code {2}".format(state["Step"], row["name"], code)
    _event(context, "error.entered", code, "")


def _error_code(context, row):
    """
    Give the code an error step posts.

    Args:
	context (dict): run context.
	row (dict): the ERROR row.

    Returns:
	int.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: error_code column of movulift.core.steps (call, move, result, or a number); CommHold -> 9055.
    """
    state = context["state"]
    if state["CommHold"]:
	return movulift.core.steps.CODE_COMM_HOLD
    if row["error_code"] == "call":
	return state["CallCode"]
    if row["error_code"] == "move":
	return state["MoveCode"]
    if row["error_code"] == "result":
	return state["ResCode"]
    return row["error_code"]


def _run_error(context, row):
    """
    ERROR run: wait for OperatorResume (a level), then drop WaitingForOperator and go to the reset target.

    Implements the "reset" exit of every error step of sequences.json _100 and _300.

    Args:
	context (dict): run context.
	row (dict): the ERROR row (exits reset, reset_clears).

    Returns:
	"reset" or None.

    Side effects: appends the WaitingForOperator write; clears CommHold and the members named by reset_clears.
    Tags written: none (writes LiftOUT/WaitingForOperator). Phase is not written here: it stays 4 until a step that
    writes it (DS-27).
    Errors: none.
    Design: DS-11 R7 (OperatorResume drives every reset; level, no one-shot); -85/-65 reset clears the counter and the
	    alarm; -150/-130 reset clears ResFail and ResTxt; the reset clears the comm hold flag (movugen.py).
    """
    state = context["state"]
    if not (_is_true(_lift_input(context, "OperatorResume")) and state["ResumeArmed"]):
	return None  # no reset, or a reset still held from the last one (edge guard, WO_MVP_INTEGRATE item 5)
    state["ResumeArmed"] = False
    _write(context, "LiftOUT/WaitingForOperator", False)
    _flush(context)
    state["CommHold"] = False
    if row["reset_clears"] == "validation":
	state["ValidationFailures"] = 0
	state["ValAlarm"] = False
    elif row["reset_clears"] == "result":
	state["ResFail"] = False
	state["ResText"] = ""
    return "reset"


def _enter_done(context, row):
    """
    DONE entry: post mission.done; the pickup leg keeps the mission for the deliver leg, the deliver leg frees it.

    Implements sequences.json _100 step 190 and _300 step 170 (Done).

    Args:
	context (dict): run context.
	row (dict): the DONE row.

    Returns:
	None.

    Side effects: appends the event and, for the deliver leg, the Mission release writes; sets LoadOnLift (pickup).
    Tags written: none (writes Mission/Owner, Mission/TaskType for the deliver leg).
    Errors: none.
    Design: step 190 "do" OTL LoadOnLift; step 170 "do" (release the mission if owned); event mission.done (text
	    missionId).
    """
    _event(context, "mission.done", 0, _mission(context).get("MissionId") or "")
    if context["kind"] == movulift.core.steps.LEG_PICKUP:
	context["state"]["LoadOnLift"] = True
    else:
	_release_mission(context)


def _run_done(context, row):
    """
    DONE run: go back to Init.

    Implements the "ok" exit of _100 step 190 and _300 step 170.

    Args:
	context (dict): run context.
	row (dict): the DONE row.

    Returns:
	"ok".

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: sequences.json DONE exits (to 0).
    """
    return "ok"


# The dispatch table: handler name (the "handler" column of the step tables) -> (enter function, run function).
HANDLERS = {
    "init": (_enter_init, _run_init),
    "idle": (None, _run_idle),
    "grant_trig": (None, _run_grant_trig),
    "grant_wait": (None, _run_grant_wait),
    "delay": (None, _run_delay),
    "validate": (None, _run_validate),
    "checkpoint_trig": (None, _run_checkpoint_trig),
    "checkpoint_wait": (None, _run_checkpoint_wait),
    "validation_fail": (None, _run_validation_fail),
    "lift_cmd": (_enter_lift_cmd, _run_lift_cmd),
    "lift_wait": (None, _run_lift_wait),
    "error": (_enter_error, _run_error),
    "done": (_enter_done, _run_done),
}
