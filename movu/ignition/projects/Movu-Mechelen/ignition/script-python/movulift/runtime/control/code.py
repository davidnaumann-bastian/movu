"""
movulift.runtime.control: the MovuControl timer body. One tick steps every area (legs, heartbeat, poll, load-moved, direction
sender), the channel health polls and the machine-facing outputs, then drains the event journal.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 D2 (core steps return actions, runtime applies them), D3 (one Dedicated 100 ms MovuControl timer), D4, D9
        (health per channel, result written to every area OUT of the channel), D10 (IntegrationHeartbeat, zone MOV.Heartbeat),
        section 4 (action model); Set B how-to/publish-health.md steps 8 and 10, how-to/manage-configuration.md;
        WO_MVP_INTEGRATE items 1 and 2 (exact core input shapes, state kept between ticks, one path authority).
Used by: gateway timer script MovuControl -> movulift.runtime.control.run(); movulift.runtime.lifecycle (read_config, refresh_names,
        publish_config_result).
Tags read: Movu/Config/**, Movu/Run/{Generation, StartId}, Movu/Channel/<ch>/State/{Severity, ClampIntervalMs}, the area members named
        in runtime.paths LIFT_IN_READ_MEMBERS, *_OUT_READ_MEMBERS, ZONE_READ_MEMBERS, POSITION_IN_READ_MEMBERS, Movu/<area>/Mission/*,
        the PosDir members in runtime.paths POSDIR_READ_MEMBERS of every direction position (core.posdir.is_direction_position),
        and the area's request records (Movu/Channel/<ch>/Requests/<area>_<role>, Channel_health).
Tags written (this module): Movu/Run/{ConfigValid, ConfigErrors}, Movu/Channel/<ch>/State/{ServiceHealthy, HealthOk, HealthFail},
        Movu/<area>/Status/* and LoadMoved/* (mirrors of the kept state, changed members only), <LiftOUT|NonLiftOUT>/{CommOK,
        ServiceHealthy, IntegrationHeartbeat}, Zone/<k>/MOV/Heartbeat. Through runtime.apply, the actions of core.legs (LiftOUT/*,
        Mission/*, Leg/<Kind>/*), core.status (Alarms/*, requests), core.poll (Pos/<k>/*, LiftOUT/Pos_Disabled_kk, Pos_AutoOK_kk,
        NonLiftOUT/Disabled_kk, Zone/<k>/MOV/*), core.loadmoved (LiftOUT/LoadMoved*) and core.posdir (<IN>/Pos_kk/PosDir/MOV_*,
        MOV_Disable on lift areas only; Pos/<k>/{CurrentDirection, TargetDirection, OperatorDirection, SyncFault}). No tag path is
        spelled here: every path comes from movulift.runtime.paths.

Step state (WO_MVP_INTEGRATE item 1). The states the core step functions return are kept in the shared store "control" (getGlobals)
and handed back on the next tick; they are never read back from tags:
    store["generation"]                 the running generation the states belong to; another generation starts from scratch.
    store["areas"][area]                {"start_id", "legs": {"pickup", "deliver"}, "status", "status_mirror", "poll", "positions",
                                        "loadmoved", "loadmoved_mirror", "posdir", "toggles"}; a new Movu/Run/StartId (restart) gives fresh
                                        initial_*_state() values (D4: every leg at step 0 rules, every position trigger R).
    store["health"][channel], store["health_written"][channel]   the channel health poll and its last published counters.
What a human watches is mirrored to tags: core.legs and core.poll write their own mirrors (Leg/*, Pos/<k>/*) as actions; this
module mirrors Status/* and LoadMoved/*. Inputs are plain values: Jython long is turned into int, a value whose quality is not Good
is None (core never treats None as true or false).
"""
import traceback

STORE_NAME = "control"

# Request roles stepped by this module per area kind (DS-IGN-03 section 3; the posdir sender is wave 6, WO_MVP_POSDIR).
STEPPED_ROLES_BY_KIND = {"lift": ("pickup", "deliver", "status", "poll", "loadmoved", "posdir"), "nonlift": ("poll", "posdir")}
LEG_KINDS = ("pickup", "deliver")  # pickup first: the deliver leg must see the pickup leg's ownership write of the same tick

# core.poll zone input key -> ZoneIO member (runtime.paths.ZONE_READ_MEMBERS); core.poll module docstring "zone slot".
ZONE_INPUT_KEYS = (("cnv_full", "CNV/Full"), ("cnv_pallet_present", "CNV/PalletPresent"), ("cnv_fault", "CNV/Fault"),
                   ("cnv_alive", "CNV/MovuAlive"), ("cnv_barcode", "CNV/Barcode"), ("cnv_reset_seq", "CNV/ResetSeq"),
                   ("mov_reset_ack", "MOV/ResetAck"), ("mov_fault", "MOV/Fault"))
ZONE_ALIVE_MEMBER = "CNV/MovuAlive"
ZONE_HEARTBEAT_MEMBER = "MOV/Heartbeat"
# core.poll plain (no zone) input key -> PosIN member (runtime.paths.POSITION_IN_READ_MEMBERS).
POSITION_INPUT_KEYS = (("position_status", "PositionStatus"), ("barcode", "Barcode"))
# The sync fault of the direction block, a Faulted source of the zone state in core.poll (Set B position-state-changed
# Prerequisites: "its copy of the sync fault, which the status poll reads as a Faulted source").
POSDIR_SYNC_FAULT_MEMBER = "MOV_SyncFault"

# Mission owner handed to core.loadmoved when Mission/Owner is not readable: any text but "" counts as "a mission is active",
# so an unreadable owner blocks the prompt and the send (fail closed, D7).
OWNER_UNKNOWN = "unknown"

ZONE_HEARTBEAT_PERIOD_MS = 1000  # D10
ZONE_HEARTBEAT_MAX = 2147483647  # D10: wraps 2147483647 -> 1
CONFIG_ERRORS_MAX_LENGTH = 2000  # text written to Movu/Run/ConfigErrors (bounded, CODING_STANDARD section 5)


def _store():
    """
    Return this module's shared store (survives project saves) with its parts present.

    Args: none.
    Returns:
        dict with "names", "areas", "health", "health_written" (and "generation", "config_signature" once set).

    Side effects: creates missing parts.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D4; module doc "Step state". runtime.lifecycle.on_startup empties it.
    """
    store = movulift.io.tagio.shared_store(movulift.runtime.paths.global_store_key(STORE_NAME))
    for part_name in ("names", "areas", "health", "health_written"):
        if part_name not in store:
            store[part_name] = {}
    return store


def refresh_names():
    """
    Browse the Movu/Config folders and remember the channel, area and slot names.

    Args: none.
    Returns:
        dict: the names that were found: {"channels": [...], "areas": [...], "slots": {area: [slot names]}}.

    Side effects: browse calls.  Tags written: none.
    Errors: none (a failed browse reads as empty and config validation then refuses the result).
    Design: DS-IGN-03 section 3 (names are folders, not code). Called by lifecycle at start-up and by read_config when empty.
    """
    store = _store()
    paths = movulift.runtime.paths
    browse = movulift.io.tagio.browse_names
    names = {"channels": browse(paths.config_channel_folder()), "areas": browse(paths.config_area_folder()), "slots": {}}
    for area_name in names["areas"]:
        names["slots"][area_name] = browse(paths.config_area(area_name, "Pos"))
    store["names"] = names
    return names


def _config_paths(names):
    """
    List (path, section, name, slot, key) for every config tag to read.

    Args:
        names (dict): result of refresh_names.
    Returns:
        list of tuples (path, section, name, slot_name_or_None, key).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 3 (the keys are the CONFIG_DEFAULTS keys of core.config).
    """
    defaults = movulift.core.config.CONFIG_DEFAULTS
    paths = movulift.runtime.paths
    wanted = [(paths.config_site(key), "Site", None, None, key) for key in sorted(defaults["Site"])]
    for channel_name in names["channels"]:
        for key in sorted(defaults["Channel"]):
            wanted.append((paths.config_channel(channel_name, key), "Channel", channel_name, None, key))
    for area_name in names["areas"]:
        for key in sorted(defaults["Area"]):
            wanted.append((paths.config_area(area_name, key), "Area", area_name, None, key))
        for slot_name in names["slots"].get(area_name, []):
            for key in sorted(defaults["Pos"]):
                wanted.append((paths.config_position(area_name, slot_name, key), "Pos", area_name, slot_name, key))
    return wanted


def read_config():
    """
    Read every Movu/Config tag in one call and return the merged config dict.

    Args: none.
    Returns:
        dict: core.config.merge_defaults of the values read. A tag that is missing or not good quality reads as None, so validation
        refuses it instead of silently using a default (fail closed, D7).

    Side effects: one readBlocking (plus a browse when the name cache is empty).  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 3; Set B manage-configuration.md (a config tag change is read at the next run).
    """
    store = _store()
    names = store["names"] if store["names"] else refresh_names()
    wanted = _config_paths(names)
    values = movulift.io.tagio.read_values([entry[0] for entry in wanted])
    raw = {"Site": {}, "Channel": {}, "Area": {}}
    for (_path_text, section, name, slot_name, key), (value, is_good) in zip(wanted, values):
        value = value if is_good else None
        if section == "Site":
            raw["Site"][key] = value
        elif section == "Channel":
            raw["Channel"].setdefault(name, {})[key] = value
        elif section == "Area":
            raw["Area"].setdefault(name, {})[key] = value
        else:
            raw["Area"].setdefault(name, {}).setdefault("Pos", {}).setdefault(slot_name, {})[key] = value
    for area_name in names["areas"]:
        raw["Area"].setdefault(area_name, {})
    for channel_name in names["channels"]:
        raw["Channel"].setdefault(channel_name, {})
    return movulift.core.config.merge_defaults(raw)


def publish_config_result(problems, now_ms, force=False):
    """
    Write Movu/Run/ConfigValid and ConfigErrors and post config.alarm, but only when the result changed (flood control).

    Args:
        problems (list of str): result of core.config.validate_config.
        now_ms (int): wall clock, epoch milliseconds.
        force (bool): write even when unchanged (start-up).
    Returns:
        bool: True when it wrote.

    Side effects: one write; one journal post when problems exist and changed.  Tags written: Movu/Run/ConfigValid, Movu/Run/ConfigErrors.
    Errors: none.
    Design: Set B configuration-resources.md :106 (invalid config: channel stays stopped, config.alarm posted at Error, never gated).
            ARCHITECT-REVIEW: the event code is the number of problems; the text is the first problem.
    """
    store = _store()
    signature = "|".join(problems)
    if not force and store.get("config_signature") == signature:
        return False
    store["config_signature"] = signature
    error_text = movulift.core.jtext.cap_text("; ".join(problems), CONFIG_ERRORS_MAX_LENGTH)
    movulift.io.tagio.write_values([(movulift.runtime.paths.run_member("ConfigValid"), len(problems) == 0), (movulift.runtime.paths.run_member("ConfigErrors"), error_text)])
    if problems:
        event = movulift.core.events.make_event("config.alarm", len(problems), problems[0], None, None, now_ms)
        movulift.runtime.journal.post(event)
    return True



# ---------------------------------------------------------------------------------------------------------------------
# Plain values, state keeping
# ---------------------------------------------------------------------------------------------------------------------
def _plain(value):
    """
    Turn a tag value into the plain Python value core expects: Jython long -> int; bool, text, None unchanged.

    Args:
        value (object): value read from a tag (None when the quality was not Good).
    Returns:
        object.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: WO_MVP_INTEGRATE item 1 ("pass plain ints"); WO_MVP_POLL_FACTS (isinstance(x, int) is False for a Jython long).
    """
    if value is None or isinstance(value, bool):
        return value
    if type(value).__name__ in ("int", "long"):
        return int(value)
    return value


def _use_generation(generation):
    """
    Empty the kept step states when they belong to another generation than the running one.

    Args:
        generation (int): running generation (runtime.lifecycle.running_generation()).
    Returns:
        dict: the store.

    Side effects: may empty store["areas"], ["health"], ["health_written"].  Tags written: none.
    Errors: none.
    Design: WO_MVP_INTEGRATE item 1 (state kept per area keyed by Generation).
    """
    store = _store()
    if store.get("generation") != generation:
        store["generation"] = generation
        store["areas"] = {}
        store["health"] = {}
        store["health_written"] = {}
    return store


def _area_state(area_name, start_id):
    """
    Return the kept step states of one area; a new StartId (a restart) or a first tick gives fresh initial states.

    Args:
        area_name (str): area folder name.
        start_id (int or None): Movu/Run/StartId of this run.
    Returns:
        dict (see the module doc "Step state").

    Side effects: may replace the area's entry in the store.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D4 (a restart starts every leg at step 0 and marks every position stale); core initial_*_state().
    """
    areas = _store()["areas"]
    area_state = areas.get(area_name)
    if area_state is None or area_state["start_id"] != start_id:
        core = movulift.core
        area_state = {"start_id": start_id,
                      "legs": dict((leg_kind, core.legs.initial_leg_state(leg_kind)) for leg_kind in LEG_KINDS),
                      "status": core.status.initial_status_state(), "status_mirror": None,
                      "poll": core.poll.initial_poll_state(), "positions": [],
                      "loadmoved": core.loadmoved.initial_load_moved_state(), "loadmoved_mirror": None,
                      "posdir": core.posdir.initial_posdir_state(), "toggles": {}}
        areas[area_name] = area_state
    return area_state


def _core_area_config(area_config):
    """
    Give the area config in the shape the core step functions read: the merged config plus "Positions", a list by slot.

    Args:
        area_config (dict): merged area config (core.config); its "Pos" maps slot int -> position config.
    Returns:
        dict (a new dict; area_config is not changed).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core.legs / core.mission / core.poll module docstrings (area_config "Positions" list, index = slot k).
    """
    core_config = dict(area_config)
    core_config["Positions"] = [area_config["Pos"].get(slot_index, {}) for slot_index in range(area_config["PositionCount"])]
    return core_config


# ---------------------------------------------------------------------------------------------------------------------
# Reading an area
# ---------------------------------------------------------------------------------------------------------------------
def _area_read_list(area_name, area_config):
    """
    List what one area tick reads: (where, slot, member, full path) for every member the core step functions need.

    Args:
        area_name (str): area folder name.
        area_config (dict): merged area config.
    Returns:
        list of tuples (where, slot_index_or_None, member, path); where is "IN", "OUT", "Mission", "Zone", "PosIN" or "PosDir".

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: WO_MVP_INTEGRATE items 1 and 2 (read back zone MOV.Fault, MOV.ResetAck and LiftOUT LoadMoved*; paths from runtime.paths).
    """
    paths = movulift.runtime.paths
    kind = area_config["Kind"]
    wanted = []
    if kind == "lift":
        wanted.extend(("IN", None, member, paths.machine_in(area_name, kind, member)) for member in paths.LIFT_IN_READ_MEMBERS)
        wanted.extend(("Mission", None, member, paths.mission(area_name, member)) for member, _default in movulift.core.steps.MISSION_FIELDS)
    out_members = paths.LIFT_OUT_READ_MEMBERS if kind == "lift" else paths.NONLIFT_OUT_READ_MEMBERS
    wanted.extend(("OUT", None, member, paths.machine_out(area_name, kind, member)) for member in out_members)
    for slot_index in range(area_config["PositionCount"]):
        if area_config["Pos"].get(slot_index, {}).get("HasZone"):
            wanted.extend(("Zone", slot_index, member, paths.zone(area_name, slot_index, member)) for member in paths.ZONE_READ_MEMBERS)
        else:
            wanted.extend(("PosIN", slot_index, member,
                           paths.area_path(area_name, paths.relative_in_position(kind, slot_index, member)))
                          for member in paths.POSITION_IN_READ_MEMBERS)
        if movulift.core.posdir.is_direction_position(area_config["Pos"].get(slot_index, {})):
            wanted.extend(("PosDir", slot_index, member, paths.area_path(area_name, paths.relative_posdir(kind, slot_index, member)))
                          for member in paths.POSDIR_READ_MEMBERS)
    return wanted


def _read_area(area_name, area_config):
    """
    Read every member one area tick needs in one readBlocking and sort the values into a view.

    Args:
        area_name (str): area folder name.
        area_config (dict): merged area config.
    Returns:
        dict: {"IN": {member: value}, "OUT": {...}, "Mission": {...}, "Zone": {slot: {member: value}}, "PosIN": {slot: {...}},
        "PosDir": {slot: {...}}, "ZoneAliveGood": {slot: bool}}. A value that is not Good is None; numbers are plain ints.

    Side effects: one readBlocking.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D3 (per area one read every tick, levels re-read).
    """
    wanted = _area_read_list(area_name, area_config)
    values = movulift.io.tagio.read_values([entry[3] for entry in wanted])
    view = {"IN": {}, "OUT": {}, "Mission": {}, "Zone": {}, "PosIN": {}, "PosDir": {}, "ZoneAliveGood": {}}
    for (where, slot_index, member, _path), (value, is_good) in zip(wanted, values):
        value = _plain(value) if is_good else None
        if slot_index is None:
            view[where][member] = value
        else:
            view[where].setdefault(slot_index, {})[member] = value
            if where == "Zone" and member == ZONE_ALIVE_MEMBER:
                view["ZoneAliveGood"][slot_index] = bool(is_good)
    return view


def _normalise_record(record):
    """
    Give a request record as the core step functions read it: State as its name, numbers plain, the reply decoded.

    Args:
        record (dict): from runtime.requests.read_records (members None when not Good).
    Returns:
        dict: every member, State as a name (None when unreadable or unknown), "ReplyParsed" (decoded JSON or None).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 4 (request results by role); runtime.paths.STATE_NAMES (numbers of this build).
    D8/D13 amendment 2026-12-12: a record with a direct submit the worker has not accepted yet (runtime.requests.awaiting_worker)
    reads as "Requested": its State and result members still belong to the previous call and must not be consumed twice.
    """
    normalised = dict((member, _plain(value)) for member, value in record.items())
    normalised["State"] = movulift.runtime.paths.STATE_NAMES.get(normalised.get("State"))
    if movulift.runtime.requests.awaiting_worker(normalised):
        normalised["State"] = movulift.runtime.paths.STATE_NAMES[movulift.runtime.paths.STATE_REQUESTED]
    parsed, _parse_failed = movulift.io.http.decode_json(record.get("Reply") or "")
    normalised["ReplyParsed"] = parsed
    return normalised


def _read_requests(channel_name, area_name, roles):
    """
    Read the area's request records of the given roles in one readBlocking.

    Args:
        channel_name (str): the area's channel.
        area_name (str): area folder name.
        roles (tuple of str): request roles.
    Returns:
        dict role -> normalised record (see _normalise_record).

    Side effects: one readBlocking.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 3 (Requests/<area>_<role>).
    """
    paths = movulift.runtime.paths
    records = movulift.runtime.requests.read_records(channel_name, [paths.record_name(area_name, role) for role in roles])
    return dict((role, _normalise_record(record)) for role, record in zip(roles, records))


# ---------------------------------------------------------------------------------------------------------------------
# Input shapes of the core step functions (each documented in the core module's docstring)
# ---------------------------------------------------------------------------------------------------------------------
def _leg_inputs(view, requests, comm_ok, leg_states):
    """
    Build the core.legs input dict: LiftIN, CommOK, Mission, requests (Reply = decoded JSON), legs (both leg states).

    Args:
        view (dict): area view.
        requests (dict): role -> normalised record.
        comm_ok (bool): the channel's CommOK.
        leg_states (dict): leg kind -> kept leg state (the pickup state already stepped this tick when the deliver leg runs).
    Returns:
        dict.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core.legs module docstring "Inputs".
    """
    leg_requests = {}
    for leg_kind in LEG_KINDS:
        record = dict(requests[leg_kind])
        record["Reply"] = record["ReplyParsed"]
        leg_requests[leg_kind] = record
    return {"LiftIN": view["IN"], "CommOK": comm_ok, "Mission": view["Mission"], "requests": leg_requests,
            "legs": dict((leg_kind, dict(leg_states[leg_kind])) for leg_kind in LEG_KINDS)}


def _position_reply(record):
    """
    Turn a poll record's decoded reply into the fields core.poll reads (core.replies.parse_position_status), or None.

    Args:
        record (dict): normalised poll record.
    Returns:
        dict or None: {"Disabled", "Barcode", "HasBarcode"}; None when there is no readable reply.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core.poll module docstring (request Reply = the parsed position-status fields).
    """
    if not isinstance(record.get("ReplyParsed"), dict):
        return None
    fields, error_code = movulift.core.replies.parse_position_status(record["ReplyParsed"])
    return fields if error_code == 0 else None


def _poll_inputs(area_config, view, requests, comm_ok, clamp_ms, start_id):
    """
    Build the core.poll input dict: start_id, comm_ok, channel_clamp_ms, request, positions (one dict per slot).

    Args:
        area_config (dict): merged area config.
        view (dict): area view.
        requests (dict): role -> normalised record.
        comm_ok (bool): the channel's CommOK.
        clamp_ms (int): the channel's ClampIntervalMs (0 = none).
        start_id (int or None): Movu/Run/StartId.
    Returns:
        dict.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core.poll module docstring "INPUT SHAPES" (zone slot / other slot keys).
    """
    record = dict(requests["poll"])
    record["Reply"] = _position_reply(record)
    positions = []
    for slot_index in range(area_config["PositionCount"]):
        if area_config["Pos"].get(slot_index, {}).get("HasZone"):
            zone_values = view["Zone"].get(slot_index, {})
            position_input = dict((key, zone_values.get(member)) for key, member in ZONE_INPUT_KEYS)
            position_input["cnv_alive_good"] = view["ZoneAliveGood"].get(slot_index, False)
            position_input["sync_fault"] = view["PosDir"].get(slot_index, {}).get(POSDIR_SYNC_FAULT_MEMBER)
        else:
            position_values = view["PosIN"].get(slot_index, {})
            position_input = dict((key, position_values.get(member)) for key, member in POSITION_INPUT_KEYS)
        positions.append(position_input)
    return {"start_id": start_id, "comm_ok": comm_ok, "channel_clamp_ms": clamp_ms or 0, "request": record,
            "positions": positions}


def _load_moved_inputs(view, requests):
    """
    Build the core.loadmoved input dict: lift_in, lift_out (read-back), mission_owner, request.

    Args:
        view (dict): area view.
        requests (dict): role -> normalised record.
    Returns:
        dict.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core.loadmoved module docstring "INPUT SHAPES"; OWNER_UNKNOWN when Mission/Owner is not readable.
    """
    owner = view["Mission"].get("Owner")
    return {"lift_in": view["IN"], "lift_out": view["OUT"], "mission_owner": OWNER_UNKNOWN if owner is None else owner,
            "request": requests["loadmoved"]}


def _posdir_inputs(area_config, view, requests, comm_ok, start_id, poll_positions):
    """
    Build the core.posdir input dict: start_id, comm_ok, request (Reply = decoded JSON), positions (one dict per slot).

    Args:
        area_config (dict): merged area config.
        view (dict): area view (PosDir and Zone values of this tick).
        requests (dict): role -> normalised record.
        comm_ok (bool): the channel's CommOK.
        start_id (int or None): Movu/Run/StartId.
        poll_positions (list): core.poll's position states after this tick's poll step (service_disabled, status_now,
            last_reply_ms).
    Returns:
        dict.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core.posdir module docstring "INPUT SHAPES"; Set B position-state-changed (the hand-over of the position-status
            handler: the `disabled` of the last used 200).
    """
    record = dict(requests["posdir"])
    record["Reply"] = record["ReplyParsed"]
    positions = []
    for slot_index in range(area_config["PositionCount"]):
        poll_position = poll_positions[slot_index] if slot_index < len(poll_positions) else {}
        has_reply = (poll_position.get("last_reply_ms") or 0) > 0
        positions.append({"posdir": view["PosDir"].get(slot_index, {}),
                          "reset_seq": view["Zone"].get(slot_index, {}).get("CNV/ResetSeq"),
                          "service_disabled": poll_position.get("service_disabled") if has_reply else None,
                          "position_status": poll_position.get("status_now") or 0,
                          "poll_reply_ms": poll_position.get("last_reply_ms") or 0})
    return {"start_id": start_id, "comm_ok": comm_ok, "request": record, "positions": positions}


# ---------------------------------------------------------------------------------------------------------------------
# Applying actions and mirrors
# ---------------------------------------------------------------------------------------------------------------------
def _apply(area_name, channel_name, actions, view):
    """
    Apply an action list through runtime.apply and copy its Mission/* and OUT writes into the view (seen later in this tick).

    Args:
        area_name (str): area folder name.
        channel_name (str): the area's channel (no extra read in runtime.apply).
        actions (list): DS-IGN-03 section 4 tuples.
        view (dict): area view, changed.
    Returns:
        dict or None: the runtime.apply summary ("refused" lists the roles whose request action did not land); None when
        there were no actions.

    Side effects: runtime.apply.apply_actions (tag writes, request writes, events).  Tags written: what the actions name.
    Errors: none raised here (an exception from apply propagates to the area guard in run()).
    Design: DS-IGN-03 section 4; one leg owns the lift: the pickup leg's Mission/Owner write is seen by the deliver leg.
    """
    if not actions:
        return None
    summary = movulift.runtime.apply.apply_actions(area_name, actions, channel_name)
    for action in actions:
        if action[0] == "write" and action[1].count("/") == 1:
            folder, member = action[1].split("/")
            if folder == "Mission":
                view["Mission"][member] = action[2]
            elif folder in movulift.runtime.paths.OUT_FOLDER_BY_KIND.values():
                view["OUT"][member] = action[2]
    return summary


def _mirror_writes(folder, previous_mirror, state):
    """
    Give the write actions that mirror a kept state dict into its tag folder, only for members that changed.

    Args:
        folder (str): "Status" or "LoadMoved".
        previous_mirror (dict or None): what was mirrored last; None writes every member.
        state (dict): the state just returned by the step function (flat: member -> plain value).
    Returns:
        list of ("write", relative_path, value).

    Side effects: none.  Tags written: none here.
    Errors: none.
    Design: DS-IGN-03 D4 (state a human watches is in memory tags); write only what changed.
    """
    paths = movulift.runtime.paths
    return [("write", paths.relative_folder_member(folder, member), state[member]) for member in sorted(state.keys())
            if previous_mirror is None or previous_mirror.get(member) != state[member]]


# ---------------------------------------------------------------------------------------------------------------------
# The steps of one area tick
# ---------------------------------------------------------------------------------------------------------------------
def _step_legs(tick, area_state):
    """
    Step the pickup leg, apply its actions, then the deliver leg (which sees the pickup leg's state and writes).

    Args:
        tick (dict): area tick context (area_name, channel_name, core_config, view, requests, comm_ok, now_ms).
        area_state (dict): kept area state; "legs" is updated.
    Returns:
        None.

    Side effects: tag writes and request writes through runtime.apply.  Tags written: LiftOUT/*, Mission/*, Leg/<Kind>/*.
    Errors: an exception propagates to the area guard.
    Design: DS-IGN-03 section 5 (one leg owns the lift); core.legs.step_leg.
    """
    leg_states = area_state["legs"]
    for leg_kind in LEG_KINDS:
        inputs = _leg_inputs(tick["view"], tick["requests"], tick["comm_ok"], leg_states)
        new_state, actions = movulift.core.legs.step_leg(leg_kind, leg_states[leg_kind], inputs, tick["core_config"],
                                                         tick["now_ms"])
        leg_states[leg_kind] = new_state
        _apply(tick["area_name"], tick["channel_name"], actions, tick["view"])


def _step_status(tick, area_state):
    """
    Step the heartbeat, apply its actions and mirror the changed state members to Status/*.

    Args:
        tick (dict): area tick context.
        area_state (dict): kept area state; "status" and "status_mirror" are updated.
    Returns:
        None.

    Side effects: tag writes and request writes through runtime.apply.  Tags written: Status/*, Alarms/* (alarm actions).
    Errors: an exception propagates to the area guard.
    Design: DS-IGN-03 section 2 core.status (inputs IN and requests["status"]).
    """
    inputs = {"IN": tick["view"]["IN"], "requests": {"status": tick["requests"]["status"]}}
    new_state, actions = movulift.core.status.step_status(area_state["status"], inputs, tick["core_config"], tick["now_ms"])
    writes = _mirror_writes("Status", area_state["status_mirror"], new_state)
    area_state["status"] = new_state
    area_state["status_mirror"] = dict(new_state)
    _apply(tick["area_name"], tick["channel_name"], list(actions) + writes, tick["view"])


def _step_poll(tick, area_state):
    """
    Step position polling (scheduler, replies, zone state, stale gate) and apply its actions (it mirrors Pos/<k>/* itself).

    Args:
        tick (dict): area tick context (also clamp_ms, start_id).
        area_state (dict): kept area state; "poll" and "positions" are updated.
    Returns:
        None.

    Side effects: tag writes and request writes through runtime.apply.  Tags written: Pos/<k>/* (Movu_PositionState members),
    LiftOUT/Pos_Disabled_kk, Pos_AutoOK_kk or NonLiftOUT/Disabled_kk, Zone/<k>/MOV/*.
    Errors: an exception propagates to the area guard.
    Design: DS-IGN-03 D8; core.poll (its internal position dicts stay in the store: only its own mirror actions reach tags).
    """
    inputs = _poll_inputs(tick["core_config"], tick["view"], tick["requests"], tick["comm_ok"], tick["clamp_ms"],
                          tick["start_id"])
    new_poll, new_positions, actions = movulift.core.poll.step_poll(area_state["poll"], area_state["positions"], inputs,
                                                                     tick["core_config"], tick["now_ms"])
    area_state["poll"] = new_poll
    area_state["positions"] = new_positions
    summary = _apply(tick["area_name"], tick["channel_name"], actions, tick["view"])
    if summary and movulift.core.poll.ROLE_POLL in summary["refused"]:
        # The submit did not reach the record (write failed or record not free): nothing is in flight. Without this the
        # scheduler would wait for a reply that never comes, or (direct submit) take the previous call's result as the reply
        # of the new position. The record is then freed by the "left Done by an earlier run" rule of core.poll.
        area_state["poll"] = dict(new_poll, inflight_position=-1)


def _step_load_moved(tick, area_state):
    """
    Step the load-moved requester, apply its actions and mirror the changed state members to LoadMoved/*.

    Args:
        tick (dict): area tick context.
        area_state (dict): kept area state; "loadmoved" and "loadmoved_mirror" are updated.
    Returns:
        None.

    Side effects: tag writes and request writes through runtime.apply.  Tags written: LiftOUT/LoadMoved*, LoadMoved/*.
    Errors: an exception propagates to the area guard.
    Design: DS-IGN-03 section 2 core.loadmoved.
    """
    inputs = _load_moved_inputs(tick["view"], tick["requests"])
    new_state, actions = movulift.core.loadmoved.step_load_moved(area_state["loadmoved"], inputs, tick["core_config"],
                                                                 tick["now_ms"])
    writes = _mirror_writes("LoadMoved", area_state["loadmoved_mirror"], new_state)
    area_state["loadmoved"] = new_state
    area_state["loadmoved_mirror"] = dict(new_state)
    _apply(tick["area_name"], tick["channel_name"], list(actions) + writes, tick["view"])


def _step_posdir(tick, area_state):
    """
    Step the area's direction sender and operator changes (after the poll: it reads this tick's service-side disabled).

    Args:
        tick (dict): area tick context (also start_id).
        area_state (dict): kept area state; "posdir" is updated; "positions" (core.poll's) is read.
    Returns:
        None.

    Side effects: tag writes and request writes through runtime.apply.  Tags written: <IN>/Pos_kk/PosDir/MOV_* (MOV_Disable on
    lift areas only), Pos/<k>/{CurrentDirection, TargetDirection, OperatorDirection, SyncFault}; the posdir record.
    Errors: an exception propagates to the area guard.
    Design: DS-IGN-03 D12 (wave 6); core.posdir.step_posdir.
    """
    inputs = _posdir_inputs(tick["core_config"], tick["view"], tick["requests"], tick["comm_ok"], tick["start_id"],
                            area_state["positions"])
    new_state, actions = movulift.core.posdir.step_posdir(area_state["posdir"], inputs, tick["core_config"], tick["now_ms"])
    area_state["posdir"] = new_state
    _apply(tick["area_name"], tick["channel_name"], actions, tick["view"])


def _next_zone_heartbeat(current_value):
    """
    Return the next zone heartbeat counter value: +1, wrapping 2147483647 to 1; an unreadable value restarts at 1.

    Args:
        current_value (int or None): value read from Zone/<k>/MOV/Heartbeat.
    Returns:
        int.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D10.
    """
    if type(current_value).__name__ not in ("int", "long") or current_value < 1 or current_value >= ZONE_HEARTBEAT_MAX:
        return 1
    return current_value + 1


def _output_actions(tick, area_config, toggles, context):
    """
    Work out the machine-facing output writes of one area for this tick (only the ones that change).

    Args:
        tick (dict): area tick context (view, channel_name, now_ms).
        area_config (dict): merged area config.
        toggles (dict): kept toggle times of the area ("heartbeat_ms", "zone_ms"), updated.
        context (dict): per-tick values (comm_ok, service_healthy per channel, heartbeat_period_ms).
    Returns:
        list of ("write", relative_path, value) actions.

    Side effects: updates toggles.  Tags written: none here (the caller applies the actions).
    Errors: none.
    Design: DS-IGN-03 D9 (CommOK and ServiceHealthy to every area OUT of the channel), D10 (IntegrationHeartbeat toggles every
            Site/IntegrationHeartbeatMs; zone MOV.Heartbeat +1 every 1000 ms). Set B publish-health.md steps 8 and 10.
    """
    paths = movulift.runtime.paths
    kind = area_config["Kind"]
    view_out = tick["view"]["OUT"]
    now_ms = tick["now_ms"]
    desired = [("CommOK", tick["comm_ok"])]
    if context["service_healthy"].get(tick["channel_name"]) is not None:
        desired.append(("ServiceHealthy", context["service_healthy"][tick["channel_name"]]))
    writes = [("write", paths.relative_out(kind, member), value) for member, value in desired if view_out.get(member) != value]
    if toggles.get("heartbeat_ms") is None or now_ms - toggles["heartbeat_ms"] >= context["heartbeat_period_ms"]:
        toggles["heartbeat_ms"] = now_ms
        writes.append(("write", paths.relative_out(kind, "IntegrationHeartbeat"), not bool(view_out.get("IntegrationHeartbeat"))))
    if toggles.get("zone_ms") is None or now_ms - toggles["zone_ms"] >= ZONE_HEARTBEAT_PERIOD_MS:
        toggles["zone_ms"] = now_ms
        for slot_index in range(area_config["PositionCount"]):
            if area_config["Pos"].get(slot_index, {}).get("HasZone"):
                current_value = tick["view"]["Zone"].get(slot_index, {}).get(ZONE_HEARTBEAT_MEMBER)
                writes.append(("write", paths.relative_zone(slot_index, ZONE_HEARTBEAT_MEMBER), _next_zone_heartbeat(current_value)))
    return writes


def _run_area(area_name, area_config, context):
    """
    Run one area for one tick: read, write outputs, step legs / heartbeat / poll / load-moved / direction sender with their kept
    states.

    Args:
        area_name (str): area folder name.
        area_config (dict): merged area config (enabled, valid).
        context (dict): per-tick values (now_ms, start_id, comm_ok, clamp_ms, service_healthy, heartbeat_period_ms).
    Returns:
        None.

    Side effects: tag reads and writes, request writes, journal posts.  Tags written: see the module doc.
    Errors: any exception propagates to the one guard per area in run() (WO_MVP_INTEGRATE item 1: no per-step guards that
            would hide a shape error).
    Design: DS-IGN-03 D3 (one control timer for all areas), section 4. Outputs first: the PLC sees CommOK of this tick.
    """
    channel_name = area_config["Channel"]
    area_state = _area_state(area_name, context["start_id"])
    view = _read_area(area_name, area_config)
    tick = {"area_name": area_name, "channel_name": channel_name, "core_config": _core_area_config(area_config), "view": view,
            "requests": _read_requests(channel_name, area_name, STEPPED_ROLES_BY_KIND[area_config["Kind"]]),
            "comm_ok": context["comm_ok"].get(channel_name, False),  # unknown severity reads as not OK (fail closed)
            "clamp_ms": context["clamp_ms"].get(channel_name, 0), "start_id": context["start_id"], "now_ms": context["now_ms"]}
    _apply(area_name, channel_name, _output_actions(tick, area_config, area_state["toggles"], context), view)
    if area_config["Kind"] == "lift":
        _step_legs(tick, area_state)
        _step_status(tick, area_state)
    _step_poll(tick, area_state)
    if area_config["Kind"] == "lift":
        _step_load_moved(tick, area_state)
    _step_posdir(tick, area_state)


# ---------------------------------------------------------------------------------------------------------------------
# Channels and the tick
# ---------------------------------------------------------------------------------------------------------------------
def _run_channel_health(channel_name, channel_config, context):
    """
    Step one channel's health poll, apply its request actions to the channel health record, publish ServiceHealthy and the counters.

    Args:
        channel_name (str): channel folder name.
        channel_config (dict): merged channel config.
        context (dict): per-tick values; context["service_healthy"][channel] is set here for the area loop.
    Returns:
        None.

    Side effects: request writes through runtime.apply; writes when a value changed.
    Tags written: Movu/Channel/<ch>/State/{ServiceHealthy, HealthOk, HealthFail}; Requests/Channel_health (requester members).
    Errors: an exception propagates to the channel guard in run().
    Design: DS-IGN-03 D9; core.status.step_health. ARCHITECT-REVIEW: HealthOk = completed healthy calls, HealthFail = completed
            unhealthy calls (Set B publish-health.md member names).
    """
    store = _store()
    paths = movulift.runtime.paths
    record = _normalise_record(movulift.runtime.requests.read_records(channel_name, [paths.HEALTH_RECORD_NAME])[0])
    new_state, actions = movulift.core.status.step_health(
        store["health"].get(channel_name), {"requests": {"health": record}}, channel_config, context["now_ms"])
    store["health"][channel_name] = new_state
    # Channel-level actions: role "health" maps to the Channel_health record (runtime.apply); the area name is empty.
    movulift.runtime.apply.apply_actions("", actions, channel_name)
    context["service_healthy"][channel_name] = new_state["ServiceHealthy"]
    published = {"ServiceHealthy": new_state["ServiceHealthy"], "HealthOk": new_state["HealthCount"] - new_state["HealthFailCount"],
                 "HealthFail": new_state["HealthFailCount"]}
    if published != store["health_written"].get(channel_name) and new_state["ServiceHealthy"] is not None:
        pairs = [(paths.channel_state(channel_name, member), value) for member, value in sorted(published.items())]
        movulift.io.tagio.write_values(pairs)
        store["health_written"][channel_name] = published


def _read_channel_states(config):
    """
    Read Severity and ClampIntervalMs of every enabled channel's State; give the CommOK and clamp values.

    Args:
        config (dict): merged config.
    Returns:
        tuple (comm_ok, clamp_ms): dicts channel name -> bool and -> int. A severity that is not readable counts as not OK (fail closed).

    Side effects: one readBlocking.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 5 (CommOK = channel severity below 2); core.severity.comm_ok; Set B retry rule 8 (ClampIntervalMs).
    """
    paths = movulift.runtime.paths
    channel_names = sorted(name for name, channel in config["Channel"].items() if channel["Enabled"])
    read_paths = []
    for name in channel_names:
        read_paths.extend([paths.channel_state(name, "Severity"), paths.channel_state(name, "ClampIntervalMs")])
    values = movulift.io.tagio.read_values(read_paths)
    comm_ok = {}
    clamp_ms = {}
    for index, name in enumerate(channel_names):
        (severity, severity_good), (clamp, clamp_good) = values[2 * index], values[2 * index + 1]
        comm_ok[name] = bool(movulift.core.severity.comm_ok(_plain(severity))) if severity_good and severity is not None else False
        clamp_ms[name] = _plain(clamp) if clamp_good and clamp is not None else 0
    return comm_ok, clamp_ms


def _log_failure(what, error):
    """
    Log an exception raised by one area or channel so the other ones keep running.

    Args:
        what (str): for example "area Lift1".
        error (Exception): the exception.
    Returns:
        None.

    Side effects: one error log line with the traceback text (first 600 characters).  Tags written: none.
    Errors: none.
    Design: CODING_STANDARD section 4 (boundary handler classifies and logs with context, never swallows silently).
    """
    movulift.io.log.log("error", "control: {0} failed: {1} {2}".format(what, error, traceback.format_exc()[:600]))


def _read_run_tags(generation):
    """
    Read Movu/Run/Generation and StartId; tell whether the tag generation agrees with the running one.

    Args:
        generation (int): running generation (runtime.lifecycle.running_generation()).
    Returns:
        tuple (agrees, start_id): agrees is True when the tag holds the same positive generation; start_id plain or None.

    Side effects: one readBlocking.  Tags written: none.
    Errors: none.
    Design: runtime.lifecycle generation coding (tag positive while running, negated by on_shutdown); WO_MVP_INTEGRATE item 4.
    """
    paths = movulift.runtime.paths
    (tag_generation, generation_good), (start_id, start_good) = movulift.io.tagio.read_values(
        [paths.run_member("Generation"), paths.run_member("StartId")])
    agrees = bool(generation_good and _plain(tag_generation) == generation and generation > 0)
    return agrees, (_plain(start_id) if start_good else None)


def run():
    """
    The MovuControl timer body: one tick for every channel and area. Invalid configuration stops everything (fail closed).

    Args: none.
    Returns:
        None.

    Side effects: tag reads and writes, request writes, event journal output.  Tags written: see the module doc.
    Errors: an exception in one area or channel is logged and the next one still runs.
    Design: DS-IGN-03 D3, D7, section 2 runtime.control. Order: generation check, config check, channel health, areas, journal drain.
    """
    generation = movulift.runtime.lifecycle.running_generation()
    if generation is None:
        return  # Startup has not finished, Shutdown ran, or the JVM restarted (globals empty)
    # Bench-only PLC mock reset is also accepted here because it must affect the
    # gateway timer's retained leg state, not a Designer Script Console scope.
    movulift.runtime.plcmock.reset_if_requested_from_plc()
    agrees, start_id = _read_run_tags(generation)
    if not agrees:
        return
    _use_generation(generation)
    now_ms = movulift.io.clock.now_ms()
    config = read_config()
    problems = movulift.core.config.validate_config(config)
    publish_config_result(problems, now_ms)
    if problems:
        movulift.runtime.journal.drain()
        return
    # Log-level gate (WO_MVP_FIX2 item 2, T-46): runtime.journal.post gates every event by the levels of this valid config.
    movulift.runtime.journal.set_levels(config)
    comm_ok, clamp_ms = _read_channel_states(config)
    context = {"now_ms": now_ms, "start_id": start_id, "comm_ok": comm_ok, "clamp_ms": clamp_ms, "service_healthy": {},
               "heartbeat_period_ms": config["Site"]["IntegrationHeartbeatMs"]}
    for channel_name in sorted(config["Channel"].keys()):
        if config["Channel"][channel_name]["Enabled"]:
            try:
                _run_channel_health(channel_name, config["Channel"][channel_name], context)
            except Exception as error:  # boundary: one bad channel must not stop the others
                _log_failure("channel " + channel_name, error)
    for area_name in sorted(config["Area"].keys()):
        area_config = config["Area"][area_name]
        if area_config["Enabled"] and config["Channel"][area_config["Channel"]]["Enabled"]:
            try:
                _run_area(area_name, area_config, context)
            except Exception as error:  # boundary: the one guard per area (a shape error is logged, other areas run)
                _log_failure("area " + area_name, error)
    movulift.runtime.journal.drain()
