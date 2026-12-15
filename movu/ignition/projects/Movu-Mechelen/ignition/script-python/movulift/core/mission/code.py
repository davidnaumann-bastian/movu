"""
movulift.core.mission: check a mission received from the service, and work out what the machine is told about its destination.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.mission) and section 5; Set A reference/mission-validation.md (check order, codes) and
        reference/positions.md (name grammar, decode). Carried over from the PLC build (MovuLift, read-only):
        ValidateMission.st (structural checks 9102-9109), PosFromString.st (destination decode 9120-9126),
        MissionGuard.st (guards 9073-9079, 9090-9097). Codes and texts: MovuLift error_map.json and movugen.py ETXT_ literals.
Used by: movulift.core.legs (Validate step).
Tags read/written: none (pure logic). The caller reads tags and passes plain dicts.

Order of checks, first failure wins (Set A mission-validation.md flowchart):
  1 structural: 9109 or 9102 (mission id), 9105, 9106, 9107
  2 destination decode: 9121, 9120, 9124, 9122, 9126
  3 payload guard: 9079 (delivery only)
  4 lift health: 9091, 9092, 9093, 9090
  5 position guards (only when the caller passes position inputs): 9075, 9074 or 9073, 9076
  6 direction check: 9077, 9095, 9097, else "needs a direction change" (not a refusal)
Not built in the MVP (ARCHITECT-REVIEW): 9098 (conflicting rulings, Set A open item), 9094 (belongs to the direction sender),
the pickup-leg target check of the intended delivery position (9073 for pickup), 9125 and 9127 (not reachable in the PLC build).
"""

# Leg kinds (Mission/Owner text values, DS-IGN-03 section 6).
LEG_PICKUP = "pickup"
LEG_DELIVER = "deliver"

# Error codes (MovuLift error_map.json keys in the comment).
ERROR_MISSION_ID_VALUE = 9102  # VMISSIONID: missionId is not an integer above 0 within int64
ERROR_DESTINATION_EMPTY = 9105  # VDEST
ERROR_TEXT_TRUNCATED = 9106  # VTRUNC
ERROR_HANDLING_TYPE = 9107  # VHANDLING: handlingType not 1, 2 or 3
ERROR_MISSION_ID_FIT = 9109  # VMISSIONFIT: missionId text empty or over 64
ERROR_DESTINATION_KIND = 9120  # VDKIND: no KIND code at its distance from the end, or more than one
ERROR_DESTINATION_LENGTH = 9121  # VDLEN: too short, too long, or zone length wrong
ERROR_DESTINATION_RANGE = 9122  # VDRANGE: number out of range, or no enabled lift position with that level and number
ERROR_DESTINATION_DIGIT = 9124  # VDDIGIT: non-digit in the digit part behind a matching KIND code
ERROR_DESTINATION_IDENTITY = 9126  # VDIDENT: zone, area or lift id is not this lift
ERROR_DEST_NOT_EMPTY = 9073  # ZDESTNOTEMPTY
ERROR_SOURCE_NOT_READY = 9074  # ZSRCNOTREADY
ERROR_LINK_DOWN = 9075  # ZLINKDOWN
ERROR_NO_MODE = 9076  # ZNOMODE
ERROR_CANNOT_CHANGE_DIRECTION = 9077  # ZMODEEQUAL: wrong direction and the position cannot change
ERROR_INTENDED_DIFFERS = 9079  # ZINTDIFF
ERROR_NOT_AUTO = 9090  # LNOTAUTO
ERROR_ESTOP = 9091  # LESTOP
ERROR_ALARM = 9092  # LALARM
ERROR_FAULTED = 9093  # LFAULTED
ERROR_DIRECTION_NEEDS_ACK = 9095  # DIRNEEDSACK
ERROR_DIRECTION_BUSY = 9097  # DIRBUSY

# Error texts "<code>: <text>" sent as the checkpoint message (movugen.py ETXT_ literals; each is under 128 characters).
ERROR_TEXTS = {
    9102: "9102: missionId not an integer above 0 within int64",
    9105: "9105: destination empty",
    9106: "9106: a mission text was truncated",
    9107: "9107: handlingType not 1, 2 or 3",
    9109: "9109: missionId text does not fit (empty or over 64 characters)",
    9120: "9120: destination: no KIND code found at its distance from the end",
    9121: "9121: destination: length or zone length wrong",
    9122: "9122: destination: level or position not configured for this lift",
    9124: "9124: destination: non-digit in a number",
    9126: "9126: destination: not a position of this zone, area or lift",
    9073: "9073: destination position not empty or pallet present",
    9074: "9074: pickup position not Ready",
    9075: "9075: Zone interface of the mission position not alive",
    9076: "9076: position mode neither Inbound nor Outbound",
    9077: "9077: wrong direction for the mission and the position cannot change it",
    9079: "9079: delivery intendedDelivery differs from destination",
    9090: "9090: lift not in auto mode",
    9091: "9091: lift emergency stop pulled",
    9092: "9092: lift alarm active",
    9093: "9093: lift reported Faulted",
    9095: "9095: direction change needs a CNV or AOR acknowledgement",
    9097: "9097: position busy: direction change, restore or request pending",
}

# Machine codings used by the guards (MissionGuard.st).
LIFT_STATUS_FAULTED = 3  # LiftIN.LiftStatus 3 = Faulted
POSITION_STATE_EMPTY = 2  # AOI_Movu_PosState Out_State: 2 Empty
POSITION_STATE_READY = 3  # 3 Ready
DIRECTION_INBOUND = 1
DIRECTION_OUTBOUND = 2
ROLE_GRID = 1  # CfgPosition.Role: 1 Grid, 2 Conveyor (DS-22 R6)
ROLE_CONVEYOR = 2

# Name grammar (Set A positions.md section 1): segments of 3 characters, no separators.
SEGMENT_LENGTH = 3
KIND_LIFT_POSITION = "LPD"  # lift P&D position: ZONE AREA KIND LIFTID LEVEL POS, 18 characters
KIND_STATIC_POSITION = "SPD"  # static P&D: ZONE AREA KIND LEVEL LANE POS, 18 characters
KIND_STORAGE = "LOC"  # storage location: ZONE AREA KIND LEVEL LANE SEC SLOT, 21 characters
KIND_LIFT_IDENTIFIER = "LFT"  # lift identifier: ZONE AREA KIND LIFTID, 12 characters
# For each kind: the number of characters behind the KIND code, and how many of the last of them are digits
# (PosFromString.st STEP 2: the KIND is found at its distance from the end of the text).
KIND_TAILS = (
    (KIND_LIFT_POSITION, 9, 6),
    (KIND_STATIC_POSITION, 9, 9),
    (KIND_STORAGE, 12, 12),
    (KIND_LIFT_IDENTIFIER, 3, 0),
)
MIN_NAME_LENGTH = 7  # PosFromString.st STEP 1: a text shorter than 7 is a length error
ZONE_LENGTH = 3  # CfgArea.ZoneLen: this build fixes the zone at 3 characters (positions.md N2)
# Indexes inside a 12 character lift identifier (see core.body): ZONE 0-2, AREA 3-5, KIND 6-8, LIFTID 9-11.
LIFT_ID_ZONE_END = 3
LIFT_ID_AREA_END = 6
LIFT_ID_LIFTID_START = 9


def _is_text(value):
    """
    Tell whether value is a text string (str, or unicode in Jython 2.7).

    Args:
        value (object): anything.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: CODING_STANDARD section 4.
    """
    return isinstance(value, (str, type(u"")))


def _is_digits(text):
    """
    Tell whether text is non-empty and holds only the ASCII digits 0-9.

    Args:
        text (str): the text.

    Returns:
        bool. (str.isdigit is not used: it accepts digits of other scripts.)

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-13 rule N3 (numbers are ASCII digits).
    """
    if len(text) == 0:
        return False
    for character in text:
        if character < "0" or character > "9":
            return False
    return True


def _refusal(code):
    """
    Build the (ok, code, text) result of a failed check.

    Args:
        code (int): a code of ERROR_TEXTS.

    Returns:
        tuple (False, code, "<code>: <text>").

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: ValidateMission.st Out_Error "<code>: <text>".
    """
    return False, code, ERROR_TEXTS[code]


def _check_structure(mission_fields):
    """
    Run the structural checks 9109/9102, 9105, 9106, 9107 on the mission as received.

    Args:
        mission_fields (dict): MissionId (text), Destination (text), HandlingType (int), Truncated (bool, optional).

    Returns:
        int: 0 when all pass, else the code of the first failing check.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: ValidateMission.st steps 9102, 9109, 9105, 9106, 9107 (the 9102 value check runs only when the id text fits).
    """
    mission_id = mission_fields.get("MissionId")
    if _is_text(mission_id) and 1 <= len(mission_id) <= movulift.core.routes.LIMITS["mission_text"]:
        # Above 0 and within int64: stricter than the service's "not 0" (error_map 9102).
        checked_id = movulift.core.jtext.int64_text(mission_id)
        if checked_id is None or int(checked_id) <= 0:
            return ERROR_MISSION_ID_VALUE
    else:
        return ERROR_MISSION_ID_FIT
    destination = mission_fields.get("Destination")
    if not _is_text(destination) or len(destination) == 0:
        return ERROR_DESTINATION_EMPTY
    if mission_fields.get("Truncated"):
        return ERROR_TEXT_TRUNCATED
    handling_type = mission_fields.get("HandlingType")
    if isinstance(handling_type, bool) or handling_type not in (1, 2, 3):
        return ERROR_HANDLING_TYPE
    return 0


def _find_kind(destination):
    """
    Find the KIND code of a destination name, from the right end of the text.

    Args:
        destination (str): the destination, 7 or more characters.

    Returns:
        tuple (kind_code, kind_start_index, error_code): exactly one kind must match its code at its distance from the end
        with digits where digits belong. error 9124 when no kind matches but a code matched with a non-digit; else 9120.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: PosFromString.st STEP 2 (candidate rule, exactly one must count; BadDig gives 9014 + 110 = 9124).
    """
    candidate_count = 0
    found_kind = ""
    found_start = 0
    saw_bad_digit = False
    for kind_code, tail_length, digit_count in KIND_TAILS:
        kind_start = len(destination) - tail_length - SEGMENT_LENGTH
        # PosFromString.st: the position must lie after the first character (a zone needs room).
        if kind_start < 1:
            continue
        if destination[kind_start:kind_start + SEGMENT_LENGTH] != kind_code:
            continue
        digit_part = destination[len(destination) - digit_count:] if digit_count > 0 else "0"
        if _is_digits(digit_part):
            candidate_count = candidate_count + 1
            found_kind = kind_code
            found_start = kind_start
        else:
            saw_bad_digit = True
    if candidate_count == 1:
        return found_kind, found_start, 0
    if candidate_count == 0 and saw_bad_digit:
        return "", 0, ERROR_DESTINATION_DIGIT
    return "", 0, ERROR_DESTINATION_KIND


def decode_destination(destination, lift_identifier, positions):
    """
    Decode a mission destination as a lift position of this lift.

    Args:
        destination (str): the destination text as received.
        lift_identifier (str): this lift's 12 character identifier (ZONE AREA LFT LIFTID).
        positions (list): the area's configured positions, each a dict with Name (full 18 character name) and Enabled (bool).

    Returns:
        tuple (decoded, error_code). decoded is a dict Kind (1 = lift P&D), Level, Pos, LiftId (3 characters), PosIdx
        (index into positions) or None on error. error_code is 0 or one of 9120, 9121, 9122, 9124, 9126.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: PosFromString.st with Cfg_CheckIdentity (DS-14 section 6). ARCHITECT-REVIEW: (a) the slot is found by comparing
            the full name with the configured Name (DS-IGN-03 D11: positions carry their full names), not by level and
            number; (b) a destination of a kind other than lift P&D is 9122 (the PLC build decoded it and let it pass).
    """
    if not _is_text(destination) or len(destination) < MIN_NAME_LENGTH or len(destination) > movulift.core.routes.LIMITS["mission_text"]:
        return None, ERROR_DESTINATION_LENGTH
    kind_code, kind_start, kind_error = _find_kind(destination)
    if kind_error != 0:
        return None, kind_error
    # The zone is everything before the 3 character AREA; its length must be the configured zone length.
    if kind_start - SEGMENT_LENGTH != ZONE_LENGTH:
        return None, ERROR_DESTINATION_LENGTH
    if kind_code != KIND_LIFT_POSITION:
        return None, ERROR_DESTINATION_RANGE
    # Tail of a lift P&D name: LIFTID(3) LEVEL(3) POS(3 digits); the _find_kind check made LEVEL and POS digits.
    lift_part = destination[kind_start + SEGMENT_LENGTH:kind_start + 2 * SEGMENT_LENGTH]
    level_number = int(destination[kind_start + 2 * SEGMENT_LENGTH:kind_start + 3 * SEGMENT_LENGTH])
    position_number = int(destination[kind_start + 3 * SEGMENT_LENGTH:])
    if position_number < 1:
        # PosFromString.st STEP 4: POS 000 is out of range (LEVEL 000 is allowed).
        return None, ERROR_DESTINATION_RANGE
    zone_and_area = destination[:kind_start]
    is_this_lift = (zone_and_area == lift_identifier[:LIFT_ID_AREA_END]
                    and lift_part == lift_identifier[LIFT_ID_LIFTID_START:])
    if not is_this_lift:
        return None, ERROR_DESTINATION_IDENTITY
    for position_index in range(len(positions)):
        position_config = positions[position_index]
        if position_config.get("Enabled") and position_config.get("Name") == destination:
            return {
                "Kind": 1,
                "Level": level_number,
                "Pos": position_number,
                "LiftId": lift_part,
                "PosIdx": position_index,
            }, 0
    return None, ERROR_DESTINATION_RANGE


def _check_payload_and_health(leg_kind, mission_fields, lift_inputs):
    """
    Run the payload guard (9079) and the lift health guards (9091, 9092, 9093, 9090).

    Args:
        leg_kind (str): "pickup" or "deliver".
        mission_fields (dict): Destination and IntendedDelivery.
        lift_inputs (dict): EStopPulled, AlarmActive, LiftStatus (3 = Faulted), AutoMode. A missing key fails closed.

    Returns:
        int: 0 or the first refusing code.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: MissionGuard.st order 9079, 9091, 9092, 9093, 9090. A signal that is missing is read as the unsafe value.
    """
    if leg_kind == LEG_DELIVER and mission_fields.get("IntendedDelivery") != mission_fields.get("Destination"):
        return ERROR_INTENDED_DIFFERS
    if lift_inputs.get("EStopPulled", True):
        return ERROR_ESTOP
    if lift_inputs.get("AlarmActive", True):
        return ERROR_ALARM
    if lift_inputs.get("LiftStatus", LIFT_STATUS_FAULTED) == LIFT_STATUS_FAULTED:
        return ERROR_FAULTED
    if not lift_inputs.get("AutoMode", False):
        return ERROR_NOT_AUTO
    return 0


def _required_direction(leg_kind, role):
    """
    Work out which direction a position needs for a leg.

    Args:
        leg_kind (str): "pickup" or "deliver".
        role (int): 1 Grid, 2 Conveyor; anything else needs none.

    Returns:
        int: 1 Inbound, 2 Outbound, or 0 for no check.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: MissionGuard.st / DS-22 R6: Grid pickup Outbound, Grid delivery Inbound; Conveyor the reverse.
    """
    is_delivery = leg_kind == LEG_DELIVER
    if role == ROLE_GRID:
        return DIRECTION_INBOUND if is_delivery else DIRECTION_OUTBOUND
    if role == ROLE_CONVEYOR:
        return DIRECTION_OUTBOUND if is_delivery else DIRECTION_INBOUND
    return 0


def _check_position(leg_kind, position_inputs):
    """
    Run the position guards 9075, 9074 or 9073, 9076 and the direction check 9077, 9095, 9097.

    Args:
        leg_kind (str): "pickup" or "deliver".
        position_inputs (dict): Alive, State (2 Empty, 3 Ready; 0 not resolved), Full, PalletPresent, CurrentDirection,
            DefaultDirection, DirCheck, Role, DirChgAllowed, RequireCNV, RequireAOR, RequestActive, HmiRequest, SendReq,
            RestoreState. A missing key fails closed (Alive False, State 0).

    Returns:
        tuple (code, needs_direction_change, required_direction).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: MissionGuard.st (the position branch, "Inp_Configured"). Nothing is sent here; a needed change is reported only.
    """
    is_delivery = leg_kind == LEG_DELIVER
    state = position_inputs.get("State", 0)
    # The effective mode is the current direction, or the configured default when none is set (order Z3c rule 4).
    mode = position_inputs.get("CurrentDirection", 0)
    if mode == 0:
        mode = position_inputs.get("DefaultDirection", 0)
    required_direction = _required_direction(leg_kind, position_inputs.get("Role", 0))
    if not position_inputs.get("Alive", False):
        return ERROR_LINK_DOWN, False, required_direction
    if not is_delivery and state != POSITION_STATE_READY:
        return ERROR_SOURCE_NOT_READY, False, required_direction
    if is_delivery and (position_inputs.get("Full", False) or position_inputs.get("PalletPresent", False)
                        or state != POSITION_STATE_EMPTY):
        return ERROR_DEST_NOT_EMPTY, False, required_direction
    if mode not in (DIRECTION_INBOUND, DIRECTION_OUTBOUND):
        return ERROR_NO_MODE, False, required_direction
    if not position_inputs.get("DirCheck", False) or required_direction == 0 or mode == required_direction:
        return 0, False, required_direction
    # Direction check (DS-22 2.5 (b)): wrong direction. A pure test: refuse, or report that a change is needed.
    if not position_inputs.get("DirChgAllowed", False):
        return ERROR_CANNOT_CHANGE_DIRECTION, False, required_direction
    if position_inputs.get("RequireCNV", False) or position_inputs.get("RequireAOR", False):
        return ERROR_DIRECTION_NEEDS_ACK, False, required_direction
    if (position_inputs.get("RequestActive", False) or position_inputs.get("HmiRequest", False)
            or position_inputs.get("SendReq", False) or position_inputs.get("RestoreState", 0) != 0):
        return ERROR_DIRECTION_BUSY, False, required_direction
    return 0, True, required_direction


def guard_mission(leg_kind, mission_fields, lift_inputs):
    """
    Run the guards after a mission passed the structural checks and the decode (9079, health, position, direction).

    Args:
        leg_kind (str): "pickup" or "deliver".
        mission_fields (dict): Destination and IntendedDelivery.
        lift_inputs (dict): EStopPulled, AlarmActive, LiftStatus, AutoMode, and optionally Position (a dict, see
            _check_position). When Position is absent, no position guard and no direction check runs.

    Returns:
        tuple (code, needs_direction_change, required_direction): code 0 means no refusal. needs_direction_change is True
        when the only thing wrong is the direction and the position may change it (the caller sends the change).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: MissionGuard.st; Set A mission-validation.md "Runtime refusals as built". Public so the leg can read
            needs_direction_change, which validate_mission's three-value result cannot carry.
    """
    health_code = _check_payload_and_health(leg_kind, mission_fields, lift_inputs)
    if health_code != 0:
        return health_code, False, 0
    position_inputs = lift_inputs.get("Position")
    if not isinstance(position_inputs, dict):
        return 0, False, 0
    return _check_position(leg_kind, position_inputs)


def validate_mission(mission_fields, leg_kind, area_config, lift_inputs):
    """
    Check a received mission; report the first failing check.

    Args:
        mission_fields (dict): MissionId (text), Destination, IntendedDelivery, HandlingType (1-3), Truncated (bool, optional).
        leg_kind (str): "pickup" or "deliver".
        area_config (dict): LiftId (12 character lift identifier) and Positions (list of dicts with Name and Enabled).
        lift_inputs (dict): see guard_mission.

    Returns:
        tuple (ok, code, reason_text): (True, 0, "") when every check passes, else (False, code, "<code>: <text>")
        with the text at most 128 characters, ready for build_checkpoint.

    Side effects: none.  Tags written: none.
    Errors: none (a bad mission is a returned refusal). A leg_kind that is not pickup or deliver raises ValueError (caller bug).
    Design: Set A mission-validation.md order; ValidateMission.st + MissionGuard.st. Scenarios SQ-V1..V6 expect 9105, 9120,
            9121, 9122, 9126. A direction refusal 9077/9095/9097 is returned like any other; use guard_mission to also
            learn that a change is needed.
    """
    if leg_kind not in (LEG_PICKUP, LEG_DELIVER):
        raise ValueError("leg_kind must be pickup or deliver")
    structure_code = _check_structure(mission_fields)
    if structure_code != 0:
        return _refusal(structure_code)
    decoded, decode_code = decode_destination(
        mission_fields["Destination"], area_config.get("LiftId", ""), area_config.get("Positions", []))
    if decode_code != 0:
        return _refusal(decode_code)
    guard_code = guard_mission(leg_kind, mission_fields, lift_inputs)[0]
    if guard_code != 0:
        return _refusal(guard_code)
    return True, 0, ""


def destination_target(mission_fields, area_config):
    """
    Work out the LiftOUT destination members for the machine from a mission that passed validation.

    Args:
        mission_fields (dict): Destination (text).
        area_config (dict): LiftId and Positions; a position dict may also hold Side (1 Forward, 2 Reverse),
            CurrentDirection and DefaultDirection (0, 1 or 2).

    Returns:
        dict: DestKind, DestLevel, DestPos, DestPosIdx, DestLiftId, DestSide, DestMode. When the destination does not decode
        as a configured lift position: DestKind 0, DestLevel 0, DestPos 0, DestPosIdx -1, DestLiftId "", DestSide 0, DestMode 0.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: UDT_Movu_LiftOUT.Dest* member descriptions (MovuLift udts.json). ARCHITECT-REVIEW: DS-IGN-03 section 3 lists no Side
            or direction in Config/Area/<area>/Pos/<k>; this reads optional Side, CurrentDirection and DefaultDirection from
            the position dict, with 0 when absent. DestMode = CurrentDirection, or DefaultDirection when that is 0.
    """
    empty_target = {"DestKind": 0, "DestLevel": 0, "DestPos": 0, "DestPosIdx": -1, "DestLiftId": "",
                    "DestSide": 0, "DestMode": 0}
    positions = area_config.get("Positions", [])
    decoded, decode_code = decode_destination(mission_fields.get("Destination"), area_config.get("LiftId", ""), positions)
    if decode_code != 0:
        return empty_target
    position_config = positions[decoded["PosIdx"]]
    mode = position_config.get("CurrentDirection", 0)
    if mode == 0:
        mode = position_config.get("DefaultDirection", 0)
    return {
        "DestKind": decoded["Kind"],
        "DestLevel": decoded["Level"],
        "DestPos": decoded["Pos"],
        "DestPosIdx": decoded["PosIdx"],
        "DestLiftId": decoded["LiftId"],
        "DestSide": position_config.get("Side", 0),
        "DestMode": mode,
    }
