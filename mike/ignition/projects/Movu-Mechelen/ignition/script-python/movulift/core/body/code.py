"""
movulift.core.body: build the JSON body text of every request the integration layer sends.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.body); Set A route cards and spec v10 (schemas, required fields); Set B
        how-to/routes/index.md (key order, json_str the only escape helper, never cut, missionId unquoted).
        Carried over from the PLC build (MovuLift, read-only): BuildLoadRequest.st, BuildCheckpoint.st, BuildStatus.st,
        BuildPositionState.st, BuildLoadMoved.st, PosStatusBuild.st. Codes: MovuLift error_map.json.
Used by: movulift.core.legs, movulift.core.status, movulift.core.poll, movulift.core.loadmoved.
Tags read/written: none (pure logic).

Every builder returns (body_text, error_code). On success error_code is 0. On failure body_text is None and
error_code says why; nothing is ever cut, padded or guessed. The same input always gives the same bytes (a repeat
after a 5xx must equal the first try), because a body is built by concatenation in a fixed key order.
"""

# Error codes of the builders, from MovuLift error_map.json (names are the map's keys).
ERROR_POSITION_STATUS_NOT_REPORTABLE = 9030  # NOSTATUS: position status word not one of the four
ERROR_POSITION_STATUS_BODY = 9031  # BODYBUILD: a position-status value cannot be built (too long, wrong type)
ERROR_LIFT_INPUT = 9042  # LINPUT: required input empty or invalid (lift id, barcode, mission id, position, error code)
ERROR_LIFT_STATUS_NOT_REPORTABLE = 9043  # LSTATUS: lift status word not Running, Stopped or Faulted
ERROR_LOAD_MOVED_INPUT = 9057  # LMINPUT: lift-load-moved input invalid
ERROR_DIRECTION_INPUT = 9058  # PSINPUT: position-state-changed input invalid

# Kind code inside a lift identifier (Set A positions.md section 2: LFT = lift identifier).
LIFT_KIND_CODE = "LFT"
# The kind code starts at this index of a 12 character lift identifier: ZONE(0-2) AREA(3-5) KIND(6-8) LIFTID(9-11).
LIFT_KIND_START = 6


def _is_text(value):
    """
    Tell whether value is a text string (str, or unicode in Jython 2.7).

    Args:
        value (object): anything.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: CODING_STANDARD section 4 (text from outside is unicode in Jython).
    """
    return isinstance(value, (str, type(u"")))


def _is_integer(value):
    """
    Tell whether value is a whole number and not a boolean (a bool is an int in Python).

    Args:
        value (object): anything.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: CODING_STANDARD section 5 (every value is type-checked before use).
    """
    return isinstance(value, (int, type(2 ** 70))) and not isinstance(value, bool)


def _text_or_empty(value):
    """
    Read an optional text: None means empty.

    Args:
        value (object): None, or a text string.

    Returns:
        str, or None when value is neither None nor a text (a caller bug the builder reports).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A "" = null reading for nullable text fields.
    """
    if value is None:
        return ""
    if _is_text(value):
        return value
    return None


def _is_valid_lift_identifier(lift_id):
    """
    Check a lift identifier: 12 characters A-Z0-9, with the kind code LFT at characters 7 to 9.

    Args:
        lift_id (str): for example "WH1INBLFT001".

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A positions.md rules N1, N2, N5 (DS-13:21, :99, :100, :103); never cut or padded (DS-14:37).
    """
    if not _is_text(lift_id) or len(lift_id) != movulift.core.routes.LIMITS["lift_identifier"]:
        return False
    if not movulift.core.jtext.is_ascii_upper_alnum(lift_id):
        return False
    return lift_id[LIFT_KIND_START:LIFT_KIND_START + 3] == LIFT_KIND_CODE


def _json_bool(flag):
    """
    Write a boolean as the JSON literal true or false.

    Args:
        flag (bool): the value.

    Returns:
        str: "true" or "false".

    Side effects: none.  Tags written: none.
    Errors: none (the caller has checked that flag is a bool).
    Design: Set B routes/index.md: booleans are real JSON literals, never quoted.
    """
    if flag:
        return "true"
    return "false"


def build_lift_pickup(lift_id):
    """
    Build the lift-pickup body: {"liftIdentifier":"<id>","barcode":""}.

    Args:
        lift_id (str): the 12 character lift identifier.

    Returns:
        tuple (body_text, error_code): error 9042 when the identifier is not valid.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: Set A routes/lift-pickup.md request; DS-16 Q-A: pickup always sends barcode "" (the ruled reading of null);
            BuildLoadRequest.st call 1.
    """
    if not _is_valid_lift_identifier(lift_id):
        return None, ERROR_LIFT_INPUT
    # Key order is liftIdentifier then barcode (spec v10 LiftLoadRequest, Set A example).
    return '{"liftIdentifier":' + movulift.core.jtext.json_str(lift_id) + ',"barcode":""}', 0


def build_lift_delivery(lift_id, barcode):
    """
    Build the lift-delivery body: {"liftIdentifier":"<id>","barcode":"<text>"}.

    Args:
        lift_id (str): the 12 character lift identifier.
        barcode (str): barcode of the load on the lift, 1 to 64 characters, any characters (escaped).

    Returns:
        tuple (body_text, error_code): error 9042 for a bad identifier or an empty, non-text or over-long barcode.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: Set A routes/lift-delivery.md request ("an empty text is not sent, code 9042"); BuildLoadRequest.st call 2.
    """
    if not _is_valid_lift_identifier(lift_id):
        return None, ERROR_LIFT_INPUT
    if not _is_text(barcode) or len(barcode) == 0 or len(barcode) > movulift.core.routes.LIMITS["barcode"]:
        return None, ERROR_LIFT_INPUT
    jtext = movulift.core.jtext
    return '{"liftIdentifier":' + jtext.json_str(lift_id) + ',"barcode":' + jtext.json_str(barcode) + "}", 0


def _check_checkpoint_inputs(mission_id_text, lift_id, position_name, result, error_code, error_message):
    """
    Check every input of a checkpoint body; return the mission id text and the cleaned message, or an error.

    Args:
        mission_id_text (str or int): the mission id, a decimal int64 above 0.
        lift_id (str): the 12 character lift identifier.
        position_name (str): the mission position as received; empty only for a Failure.
        result (str): "Success" or "Failure".
        error_code (int): Failure only: the code sent as text in errorDetails, above 0. Ignored for a Success.
        error_message (str or None): Failure only: at most 128 characters, sent as it is.

    Returns:
        tuple (mission_id_text_or_None, message_text, error_code): error_code is 0 when all inputs are fine.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: BuildCheckpoint.st checks (9042 for each); FAILCKP R1: a Failure may carry an empty position.
    """
    routes = movulift.core.routes
    checked_mission_id = movulift.core.jtext.int64_text(mission_id_text)
    # The PLC build refuses 0 and negative ids: the service rejects a zero missionId (BuildCheckpoint.st, D-25).
    if checked_mission_id is None or int(checked_mission_id) <= 0:
        return None, "", ERROR_LIFT_INPUT
    if not _is_valid_lift_identifier(lift_id):
        return None, "", ERROR_LIFT_INPUT
    if result not in (routes.RESULT_SUCCESS, routes.RESULT_FAILURE):
        return None, "", ERROR_LIFT_INPUT
    if not _is_text(position_name) or len(position_name) > routes.LIMITS["mission_text"]:
        return None, "", ERROR_LIFT_INPUT
    if result == routes.RESULT_SUCCESS:
        # A Success checkpoint with an empty position is refused (BuildCheckpoint.st; Set B mission-validation).
        if len(position_name) == 0:
            return None, "", ERROR_LIFT_INPUT
        return checked_mission_id, "", 0
    if not _is_integer(error_code) or error_code <= 0:
        return None, "", ERROR_LIFT_INPUT
    message_text = _text_or_empty(error_message)
    # 128 character limit: a longer text is refused, never cut (Set B mission-validation: "build_body returns None").
    if message_text is None or len(message_text) > routes.LIMITS["checkpoint_message"]:
        return None, "", ERROR_LIFT_INPUT
    return checked_mission_id, message_text, 0


def build_checkpoint(mission_id_text, lift_id, position_name, result, error_code, error_message):
    """
    Build a LiftCheckpointResult body for mission-validation, lift-moved or mission-result.

    Args:
        mission_id_text (str or int): the mission id, kept as text; written unquoted as a JSON integer.
        lift_id (str): the 12 character lift identifier.
        position_name (str): the mission destination as received (escaped, up to 64 characters). May be "" for a Failure.
        result (str): "Success" or "Failure".
        error_code (int): Failure only: the error code, sent as decimal text. Must be above 0 for a Failure.
        error_message (str): Failure only: sent as it is, up to 128 characters. "" or None leaves the message out.

    Returns:
        tuple (body_text, error_code): error 9042 for any input that is not valid.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: Set B mission-validation "Build the request" (key order missionId, liftIdentifier, position, result,
            errorDetails); BuildCheckpoint.st. ARCHITECT-REVIEW: an empty Failure message omits the message key (the PLC
            build does; the Set B sketch would send "message":"").
    """
    checked_mission_id, message_text, problem_code = _check_checkpoint_inputs(
        mission_id_text, lift_id, position_name, result, error_code, error_message)
    if problem_code != 0:
        return None, problem_code
    jtext = movulift.core.jtext
    body_text = ('{"missionId":' + checked_mission_id
                 + ',"liftIdentifier":' + jtext.json_str(lift_id)
                 + ',"position":' + jtext.json_str(position_name)
                 + ',"result":' + jtext.json_str(result))
    if result == movulift.core.routes.RESULT_FAILURE:
        # One errorDetails entry, errorCode as decimal text (DS-16 Q-B); the message key only when there is a text.
        entry_text = '{"errorCode":' + jtext.json_str(str(error_code))
        if len(message_text) > 0:
            entry_text = entry_text + ',"message":' + jtext.json_str(message_text)
        body_text = body_text + ',"errorDetails":[' + entry_text + "}]"
    return body_text + "}", 0


def build_lift_status_update(lift_id, status_text, estop, alarm, message):
    """
    Build the lift-status-update (heartbeat) body.

    Args:
        lift_id (str): the 12 character lift identifier.
        status_text (str): "Running", "Stopped" or "Faulted" (see core.routes.STATUS_TEXT for the machine coding).
        estop (bool): eStopPulled.
        alarm (bool): alarmActive.
        message (str or None): optional text up to 128 characters; "" or None leaves the key out.

    Returns:
        tuple (body_text, error_code): 9043 for a status word that is not reportable; 9042 for any other bad input.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: Set B lift-status-update "Build the request" (key order liftIdentifier, currentStatus, eStopPulled,
            alarmActive); BuildStatus.st (message key only when the text is not empty).
    """
    if status_text not in movulift.core.routes.LIFT_STATUS_WORDS:
        return None, ERROR_LIFT_STATUS_NOT_REPORTABLE
    message_text = _text_or_empty(message)
    if (not _is_valid_lift_identifier(lift_id) or not isinstance(estop, bool) or not isinstance(alarm, bool)
            or message_text is None or len(message_text) > movulift.core.routes.LIMITS["status_message"]):
        return None, ERROR_LIFT_INPUT
    jtext = movulift.core.jtext
    body_text = ('{"liftIdentifier":' + jtext.json_str(lift_id)
                 + ',"currentStatus":' + jtext.json_str(status_text)
                 + ',"eStopPulled":' + _json_bool(estop)
                 + ',"alarmActive":' + _json_bool(alarm))
    if len(message_text) > 0:
        body_text = body_text + ',"message":' + jtext.json_str(message_text)
    return body_text + "}", 0


def build_position_status(position_name, status_text, barcode, message, lift_id):
    """
    Build the position-status (status poll) body.

    Args:
        position_name (str): the configured position name, 1 to 21 characters.
        status_text (str): "Empty", "Occupied", "Faulted" or "Mismatch".
        barcode (str or None): barcode at the position, up to 64 characters; "" or None leaves the key out.
        message (str or None): optional text up to 64 characters; "" or None leaves the key out.
        lift_id (str or None): 12 character lift identifier for a lift position; "" or None for a non-lift position
            (the key is left out, which tells the service it is a grid position).

    Returns:
        tuple (body_text, error_code): 9030 for a status word that is not reportable; 9031 for any other bad input.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: Set B position-status "Build the request" (key order position, currentStatus, liftIdentifier, barcode,
            then message); PosStatusBuild.st; DS-16 A4 (no trackId).
    """
    if status_text not in movulift.core.routes.POSITION_STATUS_WORDS:
        return None, ERROR_POSITION_STATUS_NOT_REPORTABLE
    limits = movulift.core.routes.LIMITS
    barcode_text = _text_or_empty(barcode)
    message_text = _text_or_empty(message)
    lift_id_text = _text_or_empty(lift_id)
    if (not _is_text(position_name) or len(position_name) == 0 or len(position_name) > limits["position_name"]
            or barcode_text is None or len(barcode_text) > limits["barcode"]
            or message_text is None or len(message_text) > limits["position_status_message"]
            or lift_id_text is None or (len(lift_id_text) > 0 and not _is_valid_lift_identifier(lift_id_text))):
        return None, ERROR_POSITION_STATUS_BODY
    jtext = movulift.core.jtext
    body_text = '{"position":' + jtext.json_str(position_name) + ',"currentStatus":' + jtext.json_str(status_text)
    # Optional keys are left out when empty (Set A: barcode omitted when empty; liftIdentifier omitted for a grid position).
    if len(lift_id_text) > 0:
        body_text = body_text + ',"liftIdentifier":' + jtext.json_str(lift_id_text)
    if len(barcode_text) > 0:
        body_text = body_text + ',"barcode":' + jtext.json_str(barcode_text)
    if len(message_text) > 0:
        body_text = body_text + ',"message":' + jtext.json_str(message_text)
    return body_text + "}", 0


def build_lift_load_moved(barcode, position_name, reason, lift_id):
    """
    Build the lift-load-moved body: barcode, liftIdentifier, position, reason.

    Args:
        barcode (str): the load's barcode, 1 to 64 characters.
        position_name (str or None): where the load is now, up to 21 characters; "" or None is sent as "".
        reason (str or None): reason text up to 32 characters; "" or None is sent as "".
        lift_id (str): the 12 character lift identifier.

    Returns:
        tuple (body_text, error_code): 9057 for any input that is not valid.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: Set A lift-load-moved card; Set B lift-load-moved "Build the request"; BuildLoadMoved.st (position and
            reason are always present, "" = null).
    """
    limits = movulift.core.routes.LIMITS
    position_text = _text_or_empty(position_name)
    reason_text = _text_or_empty(reason)
    if (not _is_text(barcode) or len(barcode) == 0 or len(barcode) > limits["barcode"]
            or not _is_valid_lift_identifier(lift_id)
            or position_text is None or len(position_text) > limits["position_name"]
            or reason_text is None or len(reason_text) > limits["load_moved_reason"]):
        return None, ERROR_LOAD_MOVED_INPUT
    jtext = movulift.core.jtext
    return ('{"barcode":' + jtext.json_str(barcode)
            + ',"liftIdentifier":' + jtext.json_str(lift_id)
            + ',"position":' + jtext.json_str(position_text)
            + ',"reason":' + jtext.json_str(reason_text) + "}"), 0


def build_position_state_changed(position_name, direction, enabled, message):
    """
    Build the position-state-changed (direction sender) body: position, direction, enabled, message.

    Args:
        position_name (str): the configured position name, 1 to 21 characters.
        direction (int or str): 1 or "Inbound", 2 or "Outbound" (core.routes.DIRECTION_TEXT).
        enabled (bool): true only when no disable source is on (the caller decides).
        message (str or None): optional text up to 128 characters; "" or None is sent as "".

    Returns:
        tuple (body_text, error_code): 9058 for any input that is not valid.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: Set B position-state-changed "Build the request"; BuildPositionState.st (message always present, "" = null).
            ARCHITECT-REVIEW: direction accepts the machine code or the spec word; DS-IGN-03 section 2 does not say which.
    """
    routes = movulift.core.routes
    if _is_integer(direction):
        direction_word = routes.DIRECTION_TEXT.get(direction)
    elif direction in routes.DIRECTION_TEXT.values():
        direction_word = direction
    else:
        direction_word = None
    message_text = _text_or_empty(message)
    if (direction_word is None or not isinstance(enabled, bool)
            or not _is_text(position_name) or len(position_name) == 0
            or len(position_name) > routes.LIMITS["position_name"]
            or message_text is None or len(message_text) > routes.LIMITS["status_message"]):
        return None, ERROR_DIRECTION_INPUT
    jtext = movulift.core.jtext
    return ('{"position":' + jtext.json_str(position_name)
            + ',"direction":' + jtext.json_str(direction_word)
            + ',"enabled":' + _json_bool(enabled)
            + ',"message":' + jtext.json_str(message_text) + "}"), 0
