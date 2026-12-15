"""
movulift.core.poll: position-status polling for one area: scheduler, reply handling, zone state, stale gate, compare.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 D8 (poll driven by the control timer, one position in flight per area, never retried), section 4 (actions);
Set B how-to/routes/position-status.md and how-to/implement-the-stale-gate.md (pin 6bf2802); port of the PLC build's
AOI_Movu_PosState Rev 1.3 (zone state, compare, own fault, stale gate) and of the _050_Poll scheduler (movugen.py poll_rungs).
Used by: movulift.runtime.control (one call per area per control tick).
Tags read/written: none (pure logic). It returns actions; movulift.runtime.apply writes them.

INPUT SHAPES (this module defines them; runtime.control must build them; see 03-Design-History/WO_MVP_POLL_FACTS.md)

area_config (dict): Kind ("lift" or "nonlift"), LiftId (the 12-character lift identifier, lift areas only),
    PollOccupiedMs (1000), PollEmptyMs (5000), Positions (list, index = slot k). Each position dict has Name, Enabled, HasZone,
    StaleOnRestart, StaleOnCommLoss, StaleOnHeartbeatLoss, StaleOnEmptyReply (all default True), EmptyReplyTimeMs (10000);
    optional StateSettleMs (2000), OrphanFaultTimeMs (5000), AutoResetOnMatch (False).
inputs (dict): start_id (int, Movu/Run/StartId), comm_ok (bool), channel_clamp_ms (int, 0 = none, optional),
    request (dict of the area's role "poll" record: State as text Idle/Requested/InFlight/Backoff/Done/Error/Cancelled/
    RequesterFault, Class, HttpStatus, Reply = the parsed position-status fields {"Disabled": bool, "Barcode": text} as core.replies returns it),
    positions (list, index k, one dict each):
      zone slot : cnv_full, cnv_pallet_present, cnv_fault, cnv_alive (CNV.MovuAlive), cnv_alive_good (tag quality Good,
                  optional, default True), cnv_barcode, cnv_reset_seq, mov_reset_ack, mov_fault, sync_fault (optional);
      other slot: position_status (1..4), barcode.
Actions returned (DS-IGN-03 section 4, paths relative to Movu/<area>/): write, flush, submit, submit_next, release, event.
"submit_next" (DS-IGN-03 D8/D13 amendment 2026-12-12) submits the next position directly on the finished poll record in the
same tick its result was consumed (no release / Idle round trip); "release" is then not emitted. When nothing is due, the
finished record is released as before.
"""

# Request roles and route keys (DS-IGN-03 section 3 and core.routes).
ROLE_POLL = "poll"
ROUTE_POSITION_STATUS = "position-status"

# Request record states that mean "the worker has finished with this call" (Movu_Request.State, tag-and-data-model).
REQUEST_IDLE = "Idle"
FINISHED_REQUEST_STATES = ("Done", "Error", "Cancelled", "RequesterFault")
REQUEST_DONE = "Done"
# How the finished poll record was met this tick (_handle_finished_request): the in-flight call's result was consumed (the
# record may take the next position at once, D8/D13 amendment 2026-12-12), or a leftover nothing was in flight for (release).
FINISHED_CONSUMED = "consumed"
FINISHED_LEFTOVER = "leftover"

# Reply class numbers used here (core.codes.CLASS_ROWS): 1 = 2xx with a readable reply.
CLASS_OK = 1
# Poll failure classes that count as a retried-class failure (Set B position-status: Failed marks only these).
RETRIED_CLASSES = (5, 8)

# PositionStatus coding (UDT_Movu_PosIN.PositionStatus; service enum PositionStatus).
STATUS_EMPTY = 1
STATUS_OCCUPIED = 2
STATUS_FAULTED = 3
STATUS_MISMATCH = 4
POSITION_STATUS_TEXT = {1: "Empty", 2: "Occupied", 3: "Faulted", 4: "Mismatch"}

# Zone state coding (AOI_Movu_PosState Out_State).
ZONE_FAULTED = 1
ZONE_EMPTY = 2
ZONE_READY = 3
ZONE_UNKNOWN_PALLET = 4
ZONE_ORPHAN_DATA = 5

# Defaults (DS-19 section 7, DS-25 section 4) used when the position config does not carry the key.
DEFAULT_STATE_SETTLE_MS = 2000
DEFAULT_ORPHAN_FAULT_MS = 5000
DEFAULT_EMPTY_REPLY_MS = 10000

# poll.late is posted when the actual period exceeds this multiple of the target interval (build poll step 40).
LATE_FACTOR = 2
MAX_PERIOD_MS = 2147483647

# Own fault: MOV.FaultCode 1 = barcode mismatch (DS-19 section 5). Error codes: core.codes.ERROR_CODES 9030.
FAULT_CODE_BARCODE_MISMATCH = 1
CODE_POSITION_STATUS_NOT_REPORTABLE = 9030
# Text pieces of MOV.FaultText (AOI constants MISMATCH_PLC / MISMATCH_SVC); the tag holds 128 characters.
FAULT_TEXT_PLC = "barcode mismatch: PLC "
FAULT_TEXT_SERVICE = " service "
FAULT_TEXT_MAX = 128


def initial_poll_state():
    """
    Give the area-level poll state before the first tick.

    Args: none.

    Returns:
        dict: started (False), seen_start_id (None), sequence (ordering counter), inflight_position (-1), last_served (-1).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D4 (a restart starts from scratch), Set B stale gate step 9 (ordering counter).
    """
    return {"started": False, "seen_start_id": None, "sequence": 0, "inflight_position": -1, "last_served": -1}


def initial_position_state():
    """
    Give the state of one position before the first tick (everything unknown, nothing stale until restart marks it).

    Args: none.

    Returns:
        dict of plain int/bool/text values (safe to keep in a global or mirror to tags).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B Movu_PositionState; AOI_Movu_PosState instance data (0 after download).
    """
    return {
        # poll entry
        "last_try_ms": 0, "target_ms": 0, "status_sent": 0, "sent_barcode": "", "last_ok_status": 0,
        "last_reply_ms": 0, "reply_barcode": "", "service_disabled": False, "carried_barcode": False,
        "actual_period_ms": 0, "failed": False, "fail_class": 0, "nostatus_posted": False,
        "status_now": 0, "barcode_now": "", "occupied": False,
        # zone state (settle, link, last known barcode)
        "zone_state": 0, "candidate_state": 0, "candidate_since_ms": 0, "state_since_ms": 0,
        "link_since_ms": 0, "link_reported": False, "unknown_seen": False, "last_barcode": "", "plc_barcode": "",
        # stale gate (counter based)
        "stale": False, "stale_mark_seq": 0, "stale_mark_ms": 0, "last_reply_seq": 0, "gated_reply_seq": 0,
        # compare and own fault
        "reply_seen_seq": 0, "compare_was": False, "empty_running": False, "empty_since_ms": 0,
        "mismatch_held": False, "own_fault": False, "auto_ok": None,
        # last values mirrored to Pos/<k>/ tags
        "mirrored": {},
    }


def step_poll(poll_state, positions_state, inputs, area_config, now_ms):
    """
    Run one control tick of position polling for one area.

    Args:
        poll_state (dict): area-level state from the last tick (initial_poll_state() on the first).
        positions_state (list): one position-state dict per slot (initial_position_state()); short lists are extended.
        inputs (dict): see the module docstring.
        area_config (dict): see the module docstring.
        now_ms (int): wall clock, epoch milliseconds.

    Returns:
        tuple (new_poll_state, new_positions_state, actions). Inputs are not modified.

    Side effects: none.  Tags written: none here; actions write LiftOUT/Pos_Disabled[k], LiftOUT/Pos_AutoOK[k],
        NonLiftOUT/Disabled[k], Zone/<k>/MOV/{Fault,FaultCode,FaultText,ResetAck}, Pos/<k>/* mirror members.
    Errors: none raised for missing optional inputs; a position with no input dict is treated as having no data.
    Design: DS-IGN-03 D8; Set B position-status route and stale gate; build _050_Poll and AOI_Movu_PosState.
    """
    state = dict(poll_state) if poll_state else initial_poll_state()
    position_configs = area_config.get("Positions", [])
    positions = _copy_positions(positions_state, len(position_configs))
    actions = []
    # Trigger R: the first call, or a StartId different from the one seen (fails closed when start_id is missing).
    restart_now = (not state["started"]) or state["seen_start_id"] != inputs.get("start_id")
    if restart_now:
        state["started"] = True
        state["seen_start_id"] = inputs.get("start_id")
        state["inflight_position"] = -1
        positions = [initial_position_state() for _slot in position_configs]
    replied_position, finished_kind = _handle_finished_request(state, positions, inputs, area_config, now_ms, actions)
    for slot, position_config in enumerate(position_configs):
        if not position_config.get("Enabled", True):
            continue
        position_input = _input_for(inputs, slot)
        if position_config.get("HasZone"):
            context = {"restart_now": restart_now, "comm_ok": inputs.get("comm_ok", True),
                       "replied": replied_position == slot, "now_ms": now_ms,
                       "is_lift": area_config.get("Kind") == "lift"}
            _step_zone_position(state, positions[slot], position_config, position_input, context, slot, actions)
        else:
            _step_plain_position(positions[slot], position_input)
    submitted_next = _schedule_poll(state, positions, inputs, area_config, now_ms, actions, finished_kind == FINISHED_CONSUMED)
    if finished_kind is not None and not submitted_next:
        actions.append(("release", ROLE_POLL))  # D13: nothing due, the finished record goes back to Idle
    for slot, position_config in enumerate(position_configs):
        if position_config.get("Enabled", True):
            _mirror_members(positions[slot], slot, state["inflight_position"] == slot, actions)
    return state, positions, actions


def _copy_positions(positions_state, count):
    """
    Copy the position state list (one dict per slot) so the caller's state is never modified.

    Args:
        positions_state (list or None): previous tick's dicts.
        count (int): number of configured positions.

    Returns:
        list of dicts, exactly count long (new slots start from initial_position_state()).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D2 (core step functions return new state).
    """
    copied = []
    for slot in range(count):
        if positions_state and slot < len(positions_state):
            copied.append(dict(positions_state[slot]))
        else:
            copied.append(initial_position_state())
    return copied


def _input_for(inputs, slot):
    """
    Pick the input dict of one slot (empty dict when the runtime gave none).

    Args:
        inputs (dict): step inputs.
        slot (int): position slot k.

    Returns:
        dict.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 4 (inputs are plain dicts).
    """
    position_inputs = inputs.get("positions") or []
    if slot < len(position_inputs) and position_inputs[slot]:
        return position_inputs[slot]
    return {}


def _handle_finished_request(state, positions, inputs, area_config, now_ms, actions):
    """
    Consume the finished poll call, if any: store the reply or the failure. The record is released or re-used by step_poll.

    Args:
        state (dict): area poll state (modified: inflight_position, last_served, sequence).
        positions (list): position state dicts (modified).
        inputs (dict): step inputs (request record).
        area_config (dict): area configuration.
        now_ms (int): clock.
        actions (list): action list (appended).

    Returns:
        tuple (replied_slot, finished_kind): replied_slot = the slot whose used 200 was stored in this call, else -1;
        finished_kind = None (record not finished), FINISHED_CONSUMED (the in-flight call's result was consumed now: step_poll
        submits the next position directly on the record or releases it) or FINISHED_LEFTOVER (a finished record nothing
        was in flight for: left by an earlier run, or a direct submit that did not land; it is only released, never re-used,
        so a failed direct submit falls back to release / Idle / submit).

    Side effects: none outside the arguments.  Tags written: LiftOUT/Pos_Disabled[k] or NonLiftOUT/Disabled[k]
        (used 200 only).
    Errors: none.
    Design: DS-IGN-03 D8, D13 and the D8/D13 amendment 2026-12-12; Set B position-status "Handle each outcome and write
        back"; build poll step 40.
    """
    request = inputs.get("request") or {}
    request_state = request.get("State")
    inflight_slot = state["inflight_position"]
    if request_state not in FINISHED_REQUEST_STATES:
        return -1, None
    if inflight_slot < 0 and request.get("Req") is False:
        # Already released (Req cleared), the worker has not set Idle yet: nothing to consume, nothing to re-use.
        return -1, None
    if inflight_slot < 0 or inflight_slot >= len(positions):
        # A record left Done by an earlier run: freed, its result is not trusted (restart marks everything stale).
        state["inflight_position"] = -1
        return -1, FINISHED_LEFTOVER
    position = positions[inflight_slot]
    position["last_try_ms"] = now_ms  # the build stamps LastTry when the call completes
    state["inflight_position"] = -1
    state["last_served"] = inflight_slot
    reply_fields = request.get("Reply")
    if request_state == REQUEST_DONE and request.get("Class") == CLASS_OK and _is_reply_readable(reply_fields):
        _store_used_reply(state, position, reply_fields, inflight_slot, area_config, now_ms, actions)
        return inflight_slot, FINISHED_CONSUMED
    # Any other ending: nothing goes to the machine; the next due poll is the retry (DS-03:44).
    failure_class = request.get("Class") or 0
    position["failed"] = failure_class in RETRIED_CLASSES
    position["fail_class"] = failure_class
    return -1, FINISHED_CONSUMED


def _reply_field(reply_fields, member_name):
    """
    Read one field of the parsed reply: core.replies uses "Disabled"/"Barcode"; lower-case spellings are also accepted.

    Args:
        reply_fields (dict): fields from core.replies.parse_position_status.
        member_name (text): "Disabled" or "Barcode".

    Returns:
        the value, or None when absent.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: WO_MVP_CORE-B interface (parse_position_status returns Disabled, Barcode, HasBarcode).
    """
    if member_name in reply_fields:
        return reply_fields[member_name]
    return reply_fields.get(member_name.lower())


def _is_reply_readable(reply_fields):
    """
    Check that the parsed 200 reply carries a boolean disabled and a text barcode.

    Args:
        reply_fields (object): what core.replies.parse_position_status returned as fields.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B position-status parse_reply (disabled required, barcode optional; null reads as "").
    """
    if not isinstance(reply_fields, dict) or not isinstance(_reply_field(reply_fields, "Disabled"), bool):
        return False
    barcode = _reply_field(reply_fields, "Barcode")
    return barcode is None or isinstance(barcode, (str, type(u"")))


def _store_used_reply(state, position, reply_fields, slot, area_config, now_ms, actions):
    """
    Record a used 200: stamp, barcode, disabled flag, period; write the disabled output; post late/changed events.

    Args:
        state (dict): area poll state (sequence advanced).
        position (dict): position state (modified).
        reply_fields (dict): {"disabled": bool, "barcode": text or None}.
        slot (int): position slot k.
        area_config (dict): area configuration (Kind, Positions[slot].Name).
        now_ms (int): clock.
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: LiftOUT/Pos_Disabled[k] (lift) or NonLiftOUT/Disabled[k].
    Errors: none.
    Design: Set B position-status outcome table row "200, readable"; build poll step 40 (changed, late, period).
    """
    disabled = _reply_field(reply_fields, "Disabled")
    reply_barcode = _reply_field(reply_fields, "Barcode") or ""
    had_reply = position["last_reply_ms"] > 0
    changed = had_reply and (position["status_sent"] != position["last_ok_status"]
                             or reply_barcode != position["reply_barcode"]
                             or disabled != position["service_disabled"])
    late = False
    if had_reply:  # ActualPeriodMs only between two used 200s, never on the first (build step 40)
        period_ms = max(0, min(now_ms - position["last_reply_ms"], MAX_PERIOD_MS))
        position["actual_period_ms"] = period_ms
        late = period_ms > LATE_FACTOR * position["target_ms"]
    state["sequence"] += 1
    position["last_reply_seq"] = state["sequence"]
    position["last_reply_ms"] = now_ms
    position["reply_barcode"] = reply_barcode
    position["service_disabled"] = disabled
    position["carried_barcode"] = position["sent_barcode"] != ""
    position["last_ok_status"] = position["status_sent"]
    position["failed"] = False
    position["fail_class"] = 0
    if area_config.get("Kind") == "lift":
        actions.append(("write", "LiftOUT/Pos_Disabled[{0}]".format(slot), disabled))
    else:
        actions.append(("write", "NonLiftOUT/Disabled[{0}]".format(slot), disabled))
    if late:
        actions.append(("event", "poll.late", position["actual_period_ms"], "", slot))
    if changed:
        actions.append(("event", "position.status.changed", position["status_sent"], "", slot))


def _step_plain_position(position, position_input):
    """
    Take status and barcode of a slot without a zone straight from the machine inputs.

    Args:
        position (dict): position state (status_now, barcode_now, occupied modified).
        position_input (dict): position_status (int) and barcode (text).

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none; a status outside 1..4 is kept as given and refused when the poll is built (9030).
    Design: Set A position-status "The request" table (lift slot without zone, non-lift position).
    """
    status = position_input.get("position_status", 0)
    position["status_now"] = status if isinstance(status, int) else 0
    position["barcode_now"] = position_input.get("barcode") or ""
    position["occupied"] = position["status_now"] in (STATUS_OCCUPIED, STATUS_MISMATCH)


def _step_zone_position(state, position, position_config, position_input, context, slot, actions):
    """
    One tick of the zone slot logic: zone state, stale gate, barcode compare, own fault, outputs.

    Args:
        state (dict): area poll state (sequence advanced when a stale mark is made).
        position (dict): position state (modified).
        position_config (dict): position configuration (flags, times).
        position_input (dict): zone inputs (cnv_*, mov_*).
        context (dict): restart_now, comm_ok, replied (a used 200 for this slot arrived this tick), now_ms, is_lift.
        slot (int): position slot k.
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: Zone/<k>/MOV/{Fault,FaultCode,FaultText,ResetAck},
        LiftOUT/Pos_AutoOK[k] (lift areas only).
    Errors: none.
    Design: AOI_Movu_PosState Rev 1.3 order of steps; Set B stale gate step 4 order (store reply, renew marks, fresh test).
    """
    now_ms = context["now_ms"]
    alive = bool(position_input.get("cnv_alive"))
    reset_requested = _begin_zone_tick(position, position_input, context, slot, actions)
    raw_state = _raw_zone_state(position_input, alive)
    _settle_zone_state(position, raw_state, position_config, now_ms)
    orphan_fault = _orphan_fault_active(position, position_config, now_ms)
    _track_link_loss(position, alive, position_config, now_ms, slot, actions)
    _update_last_barcode(position, raw_state, position_input)
    _post_unknown_pallet_event(position, orphan_fault, slot, actions)
    plc_changed = _note_plc_barcode(position, position_input)
    _update_stale_gate(state, position, position_config, context, alive, position_input)
    mismatch_raised = _run_barcode_compare(position, position_config, position_input, raw_state, alive,
                                           reset_requested, plc_changed, now_ms)
    _derive_poll_status(position, raw_state, orphan_fault, position_input)
    if mismatch_raised:
        actions.append(("event", "barcode.mismatch", STATUS_MISMATCH, "", slot))
    _publish_zone_outputs(position, position_input, raw_state, mismatch_raised, slot, context["is_lift"], actions)


def _begin_zone_tick(position, position_input, context, slot, actions):
    """
    Handle the restart rebuild and the operator reset request of a zone slot.

    Args:
        position (dict): position state (own_fault, stale, stale_mark_* modified on restart).
        position_input (dict): zone inputs.
        context (dict): restart_now, now_ms.
        slot (int): position slot k.
        actions (list): appended.

    Returns:
        bool: True when ResetSeq differs from the read-back ResetAck (one reset request), never on the restart tick.

    Side effects: none outside the arguments.  Tags written: Zone/<k>/MOV/ResetAck (echo of ResetSeq).
    Errors: none.
    Design: stale gate steps 2 and 8: own fault rebuilt from MOV.Fault at start and never written false by a restart;
        ResetAck synchronised at start (a restart is not a reset); DS-21 S4 (reset = ResetSeq differs from ResetAck).
    """
    reset_seq = position_input.get("cnv_reset_seq", 0)
    if context["restart_now"]:
        position["own_fault"] = bool(position_input.get("mov_fault"))
        position["plc_barcode"] = position_input.get("cnv_barcode") or ""
        reset_requested = False
    else:
        reset_requested = reset_seq != position_input.get("mov_reset_ack", reset_seq)
    if reset_seq != position_input.get("mov_reset_ack", reset_seq):
        actions.append(("write", "Zone/{0}/MOV/ResetAck".format(slot), reset_seq))
    return reset_requested


def _raw_zone_state(position_input, alive):
    """
    Derive the raw zone state from the CNV signals, first match wins.

    Args:
        position_input (dict): cnv_fault, sync_fault, cnv_full, cnv_pallet_present.
        alive (bool): CNV.MovuAlive.

    Returns:
        int: ZONE_FAULTED, ZONE_EMPTY, ZONE_READY, ZONE_UNKNOWN_PALLET or ZONE_ORPHAN_DATA.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A position-status "Status of a slot with a conveyor zone" table; DS-19 section 4; MOV_SyncFault is a
        further Faulted source (IG:213).
    """
    full = bool(position_input.get("cnv_full"))
    pallet_present = bool(position_input.get("cnv_pallet_present"))
    if position_input.get("cnv_fault") or position_input.get("sync_fault") or not alive:
        return ZONE_FAULTED
    if not full and not pallet_present:
        return ZONE_EMPTY
    if full and pallet_present:
        return ZONE_READY
    if full:
        return ZONE_UNKNOWN_PALLET
    return ZONE_ORPHAN_DATA


def _settle_zone_state(position, raw_state, position_config, now_ms):
    """
    Act on a new raw zone state only after it has held StateSettleMs (the first state at once).

    Args:
        position (dict): zone_state, candidate_state, candidate_since_ms, state_since_ms modified.
        raw_state (int): this tick's raw state.
        position_config (dict): optional StateSettleMs.
        now_ms (int): clock.

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: AOI_Movu_PosState settle steps; a clock that goes back restarts the settle time.
    """
    settle_ms = max(0, position_config.get("StateSettleMs", DEFAULT_STATE_SETTLE_MS))
    if raw_state != position["candidate_state"] or now_ms < position["candidate_since_ms"]:
        position["candidate_state"] = raw_state
        position["candidate_since_ms"] = now_ms
    held_ms = now_ms - position["candidate_since_ms"]
    if position["candidate_state"] != position["zone_state"] and (held_ms >= settle_ms or position["zone_state"] == 0):
        position["zone_state"] = position["candidate_state"]
        position["state_since_ms"] = now_ms
    if position["state_since_ms"] > now_ms:
        position["state_since_ms"] = now_ms


def _orphan_fault_active(position, position_config, now_ms):
    """
    Tell whether OrphanData has lasted OrphanFaultTimeMs (then it is reported as Faulted).

    Args:
        position (dict): zone_state, state_since_ms.
        position_config (dict): optional OrphanFaultTimeMs.
        now_ms (int): clock.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A position-status table row "Orphan data"; DS-19 section 4.
    """
    if position["zone_state"] != ZONE_ORPHAN_DATA:
        return False
    orphan_ms = max(0, position_config.get("OrphanFaultTimeMs", DEFAULT_ORPHAN_FAULT_MS))
    return now_ms - position["state_since_ms"] >= orphan_ms


def _track_link_loss(position, alive, position_config, now_ms, slot, actions):
    """
    Post zone.link.invalid once per loss when the zone link has been not alive for StateSettleMs.

    Args:
        position (dict): link_since_ms, link_reported modified.
        alive (bool): CNV.MovuAlive.
        position_config (dict): optional StateSettleMs.
        now_ms (int): clock.
        slot (int): position slot k (event code).
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: Set B stale gate step 10; AOI_Movu_PosState link loss step (Code = the position index).
    """
    settle_ms = max(0, position_config.get("StateSettleMs", DEFAULT_STATE_SETTLE_MS))
    if alive:
        position["link_since_ms"] = now_ms
        position["link_reported"] = False
    elif position["link_since_ms"] <= 0 or now_ms < position["link_since_ms"]:
        position["link_since_ms"] = now_ms
    elif not position["link_reported"] and now_ms - position["link_since_ms"] >= settle_ms:
        position["link_reported"] = True
        actions.append(("event", "zone.link.invalid", slot, "", slot))


def _update_last_barcode(position, raw_state, position_input):
    """
    Keep the last known barcode while a pallet is present; clear it when the pallet data drops.

    Args:
        position (dict): last_barcode modified.
        raw_state (int): this tick's raw zone state.
        position_input (dict): cnv_pallet_present, cnv_barcode.

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: AOI_Movu_PosState "last known barcode" step (follows only when no state change is pending, or in Faulted).
    """
    if raw_state == position["zone_state"] or position["zone_state"] == ZONE_FAULTED:
        if position_input.get("cnv_pallet_present"):
            position["last_barcode"] = position_input.get("cnv_barcode") or ""
        else:
            position["last_barcode"] = ""


def _post_unknown_pallet_event(position, orphan_fault, slot, actions):
    """
    Post zone.data.unknown once per entry into UnknownPallet or the OrphanData fault.

    Args:
        position (dict): unknown_seen modified.
        orphan_fault (bool): OrphanData has lasted OrphanFaultTimeMs.
        slot (int): position slot k.
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: AOI_Movu_PosState step "zone.data.unknown once per entry" (Code = the zone state).
    """
    unknown_now = position["zone_state"] == ZONE_UNKNOWN_PALLET or orphan_fault
    if unknown_now and not position["unknown_seen"]:
        actions.append(("event", "zone.data.unknown", position["zone_state"], "", slot))
    position["unknown_seen"] = unknown_now


def _note_plc_barcode(position, position_input):
    """
    Detect a change of the PLC-side barcode (it restarts the empty-reply timer).

    Args:
        position (dict): plc_barcode modified.
        position_input (dict): cnv_barcode.

    Returns:
        bool: True when it differs from the previous tick.

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: AOI_Movu_PosState "PLC barcode change" step.
    """
    current_barcode = position_input.get("cnv_barcode") or ""
    changed = current_barcode != position["plc_barcode"]
    position["plc_barcode"] = current_barcode
    return changed


def _update_stale_gate(state, position, position_config, context, alive, position_input):
    """
    Run the stale gate: renew marks for R, C, H, E, then the fresh test; freeze or follow the compare stamp.

    Args:
        state (dict): area poll state (sequence advanced: every mark takes the next counter value).
        position (dict): stale, stale_mark_seq, stale_mark_ms, gated_reply_seq modified.
        position_config (dict): StaleOn* flags (all default True).
        context (dict): restart_now, comm_ok, replied, now_ms.
        alive (bool): CNV.MovuAlive.
        position_input (dict): cnv_alive_good (optional quality flag).

    Returns:
        None.

    Side effects: none outside the arguments (the reply was stored before this call: step order 4.1, 4.2, 4.3).
    Tags written: none (Pos/<k>/Stale is mirrored later).
    Errors: none.
    Design: Set B stale gate step 4 (order matters), 5 (H includes bad tag quality); Set A stale-data rules (all flags ON).
    """
    zone_not_alive = (not alive) or (not position_input.get("cnv_alive_good", True))
    reply_empty = context["replied"] and position["reply_barcode"] == ""
    renew = ((position_config.get("StaleOnRestart", True) and context["restart_now"])
             or (position_config.get("StaleOnCommLoss", True) and not context["comm_ok"])
             or (position_config.get("StaleOnHeartbeatLoss", True) and zone_not_alive)
             or (position_config.get("StaleOnEmptyReply", True) and reply_empty))
    if renew:
        if not position["stale"]:
            position["stale_mark_ms"] = context["now_ms"]  # time shown to humans; the order uses the counter
        position["stale"] = True
        state["sequence"] += 1  # step 9: a mark takes the next value, so a reply stored before it is never fresh
        position["stale_mark_seq"] = state["sequence"]
    elif position["stale"]:
        fresh = (position["last_reply_seq"] > position["stale_mark_seq"] and position["reply_barcode"] != ""
                 and position["carried_barcode"])
        if fresh:
            position["stale"] = False
    if not position["stale"]:
        position["gated_reply_seq"] = position["last_reply_seq"]


def _run_barcode_compare(position, position_config, position_input, raw_state, alive, reset_requested, plc_changed, now_ms):
    """
    Compare the reply barcode with the PLC barcode (exact) while Ready; manage the mismatch condition and own fault.

    Args:
        position (dict): mismatch_held, own_fault, compare_was, reply_seen_seq, empty_* modified.
        position_config (dict): EmptyReplyTimeMs, AutoResetOnMatch.
        position_input (dict): cnv_full, cnv_pallet_present, cnv_barcode.
        raw_state (int): raw zone state this tick.
        alive (bool): CNV.MovuAlive.
        reset_requested (bool): one operator reset request this tick.
        plc_changed (bool): the PLC barcode changed this tick.
        now_ms (int): clock.

    Returns:
        bool: True on the tick the mismatch is raised (event barcode.mismatch, once per mismatch).

    Side effects: none outside the arguments.  Tags written: none (publish step writes MOV members).
    Errors: none.
    Design: AOI_Movu_PosState compare steps; Set B stale gate steps 6 and 7 (no compare, no empty timer while stale; the
        gate does not touch the own fault); Set A "Barcode compare" (exact, case and whitespace count).
    """
    if reset_requested:
        position["mismatch_held"] = False
        position["own_fault"] = False
    override = position["own_fault"] and alive and bool(position_input.get("cnv_full")) \
        and bool(position_input.get("cnv_pallet_present"))
    compare_now = (position["zone_state"] == ZONE_READY and raw_state == ZONE_READY) or override
    entered = compare_now and not position["compare_was"]
    position["compare_was"] = compare_now
    if (not compare_now) or entered:
        position["reply_seen_seq"] = position["gated_reply_seq"]
        position["empty_running"] = False
    if not compare_now:
        position["mismatch_held"] = False
    if plc_changed:
        position["empty_running"] = False
    new_reply = compare_now and position["gated_reply_seq"] != position["reply_seen_seq"]
    if new_reply:
        position["reply_seen_seq"] = position["gated_reply_seq"]
    hit, equal = _compare_outcome(position, position_config, new_reply, now_ms)
    if equal:
        position["mismatch_held"] = False
        if position["own_fault"] and position_config.get("AutoResetOnMatch", False):
            position["own_fault"] = False
    if hit and not position["mismatch_held"]:
        position["mismatch_held"] = True
        position["own_fault"] = True
        return True
    return False


def _compare_outcome(position, position_config, new_reply, now_ms):
    """
    Decide hit (mismatch found) and equal for one new reply.

    Args:
        position (dict): reply_barcode, plc_barcode, empty_running, empty_since_ms (empty_* modified).
        position_config (dict): EmptyReplyTimeMs.
        new_reply (bool): a gated reply arrived since the last compare.
        now_ms (int): clock.

    Returns:
        tuple (hit, equal).

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: AOI_Movu_PosState: non-empty reply equal to the PLC barcode clears; non-empty and different is a mismatch at
        once; an empty reply is a mismatch only after EmptyReplyTimeMs of empty replies (never reached while the E flag
        keeps the position stale; this is how ruling H-6 falls out).
    """
    if not new_reply:
        return False, False
    if position["reply_barcode"] != "":
        position["empty_running"] = False
        equal = position["reply_barcode"] == position["plc_barcode"]
        return (not equal), equal
    if (not position["empty_running"]) or now_ms < position["empty_since_ms"]:
        position["empty_running"] = True
        position["empty_since_ms"] = now_ms
    empty_limit_ms = max(0, position_config.get("EmptyReplyTimeMs", DEFAULT_EMPTY_REPLY_MS))
    return (now_ms - position["empty_since_ms"] >= empty_limit_ms), False


def _derive_poll_status(position, raw_state, orphan_fault, position_input):
    """
    Work out the position status to send, the barcode to send and the poll interval class for a zone slot.

    Args:
        position (dict): status_now, barcode_now, occupied modified.
        raw_state (int): raw zone state this tick.
        orphan_fault (bool): OrphanData fault active.
        position_input (dict): cnv_full, cnv_pallet_present, cnv_alive.

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none.
    Errors: none.
    Design: Set A position-status zone table (Faulted with last barcode, Empty, Occupied with barcode, Occupied without,
        Orphan Empty then Faulted); Mismatch overrides in Ready or under the own-fault override (C9).
    """
    zone_state = position["zone_state"]
    status, send_barcode, occupied = 0, False, False
    if zone_state == ZONE_FAULTED:
        status, send_barcode, occupied = STATUS_FAULTED, True, position["last_barcode"] != ""
    elif zone_state == ZONE_EMPTY:
        status = STATUS_EMPTY
    elif zone_state == ZONE_READY:
        status, send_barcode, occupied = STATUS_OCCUPIED, True, True
    elif zone_state == ZONE_UNKNOWN_PALLET:
        status, occupied = STATUS_OCCUPIED, True
    elif zone_state == ZONE_ORPHAN_DATA:
        status = STATUS_FAULTED if orphan_fault else STATUS_EMPTY
        send_barcode = orphan_fault
    override = position["own_fault"] and bool(position_input.get("cnv_alive")) and bool(position_input.get("cnv_full")) \
        and bool(position_input.get("cnv_pallet_present"))
    if (position["mismatch_held"] and zone_state == ZONE_READY and raw_state == ZONE_READY) or override:
        status, send_barcode, occupied = STATUS_MISMATCH, True, True
    position["status_now"] = status
    position["barcode_now"] = position["last_barcode"] if send_barcode else ""
    position["occupied"] = occupied


def _publish_zone_outputs(position, position_input, raw_state, mismatch_raised, slot, is_lift, actions):
    """
    Write the zone slot outputs that changed: own fault members and Pos_AutoOK.

    Args:
        position (dict): own_fault, mismatch_held, auto_ok (cache) modified.
        position_input (dict): mov_fault read-back, cnv_barcode.
        raw_state (int): raw zone state this tick.
        mismatch_raised (bool): the mismatch was raised this tick (new fault text).
        slot (int): position slot k.
        is_lift (bool): the area is a lift area (only LiftOUT has Pos_AutoOK; NonLiftOUT has no AutoOK member).
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.
    Tags written: Zone/<k>/MOV/FaultText, FaultCode, Fault (data first, flag last); LiftOUT/Pos_AutoOK[k] on change (lift only).
    Errors: none.
    Design: Set B stale gate step 8 (MOV.Fault is written only when it differs from the read-back, so a restart never
        writes it false); position-status "The mismatch write" (data, then flag); AutoOK = Ready, no mismatch, no own fault.
    """
    fault_now = bool(position["own_fault"])
    fault_before = bool(position_input.get("mov_fault"))
    base = "Zone/{0}/MOV/".format(slot)
    if fault_now and (not fault_before or mismatch_raised):
        text = FAULT_TEXT_PLC + position["plc_barcode"] + FAULT_TEXT_SERVICE + position["reply_barcode"]
        actions.append(("write", base + "FaultText", text[:FAULT_TEXT_MAX]))
        actions.append(("write", base + "FaultCode", FAULT_CODE_BARCODE_MISMATCH))
        actions.append(("flush",))
        actions.append(("write", base + "Fault", True))
        actions.append(("flush",))
    elif fault_before and not fault_now:
        actions.append(("write", base + "Fault", False))
        actions.append(("write", base + "FaultCode", 0))
        actions.append(("write", base + "FaultText", ""))
        actions.append(("flush",))
    auto_ok = (position["zone_state"] == ZONE_READY and raw_state == ZONE_READY
               and not position["mismatch_held"] and not position["own_fault"])
    if position["auto_ok"] != auto_ok:
        position["auto_ok"] = auto_ok
        if not is_lift:
            return  # WO_MVP_INTEGRATE: NonLiftOUT has no AutoOK member (udts.json :661); the value stays in the state only
        actions.append(("write", "LiftOUT/Pos_AutoOK[{0}]".format(slot), auto_ok))


def _schedule_poll(state, positions, inputs, area_config, now_ms, actions, record_finished):
    """
    Pick the next due position (round-robin) and submit its poll when the poll record is free (Idle, or finished and
    consumed in this tick: then the submit is a direct one, "submit_next").

    Args:
        state (dict): inflight_position, last_served modified.
        positions (list): position state dicts (modified for the chosen slot).
        inputs (dict): request record and channel_clamp_ms.
        area_config (dict): intervals, positions, names, LiftId.
        now_ms (int): clock.
        actions (list): appended.
        record_finished (bool): the in-flight call's result was consumed in this tick (FINISHED_CONSUMED).

    Returns:
        bool: True when a poll was submitted directly on the finished record ("submit_next"); False otherwise.

    Side effects: none outside the arguments.  Tags written: none directly; "submit"/"submit_next" fills the poll record.
    Errors: a status not in 1..4 or a body that cannot be built posts config.alarm (9030 or the builder's code) and the
        position is tried again at its interval (nothing is sent).
    Design: DS-IGN-03 D8 and the D8/D13 amendment 2026-12-12 (submit in the same tick the result was consumed: bench T-36);
        Set B position-status "Trigger and gating" (gate rows, round-robin, clamp); build poll steps 10, 30.
    """
    request = inputs.get("request") or {}
    if state["inflight_position"] >= 0:
        return False
    if record_finished:
        submit_action = "submit_next"
    elif request.get("State") == REQUEST_IDLE:
        submit_action = "submit"
    else:
        return False
    position_configs = area_config.get("Positions", [])
    clamp_ms = inputs.get("channel_clamp_ms", 0) or 0
    best_slot, best_key = -1, None
    for slot, position_config in enumerate(position_configs):
        if not position_config.get("Enabled", True):
            continue
        interval_ms = _class_interval_ms(positions[slot], area_config)
        if not _is_due(positions[slot], max(interval_ms, clamp_ms), now_ms):
            continue
        key = (slot - state["last_served"] - 1) % len(position_configs)
        if best_key is None or key < best_key:
            best_slot, best_key = slot, key
    if best_slot < 0:
        return False
    _submit_poll(state, positions[best_slot], best_slot, position_configs[best_slot], area_config, now_ms, actions,
                 submit_action)
    return submit_action == "submit_next" and state["inflight_position"] == best_slot


def _class_interval_ms(position, area_config):
    """
    Pick the poll interval of a position: occupied or empty (an error never changes the class).

    Args:
        position (dict): occupied.
        area_config (dict): PollOccupiedMs, PollEmptyMs.

    Returns:
        int: milliseconds.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A position-status "When to call it": 1000 ms occupied, 5000 ms empty.
    """
    if position["occupied"]:
        return area_config.get("PollOccupiedMs", 1000)
    return area_config.get("PollEmptyMs", 5000)


def _is_due(position, interval_ms, now_ms):
    """
    Tell whether a position's poll is due (never polled, interval passed, or the clock went back).

    Args:
        position (dict): last_try_ms.
        interval_ms (int): effective interval (class interval stretched by the channel clamp).
        now_ms (int): clock.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: build poll "DUE MARKING" (LastTry 0, NowUs >= DueUs, LastTry above now).
    """
    last_try_ms = position["last_try_ms"]
    return last_try_ms == 0 or now_ms >= last_try_ms + interval_ms or last_try_ms > now_ms


def _submit_poll(state, position, slot, position_config, area_config, now_ms, actions, submit_action):
    """
    Build the position-status body and submit it, or record a refusal (nothing sent).

    Args:
        state (dict): inflight_position set on a submit; last_served set on a refusal.
        position (dict): position state (modified).
        slot (int): position slot k.
        position_config (dict): Name.
        area_config (dict): Kind, LiftId, intervals.
        now_ms (int): clock.
        actions (list): appended.
        submit_action (str): "submit" (record Idle) or "submit_next" (direct submit on the finished record).

    Returns:
        None.

    Side effects: none outside the arguments.  Tags written: none directly.
    Errors: refusal posts config.alarm once per entry until the status is valid again (flood rule).
    Design: DS-IGN-03 D8 (body built at submit time); Set A position-status reference algorithm step 2; build poll step 30.
    """
    status = position["status_now"]
    body_text, error_code = "", 0
    if status not in POSITION_STATUS_TEXT:
        error_code = CODE_POSITION_STATUS_NOT_REPORTABLE
    else:
        lift_id = area_config.get("LiftId", "") if area_config.get("Kind") == "lift" else ""
        body_text, error_code = movulift.core.body.build_position_status(
            position_config.get("Name", ""), POSITION_STATUS_TEXT[status], position["barcode_now"], "", lift_id)
    if error_code:
        position["last_try_ms"] = now_ms
        position["failed"] = True
        position["fail_class"] = 12  # class 12 = requester fault (core.codes), never sent
        state["last_served"] = slot
        if not position["nostatus_posted"]:
            position["nostatus_posted"] = True
            actions.append(("event", "config.alarm", error_code, "position-status not built", slot))
        return
    position["nostatus_posted"] = False
    position["status_sent"] = status
    position["sent_barcode"] = position["barcode_now"]
    position["target_ms"] = _class_interval_ms(position, area_config)
    state["inflight_position"] = slot
    actions.append((submit_action, ROLE_POLL, ROUTE_POSITION_STATUS, body_text, slot))


def _mirror_members(position, slot, is_inflight, actions):
    """
    Write the Pos/<k>/ members a human watches, only those that changed since the last tick.

    Args:
        position (dict): state; "mirrored" replaced with the values just written.
        slot (int): position slot k.
        is_inflight (bool): this position's poll is in flight (member Due).
        actions (list): appended.

    Returns:
        None.

    Side effects: none outside the arguments.
    Tags written: Pos/<k>/{Due,LastPollTime,ActualPeriodMs,Failed,State,StatusSent,LocalBarcode,ReplyBarcode,
        ServiceDisabled,Stale,StaleMarkTime,LastReplyTime,LastPollCarriedBarcode,MismatchPending,OwnFault}.
    Errors: none.
    Design: DS-IGN-03 D4 (state in memory tags a human can watch); Set B tag-and-data-model Movu_PositionState.
    """
    current = {
        "Due": is_inflight, "LastPollTime": position["last_try_ms"], "ActualPeriodMs": position["actual_period_ms"],
        "Failed": position["failed"], "State": position["zone_state"], "StatusSent": position["status_sent"],
        "LocalBarcode": position["plc_barcode"], "ReplyBarcode": position["reply_barcode"],
        "ServiceDisabled": position["service_disabled"], "Stale": position["stale"],
        "StaleMarkTime": position["stale_mark_ms"], "LastReplyTime": position["last_reply_ms"],
        "LastPollCarriedBarcode": position["carried_barcode"], "MismatchPending": position["mismatch_held"],
        "OwnFault": position["own_fault"],
    }
    previous = position["mirrored"]
    for member_name in sorted(current):
        if previous.get(member_name) != current[member_name]:
            actions.append(("write", "Pos/{0}/{1}".format(slot, member_name), current[member_name]))
    position["mirrored"] = current
