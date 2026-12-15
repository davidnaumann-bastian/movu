"""
movulift.core.steps: the step tables of the pickup and deliver legs, and the constants the legs use.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.steps), section 5 (behaviour carried over), D6 (tables with a cite on every row).
	Transcribed from MovuLift 02-Deliverables/src/sequences.json (read-only; sha256 7a185d46...a48c): sequence
	_100_SQ_Pickup and _300_SQ_Deliver, every step, exit, timer, comm-hold step and reset target. Phase codes DS-11 D1;
	Phase after a reset DS-27 / Set A reference/commok-and-channel-severity.md "Phase after every reset" (pin 6bf2802).
Used by: movulift.core.legs (the step machine), offline tests, later the tag generator (LEG_STATE_FIELDS, MISSION_FIELDS).
Tags read/written: none (pure data).

How to read a step table
------------------------
Each table maps a step number to one row (a dict). Positive steps are work steps, negative steps are error steps (the
lift waits for the operator). The keys of a row:
    name       the step name in sequences.json.
    kind       the sequences.json kind: INIT, IDLE, TRIG, WAIT, ERROR, DELAY, ACT, LIFT_CMD, LIFT_WAIT, DONE.
    handler    which handler of movulift.core.legs runs the step (one small function per handler).
    phase      LiftOUT.Phase written when the step is entered, or None (the step writes no Phase: DS-27).
    comm_hold  True: while a mission is active, CommOK false sends this step to its error twin -step (DS-11 R8, A1).
    error_code for ERROR rows: the code posted by error.entered. A number, or "call" (the class of the failed call, or the
	       body-builder code), "move" (the move failure code 9052/9053), "result" (the first result failure code).
	       A comm hold posts COMMHOLD 9055 instead, in every error step it reaches.
    exits      exit label -> target step. ERROR rows have one exit, "reset" (the operator reset target).
    call       TRIG/WAIT rows: which call of the leg (CALLS below).
    plus per handler: delay_key / timeout_key (a Config/Area key, ms), signal (LiftIN member prefix), slot ("move" or
	       "result": which failure record the wait fills), checkpoint (Mission.LastCheckpoint on a 200),
	       event_code (the checkpoint.* event code), reset_clears ("validation" or "result"), publish (move command).
Error rows marked "comm hold (generated)" are the rows the PLC generator adds for comm_hold steps that have no table
error step (movugen.py comm_hold_steps); they are written out here so a reader sees every step.
"""

# ---------------------------------------------------------------------------------------------------------------------
# Leg kinds, request roles and Mission/Owner values (DS-IGN-03 section 2 core.legs; section 6: Owner as text).
# ---------------------------------------------------------------------------------------------------------------------
LEG_PICKUP = "pickup"
LEG_DELIVER = "deliver"
LEG_KINDS = (LEG_PICKUP, LEG_DELIVER)
OWNER_NONE = ""  # Mission/Owner when no leg holds the mission (the build's Owner 0)

# Folder of each leg's state below Movu/<area>/ (DS-IGN-03 section 3: Leg/Pickup, Leg/Deliver).
LEG_FOLDER = {LEG_PICKUP: "Leg/Pickup", LEG_DELIVER: "Leg/Deliver"}

# Mission/TaskType (UDT_Movu_Mission.TaskType: 1 Pickup, 2 Delivery; movugen.py DSP TASK_PICKUP, TASK_DELIVERY).
TASK_TYPE = {LEG_PICKUP: 1, LEG_DELIVER: 2}

# ---------------------------------------------------------------------------------------------------------------------
# LiftOUT.Phase codes (DS-11 D1; movugen.py DSP PHASE_*). Both legs share the one Phase member.
# ---------------------------------------------------------------------------------------------------------------------
PHASE = {"IDLE": 0, "MOVE": 1, "RECEIVE": 2, "SEND": 3, "HOLD": 4}
PHASE_IDLE = PHASE["IDLE"]
PHASE_MOVE = PHASE["MOVE"]
PHASE_RECEIVE = PHASE["RECEIVE"]
PHASE_SEND = PHASE["SEND"]
PHASE_HOLD = PHASE["HOLD"]  # every error step writes it (DS-11 section 8 A2)

# ---------------------------------------------------------------------------------------------------------------------
# Sequence error codes (MovuLift error_map.json, tenth slice; also in movulift.core.codes.ERROR_CODES).
# ---------------------------------------------------------------------------------------------------------------------
CODE_SEQ_TIMEOUT = 9052  # SEQTIMEOUT: a lift wait step timed out (MoveTimeout, LoadTimeout)
CODE_LIFT_FAILURE = 9053  # LIFTFAIL: the lift reported a Failure at a checkpoint
CODE_ABORT = 9054  # SEQABORT: operator abort of a mission (engine.abort code)
CODE_COMM_HOLD = 9055  # COMMHOLD: CommOK was false during a mission (comm hold)
CODE_VALIDATION_LIMIT = 9056  # VALLIMIT: the validation failure limit was reached

# Timeout text sent as the Failure message (movugen.py:540 ETXT_SEQTIMEOUT; "<code>: <text>" form).
TEXT_SEQ_TIMEOUT = "9052: lift wait step timed out"

# ---------------------------------------------------------------------------------------------------------------------
# Reply classes the legs branch on (17-row table classes; movugen.py DSP CLASS_OK, CLASS_422, CLASS_PARSE).
# ---------------------------------------------------------------------------------------------------------------------
CLASS_OK = 1  # 2xx
CLASS_UNPROCESSABLE = 2  # 422: on a grant poll = "ask again after GrantPollInterval"
CLASS_PARSE = 9  # a reply that could not be read (also posted by the leg for an unreadable 422 body, FAILCKP R2)

# ---------------------------------------------------------------------------------------------------------------------
# Checkpoint codes: the checkpoint.* event Code (movugen.py DSP CKP_*, the same on both legs) and the
# Mission.LastCheckpoint value written on a 200 (pickup 1-3, deliver 1, 4, 5: DSP LASTCKP_DEST_*; Set B data model).
# ---------------------------------------------------------------------------------------------------------------------
CHECKPOINT_VALIDATION = 1
CHECKPOINT_MOVED = 2
CHECKPOINT_RESULT = 3
CHECKPOINT_DEST_MOVED = 4
CHECKPOINT_DEST_RESULT = 5

# LiftIN.LiftStatus value Idle (movugen.py DSP LIFT_IDLE; the grant needs it).
LIFT_STATUS_IDLE = 1

# Request states of a Movu_Request record (Set B reference/tag-and-data-model.md Movu_Request.State, in that order).
# ARCHITECT-REVIEW: Set B names the states but not their integer coding; the worker order owns the coding. The legs
# accept the name or its 0-based index in this tuple (movulift.core.legs._record_state).
REQUEST_STATES = ("Idle", "Requested", "InFlight", "Backoff", "Done", "Error", "Cancelled", "RequesterFault")
REQUEST_ACTIVE_STATES = ("Requested", "InFlight", "Backoff")  # the call is still pending
REQUEST_FINAL_STATES = ("Done", "Error", "Cancelled", "RequesterFault")  # the requester reads it and releases it

# After an abort cancel, how long a leg keeps its cancelled record before it releases it when the worker has not
# answered with Cancelled (10 worker runs at the D3 100 ms period). ARCHITECT-REVIEW: gives the worker time to see the
# Cancel on a record that had already finished (the Q47 case: a grant 5xx, then an abort; DS-IGN-03 section 5).
CANCEL_ACK_WAIT_MS = 1000

# ---------------------------------------------------------------------------------------------------------------------
# The calls of each leg: call name -> route key of movulift.core.routes.ROUTES. Every call uses the leg's own request
# record (role = leg kind), one call at a time (DS-IGN-03 section 2, LEGS order).
# ---------------------------------------------------------------------------------------------------------------------
CALLS = {
    LEG_PICKUP: {
	"grant": "lift-pickup",  # sequences.json _100 calls.pickup (ROUTE_LIFT_PICKUP, priority 4)
	"validation": "mission-validation",  # _100 calls.validation (priority 1)
	"moved": "lift-moved",  # _100 calls.moved (priority 1)
	"result": "mission-result",  # _100 calls.result (priority 1)
    },
    LEG_DELIVER: {
	"grant": "lift-delivery",  # sequences.json _300 calls.delivery (ROUTE_LIFT_DELIVERY, priority 4)
	"validation": "mission-validation",  # _300 calls.validation
	"moved": "lift-moved",  # _300 calls.moved
	"result": "mission-result",  # _300 calls.result
    },
}

# ---------------------------------------------------------------------------------------------------------------------
# Leg state record (UDT Movu_LegState, one per leg in Movu/<area>/Leg/<Pickup|Deliver>): member -> default value.
# DS-IGN-03 section 3 names Step, StepEnterMs, LastCode, LastText, ValidationFailures, CommHold. ARCHITECT-REVIEW: the
# members after CommHold are added here because the step machine must carry them from one timer run to the next (the
# build keeps them as program tags Pickup_ValOK, Pickup_MoveFail, Pickup_ResCode, ... : sequences.json "tags").
# Kept as an ordered tuple so a tag generator can emit the members in this order.
# ---------------------------------------------------------------------------------------------------------------------
LEG_STATE_FIELDS = (
    ("Step", 0),  # current step of the step table
    ("StepEnterMs", 0),  # wall clock (epoch ms) when the step was entered; DELAY and LIFT_WAIT timers count from it
    ("StepEntered", False),  # False until the entry actions of Step have run (first run after a restart)
    ("LastCode", 0),  # code posted by the last error.entered
    ("LastText", ""),  # human text of the last error step entered
    ("ValidationFailures", 0),  # consecutive validation failures (DS-11 R5; build Pickup_ValFails)
    ("CommHold", False),  # a comm hold sent the leg to its error step (build Pickup_CommHold)
    ("ValAlarm", False),  # a validation failure since the last success (DS-11 R5; build ValAlarm)
    ("ValOk", False),  # result of the Validate step (build ValOK)
    ("ValCode", 0),  # its code, 0 or 91xx/90xx (build ValCode)
    ("ValText", ""),  # its text "<code>: <text>" (build ValTxt)
    ("MoveFail", False),  # the move failed or timed out; lift-moved reports Failure (build MoveFail)
    ("MoveTimedOut", False),  # the move wait timed out (build MoveTmo)
    ("MoveCode", 0),  # 9052 timeout or 9053 lift Failure (build MoveCode)
    ("MoveText", ""),  # lift-moved Failure text (build MoveTxt)
    ("ResFail", False),  # load or mission-done failed or timed out; mission-result reports Failure (build ResFail)
    ("LoadTimedOut", False),  # the load wait timed out (build LoadTmo)
    ("ResCode", 0),  # code of the FIRST result failure (build ResCode)
    ("ResText", ""),  # text of the first result failure (build ResTxt)
    ("LoadOnLift", False),  # pickup only: the pickup finished and handed the mission to the deliver leg (build LoadOnLift)
    ("CallCode", 0),  # class of the last failed call, or the body-builder code when no call was made
    ("RecordHeld", False),  # the leg has raised or cancelled its request record and not yet released it
    ("CancelSent", False),  # the leg wrote Cancel on its record
    ("CancelSentMs", 0),  # when it wrote Cancel
)

# Leg state kept between runs but NOT written to tags (no Movu_LegState member; the runtime keeps the whole leg state in
# its control store, WO_MVP_INTEGRATE item 1). Operator edge guard (WO_MVP_INTEGRATE item 5): a held OperatorResume or
# OperatorAbort acts once; the leg acts on it again only after it has read the input exactly false. PLC change C-2 holds
# Resume until WaitingForOperator drops; this guard keeps a held bit from re-sending a failing call every run either way.
# ARCHITECT-REVIEW: not mirrored to tags so the Movu_LegState UDT (GEN order) needs no new member; add them to
# LEG_STATE_FIELDS (and the UDT) if a human should watch them.
LEG_MEMORY_FIELDS = (
    ("ResumeArmed", True),  # OperatorResume was seen false since the last reset acted on (True at start: first reset works)
    ("AbortArmed", True),  # OperatorAbort was seen false since the last abort acted on
)

# Mission record (UDT Movu_Mission in Movu/<area>/Mission): member -> default value. Written only by the leg that owns
# it; Owner "" = free. ARCHITECT-REVIEW: Set B lists Owner, MissionId, Destination, IntendedDelivery, HandlingType,
# LastCheckpoint; the members after LastCheckpoint carry the build's Movu_ActiveMission trace members (TaskType,
# Received, LastCheckpointAt, Barcode, Position) as integer epoch ms and text.
MISSION_FIELDS = (
    ("Owner", OWNER_NONE),
    ("MissionId", ""),  # int64 as decimal text (never a float)
    ("Destination", ""),
    ("IntendedDelivery", ""),
    ("HandlingType", 0),  # 1 Pallet, 2 Shuttle, 3 LoadedShuttle
    ("LastCheckpoint", 0),
    ("TaskType", 0),
    ("ReceivedMs", 0),
    ("LastCheckpointAtMs", 0),
    ("Barcode", ""),  # barcode sent with the grant call (trace; "" for pickup)
    ("Position", ""),  # position sent with the last checkpoint call (trace)
)

# LiftOUT destination members cleared by the Init step (sequences.json step 0 "do", order Z3d) and published by the move
# step (DS-14 I9, DS-20 L-4): name -> cleared value.
DESTINATION_CLEARED = (
    ("DestKind", 0),
    ("DestLevel", 0),
    ("DestPosIdx", -1),
    ("DestPos", 0),
    ("DestLiftId", ""),
    ("DestSide", 0),
    ("DestMode", 0),
)


def _row(name, kind, handler, exits, **details):
    """
    Build one step-table row (a dict) from its name, kind, handler, exits and handler details.

    Args:
	name (str): the sequences.json step name.
	kind (str): the sequences.json step kind.
	handler (str): key of the handler table in movulift.core.legs.
	exits (dict): exit label -> target step.
	details: optional row keys (phase, comm_hold, error_code, call, delay_key, timeout_key, signal, slot,
	    checkpoint, event_code, reset_clears, publish).

    Returns:
	dict: the row with every key present (absent details are None, comm_hold False, publish False).

    Side effects: none.  Tags written: none.
    Errors: raises ValueError for a detail key that is not a row key (a typing error in a table).
    Design: DS-IGN-03 section 2 (step -> name, phase, kind, comm_hold, error_code), extended with the handler details.
    """
    row = {"name": name, "kind": kind, "handler": handler, "exits": exits, "phase": None, "comm_hold": False,
	   "error_code": None, "call": None, "delay_key": None, "timeout_key": None, "signal": None, "slot": None,
	   "checkpoint": None, "event_code": None, "reset_clears": None, "publish": False}
    for key in details:
	if key not in row:
	    raise ValueError("unknown step row key " + key)
	row[key] = details[key]
    return row


def _comm_hold_row(step):
    """
    Build the error row the PLC generator adds for a comm-hold step that has no table error step.

    Args:
	step (int): the reset target (the work step itself, or the LIFT_CMD before a LIFT_WAIT: reset_to).

    Returns:
	dict: an ERROR row, Phase 4, code COMMHOLD, one exit "reset" -> step.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: movugen.py comm_hold_steps (DS-11 R8, D10, section 8 A1, A2); Set A commok page "Phase after every reset".
    """
    return _row("Comm hold", "ERROR", "error", {"reset": step}, phase=PHASE_HOLD, error_code=CODE_COMM_HOLD)


def _pickup_steps():
    """
    Build the pickup step table (sequences.json _100_SQ_Pickup, 27 table steps plus 7 generated comm-hold steps).

    Args: none.

    Returns:
	dict: step number -> row.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: sequences.json _100_SQ_Pickup steps; comm_hold.steps [60..180], reset_to {140: 130}; DS-11 section 2.
    """
    return {
	0: _row("Init", "INIT", "init", {"ok": 10}, phase=PHASE_IDLE),  # clear command and Dest*, drain the record
	10: _row("Idle", "IDLE", "idle", {"grant": 20}),  # wait the _080 grant conditions
	20: _row("Grant trig", "TRIG", "grant_trig", {"ok": 30, "fail": -30}, call="grant"),  # lift-pickup
	30: _row("Grant wait", "WAIT", "grant_wait", {"mission": 60, "poll": 35, "fail": -30}, call="grant"),
	-30: _row("Grant fail", "ERROR", "error", {"reset": 20}, phase=PHASE_HOLD, error_code="call"),
	35: _row("Poll gap", "DELAY", "delay", {"ok": 10}, delay_key="GrantPollInterval"),
	60: _row("Validate", "ACT", "validate", {"ok": 70}, comm_hold=True),
	-60: _comm_hold_row(60),  # comm hold (generated)
	70: _row("Validation trig", "TRIG", "checkpoint_trig", {"ok": 80, "fail": -80}, call="validation",
		 comm_hold=True),
	-70: _comm_hold_row(70),  # comm hold (generated)
	80: _row("Validation wait", "WAIT", "checkpoint_wait", {"success": 90, "failure_reported": 85, "fail": -80},
		 call="validation", comm_hold=True, checkpoint=CHECKPOINT_VALIDATION,
		 event_code=CHECKPOINT_VALIDATION),
	-80: _row("Validation fail", "ERROR", "error", {"reset": 70}, phase=PHASE_HOLD, error_code="call"),
	85: _row("Validation fail", "ACT", "validation_fail", {"below_limit": 87, "limit": -85}),
	-85: _row("Validation limit", "ERROR", "error", {"reset": 10}, phase=PHASE_HOLD,
		  error_code=CODE_VALIDATION_LIMIT, reset_clears="validation"),
	87: _row("Retry delay", "DELAY", "delay", {"ok": 10}, delay_key="ValidationRetryTime"),
	90: _row("Move", "LIFT_CMD", "lift_cmd", {"ok": 100}, phase=PHASE_MOVE, publish=True, comm_hold=True),
	-90: _comm_hold_row(90),  # comm hold (generated)
	100: _row("Move wait", "LIFT_WAIT", "lift_wait", {"ok": 110, "fail": 110, "timeout": 110},
		  signal="MovedToPosition", timeout_key="MoveTimeout", slot="move", comm_hold=True),
	-100: _row("Move failure", "ERROR", "error", {"reset": 90}, phase=PHASE_HOLD, error_code="move"),
	110: _row("Moved trig", "TRIG", "checkpoint_trig", {"ok": 120, "fail": -120}, call="moved", comm_hold=True),
	-110: _comm_hold_row(110),  # comm hold (generated)
	120: _row("Moved wait", "WAIT", "checkpoint_wait", {"success": 130, "failure_reported": -100, "fail": -120},
		  call="moved", comm_hold=True, checkpoint=CHECKPOINT_MOVED, event_code=CHECKPOINT_MOVED),
	-120: _row("Moved fail", "ERROR", "error", {"reset": 110}, phase=PHASE_HOLD, error_code="call"),
	130: _row("Load on", "LIFT_CMD", "lift_cmd", {"ok": 140}, phase=PHASE_RECEIVE, comm_hold=True,
		  reset_clears="result"),
	-130: _comm_hold_row(130),  # comm hold (generated)
	140: _row("Load wait", "LIFT_WAIT", "lift_wait", {"ok": 150, "fail": 150, "timeout": 150},
		  signal="LoadReceived", timeout_key="LoadTimeout", slot="result", comm_hold=True),
	-140: _comm_hold_row(130),  # comm hold (generated); reset_to {140: 130}: re-issue the load command
	150: _row("Done wait", "LIFT_WAIT", "lift_wait", {"ok": 170, "fail": 170}, signal="MissionDone",
		  slot="result", comm_hold=True),  # no timeout (DS-11 R17)
	-150: _row("Result failure", "ERROR", "error", {"reset": 130}, phase=PHASE_HOLD, error_code="result",
		   reset_clears="result"),
	170: _row("Result trig", "TRIG", "checkpoint_trig", {"ok": 180, "fail": -180}, call="result", comm_hold=True),
	-170: _comm_hold_row(170),  # comm hold (generated)
	180: _row("Result wait", "WAIT", "checkpoint_wait", {"success": 190, "failure_reported": -150, "fail": -180},
		  call="result", comm_hold=True, checkpoint=CHECKPOINT_RESULT, event_code=CHECKPOINT_RESULT),
	-180: _row("Result fail", "ERROR", "error", {"reset": 170}, phase=PHASE_HOLD, error_code="call"),
	190: _row("Done", "DONE", "done", {"ok": 0}),  # LoadOnLift: keep the mission for the deliver leg
    }


def _deliver_steps():
    """
    Build the deliver step table (sequences.json _300_SQ_Deliver, 27 table steps plus 7 generated comm-hold steps).

    Args: none.

    Returns:
	dict: step number -> row.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: sequences.json _300_SQ_Deliver steps; comm_hold.steps [40..160], reset_to {120: 110}; DS-11 section 2,
	    section 8 A11, A12 (loop targets go to 10).
    """
    return {
	0: _row("Init", "INIT", "init", {"ok": 10}, phase=PHASE_IDLE),
	10: _row("Idle", "IDLE", "idle", {"grant": 20}),
	20: _row("Delivery trig", "TRIG", "grant_trig", {"ok": 30, "fail": -30}, call="grant"),  # lift-delivery
	30: _row("Delivery wait", "WAIT", "grant_wait", {"mission": 40, "poll": 25, "fail": -30}, call="grant"),
	-30: _row("Delivery fail", "ERROR", "error", {"reset": 20}, phase=PHASE_HOLD, error_code="call"),
	25: _row("Poll gap", "DELAY", "delay", {"ok": 10}, delay_key="GrantPollInterval"),
	40: _row("Validate", "ACT", "validate", {"ok": 50}, comm_hold=True),
	-40: _comm_hold_row(40),  # comm hold (generated)
	50: _row("Validation trig", "TRIG", "checkpoint_trig", {"ok": 60, "fail": -60}, call="validation",
		 comm_hold=True),
	-50: _comm_hold_row(50),  # comm hold (generated)
	60: _row("Validation wait", "WAIT", "checkpoint_wait", {"success": 70, "failure_reported": 65, "fail": -60},
		 call="validation", comm_hold=True, checkpoint=CHECKPOINT_VALIDATION,
		 event_code=CHECKPOINT_VALIDATION),
	-60: _row("Validation fail", "ERROR", "error", {"reset": 50}, phase=PHASE_HOLD, error_code="call"),
	65: _row("Validation fail", "ACT", "validation_fail", {"below_limit": 67, "limit": -65}),
	-65: _row("Validation limit", "ERROR", "error", {"reset": 10}, phase=PHASE_HOLD,
		  error_code=CODE_VALIDATION_LIMIT, reset_clears="validation"),
	67: _row("Retry delay", "DELAY", "delay", {"ok": 10}, delay_key="ValidationRetryTime"),
	70: _row("Move", "LIFT_CMD", "lift_cmd", {"ok": 80}, phase=PHASE_MOVE, publish=True, comm_hold=True),
	-70: _comm_hold_row(70),  # comm hold (generated)
	80: _row("Move wait", "LIFT_WAIT", "lift_wait", {"ok": 90, "fail": 90, "timeout": 90},
		 signal="MovedToPosition", timeout_key="MoveTimeout", slot="move", comm_hold=True),
	-80: _row("Move failure", "ERROR", "error", {"reset": 70}, phase=PHASE_HOLD, error_code="move"),
	90: _row("Moved trig", "TRIG", "checkpoint_trig", {"ok": 100, "fail": -100}, call="moved", comm_hold=True),
	-90: _comm_hold_row(90),  # comm hold (generated)
	100: _row("Moved wait", "WAIT", "checkpoint_wait", {"success": 110, "failure_reported": -80, "fail": -100},
		  call="moved", comm_hold=True, checkpoint=CHECKPOINT_DEST_MOVED, event_code=CHECKPOINT_MOVED),
	-100: _row("Moved fail", "ERROR", "error", {"reset": 90}, phase=PHASE_HOLD, error_code="call"),
	110: _row("Load off", "LIFT_CMD", "lift_cmd", {"ok": 120}, phase=PHASE_SEND, comm_hold=True,
		  reset_clears="result"),
	-110: _comm_hold_row(110),  # comm hold (generated)
	120: _row("Load off wait", "LIFT_WAIT", "lift_wait", {"ok": 130, "fail": 130, "timeout": 130},
		  signal="LoadSent", timeout_key="LoadTimeout", slot="result", comm_hold=True),
	-120: _comm_hold_row(110),  # comm hold (generated); reset_to {120: 110}: re-issue the load-off command
	130: _row("Done wait", "LIFT_WAIT", "lift_wait", {"ok": 150, "fail": 150}, signal="MissionDone",
		  slot="result", comm_hold=True),  # no timeout (DS-11 R17)
	-130: _row("Result failure", "ERROR", "error", {"reset": 110}, phase=PHASE_HOLD, error_code="result",
		   reset_clears="result"),
	150: _row("Result trig", "TRIG", "checkpoint_trig", {"ok": 160, "fail": -160}, call="result", comm_hold=True),
	-150: _comm_hold_row(150),  # comm hold (generated)
	160: _row("Result wait", "WAIT", "checkpoint_wait", {"success": 170, "failure_reported": -130, "fail": -160},
		  call="result", comm_hold=True, checkpoint=CHECKPOINT_DEST_RESULT, event_code=CHECKPOINT_RESULT),
	-160: _row("Result fail", "ERROR", "error", {"reset": 150}, phase=PHASE_HOLD, error_code="call"),
	170: _row("Done", "DONE", "done", {"ok": 0}),  # clear the mission record
    }


# The two tables (built once at module load: plain literals, no work outside this module).
PICKUP_STEPS = _pickup_steps()
DELIVER_STEPS = _deliver_steps()
STEPS = {LEG_PICKUP: PICKUP_STEPS, LEG_DELIVER: DELIVER_STEPS}

# Step numbers the legs and the grant rules name (sequences.json: step 0 Init, step 10 Idle in both legs).
STEP_INIT = 0
STEP_IDLE = 10  # a leg in any other step is "in progress" (the build's Out_SequenceInProgress)

# Comm-hold step lists exactly as sequences.json comm_hold.steps (rows above carry comm_hold True for these).
COMM_HOLD_STEPS = {
    LEG_PICKUP: (60, 70, 80, 90, 100, 110, 120, 130, 140, 150, 170, 180),
    LEG_DELIVER: (40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 150, 160),
}
