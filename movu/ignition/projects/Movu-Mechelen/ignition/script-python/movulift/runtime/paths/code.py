"""
movulift.runtime.paths: every tag path of the integration layer, spelled in one place; member lists; globals keys.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default, root folder Movu.
Design: DS-IGN-03 section 3 (tag folders), D4 (globals keys), D11 (area kinds), D13 (request writers); Set B
reference/tag-and-data-model.md Movu_Request (:179-199) and Movu_ChannelState (:203-212) member tables (pin 6bf2802).
Used by: every movulift.runtime module (and runtime tests). Nothing else spells a tag path.
Tags read/written: none (pure text building).

Array convention (Architect ruling 2026-12-12, the tag generator builds tags this way): no tag name has brackets. An array
element Member[k] is the tag Member_kk (two digits, LiftOUT/Pos_Disabled_03); a UDT array element Pos[k] is the folder
Pos_kk (LiftIN/Pos_02/PositionStatus). Core code writes "X[k]"; indexed_name() is the one translation.
"""
import re

# "Name[k]" inside a relative path (core action paths use this form).
INDEXED_SEGMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\[([0-9]+)\]")

# Tag provider and root folder (DS-IGN-03 target line and section 3).
PROVIDER = "[default]"  # GENERATED: site TagProvider
ROOT_FOLDER = "Movu-Mechelen"  # GENERATED: site RootFolder

# Names that may not be area names because they are folders of their own under Movu/ (DS-IGN-03 section 3).
RESERVED_AREA_NAMES = ("Config", "Run", "Channel")

# Request roles (DS-IGN-03 section 3). The channel-level health record has its own fixed name.
ROLE_PICKUP = "pickup"
ROLE_DELIVER = "deliver"
ROLE_STATUS = "status"
ROLE_POLL = "poll"
ROLE_LOADMOVED = "loadmoved"
ROLE_POSDIR = "posdir"
REQUEST_ROLES = (ROLE_PICKUP, ROLE_DELIVER, ROLE_STATUS, ROLE_POLL, ROLE_LOADMOVED, ROLE_POSDIR)
HEALTH_RECORD_NAME = "Channel_health"

# Which request records an area of each kind owns. ARCHITECT-REVIEW: DS-IGN-03 section 3 lists the roles but not per
# kind; a non-lift area (D11) has no mission legs, no heartbeat and no load-moved, so it gets poll and posdir only.
ROLES_BY_KIND = {
	"lift": (ROLE_PICKUP, ROLE_DELIVER, ROLE_STATUS, ROLE_POLL, ROLE_LOADMOVED, ROLE_POSDIR),
	"nonlift": (ROLE_POLL, ROLE_POSDIR),
}

# Machine contract folder names per area kind (DS-IGN-03 section 3, D5).
IN_FOLDER_BY_KIND = {"lift": "LiftIN", "nonlift": "NonLiftIN"}
OUT_FOLDER_BY_KIND = {"lift": "LiftOUT", "nonlift": "NonLiftOUT"}

# Leg folder names below Movu/<area>/Leg (DS-IGN-03 section 3).
LEG_FOLDER_BY_KIND = {"pickup": "Pickup", "deliver": "Deliver"}

# Movu_Request members (Set B tag-and-data-model.md :179-199), plus one Set B-on-Ignition addition:
#   RequestedAt (int, epoch ms, worker): when the worker saw the request (Idle -> Requested); feeds OldestAgeMs.
#   ARCHITECT-REVIEW: RequestedAt is not in the Set B member table; OldestAgeMs (Set B worker step 11) needs a start time.
# AreaIdx is not used: the area is the part of the record name before the last "_" (record_name()).
# DS-IGN-03 D8/D13 amendment (2026-12-12, bench T-36): Seq (requester) and ServedSeq (worker). A requester may submit the next
# call directly on a finished record (Req still set) by writing the call fields and raising Seq; the worker accepts it as a
# new request when Seq differs from ServedSeq (runtime.requests.submit_next, runtime.worker._advance_states).
REQUEST_REQUESTER_MEMBERS = ("Priority", "PositionIdx", "Method", "Resource", "Body", "Prepared", "Req", "Cancel", "Seq")
REQUEST_WORKER_MEMBERS = ("State", "NotBefore", "RetryIntervalMs", "Failing", "Warning", "HoldFailing", "Attempt",
						  "Generation", "StartTime", "RequestedAt", "HttpStatus", "Class", "Code", "Unknown", "Reply",
						  "DurationMs", "ServedSeq")
# Largest Seq value (Int4); the next value after it is 1 (0 is the value of a record that never had a direct submit).
REQUEST_SEQ_MAX = 2147483647
REQUEST_MEMBERS = REQUEST_REQUESTER_MEMBERS + REQUEST_WORKER_MEMBERS

# Bench-only PLC mock for the Lift1 conveyor-to-lift handoff. These are OPC item paths, not
# [default] tag-provider paths. Keep this list aligned with studio5000/Movu_ConveyorToLift_Mock.L5X.
PLC_MOCK_OPC_SERVER = "Ignition OPC UA Server"
PLC_MOCK_PROGRAMS = ("Lift1",)
PLC_MOCK_PALLET_DELETE_ITEMS = {
    "Lift1": "ns=1;s=[MovuMechelenPLC]Lift1Conveyor_ZoneIO.IN.HMI_B_ManualDeletePallet",
}
PLC_MOCK_BARCODE_ROOTS = {
    "Lift1": (
        "ns=1;s=[MovuMechelenPLC]Movu_IL1_LiftIN.LoadBarcode",
        "ns=1;s=[MovuMechelenPLC]Movu_IL1_LiftIN.LoadCurrentBarcode",
    ),
}
PLC_MOCK_REASON_ITEMS = {
    "Lift1": "ns=1;s=[MovuMechelenPLC]Movu_IL1_LiftIN.LoadMoved_ReasonCode",
}
PLC_MOCK_MEMBERS = (
	"Mock_Enable", "Mock_Start", "Mock_Reset", "Mock_AutoCycle", "Mock_Busy",
	"Mock_Complete", "Mock_Error", "Mock_State", "Mock_StateTime",
	"Mock_CycleCount", "Mock_ErrorCode", "Mock_TimeoutScans",
	"Mock_HandshakeDelayScans", "Mock_DeadlineScans")
PLC_MOCK_MISSION_TAGS = {"Lift1": "Movu_IL1_LiftOUT"}
PLC_MOCK_MISSION_MEMBERS = ("MissionReady", "Busy", "Done", "Error", "Phase")

# Movu_Request State values (Set B: Idle, Requested, InFlight, Backoff, Done, Error, Cancelled, RequesterFault).
# ARCHITECT-REVIEW: the numbers are a choice of this build (Set B names the states, not their numbers).
STATE_IDLE = 0
STATE_REQUESTED = 1
STATE_IN_FLIGHT = 2
STATE_BACKOFF = 3
STATE_DONE = 4
STATE_ERROR = 5
STATE_CANCELLED = 6
STATE_REQUESTER_FAULT = 7
STATE_NAMES = {0: "Idle", 1: "Requested", 2: "InFlight", 3: "Backoff", 4: "Done", 5: "Error", 6: "Cancelled",
			   7: "RequesterFault"}
FINISHED_STATES = (STATE_DONE, STATE_ERROR, STATE_CANCELLED, STATE_REQUESTER_FAULT)

# Movu_ChannelState members written by the worker (Set B :203-212). LastServed[p] is one text member per priority
# 1..5 holding the record name served last (ARCHITECT-REVIEW: Set B gives an integer per priority, not a layout).
# Not built in wave 1: UtilPct, SecondsInError and per-endpoint counters (Set B publish-health; not in the WORKER order).
# ServiceHealthy and the heartbeat/health counters are written by the status sequence (runtime.control), not here.
PRIORITY_LEVELS = (1, 2, 3, 4, 5)
CHANNEL_STATE_WORKER_MEMBERS = ("Severity", "SevPosted", "ClampIntervalMs", "CommOK", "QueueDepth", "OldestAgeMs",
								"WorkerLastRunMs", "WorkerRunMs", "LastServedP1", "LastServedP2", "LastServedP3",
								"LastServedP4", "LastServedP5")

# Channel configuration members (DS-IGN-03 section 3, Movu/Config/Channel/<ch>); TestMockStatus and TestMockRoutes are the
# bench-only mock lever (WO_MVP_FIX2 item 4, core.config._check_test_levers).
CHANNEL_CONFIG_MEMBERS = ("Enabled", "Scheme", "Host", "Port", "ConnectTimeoutMs", "ReadTimeoutMs", "CallWatchdogMs",
						  "HttpVersion", "RetryInterval0", "RetryFactor", "RetryIntervalMax", "HealthInterval",
						  "UserAgent", "LogLevel", "TestMockStatus", "TestMockRoutes")

# Movu_HeldAlarm members (Set B tag-and-data-model.md :262). LastPostTime is epoch ms (int) in this build.
HELD_ALARM_MEMBERS = ("Active", "Code", "LastPostTime", "Count")

# getGlobals keys (DS-IGN-03 D4). The run generation is set by runtime.lifecycle.on_startup and marked stopping by
# on_shutdown; the worker returns at once when the generation is missing or stopping (Set B worker step 10).
# DS-IGN-04 D8: system.util.getGlobals() is gateway-wide, so two projects that run this library must not share keys. Every key
# starts with GLOBAL_NS: "movulift" for the default root folder "Movu" (bench keys unchanged), else "movulift.<ROOT_FOLDER>".
# This is the only place a "movulift." key literal may be spelled (an offline test greps for it).
GLOBAL_NS = "movulift" if ROOT_FOLDER == "Movu" else "movulift." + ROOT_FOLDER
GLOBAL_GENERATION = GLOBAL_NS + ".generation"
GLOBAL_STOPPING = GLOBAL_NS + ".stopping"
GLOBAL_LEASE_PREFIX = GLOBAL_NS + ".lease."
GLOBAL_HTTP_CLIENT_PREFIX = GLOBAL_NS + ".http.client."
# Shared stores of the runtime (one dict each in getGlobals): "control" (step states per area, health per channel,
# output toggles) and "journal" (event queue and rings). Key = GLOBAL_STORE_PREFIX + store name.
GLOBAL_STORE_PREFIX = GLOBAL_NS + ".store."

# Members the control timer reads every tick (WO_MVP_INTEGRATE item 1: exactly what core.legs, core.status, core.poll
# and core.loadmoved read). Names are the package UDT members (02-Deliverables/src/tags/udts/machine_contract.json).
LIFT_IN_READ_MEMBERS = ("EStopPulled", "AlarmActive", "Validated_Req", "Validated_Failure", "Validated_Error",
						"MovedToPosition_Req", "MovedToPosition_Failure", "MovedToPosition_Error", "LoadReceived_Req",
						"LoadReceived_Failure", "LoadReceived_Error", "LoadSent_Req", "LoadSent_Failure",
						"LoadSent_Error", "MissionDone_Req", "MissionDone_Failure", "MissionDone_Error",
						"OperatorResume", "OperatorAbort", "LoadPresent", "ReadyForPickup", "AutoMode", "ManualMode",
						"LiftStatus", "LoadBarcode", "LoadMoved_Req", "LoadMoved_Decline", "LoadMoved_ReasonCode",
						"LoadCurrentBarcode", "LoadCurrentPosition", "LoadLastSentBarcode", "LoadLastSentPosition")
# Read-back of outputs: written by this layer, read so a write happens only on a change (core.loadmoved, outputs).
LIFT_OUT_READ_MEMBERS = ("CommOK", "ServiceHealthy", "IntegrationHeartbeat", "LoadMovedPrompt", "LoadMoved_Done",
						 "LoadMoved_Failure")
NONLIFT_OUT_READ_MEMBERS = ("CommOK", "ServiceHealthy", "IntegrationHeartbeat")
# Zone members (ZoneIO CNV written by the PLC; MOV read back) and the plain position members (PosIN) core.poll reads.
ZONE_READ_MEMBERS = ("CNV/Full", "CNV/PalletPresent", "CNV/Fault", "CNV/MovuAlive", "CNV/Barcode", "CNV/ResetSeq",
					 "MOV/ResetAck", "MOV/Fault", "MOV/Heartbeat")
POSITION_IN_READ_MEMBERS = ("PositionStatus", "Barcode")
# Direction block PosDir of a direction position (core.posdir.is_direction_position), read every tick by core.posdir: the
# members its owners write (HMI_, CNV_, AOR_, CFG_ and the CNV_To_MOV / AOR_To_MOV blocks) and the read-back of every MOV_
# member core.posdir writes (a write happens only on a change). Names: machine_contract.json Movu_PosDir (udts.json :375).
POSDIR_READ_MEMBERS = ("HMI_Request", "HMI_Cancel", "HMI_Disable", "HMI_Target", "CNV_Disable", "AOR_Disable",
					   "CFG_Require_CNV", "CFG_Require_AOR", "CFG_RepeatSec", "CFG_CnvClearMs", "CNV_To_MOV/Clear",
					   "AOR_To_MOV/Status", "MOV_Disable", "MOV_RequestActive", "MOV_Wait_SVC", "MOV_Wait_CNV",
					   "MOV_Wait_AOR", "MOV_Ack", "MOV_Fault", "MOV_Registered", "MOV_AutoChanged", "MOV_SyncFault",
					   "MOV_SendReq", "MOV_SendDone", "MOV_CurrentDirection", "MOV_TargetDirection", "MOV_State",
					   "MOV_SetDirection", "MOV_RestoreState", "MOV_SendDirection", "MOV_SendResult", "MOV_SendHttpStatus",
					   "MOV_StateText", "MOV_ErrorText", "MOV_To_CNV/RequestActive", "MOV_To_CNV/Release",
					   "MOV_To_CNV/TargetDirection", "MOV_To_AOR/Direction")


def _join(parts):
	"""
	Join path parts below the provider root with "/".

	Args:
		parts (list of str): folder and member names, None entries skipped.

	Returns:
		str: "[default]Movu/<part>/<part>...".

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3 (provider default, root Movu).
	"""
	return PROVIDER + "/".join([ROOT_FOLDER] + [str(part) for part in parts if part is not None and part != ""])


def plc_mock_item(program, member):
	"""
	Build an OPC UA item path for a program-scoped Lift1 mock tag.

	Args:
		program (str): one of PLC_MOCK_PROGRAMS.
		member (str): one of PLC_MOCK_MEMBERS.

	Returns:
		str, for example ns=1;s=[MovuMechelenPLC]Program:Lift1.Mock_Enable.

	Errors: ValueError for unsupported inputs so an external caller cannot accidentally
		address an arbitrary PLC item.
	"""
	if program not in PLC_MOCK_PROGRAMS:
		raise ValueError("unsupported PLC mock program " + repr(program))
	if member not in PLC_MOCK_MEMBERS:
		raise ValueError("unsupported PLC mock member " + repr(member))
	return "ns=1;s=[MovuMechelenPLC]Program:" + str(program) + "." + str(member)


def plc_mock_mission_item(program, member):
	"""
	Build an OPC UA item path for the LiftOUT status used by the bench mock.

	Errors: ValueError for unsupported programs or members.
	"""
	if program not in PLC_MOCK_MISSION_TAGS:
	    raise ValueError("unsupported PLC mock mission program " + repr(program))
	if member not in PLC_MOCK_MISSION_MEMBERS:
	    raise ValueError("unsupported PLC mock mission member " + repr(member))
	return "ns=1;s=[MovuMechelenPLC]" + PLC_MOCK_MISSION_TAGS[program] + "." + str(member)


def plc_mock_pallet_delete_item(program):
	"""Return the existing bench HMI delete-pallet command for a mock program."""
	if program not in PLC_MOCK_PALLET_DELETE_ITEMS:
	    raise ValueError("unsupported PLC mock pallet-delete program " + repr(program))
	return PLC_MOCK_PALLET_DELETE_ITEMS[program]


def plc_mock_barcode_roots(program):
	"""Return the PLC string roots that must carry a simulated load barcode."""
	if program not in PLC_MOCK_BARCODE_ROOTS:
	    raise ValueError("unsupported PLC mock barcode program " + repr(program))
	return PLC_MOCK_BARCODE_ROOTS[program]


def plc_mock_reason_item(program):
	"""Return the load-moved reason code used by the simulated load."""
	if program not in PLC_MOCK_REASON_ITEMS:
	    raise ValueError("unsupported PLC mock reason program " + repr(program))
	return PLC_MOCK_REASON_ITEMS[program]





def config_site(member=None):
	"""
	Path of Movu/Config/Site or one of its members.

	Args:
		member (str or None): Name, IntegrationHeartbeatMs, LogLevel.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Config", "Site", member])


def config_channel_folder():
	"""
	Path of the folder holding one sub-folder per channel (Movu/Config/Channel).

	Args: none.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Config", "Channel"])


def config_channel(channel_name, member=None):
	"""
	Path of Movu/Config/Channel/<ch> or one of its members.

	Args:
		channel_name (str): channel name, e.g. "Main".
		member (str or None): one of CHANNEL_CONFIG_MEMBERS.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Config", "Channel", channel_name, member])


def config_area_folder():
	"""
	Path of the folder holding one sub-folder per area (Movu/Config/Area).

	Args: none.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Config", "Area"])


def config_area(area_name, member=None):
	"""
	Path of Movu/Config/Area/<area> or one of its members.

	Args:
		area_name (str): area name, e.g. "Lift1".
		member (str or None): Enabled, Kind, Channel, LiftId, GrantPollInterval, ... (DS-IGN-03 section 3).

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Config", "Area", area_name, member])


def config_position(area_name, slot_index, member=None):
	"""
	Path of Movu/Config/Area/<area>/Pos/<k> or one of its members.

	Args:
		area_name (str): area name.
		slot_index (int): 0-based slot.
		member (str or None): Name, Level, Enabled, HasZone, StaleOn..., EmptyReplyTimeMs.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Config", "Area", area_name, "Pos", int(slot_index), member])


def run_member(member=None):
	"""
	Path of Movu/Run or one of its members (StartId, Generation, ConfigValid, ConfigErrors).

	Args:
		member (str or None): member name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Run", member])


def channel_state(channel_name, member=None):
	"""
	Path of Movu/Channel/<ch>/State (UDT Movu_ChannelState) or one of its members.

	Args:
		channel_name (str): channel name.
		member (str or None): e.g. "Severity", "CommOK", "ServiceHealthy".

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Channel", channel_name, "State", member])


def requests_folder(channel_name):
	"""
	Path of the folder that holds the channel's request records (Movu/Channel/<ch>/Requests).

	Args:
		channel_name (str): channel name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Channel", channel_name, "Requests"])


def record_name(area_name, role):
	"""
	Name of one request record: "<area>_<role>" (the role key used by runtime.requests).

	Args:
		area_name (str): area name (never contains the role separator rules: roles have no "_").
		role (str): one of REQUEST_ROLES.

	Returns:
		str, e.g. "Lift1_pickup".

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3 (Requests/<area>_<role>).
	"""
	return str(area_name) + "_" + str(role)


def split_record_name(role_key):
	"""
	Split a record name into (area_name, role); the health record gives ("", "health").

	Args:
		role_key (str): record name such as "Lift1_pickup" or "Channel_health".

	Returns:
		tuple (area_name, role): split at the LAST "_" (roles contain none).

	Side effects: none.  Tags written: none.
	Errors: none (a name without "_" gives ("", name)).
	Design: DS-IGN-03 section 3.
	"""
	if role_key == HEALTH_RECORD_NAME:
		return ("", "health")
	if "_" not in role_key:
		return ("", role_key)
	area_name, role = role_key.rsplit("_", 1)
	return (area_name, role)


def request_member(channel_name, role_key, member=None):
	"""
	Path of one request record or one of its members (Movu/Channel/<ch>/Requests/<role_key>/<member>).

	Args:
		channel_name (str): channel name.
		role_key (str): record name (record_name() or HEALTH_RECORD_NAME).
		member (str or None): one of REQUEST_MEMBERS.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join(["Channel", channel_name, "Requests", role_key, member])


def indexed_name(relative_path):
	"""
	Translate every "Name[k]" in a relative path into the tag form "Name_kk" (two digits).

	Args:
		relative_path (str or None): e.g. "LiftOUT/Pos_Disabled[3]" or "LiftIN/Pos[2]/PositionStatus".

	Returns:
		str or None: e.g. "LiftOUT/Pos_Disabled_03", "LiftIN/Pos_02/PositionStatus"; None stays None.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: Architect array/path convention 2026-12-12 (module docstring).
	"""
	if relative_path is None:
		return None
	return INDEXED_SEGMENT.sub(lambda match: "{0}_{1:02d}".format(match.group(1), int(match.group(2))),
							   str(relative_path))


def area_path(area_name, relative_path=None):
	"""
	Path below Movu/<area>/ (the base of every ("write", relative_path, value) action, DS-IGN-03 section 4).

	Args:
		area_name (str): area name.
		relative_path (str or None): e.g. "LiftOUT/MissionReady", "Leg/Pickup/Step", "LiftOUT/Pos_Disabled[3]"
			(array elements are translated by indexed_name()).

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 4; Architect array/path convention.
	"""
	return _join([area_name, indexed_name(relative_path)])


def machine_in(area_name, area_kind, member=None):
	"""
	Path of the area's machine input record (LiftIN or NonLiftIN) or a member.

	Args:
		area_name (str): area name.
		area_kind (str): "lift" or "nonlift".
		member (str or None): member name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: raises KeyError for an unknown kind.
	Design: DS-IGN-03 section 3, D5, D11.
	"""
	return _join([area_name, IN_FOLDER_BY_KIND[area_kind], member])


def machine_out(area_name, area_kind, member=None):
	"""
	Path of the area's machine output record (LiftOUT or NonLiftOUT) or a member.

	Args:
		area_name (str): area name.
		area_kind (str): "lift" or "nonlift".
		member (str or None): member name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: raises KeyError for an unknown kind.
	Design: DS-IGN-03 section 3, D5, D11.
	"""
	return _join([area_name, OUT_FOLDER_BY_KIND[area_kind], member])


def zone(area_name, slot_index, member=None):
	"""
	Path of Movu/<area>/Zone/<k> (package ZoneIO) or a member such as "CNV/MovuAlive" or "MOV/Heartbeat".

	Args:
		area_name (str): area name.
		slot_index (int): 0-based slot with HasZone.
		member (str or None): member path inside ZoneIO.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join([area_name, "Zone", int(slot_index), member])


def mission(area_name, member=None):
	"""
	Path of Movu/<area>/Mission (UDT Movu_Mission) or a member.

	Args:
		area_name (str): area name.
		member (str or None): e.g. "Owner", "MissionId".

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join([area_name, "Mission", member])


def leg(area_name, leg_kind, member=None):
	"""
	Path of Movu/<area>/Leg/Pickup or Leg/Deliver (UDT Movu_LegState) or a member.

	Args:
		area_name (str): area name.
		leg_kind (str): "pickup" or "deliver".
		member (str or None): Step, StepEnterMs, LastCode, LastText, ValidationFailures, CommHold.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: raises KeyError for an unknown leg kind.
	Design: DS-IGN-03 section 3.
	"""
	return _join([area_name, "Leg", LEG_FOLDER_BY_KIND[leg_kind], member])


def status(area_name, member=None):
	"""
	Path of Movu/<area>/Status (heartbeat state) or a member.

	Args:
		area_name (str): area name.
		member (str or None): member name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join([area_name, "Status", member])


def load_moved(area_name, member=None):
	"""
	Path of Movu/<area>/LoadMoved or a member.

	Args:
		area_name (str): area name.
		member (str or None): member name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join([area_name, "LoadMoved", member])


def position_state(area_name, slot_index, member=None):
	"""
	Path of Movu/<area>/Pos/<k> (UDT Movu_PositionState) or a member.

	Args:
		area_name (str): area name.
		slot_index (int): 0-based slot.
		member (str or None): member name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join([area_name, "Pos", int(slot_index), member])


def alarm(area_name, alarm_name, member=None):
	"""
	Path of Movu/<area>/Alarms/<name> (UDT Movu_HeldAlarm) or a member.

	Args:
		area_name (str): area name.
		alarm_name (str): "HbBuild", "HbReply422" or "HealthBuild".
		member (str or None): one of HELD_ALARM_MEMBERS.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3; Set B alarms page step 1.
	"""
	return _join([area_name, "Alarms", alarm_name, member])


def journal(area_name):
	"""
	Path of the area's event journal dataset (Movu/<area>/Events/Journal, 200 rows).

	Args:
		area_name (str): area name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join([area_name, "Events", "Journal"])


def events_dropped(area_name):
	"""
	Path of the area's dropped-event counter (Movu/<area>/Events/Dropped).

	Args:
		area_name (str): area name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return _join([area_name, "Events", "Dropped"])


def global_lease_key(channel_name):
	"""
	getGlobals key of the channel's in-flight lease.

	Args:
		channel_name (str): channel name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: Set B worker step 10 (in-flight lease per channel in getGlobals); DS-IGN-03 D4.
	"""
	return GLOBAL_LEASE_PREFIX + str(channel_name)


def global_http_client_key(channel_name):
	"""
	getGlobals key of the channel's HTTP client (io.http keeps the client there; DS-IGN-04 D8).

	Args:
		channel_name (str): channel name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 D4; DS-IGN-04 D8 (key built from the project namespace GLOBAL_NS).
	"""
	return GLOBAL_HTTP_CLIENT_PREFIX + str(channel_name)


def global_store_key(store_name):
	"""
	getGlobals key of one runtime shared store (a dict that lives for the JVM lifetime).

	Args:
		store_name (str): "control" or "journal".

	Returns:
		str, e.g. GLOBAL_NS + ".store.control".

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 D4; WO_MVP_INTEGRATE item 3 (one globals helper: movulift.io.tagio.shared_store).
	"""
	return GLOBAL_STORE_PREFIX + str(store_name)


# ------------------------------------------------------------------------------------------------------------------
# Relative paths: the action form (DS-IGN-03 section 4), relative to Movu/<area>/. area_path() turns one into a full
# path. Core modules spell their own action paths; runtime modules use these builders.
# ------------------------------------------------------------------------------------------------------------------

def relative_out(area_kind, member):
	"""
	Relative path of a machine output member: "LiftOUT/<member>" or "NonLiftOUT/<member>".

	Args:
		area_kind (str): "lift" or "nonlift".
		member (str): member name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: raises KeyError for an unknown kind.
	Design: DS-IGN-03 section 3, D11.
	"""
	return OUT_FOLDER_BY_KIND[area_kind] + "/" + member


def relative_in_position(area_kind, slot_index, member):
	"""
	Relative path of one member of the input position array element Pos[k] (core form; area_path gives Pos_kk).

	Args:
		area_kind (str): "lift" or "nonlift".
		slot_index (int): 0-based slot.
		member (str): PosIN member, e.g. "PositionStatus".

	Returns:
		str, e.g. "LiftIN/Pos[2]/PositionStatus".

	Side effects: none.  Tags written: none.
	Errors: raises KeyError for an unknown kind.
	Design: DS-IGN-03 D5 (PosIN array in LiftIN / NonLiftIN); Architect array convention (indexed_name).
	"""
	return "{0}/Pos[{1}]/{2}".format(IN_FOLDER_BY_KIND[area_kind], int(slot_index), member)


def relative_posdir(area_kind, slot_index, member):
	"""
	Relative path of one member of the direction block of input position Pos[k] (core form; area_path gives Pos_kk).

	Args:
		area_kind (str): "lift" or "nonlift".
		slot_index (int): 0-based slot.
		member (str): PosDir member, e.g. "MOV_SyncFault" or "CNV_To_MOV/Clear".

	Returns:
		str, e.g. "LiftIN/Pos[2]/PosDir/MOV_SyncFault" (the same form core.posdir writes).

	Side effects: none.  Tags written: none.
	Errors: raises KeyError for an unknown kind.
	Design: DS-IGN-03 D5 (PosIN.PosDir, udts.json :502); Architect array convention (indexed_name).
	"""
	return relative_in_position(area_kind, slot_index, "PosDir/" + member)


def relative_zone(slot_index, member):
	"""
	Relative path of a zone member: "Zone/<k>/<member>".

	Args:
		slot_index (int): 0-based slot with HasZone.
		member (str): member path inside ZoneIO, e.g. "MOV/Heartbeat".

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3 (same form as zone() and as core.poll's action paths).
	"""
	return "Zone/{0}/{1}".format(int(slot_index), member)


def relative_folder_member(folder, member):
	"""
	Relative path of a member of an area state folder: "<folder>/<member>" (Mission, Status, LoadMoved).

	Args:
		folder (str): "Mission", "Status" or "LoadMoved".
		member (str): member name.

	Returns:
		str.

	Side effects: none.  Tags written: none.
	Errors: none.
	Design: DS-IGN-03 section 3.
	"""
	return str(folder) + "/" + str(member)
