"""
movulift.runtime.requests: the requester side of a Movu_Request record (submit, cancel, release) and record reads.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (runtime.requests), D13 (one writer per member: the requester writes the call fields, Req
and Cancel; the worker writes State and every result member); Set B how-to/build-the-request-queue-and-worker.md
"Who writes what" (:88-95) and step 3 (call fields in one write, Req in a second) (pin 6bf2802).
Used by: movulift.runtime.apply, movulift.runtime.control, movulift.runtime.worker (reads only).
Tags read/written: Movu/Channel/<ch>/Requests/<role_key>/{Priority, PositionIdx, Method, Resource, Body, Prepared, Req,
Cancel, Seq} (written, requester members only); every member read.
Direct submit (DS-IGN-03 D8/D13 amendment 2026-12-12): submit_next() re-uses a finished record by raising Seq; the worker
accepts it when Seq != ServedSeq. Only the poll scheduler uses it.

role_key is the record name: "<area>_<role>" (movulift.runtime.paths.record_name) or "Channel_health".
"""


def read_records(channel_name, role_keys):
    """
    Read several request records of one channel in one readBlocking call.

    Args:
        channel_name (str): channel name.
        role_keys (list of str): record names.

    Returns:
        list of dict, one per role_key, in order: every member of paths.REQUEST_MEMBERS (None when not Good), plus
        "_name" (the role_key) and "_good" (True when every member read Good).

    Side effects: one readBlocking call.  Tags written: none.
    Errors: none raised.
    Design: Set B worker step 5 (one read of all records of the channel).
    """
    paths = movulift.runtime.paths
    member_names = paths.REQUEST_MEMBERS
    tag_paths = []
    for role_key in role_keys:
        for member in member_names:
            tag_paths.append(paths.request_member(channel_name, role_key, member))
    results = movulift.io.tagio.read_values(tag_paths)
    records = []
    for record_index, role_key in enumerate(role_keys):
        record = {"_name": role_key, "_good": True}
        for member_index, member in enumerate(member_names):
            value, is_good = results[record_index * len(member_names) + member_index]
            record[member] = value if is_good else None
            if not is_good:
                record["_good"] = False
        records.append(record)
    return records


def read_record(channel_name, role_key):
    """
    Read one request record, with its reply decoded for the step functions.

    Args:
        channel_name (str): channel name.
        role_key (str): record name ("Lift1_pickup", "Channel_health").

    Returns:
        dict: every Movu_Request member (None when not Good), "_name", "_good", plus "ReplyParsed" (decoded JSON as
        plain Python, or None) and "ReplyParseFailed" (bool). "Reply" stays the raw text.

    Side effects: one readBlocking call.  Tags written: none.
    Errors: none raised.
    Design: DS-IGN-03 section 4 (inputs carry request results by role: State, Class, HttpStatus, Code, Reply parsed).
    """
    record = read_records(channel_name, [role_key])[0]
    parsed, parse_failed = movulift.io.http.decode_json(record.get("Reply") or "")
    record["ReplyParsed"] = parsed
    record["ReplyParseFailed"] = parse_failed
    return record


def submit(channel_name, role_key, method, route_key, body_text, priority, area_name, position_index):
    """
    Raise one request on an idle record: call fields first (one write), then Req (a second write).

    Args:
        channel_name (str): channel name.
        role_key (str): record name.
        method (str): "GET" or "POST" (from core.routes.ROUTES).
        route_key (str): hyphenated route key; the Resource written is ROUTES[route_key]["path"].
        body_text (str): prepared JSON body ("" for GET health). Bodies are always prepared at submit (D8).
        priority (int): 1..5 (from core.routes.ROUTES).
        area_name (str): area the result belongs to (informational; the record name already carries it).
        position_index (int): 0-based slot, -1 for none.

    Returns:
        bool: True when both writes were Good. False, with nothing written, when the record is not free (State not
        Idle, or Req still set): the worker has not yet returned the previous request to Idle (D13); the caller simply
        tries again on a later tick.

    Side effects: one readBlocking, then two writeBlocking calls. A debug logger line on a refusal.
    Tags written: Requests/<role_key>/{Priority, PositionIdx, Method, Resource, Body, Prepared, Cancel}, then Req.
    Errors: raises KeyError for an unknown route_key (a programming error, caught by the caller's run guard).
    Design: Set B worker step 3 (the worker never sees Req with an old body); "Who writes what": Cancel is cleared here,
    by the requester, before the new Req (ARCHITECT-REVIEW: release() leaves Cancel set, see release()).
    """
    paths = movulift.runtime.paths
    resource = movulift.core.routes.ROUTES[route_key]["path"]
    current = movulift.io.tagio.read_values([paths.request_member(channel_name, role_key, "State"),
                                             paths.request_member(channel_name, role_key, "Req")])
    (state_value, state_good), (req_value, req_good) = current
    if not (state_good and req_good) or state_value != paths.STATE_IDLE or req_value:
        movulift.io.log.log("debug", "submit {0}/{1} refused: State {2} Req {3}".format(
            channel_name, role_key, state_value, req_value))
        return False
    field_pairs = [
        (paths.request_member(channel_name, role_key, "Priority"), int(priority)),
        (paths.request_member(channel_name, role_key, "PositionIdx"), int(position_index)),
        (paths.request_member(channel_name, role_key, "Method"), method),
        (paths.request_member(channel_name, role_key, "Resource"), resource),
        (paths.request_member(channel_name, role_key, "Body"), body_text),
        (paths.request_member(channel_name, role_key, "Prepared"), True),
        (paths.request_member(channel_name, role_key, "Cancel"), False),
    ]
    fields_ok = movulift.io.tagio.write_values(field_pairs)
    if not all(fields_ok):
        return False
    # Req last, in its own write (Set B worker step 3).
    return all(movulift.io.tagio.write_values([(paths.request_member(channel_name, role_key, "Req"), True)]))


def next_seq(current_seq):
    """
    The request sequence value that follows current_seq (wraps at the Int4 limit to 1, never 0).

    Args:
        current_seq (int): the record's Seq as read.

    Returns:
        int: current_seq + 1, or 1 after paths.REQUEST_SEQ_MAX (0 is kept for "never directly submitted").

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D8/D13 amendment 2026-12-12 (Seq is an Int4 member).
    """
    if current_seq >= movulift.runtime.paths.REQUEST_SEQ_MAX or current_seq < 0:
        return 1
    return current_seq + 1


def awaiting_worker(record):
    """
    Tell whether a record carries a direct submit the worker has not accepted yet (Seq differs from ServedSeq).

    Args:
        record (dict): a record as read_records() returns it (Seq and ServedSeq None when not Good).

    Returns:
        bool: True when Req is set and Seq != ServedSeq (both readable). The State member then still shows the previous
        call's ending, and its result members belong to that previous call: a requester must read the record as
        "Requested" until the worker re-arms it.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D8/D13 amendment 2026-12-12.
    """
    seq, served_seq = record.get("Seq"), record.get("ServedSeq")
    if not record.get("Req") or seq is None or served_seq is None:
        return False
    return seq != served_seq


def submit_next(channel_name, role_key, method, route_key, body_text, priority, area_name, position_index):
    """
    Raise the next request directly on a finished record (Req still set), without the release / Idle round trip:
    call fields first (one write), then Seq raised by one (a second write).

    Args:
        channel_name (str): channel name.
        role_key (str): record name.
        method (str): "GET" or "POST" (from core.routes.ROUTES).
        route_key (str): hyphenated route key; the Resource written is ROUTES[route_key]["path"].
        body_text (str): prepared JSON body.
        priority (int): 1..5 (from core.routes.ROUTES).
        area_name (str): area the result belongs to (informational).
        position_index (int): 0-based slot, -1 for none.

    Returns:
        bool: True when both writes were Good. False, with nothing written, when the record is not a finished record the
        worker has caught up with (State not Done/Error/Cancelled/RequesterFault, Req not set, Seq or ServedSeq unreadable,
        or Seq != ServedSeq: an earlier direct submit is still waiting for the worker).

    Side effects: one readBlocking, then two writeBlocking calls. A debug logger line on a refusal.
    Tags written: Requests/<role_key>/{Priority, PositionIdx, Method, Resource, Body, Prepared, Cancel}, then Seq.
    Errors: raises KeyError for an unknown route_key (a programming error, caught by the caller's run guard).
    Design: DS-IGN-03 D8/D13 amendment 2026-12-12 (bench T-36: the poll record was tied up 3-4 ticks per call). Seq is
    written last, in its own write, for the same reason as Req in submit(): the worker never sees a new Seq with an old body.
    Used by the poll scheduler only (core.poll "submit_next" action); every other requester releases and submits.
    """
    paths = movulift.runtime.paths
    resource = movulift.core.routes.ROUTES[route_key]["path"]
    member_names = ("State", "Req", "Seq", "ServedSeq")
    results = movulift.io.tagio.read_values([paths.request_member(channel_name, role_key, member)
                                             for member in member_names])
    current = dict((member, value if is_good else None) for member, (value, is_good) in zip(member_names, results))
    if (current["State"] not in paths.FINISHED_STATES or not current["Req"] or current["Seq"] is None
            or current["ServedSeq"] is None or current["Seq"] != current["ServedSeq"]):
        movulift.io.log.log("debug", "submit_next {0}/{1} refused: State {2} Req {3} Seq {4} ServedSeq {5}".format(
            channel_name, role_key, current["State"], current["Req"], current["Seq"], current["ServedSeq"]))
        return False
    field_pairs = [
        (paths.request_member(channel_name, role_key, "Priority"), int(priority)),
        (paths.request_member(channel_name, role_key, "PositionIdx"), int(position_index)),
        (paths.request_member(channel_name, role_key, "Method"), method),
        (paths.request_member(channel_name, role_key, "Resource"), resource),
        (paths.request_member(channel_name, role_key, "Body"), body_text),
        (paths.request_member(channel_name, role_key, "Prepared"), True),
        (paths.request_member(channel_name, role_key, "Cancel"), False),
    ]
    if not all(movulift.io.tagio.write_values(field_pairs)):
        return False
    # Seq last, in its own write: this is the "new request" signal for the worker.
    seq_path = paths.request_member(channel_name, role_key, "Seq")
    return all(movulift.io.tagio.write_values([(seq_path, next_seq(int(current["Seq"])))]))


def cancel(channel_name, role_key):
    """
    Ask the worker to end the record's request without a call, and to clear its failure marks.

    Args:
        channel_name (str): channel name.
        role_key (str): record name.

    Returns:
        bool: True when the write was Good.

    Side effects: one writeBlocking call.  Tags written: Requests/<role_key>/Cancel.
    Errors: none raised.
    Design: Set B "Who writes what" (Cancel set, Req kept until the Cancelled result is read); A4 (a cancel clears
    Failing, Warning and the interval). Writing Cancel on an idle record is allowed on purpose: the worker then clears
    marks left by a finished poll (DS-IGN-03 section 5, Q47: grant 5xx then abort must not leave CommOK false).
    """
    paths = movulift.runtime.paths
    return all(movulift.io.tagio.write_values([(paths.request_member(channel_name, role_key, "Cancel"), True)]))


def release(channel_name, role_key):
    """
    Release a finished record after its result was read: Req and Prepared cleared in one write.

    Args:
        channel_name (str): channel name.
        role_key (str): record name.

    Returns:
        bool: True when the write was Good.

    Side effects: one writeBlocking call.  Tags written: Requests/<role_key>/{Req, Prepared}.
    Errors: none raised.
    Design: D13 (the requester releases with Req=False; the worker then sets State Idle).
    ARCHITECT-REVIEW: Set B clears Cancel together with Req. This build leaves Cancel set until the next submit()
    clears it, so a cancel followed by a release in the same tick still reaches the worker (Q47 safety).
    """
    paths = movulift.runtime.paths
    return all(movulift.io.tagio.write_values([
        (paths.request_member(channel_name, role_key, "Req"), False),
        (paths.request_member(channel_name, role_key, "Prepared"), False),
    ]))
