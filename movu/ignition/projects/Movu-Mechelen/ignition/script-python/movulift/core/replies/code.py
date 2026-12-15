"""
movulift.core.replies: read the JSON replies of the service into plain dicts, with type and length checks.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.replies); spec v10 schemas LiftMission, PlcUnprocessableDetails, MovuHealth,
        MovuPositionDetails; Set A route cards (reply tables). Carried over from the PLC build (MovuLift, read-only):
        ParseMission.st, ParseUnprocessable.st, PosStatusParse.st. Codes: MovuLift error_map.json.
Used by: movulift.runtime.worker (parse after a 2xx or a 422), movulift.core.legs, movulift.core.poll,
         movulift.core.status.
Tags read/written: none (pure logic).

Input is the already decoded JSON (a dict, list, text, number, bool or None), never raw text. Every parser returns
(fields_dict, error_code). On error fields_dict is empty and error_code says why. Nothing is ever cut: a text that does not
fit its limit is an error. Types are strict: a number given as text, or a boolean given as a number, is invalid.
"""

# Error codes, from MovuLift error_map.json.
ERROR_POSITION_REPLY_PARSE = 9032  # REPLYPARSE: reply is not a JSON object (position-status; reused for health)
ERROR_POSITION_REPLY_MISSING = 9033  # REPLYMISSING: a required field is missing (position-status disabled; reused for health)
ERROR_POSITION_REPLY_INVALID = 9034  # REPLYINVALID: a field has the wrong type or is too long (reused for health)
ERROR_MISSION_REPLY_PARSE = 9044  # LREPLYPARSE: mission reply is not a JSON object
ERROR_MISSION_REPLY_MISSING = 9045  # LREPLYMISSING: a mission field is missing
ERROR_MISSION_REPLY_INVALID = 9046  # LREPLYINVALID: a mission field has the wrong type, or is too long, or missionId is not int64
ERROR_MISSION_HANDLING_TYPE = 9047  # LHANDLING: handlingType is not Pallet, Shuttle or LoadedShuttle
ERROR_UNPROCESSABLE_PARSE = 9048  # UREPLYPARSE: 422 reply is not an object, or its text is over 256 characters
ERROR_UNPROCESSABLE_MISSING = 9049  # UREPLYMISSING: 422 reason missing
ERROR_UNPROCESSABLE_INVALID = 9050  # UREPLYINVALID: 422 message has the wrong type
ERROR_UNPROCESSABLE_REASON = 9051  # UREASON: 422 reason is not Fault or Hold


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
    Design: CODING_STANDARD section 5 (types are checked); spec v10 missionId is an integer, not text.
    """
    return isinstance(value, (int, type(2 ** 70))) and not isinstance(value, bool)


def _read_field(reply_object, field_name):
    """
    Look a key up in a decoded JSON object.

    Args:
        reply_object (dict): the decoded reply.
        field_name (str): the JSON key.

    Returns:
        tuple (is_present, value): is_present is False when the key is absent. A key present with null gives (True, None).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: ParseMission.st "FindKey exact match, first row wins" (a Python dict holds each key once).
    """
    if field_name in reply_object:
        return True, reply_object[field_name]
    return False, None


def parse_mission(obj):
    """
    Read the 200 reply of lift-pickup or lift-delivery (LiftMission).

    Args:
        obj (dict): decoded JSON with missionId (int64), destination (text), intendedDelivery (text), handlingType
            (Pallet, Shuttle or LoadedShuttle). Other keys are ignored.

    Returns:
        tuple (fields, error_code). fields has MissionId (decimal text), Destination, IntendedDelivery (text up to 64
        characters, may be empty), HandlingType (1, 2 or 3) and Truncated (always False: a too-long text is an error).
        Errors: 9044 not an object; 9045 a field is missing; 9046 wrong type, too long, or missionId not an int64;
        9047 handlingType is text but not one of the three names (case-sensitive).

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: ParseMission.st (all four fields required by spec v10; trackId is ignored); Set A lift-pickup reply table.
            ARCHITECT-REVIEW: a handlingType that is not text is 9046; the PLC build read any value as text and gave 9047.
    """
    if not isinstance(obj, dict):
        return {}, ERROR_MISSION_REPLY_PARSE
    for field_name in ("missionId", "destination", "intendedDelivery", "handlingType"):
        if not _read_field(obj, field_name)[0]:
            return {}, ERROR_MISSION_REPLY_MISSING
    # missionId must be a whole JSON number inside int64; int64_text refuses floats and booleans. It travels as text.
    # A missionId sent as text is refused: spec v10 says integer (int64_text alone would accept the text "5").
    mission_id_text = None
    if _is_integer(obj["missionId"]):
        mission_id_text = movulift.core.jtext.int64_text(obj["missionId"])
    if mission_id_text is None:
        return {}, ERROR_MISSION_REPLY_INVALID
    text_limit = movulift.core.routes.LIMITS["mission_text"]
    for field_name in ("destination", "intendedDelivery"):
        field_value = obj[field_name]
        # Text up to 64 characters; an empty text is accepted here (validation reports it, code 9105).
        if not _is_text(field_value) or len(field_value) > text_limit:
            return {}, ERROR_MISSION_REPLY_INVALID
    if len(mission_id_text) > text_limit:
        return {}, ERROR_MISSION_REPLY_INVALID
    handling_name = obj["handlingType"]
    if not _is_text(handling_name):
        return {}, ERROR_MISSION_REPLY_INVALID
    handling_code = movulift.core.routes.HANDLING_TYPE_CODE.get(handling_name)
    if handling_code is None:
        return {}, ERROR_MISSION_HANDLING_TYPE
    return {
        "MissionId": mission_id_text,
        "Destination": obj["destination"],
        "IntendedDelivery": obj["intendedDelivery"],
        "HandlingType": handling_code,
        "Truncated": False,
    }, 0


def _parse_unprocessable_object(reply_object):
    """
    Read a PlcUnprocessableDetails object {reason, message}.

    Args:
        reply_object (dict): decoded 422 body.

    Returns:
        tuple (fields, error_code): see parse_unprocessable.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: ParseUnprocessable.st (reason required and exact; message optional, null or empty means none, up to 256).
    """
    is_reason_present, reason_value = _read_field(reply_object, "reason")
    if not is_reason_present:
        return {}, ERROR_UNPROCESSABLE_MISSING
    reason_code = None
    if _is_text(reason_value):
        reason_code = movulift.core.routes.UNPROCESSABLE_REASON_CODE.get(reason_value)
    if reason_code is None:
        # Wrong type, null, empty, or any other word (case-sensitive): 9051.
        return {}, ERROR_UNPROCESSABLE_REASON
    message_text = _read_field(reply_object, "message")[1]
    if message_text is None:
        message_text = ""
    if not _is_text(message_text):
        return {}, ERROR_UNPROCESSABLE_INVALID
    # The PLC cell holds 256 characters; a longer message makes the whole reply unreadable (ParseUnprocessable.st: 9048).
    if len(message_text) > movulift.core.routes.LIMITS["unprocessable_message"]:
        return {}, ERROR_UNPROCESSABLE_PARSE
    return {
        "Reason": reason_code,
        "ReasonName": reason_value,
        "Message": message_text,
        "HasMessage": len(message_text) > 0,
    }, 0


def parse_unprocessable(obj_or_text, route_key):
    """
    Read a 422 reply. Only the status class matters for control flow; this reads the reason and text for the machine and the log.

    Args:
        obj_or_text (dict or str): the decoded 422 body: an object, or a bare JSON string.
        route_key (str): key of core.routes.ROUTES. Decides whether the 422 is an object or a bare string.

    Returns:
        tuple (fields, error_code). fields has Reason (1 Fault, 2 Hold, 0 for a string-form route), ReasonName ("" for
        string form), Message (text up to 256 characters), HasMessage (bool).
        Object routes (lift-pickup, lift-delivery, lift-load-moved, position-state-changed): 9048 not an object or text
        over 256; 9049 reason missing; 9051 reason not Fault or Hold; 9050 message not text.
        String routes (checkpoints, heartbeat, position-status) and routes with no declared 422: a text is taken as the
        Message; the text is free-form (never branched on); 9048 when it is over 256 characters or is not text.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError for a route_key that is not in core.routes.ROUTES (a caller bug).
    Design: Set A routes/index.md (422 forms), spec v10 per-path 422 schema; ParseUnprocessable.st; DISC:72 (never branch on 422 text).
            ARCHITECT-REVIEW: a non-text body on a string-form route is 9048 here; the PLC build did not parse that form.
    """
    routes = movulift.core.routes
    if route_key not in routes.ROUTES:
        raise ValueError("unknown route_key: " + str(route_key))
    if routes.ROUTES[route_key]["unprocessable"] == "object":
        if not isinstance(obj_or_text, dict):
            return {}, ERROR_UNPROCESSABLE_PARSE
        return _parse_unprocessable_object(obj_or_text)
    if not _is_text(obj_or_text) or len(obj_or_text) > routes.LIMITS["unprocessable_message"]:
        return {}, ERROR_UNPROCESSABLE_PARSE
    return {
        "Reason": 0,
        "ReasonName": "",
        "Message": obj_or_text,
        "HasMessage": len(obj_or_text) > 0,
    }, 0


def parse_health(obj):
    """
    Read the 200 reply of GET health (MovuHealth).

    Args:
        obj (dict): decoded JSON with apiStatus (Unhealthy, Degraded or Healthy) and healthChecks (list of {name, status}).

    Returns:
        tuple (fields, error_code). fields has ApiStatus (text) and Checks (list of {"name", "status"} dicts, at most 32).
        Errors: 9032 not an object; 9033 apiStatus or healthChecks missing; 9034 wrong type, a word outside the enum, a
        name over 64 characters, or more than 32 checks.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: spec v10 MovuHealth. The PLC build never read the body (health card: any 2xx sets ServiceHealthy), so the caller
            decides what ApiStatus means. ARCHITECT-REVIEW: no PLC error code exists for a health reply; 9032-9034 (the
            position-status reply codes) are reused. The 32 and 64 bounds are a design choice (CODING_STANDARD section 5).
    """
    if not isinstance(obj, dict):
        return {}, ERROR_POSITION_REPLY_PARSE
    for field_name in ("apiStatus", "healthChecks"):
        if not _read_field(obj, field_name)[0]:
            return {}, ERROR_POSITION_REPLY_MISSING
    limits = movulift.core.routes.LIMITS
    status_words = movulift.core.routes.HEALTH_STATUS_WORDS
    api_status = obj["apiStatus"]
    check_list = obj["healthChecks"]
    if not _is_text(api_status) or api_status not in status_words:
        return {}, ERROR_POSITION_REPLY_INVALID
    if not isinstance(check_list, list) or len(check_list) > limits["health_check_count"]:
        return {}, ERROR_POSITION_REPLY_INVALID
    checks = []
    for check_entry in check_list:
        if not isinstance(check_entry, dict):
            return {}, ERROR_POSITION_REPLY_INVALID
        check_name = check_entry.get("name")
        check_status = check_entry.get("status")
        if (not _is_text(check_name) or len(check_name) > limits["health_check_name"]
                or not _is_text(check_status) or check_status not in status_words):
            return {}, ERROR_POSITION_REPLY_INVALID
        checks.append({"name": check_name, "status": check_status})
    return {"ApiStatus": api_status, "Checks": checks}, 0


def parse_position_status(obj):
    """
    Read the 200 reply of position-status (MovuPositionDetails).

    Args:
        obj (dict): decoded JSON with disabled (bool, required) and barcode (text or null, optional).

    Returns:
        tuple (fields, error_code). fields has Disabled (bool), Barcode (text up to 64 characters, "" when absent, null or
        empty) and HasBarcode (bool).
        Errors: 9032 not an object; 9033 disabled missing; 9034 disabled not a bool, or barcode not text or over 64.

    Side effects: none.  Tags written: none.
    Errors: none (bad input is a returned code).
    Design: PosStatusParse.st (disabled exactly true or false; barcode absent, null or empty means no barcode; other keys
            ignored); Set A position-status reply table.
    """
    if not isinstance(obj, dict):
        return {}, ERROR_POSITION_REPLY_PARSE
    is_disabled_present, disabled_value = _read_field(obj, "disabled")
    if not is_disabled_present:
        return {}, ERROR_POSITION_REPLY_MISSING
    if not isinstance(disabled_value, bool):
        return {}, ERROR_POSITION_REPLY_INVALID
    barcode_text = _read_field(obj, "barcode")[1]
    if barcode_text is None:
        barcode_text = ""
    if not _is_text(barcode_text) or len(barcode_text) > movulift.core.routes.LIMITS["barcode"]:
        return {}, ERROR_POSITION_REPLY_INVALID
    return {
        "Disabled": disabled_value,
        "Barcode": barcode_text,
        "HasBarcode": len(barcode_text) > 0,
    }, 0
