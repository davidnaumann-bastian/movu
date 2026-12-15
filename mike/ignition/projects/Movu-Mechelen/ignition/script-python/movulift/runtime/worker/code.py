"""
movulift.runtime.worker: the channel worker. One run sends at most one HTTP call, in Set A arbitration order.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Called by: gateway Timer script MovuWorker_<channel> (Dedicated, Fixed Delay 100 ms, DS-IGN-03 D3):
    movulift.runtime.worker.run("<channel>")
Design: DS-IGN-03 D3, D4, D7, D13, section 5; Set B how-to/build-the-request-queue-and-worker.md steps 5-11 (pick
:117-122, send :126-130, reload guard :142-145, metrics :149-151), how-to/retry-and-backoff.md steps 2-9,
reference/tag-and-data-model.md channel severity rule (:218-227), how-to/classify-replies-from-a-table.md steps 2-6
(pin 6bf2802).
Uses: core.classify, core.retry, core.severity, core.routes, core.events, core.config (bench mock lever rules); io.http, io.tagio, io.clock, io.log;
runtime.paths, runtime.requests, runtime.journal (post), runtime.lifecycle (running_generation).
Tags read: Movu/Config/Channel/<ch>/*, Movu/Config/Channel (browse), Movu/Config/Site/Name, Movu/Run/ConfigValid,
Movu/Channel/<ch>/Requests (browse) and every member of each record, Movu/Channel/<ch>/State/*.
Tags written (worker members only, D13): Requests/<record>/{State, NotBefore, RetryIntervalMs, Failing, Warning,
Attempt, Generation, StartTime, RequestedAt, HttpStatus, Class, Code, Unknown, Reply, DurationMs, ServedSeq};
State/{Severity, SevPosted, ClampIntervalMs, CommOK, QueueDepth, OldestAgeMs, WorkerLastRunMs, WorkerRunMs,
LastServedP1..P5}. HoldFailing is read but never set in this build (see _clear_marks).
"""
import re

# Lease margin added to CallWatchdogMs before a lease counts as abandoned (Set B worker step 10: OPEN, no supported
# starting value; it must cover the tag write timeouts of the publish step: 2 x 5000 ms io.tagio timeouts would be the
# strict bound). ARCHITECT-REVIEW: starting value 5000 ms, set from T-58.
LEASE_MARGIN_MS = 5000

# Characters of reply body carried in the event text of an unknown code (Set B classify step 6: a Set B value; the
# PLC kept about 40).
UNKNOWN_BODY_PREFIX_CHARS = 40

# Route key of the heartbeat: its failures set only Warning (severity rule 2).
HEARTBEAT_ROUTE_KEY = "lift-status-update"

# Class numbers the worker itself assigns (Set B classify step 5: 11 cancelled, 12 requester fault; 1 success).
CLASS_SUCCESS = 1
CLASS_CANCELLED = 11
CLASS_REQUESTER_FAULT = 12
RETRIED_CLASSES = (5, 8)
# Expected outcomes (Set A commok-and-channel-severity.md #route-x-outcome at pin 6bf2802): the answer is an ordinary one,
# so it is not an Error event. Grant polls: only a 422 (class 2). Health and status poll: any known 4xx/3xx answer
# (classes 2, 3, 4, 7); an unreadable body (9), a truncated one (10) or an unknown code stays an exception.
GRANT_POLL_ROUTE_KEYS = ("lift-pickup", "lift-delivery")
CLASS_UNPROCESSABLE = 2
EXPECTED_STATUS_CLASSES = (2, 3, 4, 7)
EXPECTED_STATUS_ROUTE_KEYS = ("health", "position-status")
# Result of _expected_outcome_event when the outcome is expected and nothing is posted.
EXPECTED_NO_EVENT = ""

# Channel configuration defaults (DS-IGN-03 section 3). Enabled, Host and Port have no default: a bad or missing
# value keeps the channel stopped (config fails closed, D7).
CHANNEL_DEFAULTS = {
    "Scheme": "http", "ConnectTimeoutMs": 3000, "ReadTimeoutMs": 10000, "CallWatchdogMs": 15000,
    "HttpVersion": "HTTP_1_1", "RetryInterval0": 1000, "RetryFactor": 2, "RetryIntervalMax": 30000,
    "HealthInterval": 2000, "UserAgent": "MovuLift-Ignition", "LogLevel": 3, "TestMockStatus": "", "TestMockRoutes": "",
}

# Header of the bench-only mock lever (WO_MVP_FIX2 item 4; Set B test-with-the-mock / test-matrix: the mock forces this status).
TEST_MOCK_HEADER = "X-Mock-Status"
CHANNEL_REQUIRED = ("Enabled", "Host", "Port")


# ---------------------------------------------------------------- run entry

def run(channel_name):
    """
    One worker run for one channel: guard, read, advance states, pick one record, send or end it, publish.

    Args:
        channel_name (str): channel folder name, e.g. "Main".

    Returns:
        None.

    Side effects: tag reads and writes (see module header), at most one HTTP call, events through runtime.journal,
    logger lines. Holds the channel lease in getGlobals during the call.
    Tags written: see module header.
    Errors: none raised: any exception is logged with its traceback text so the timer keeps running.
    Design: Set B worker flowchart and steps 5-11.
    """
    try:
        _run_once(channel_name)
    except movulift.io.log.boundary_errors() as error:
        movulift.io.log.log("error", "worker {0} run failed: {1}".format(
            channel_name, movulift.io.log.describe_error(error)[1]))


def _run_once(channel_name):
    """
    The body of run(); exceptions propagate to run().

    Args:
        channel_name (str): channel name.

    Returns:
        None.

    Side effects: as run().  Tags written: as run().
    Errors: any exception propagates.
    Design: Set B worker sketch "one worker run".
    """
    run_started_ms = movulift.io.clock.now_ms()
    context = _read_run_context(channel_name)
    if context is None:
        return
    if _lease_busy(channel_name, context, run_started_ms):
        return
    run_state = _read_channel(channel_name, context)
    _advance_states(run_state, run_started_ms)
    _handle_orphans(run_state, run_started_ms)
    picked_record = _pick(run_state, run_started_ms)
    if picked_record is not None:
        _serve(run_state, picked_record)
    finished_ms = movulift.io.clock.now_ms()
    _publish_channel_state(run_state, finished_ms, run_started_ms)


# ---------------------------------------------------------------- context, lease, reads

def _read_run_context(channel_name):
    """
    Read the generation, the configuration validity and the channel configuration; decide whether to run.

    Args:
        channel_name (str): channel name.

    Returns:
        dict {channel, generation, config, channel_index, site_name} or None when the run must return at once (no generation,
        generation stopping, configuration invalid, channel disabled or incomplete).

    Side effects: one readBlocking (channel config, Site Name, ConfigValid), one browse; a debug logger line when the
    channel is not runnable.
    Tags written: none.
    Errors: none raised here.
    Design: Set B worker step 10 (return at once if the generation is missing or stopping); configuration-resources
    "invalid configuration: channel stays stopped". The generation test is runtime.lifecycle.running_generation(), the
    same one runtime.control uses (WO_MVP_INTEGRATE item 4). The earlier fallback to the tag Movu/Run/Generation is gone:
    it accepted a negated (stopping) generation and let the worker run while Startup was still running.
    """
    paths = movulift.runtime.paths
    generation = movulift.runtime.lifecycle.running_generation()
    if generation is None:
        return None
    member_names = list(paths.CHANNEL_CONFIG_MEMBERS)
    tag_paths = [paths.config_channel(channel_name, member) for member in member_names]
    tag_paths += [paths.config_site("Name"), paths.run_member("ConfigValid")]
    results = movulift.io.tagio.read_values(tag_paths)
    site_name, site_name_good = results[-2]
    config_valid, config_valid_good = results[-1]
    if not (config_valid_good and config_valid):
        movulift.io.log.log("debug", "worker {0}: Movu/Run/ConfigValid is not true, channel stopped".format(channel_name))
        return None
    config = _channel_config(member_names, results[:-2])
    if config is None:
        movulift.io.log.log("debug", "worker {0}: channel disabled or Host/Port missing".format(channel_name))
        return None
    return {"channel": channel_name, "generation": generation, "config": config,
            "channel_index": _channel_index(channel_name), "site_name": site_name if site_name_good else None}


def _channel_config(member_names, results):
    """
    Turn the channel configuration read into a dict with defaults; None when the channel must not run.

    Args:
        member_names (list of str): CHANNEL_CONFIG_MEMBERS in read order.
        results (list of (value, is_good)): read results in the same order.

    Returns:
        dict of configuration values, or None when Enabled is not true or Host/Port is missing.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 3 defaults; D7 (config fails closed).
    """
    config = {}
    for member, (value, is_good) in zip(member_names, results):
        if is_good and value is not None and value != "":
            config[member] = value
        elif member in CHANNEL_DEFAULTS:
            config[member] = CHANNEL_DEFAULTS[member]
    for member in CHANNEL_REQUIRED:
        if member not in config:
            return None
    if not config["Enabled"]:
        return None
    return config


def _channel_index(channel_name):
    """
    0-based index of the channel among the configured channels (spreads retries 97 ms apart per channel).

    Args:
        channel_name (str): channel name.

    Returns:
        int: position in the sorted list of Movu/Config/Channel children; 0 when not found.

    Side effects: one browse.  Tags written: none.
    Errors: none.
    Design: Set B retry-and-backoff step 1 ("give each channel its 0-based index for the offset").
    ARCHITECT-REVIEW: "configuration order" is read as the sorted folder names (no index key in DS-IGN-03 section 3).
    """
    channel_names = movulift.io.tagio.browse_names(movulift.runtime.paths.config_channel_folder())
    if channel_name in channel_names:
        return channel_names.index(channel_name)
    return 0


def _lease_busy(channel_name, context, now_ms):
    """
    Tell whether a call of this channel may still be in progress (another run holds the lease).

    Args:
        channel_name (str): channel name.
        context (dict): run context (config CallWatchdogMs).
        now_ms (int): run start.

    Returns:
        bool: True when a lease younger than CallWatchdogMs + LEASE_MARGIN_MS exists (the run returns). An older lease
        is dropped with a warn line and the run continues (its record is then an orphan).

    Side effects: may delete the lease from getGlobals; logger line.  Tags written: none.
    Errors: none.
    Design: Set B worker step 10 (in-flight lease). The read-then-write of the lease is not atomic: the single-worker
    guarantee rests on DP-9 (one project owns the worker scripts), as Set B says.
    """
    globals_dict = movulift.io.tagio.get_globals()
    lease_key = movulift.runtime.paths.global_lease_key(channel_name)
    lease = globals_dict.get(lease_key)
    if lease is None:
        return False
    lease_age_ms = now_ms - lease[1]
    if lease_age_ms < int(context["config"]["CallWatchdogMs"]) + LEASE_MARGIN_MS:
        return True
    movulift.io.log.log("warn", "worker {0}: lease of generation {1} abandoned after {2} ms".format(
        channel_name, lease[0], lease_age_ms))
    globals_dict.pop(lease_key, None)
    return False


def _read_channel(channel_name, context):
    """
    Read all request records and the channel state in one readBlocking call.

    Args:
        channel_name (str): channel name.
        context (dict): run context.

    Returns:
        dict run_state {context, records (list of dict), channel_state (dict), events (list), failed_this_run (bool)}.

    Side effects: one browse, one readBlocking.  Tags written: none.
    Errors: none.
    Design: Set B worker step 5 (one readBlocking of all records of the channel).
    ARCHITECT-REVIEW: the records are found by browsing Movu/Channel/<ch>/Requests (io.tagio.browse_names).
    """
    paths = movulift.runtime.paths
    role_keys = movulift.io.tagio.browse_names(paths.requests_folder(channel_name))
    request_members = paths.REQUEST_MEMBERS
    state_members = paths.CHANNEL_STATE_WORKER_MEMBERS
    tag_paths = [paths.request_member(channel_name, role_key, member)
                 for role_key in role_keys for member in request_members]
    tag_paths += [paths.channel_state(channel_name, member) for member in state_members]
    results = movulift.io.tagio.read_values(tag_paths)
    records = []
    for record_index, role_key in enumerate(role_keys):
        record = {"_name": role_key}
        for member_index, member in enumerate(request_members):
            value, is_good = results[record_index * len(request_members) + member_index]
            record[member] = value if is_good else None
        records.append(record)
    channel_state = {}
    state_offset = len(role_keys) * len(request_members)
    for member_index, member in enumerate(state_members):
        value, is_good = results[state_offset + member_index]
        channel_state[member] = value if is_good else None
    return {"context": context, "records": records, "channel_state": channel_state, "events": [],
            "failed_this_run": False, "pending": []}


# ---------------------------------------------------------------- small helpers

def _set(run_state, record, member, value):
    """
    Change one worker member of a record in memory and queue its tag write.

    Args:
        run_state (dict): the run state (its "pending" list collects writes).
        record (dict): the record (key "_name").
        member (str): a worker member name.
        value: the new value.

    Returns:
        None.

    Side effects: appends to run_state["pending"].  Tags written: none until _flush().
    Errors: none.
    Design: D13 (the worker writes only worker members).
    """
    record[member] = value
    channel_name = run_state["context"]["channel"]
    run_state["pending"].append((movulift.runtime.paths.request_member(channel_name, record["_name"], member), value))


def _flush(run_state):
    """
    Write every queued member write in one writeBlocking call.

    Args:
        run_state (dict): the run state.

    Returns:
        bool: True when every write was Good (or nothing was queued).

    Side effects: one writeBlocking call when writes are queued.  Tags written: the queued paths.
    Errors: none raised.
    Design: Set B worker step 6 (InFlight written before the call).
    """
    pending = run_state["pending"]
    if not pending:
        return True
    run_state["pending"] = []
    return all(movulift.io.tagio.write_values(pending))


def _event(run_state, kind_name, code, text, area_name, position_index):
    """
    Queue one event for posting at the end of the run.

    Args:
        run_state (dict): the run state.
        kind_name (str): catalog name.
        code (int): event code.
        text (str): event text.
        area_name (str): area ("" for a channel event).
        position_index (int or None): slot, None for none.

    Returns:
        None.

    Side effects: appends to run_state["events"].  Tags written: none.
    Errors: none.
    Design: Set B post-events page (channel events carry no area).
    """
    run_state["events"].append((kind_name, code, text, area_name, position_index))


def _route_key(record):
    """
    Route key of a record: the last path segment of its Resource ("/movu-api/lift/v1/lift-moved" -> "lift-moved").

    Args:
        record (dict): request record.

    Returns:
        str ("" when Resource is empty).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core.routes.ROUTES keys are the hyphenated last segments of the spec v10 paths.
    """
    resource = record.get("Resource") or ""
    return resource.rstrip("/").rsplit("/", 1)[-1]


def _is_poll(record):
    """
    Tell whether a record carries a poll (grant poll or status poll): polls never back off.

    Args:
        record (dict): request record.

    Returns:
        bool: core.routes.ROUTES[route]["is_poll"]; for an unknown route, Priority 4 or 5 (Set B sketch).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B retry-and-backoff step 2 and sketch (is_poll = Priority in (4, 5)); DS-IGN-03 D8.
    """
    route_entry = movulift.core.routes.ROUTES.get(_route_key(record))
    if route_entry is not None:
        return bool(route_entry["is_poll"])
    return record.get("Priority") in (4, 5)


def _retry_config(run_state):
    """
    The retry keys of the channel configuration, as core.retry expects them.

    Args:
        run_state (dict): the run state.

    Returns:
        dict {RetryInterval0, RetryFactor, RetryIntervalMax} (ints).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B retry-and-backoff step 1.
    """
    config = run_state["context"]["config"]
    return {"RetryInterval0": int(config["RetryInterval0"]), "RetryFactor": int(config["RetryFactor"]),
            "RetryIntervalMax": int(config["RetryIntervalMax"])}


def _clear_marks(run_state, record, also_with_hold):
    """
    Clear the failure marks and reset the retry interval of a record.

    Args:
        run_state (dict): the run state.
        record (dict): request record.
        also_with_hold (bool): True for a cancel (A4 clears even with HoldFailing); False for every other clear,
            which leaves Failing and Warning while HoldFailing is set.

    Returns:
        None.

    Side effects: queues writes of Failing, Warning, RetryIntervalMs (only those that change).  Tags written: none yet.
    Errors: none.
    Design: Set B severity rule 4. ARCHITECT-REVIEW: HoldFailing is honoured when read but never set by this build: with
    DS-IGN-03 D8 (one poll record per area, body built at submit) the worker cannot see other position entries.
    """
    if also_with_hold or not record.get("HoldFailing"):
        if record.get("Failing"):
            _set(run_state, record, "Failing", False)
        if record.get("Warning"):
            _set(run_state, record, "Warning", False)
    first_interval_ms = _retry_config(run_state)["RetryInterval0"]
    if record.get("RetryIntervalMs") != first_interval_ms:
        _set(run_state, record, "RetryIntervalMs", first_interval_ms)


# ---------------------------------------------------------------- state advance, orphans, pick

def _advance_states(run_state, now_ms):
    """
    Move records between Idle, Requested and the finished states as their requesters asked.

    Args:
        run_state (dict): the run state.
        now_ms (int): run start.

    Returns:
        None.

    Side effects: queues worker-member writes; queues events.  Tags written: none yet.
    Errors: none.
    Design: Set B "Who writes what" (:88-95): Idle -> Requested on Req; finished + Req cleared -> Idle; Backoff + Req
    cleared -> Idle with marks cleared. A4 cancel on a finished record: marks cleared, State Cancelled, class 11.
    DS-IGN-03 section 5 (Q47): a Cancel on an idle record clears marks left by a finished poll.
    DS-IGN-03 D8/D13 amendment 2026-12-12: a finished record with Req set whose Seq differs from ServedSeq carries a direct
    submit (runtime.requests.submit_next): it is accepted as a new request (Requested, ServedSeq = Seq) in this run, before
    the cancel rule below (a Cancel written after the direct submit is then served by the pick as a class 11 ending).
    """
    paths = movulift.runtime.paths
    for record in run_state["records"]:
        state, wants_call, cancel = record.get("State"), bool(record.get("Req")), bool(record.get("Cancel"))
        if state is None:
            continue
        if wants_call and state in paths.FINISHED_STATES and movulift.runtime.requests.awaiting_worker(record):
            _mark_requested(run_state, record, now_ms)
        elif wants_call and state == paths.STATE_IDLE:
            _mark_requested(run_state, record, now_ms)
        elif not wants_call and state in paths.FINISHED_STATES + (paths.STATE_REQUESTED,):
            _set(run_state, record, "State", paths.STATE_IDLE)
            if cancel:
                _clear_marks(run_state, record, True)
        elif not wants_call and state == paths.STATE_BACKOFF:
            # Withdrawn during backoff: marks and interval cleared (A4), unless a cancel says "also with hold".
            _set(run_state, record, "State", paths.STATE_IDLE)
            _clear_marks(run_state, record, cancel)
        elif not wants_call and state == paths.STATE_IDLE and cancel and (record.get("Failing") or record.get("Warning")):
            _clear_marks(run_state, record, True)
        elif wants_call and cancel and state in (paths.STATE_DONE, paths.STATE_ERROR):
            _set(run_state, record, "State", paths.STATE_CANCELLED)
            _set(run_state, record, "Class", CLASS_CANCELLED)
            _clear_marks(run_state, record, True)


def _mark_requested(run_state, record, now_ms):
    """
    Accept a new request: State Requested, start time, fresh retry interval and empty result members.

    Args:
        run_state (dict): the run state.
        record (dict): request record found Idle with Req set, or finished with a direct submit (Seq != ServedSeq).
        now_ms (int): run start.

    Returns:
        None.

    Side effects: queues writes.  Tags written: none yet.
    Errors: none.
    Design: Set B "Who writes what" (Idle to Requested); retry step 3 ("A request starts with RetryIntervalMs =
    RetryInterval0"). Failing/Warning are kept: a poll's failure counts until a later call ends it (rule 1, 4).
    """
    paths = movulift.runtime.paths
    _set(run_state, record, "State", paths.STATE_REQUESTED)
    _set(run_state, record, "RequestedAt", now_ms)
    _set(run_state, record, "NotBefore", 0)
    _set(run_state, record, "Attempt", 0)
    _set(run_state, record, "RetryIntervalMs", _retry_config(run_state)["RetryInterval0"])
    for member, empty_value in (("HttpStatus", 0), ("Class", 0), ("Code", 0), ("Unknown", False), ("Reply", ""),
                                ("DurationMs", 0)):
        _set(run_state, record, member, empty_value)
    # D8/D13 amendment: the worker owns ServedSeq; it follows Seq on every accepted request (also Idle -> Requested), so a
    # later direct submit is recognised by Seq != ServedSeq. An unreadable Seq leaves ServedSeq alone.
    if record.get("Seq") is not None and record.get("ServedSeq") != record.get("Seq"):
        _set(run_state, record, "ServedSeq", record.get("Seq"))


def _handle_orphans(run_state, now_ms):
    """
    End or resend records left InFlight by a run that did not finish (project save, gateway stop, failed publish).

    Args:
        run_state (dict): the run state.
        now_ms (int): run start.

    Returns:
        None.

    Side effects: queues writes and events.  Tags written: none yet.
    Errors: none.
    Design: Set B worker step 10: a record InFlight while no live lease exists had an unknown outcome; a checkpoint
    (any non-poll) is sent again with the same body and journaled as request.retry; a status or grant poll is ended.
    ARCHITECT-REVIEW: an ended poll is published as no response (class 8, Failing set) because its outcome is unknown.
    """
    paths = movulift.runtime.paths
    for record in run_state["records"]:
        if record.get("State") != paths.STATE_IN_FLIGHT:
            continue
        area_name = paths.split_record_name(record["_name"])[0]
        if _is_poll(record):
            outcome = {"status_code": 0, "transport_outcome": "no_response", "body_text": "", "body_truncated": False,
                       "parse_failed": False, "duration_ms": 0, "detail": "orphan: outcome unknown"}
            _finish(run_state, record, outcome, now_ms)
        else:
            _set(run_state, record, "State", paths.STATE_BACKOFF)
            _set(run_state, record, "NotBefore", now_ms)
            _event(run_state, "request.retry", 8, "orphan {0}: outcome unknown, resent with the same body".format(
                record["_name"]), "", record.get("PositionIdx"))
            movulift.io.log.log("warn", "worker {0}: record {1} found InFlight (generation {2}); resending".format(
                run_state["context"]["channel"], record["_name"], record.get("Generation")))


def _pick(run_state, now_ms):
    """
    Choose the one record this run serves.

    Args:
        run_state (dict): the run state.
        now_ms (int): run start.

    Returns:
        dict (the record) or None when nothing is eligible.

    Side effects: may queue a corrected NotBefore (clock guard) and a LastServedP<p> change.  Tags written: none yet.
    Errors: none.
    Design: Set B worker step 5 rules 1-4: eligible = Req, State Requested or Backoff, NotBefore passed or Cancel;
    lowest priority number; ties round-robin after LastServed[p] (record names in sorted order).
    """
    paths = movulift.runtime.paths
    eligible = []
    for record in run_state["records"]:
        if not record.get("Req") or record.get("State") not in (paths.STATE_REQUESTED, paths.STATE_BACKOFF):
            continue
        if record.get("State") == paths.STATE_BACKOFF:
            _guard_clock(run_state, record, now_ms)
        if record.get("Cancel") or (record.get("NotBefore") or 0) <= now_ms:
            eligible.append(record)
    if not eligible:
        return None
    priority = min([_priority(record) for record in eligible])
    names = sorted([record["_name"] for record in eligible if _priority(record) == priority])
    last_served = run_state["channel_state"].get("LastServedP" + str(priority)) or ""
    later_names = [name for name in names if name > last_served]
    chosen_name = later_names[0] if later_names else names[0]
    run_state["channel_state"]["LastServedP" + str(priority)] = chosen_name
    for record in eligible:
        if record["_name"] == chosen_name:
            return record
    return None


def _priority(record):
    """
    Priority number of a record; an unreadable or out-of-range value counts as 5 (served last).

    Args:
        record (dict): request record.

    Returns:
        int 1..5.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B worker step 5 rule 2.
    """
    priority = record.get("Priority")
    if priority in movulift.runtime.paths.PRIORITY_LEVELS:
        return priority
    return 5


def _guard_clock(run_state, record, now_ms):
    """
    Correct a NotBefore that lies impossibly far ahead after the wall clock stepped back; log when it fires.

    Args:
        run_state (dict): the run state.
        record (dict): a record in Backoff.
        now_ms (int): run start.

    Returns:
        None.

    Side effects: may queue a NotBefore write; one logger line when corrected.  Tags written: none yet.
    Errors: none.
    Design: Set B retry-and-backoff step 9 (no event kind is invented: logger line only); core.retry.guard_not_before.
    """
    not_before_ms = record.get("NotBefore") or 0
    interval_ms = record.get("RetryIntervalMs") or _retry_config(run_state)["RetryInterval0"]
    corrected_ms = movulift.core.retry.guard_not_before(not_before_ms, now_ms, interval_ms, _retry_config(run_state))
    if corrected_ms != not_before_ms:
        _set(run_state, record, "NotBefore", corrected_ms)
        movulift.io.log.log("warn", "worker {0}: clock guard on {1}: NotBefore {2} -> {3}".format(
            run_state["context"]["channel"], record["_name"], not_before_ms, corrected_ms))


# ---------------------------------------------------------------- serve one record

def _serve(run_state, record):
    """
    End the picked record without a call (cancel, no body) or send its call and finish it.

    Args:
        run_state (dict): the run state.
        record (dict): the picked record.

    Returns:
        None.

    Side effects: tag writes (InFlight before the call), one HTTP call, the lease in getGlobals during the call.
    Tags written: the record's worker members; channel state before the call.
    Errors: exceptions from core functions propagate to run() after the lease is released.
    Design: Set B worker step 6 and sketch (lease taken just before the send, released after the publish).
    """
    paths = movulift.runtime.paths
    now_ms = movulift.io.clock.now_ms()
    if record.get("Cancel"):
        _end_without_call(run_state, record, paths.STATE_CANCELLED, CLASS_CANCELLED, True)
        return
    if not record.get("Prepared"):
        # Set B worker step 6: a body that could not be prepared ends with class 12, no call, marks cleared (A5).
        _end_without_call(run_state, record, paths.STATE_ERROR, CLASS_REQUESTER_FAULT, False)
        _event(run_state, "request.failed", CLASS_REQUESTER_FAULT, "no prepared body",
               paths.split_record_name(record["_name"])[0], record.get("PositionIdx"))
        return
    context = run_state["context"]
    _set(run_state, record, "State", paths.STATE_IN_FLIGHT)
    _set(run_state, record, "Generation", context["generation"])
    _set(run_state, record, "StartTime", now_ms)
    _set(run_state, record, "Attempt", int(record.get("Attempt") or 0) + 1)
    _publish_channel_state(run_state, now_ms, None)  # also flushes the InFlight marks before the call
    globals_dict = movulift.io.tagio.get_globals()
    lease_key = paths.global_lease_key(context["channel"])
    globals_dict[lease_key] = (context["generation"], now_ms)
    try:
        outcome = movulift.io.http.send(context["channel"], context["config"], record.get("Method") or "",
                                        record.get("Resource") or "", record.get("Body") or "",
                                        paths.global_http_client_key(context["channel"]), _test_mock_headers(context, _route_key(record)))
        _finish(run_state, record, outcome, movulift.io.clock.now_ms())
        _flush(run_state)
    finally:
        globals_dict.pop(lease_key, None)


def _test_mock_headers(context, route_key):
    """
    The bench-only mock lever: the X-Mock-Status header for this route, or no extra header.

    Args:
        context (dict): run context (config TestMockStatus, TestMockRoutes; site_name).
        route_key (str): route key of the record being sent.

    Returns:
        dict: {"X-Mock-Status": "<status>"} when TestMockStatus is a valid status, the route is listed in TestMockRoutes and
        the Site Name starts with "bench"; else {} (always {} on a site).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: WO_MVP_FIX2 item 4 (b); Set B HC-29 (forced statuses only from a test hook, only in test configuration). The same
    three conditions are checked by core.config._check_test_levers at every control tick (ConfigValid); they are checked
    here again so a value edited between two control ticks can never reach the wire (fail closed).
    """
    config_module = movulift.core.config
    status_text = context["config"].get("TestMockStatus") or ""
    site_name = context.get("site_name")
    if status_text == "" or not isinstance(site_name, movulift.io.log.basestring_type()) \
            or not site_name.startswith(config_module.TEST_SITE_NAME_PREFIX):
        return {}
    if not re.match(config_module.TEST_MOCK_STATUS_PATTERN, status_text):
        return {}
    if route_key not in config_module.test_mock_routes(context["config"]):
        return {}
    return {TEST_MOCK_HEADER: status_text}


def _end_without_call(run_state, record, state, class_id, is_cancel):
    """
    Complete a record with a worker class and no HTTP call.

    Args:
        run_state (dict): the run state.
        record (dict): request record.
        state (int): STATE_CANCELLED or STATE_ERROR.
        class_id (int): 11 (cancel) or 12 (requester fault).
        is_cancel (bool): True for a cancel (marks cleared even with HoldFailing).

    Returns:
        None.

    Side effects: queues writes.  Tags written: none yet.
    Errors: none.
    Design: Set B worker step 6 (class 11, class 12); severity rule 4.
    """
    _set(run_state, record, "State", state)
    _set(run_state, record, "Class", class_id)
    _set(run_state, record, "HttpStatus", 0)
    _set(run_state, record, "Code", 0)
    _set(run_state, record, "Unknown", False)
    _clear_marks(run_state, record, is_cancel)


def _finish(run_state, record, outcome, now_ms):
    """
    Classify a finished call and either put the record in backoff or publish Done / Error.

    Args:
        run_state (dict): the run state.
        record (dict): the record that was sent.
        outcome (dict): io.http.send result.
        now_ms (int): time the call ended.

    Returns:
        None.

    Side effects: queues writes and events; a warn logger line for an unknown code.  Tags written: none yet.
    Errors: ValueError from core.classify propagates (a table defect).
    Design: Set B worker step 7; retry steps 2-4, 8; classify steps 3, 5, 6. The parse flag is passed only for a 2xx
    reply (a flag on a 5xx would demote it to class 9).
    """
    status_code = int(outcome.get("status_code") or 0)
    parse_failed = bool(outcome.get("parse_failed")) and 200 <= status_code <= 299
    verdict = movulift.core.classify.classify(status_code, outcome["transport_outcome"],
                                              bool(outcome.get("body_truncated")), parse_failed)
    class_id = verdict["class_id"]
    area_name = movulift.runtime.paths.split_record_name(record["_name"])[0]
    event_text = outcome["transport_outcome"] + " attempt " + str(record.get("Attempt") or 0)
    if verdict["unknown"]:
        event_text = "status={0} {1} {2}".format(status_code, outcome.get("detail") or outcome["transport_outcome"],
                                                 (outcome.get("body_text") or "")[:UNKNOWN_BODY_PREFIX_CHARS])
        movulift.io.log.log("warn", "worker {0}: unknown code on {1}: {2}".format(
            run_state["context"]["channel"], record["_name"], event_text))
    for member, value in (("HttpStatus", status_code), ("Class", class_id), ("Code", verdict["code"]),
                          ("Unknown", bool(verdict["unknown"])), ("Reply", outcome.get("body_text") or ""),
                          ("DurationMs", int(outcome.get("duration_ms") or 0))):
        _set(run_state, record, member, value)
    if movulift.core.retry.is_retried(class_id, _is_poll(record)):
        _enter_backoff(run_state, record, now_ms)
        _event(run_state, "request.retry", class_id, event_text, "", record.get("PositionIdx"))
    elif class_id == CLASS_SUCCESS:
        _set(run_state, record, "State", movulift.runtime.paths.STATE_DONE)
        _clear_marks(run_state, record, False)
        _event(run_state, "request.done", class_id, record["_name"], area_name, record.get("PositionIdx"))
    else:
        _set(run_state, record, "State", movulift.runtime.paths.STATE_ERROR)
        if class_id in RETRIED_CLASSES:
            # A poll with a retried class ends at once and its failure counts (severity rule 1).
            _mark_failure(run_state, record)
        else:
            _clear_marks(run_state, record, False)
        expected_event = _expected_outcome_event(_route_key(record), class_id, bool(verdict["unknown"]))
        if expected_event is None:
            _event(run_state, "request.failed", class_id, event_text, area_name, record.get("PositionIdx"))
        elif expected_event != EXPECTED_NO_EVENT:
            _event(run_state, expected_event, class_id, event_text, area_name, record.get("PositionIdx"))


def _expected_outcome_event(route_key, class_id, is_unknown_code):
    """
    Tell whether a non-retried, non-success answer is an EXPECTED outcome of its route, and what (if anything) to post.

    Args:
        route_key (str): last path segment of the request, e.g. "lift-pickup".
        class_id (int): reply class from core.classify.
        is_unknown_code (bool): True when the status is not in the table (never expected).

    Returns:
        None for an exception (post request.failed at Error); "poll.grant" for a grant poll Hold (Info);
        EXPECTED_NO_EVENT ("") for an expected answer that posts nothing.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A commok-and-channel-severity.md route x outcome (pin 6bf2802): grant poll 422 EXP "poll again";
    health and position-status EXP for 400/422/404/3xx. ARCHITECT-REVIEW: poll.grant (catalog kind 16 here; the order said 17)
    is the order's chosen Info event for a grant Hold; health and status-poll expected answers post no event
    (the record keeps HttpStatus and Class).
    """
    if is_unknown_code:
        return None
    if route_key in GRANT_POLL_ROUTE_KEYS and class_id == CLASS_UNPROCESSABLE:
        return "poll.grant"
    if route_key in EXPECTED_STATUS_ROUTE_KEYS and class_id in EXPECTED_STATUS_CLASSES:
        return EXPECTED_NO_EVENT
    return None


def _mark_failure(run_state, record):
    """
    Set the failure mark of a retried-class failure: Warning for the heartbeat, Failing for every other request.

    Args:
        run_state (dict): the run state.
        record (dict): request record.

    Returns:
        None.

    Side effects: queues a write; sets run_state["failed_this_run"] for a Failing mark (ClampIntervalMs rule 8).
    Tags written: none yet.
    Errors: none.
    Design: Set B severity rules 1 and 2.
    """
    if _route_key(record) == HEARTBEAT_ROUTE_KEY:
        if not record.get("Warning"):
            _set(run_state, record, "Warning", True)
        return
    if not record.get("Failing"):
        _set(run_state, record, "Failing", True)
    run_state["failed_this_run"] = True


def _enter_backoff(run_state, record, now_ms):
    """
    Put a record of a retried class in backoff: NotBefore, grown interval, failure mark.

    Args:
        run_state (dict): the run state.
        record (dict): request record (Req stays set; Method, Resource, Body untouched, so a repeat is identical).
        now_ms (int): time the call ended.

    Returns:
        None.

    Side effects: queues writes.  Tags written: none yet.
    Errors: ValueError from core.retry for a bad retry configuration propagates.
    Design: Set B retry-and-backoff step 3 (NotBefore = now + interval + index x 97; interval grows to the cap).
    """
    retry_config = _retry_config(run_state)
    interval_ms = int(record.get("RetryIntervalMs") or retry_config["RetryInterval0"])
    not_before_ms, next_interval_ms = movulift.core.retry.next_backoff(
        interval_ms, run_state["context"]["channel_index"], now_ms, retry_config)
    _set(run_state, record, "State", movulift.runtime.paths.STATE_BACKOFF)
    _set(run_state, record, "NotBefore", not_before_ms)
    _set(run_state, record, "RetryIntervalMs", next_interval_ms)
    _mark_failure(run_state, record)


# ---------------------------------------------------------------- channel state and events

def _publish_channel_state(run_state, now_ms, run_started_ms):
    """
    Recompute severity and metrics, write the channel state with the queued record writes, post the run's events.

    Args:
        run_state (dict): the run state.
        now_ms (int): current time.
        run_started_ms (int or None): run start; when given, WorkerLastRunMs and WorkerRunMs are written too.

    Returns:
        None.

    Side effects: one writeBlocking (records and channel state together); events through runtime.journal.
    Tags written: State/{Severity, SevPosted, ClampIntervalMs, CommOK, QueueDepth, OldestAgeMs, LastServedP1..P5,
    WorkerLastRunMs, WorkerRunMs}.
    Errors: none raised here.
    Design: Set B severity rules 5-8 (recompute after every outcome and at run start; transitions post comm.* once);
    worker step 11 (QueueDepth, OldestAgeMs).
    """
    paths = movulift.runtime.paths
    channel_name = run_state["context"]["channel"]
    channel_state = run_state["channel_state"]
    records = run_state["records"]
    severity = movulift.core.severity.channel_severity(records)
    previous_posted = channel_state.get("SevPosted") or 0
    transition = movulift.core.severity.transition_event(previous_posted, severity)
    if transition is not None:
        _event(run_state, transition, severity, "channel " + channel_name, "", None)
    channel_state["Severity"] = severity
    channel_state["SevPosted"] = severity
    channel_state["CommOK"] = bool(movulift.core.severity.comm_ok(severity))
    channel_state["ClampIntervalMs"] = _clamp_interval(run_state, severity)
    run_state["failed_this_run"] = False
    waiting = [record for record in records if record.get("Req")]
    channel_state["QueueDepth"] = len(waiting)
    ages = [now_ms - record["RequestedAt"] for record in waiting if record.get("RequestedAt")]
    channel_state["OldestAgeMs"] = max(ages) if ages else 0
    if run_started_ms is not None:
        channel_state["WorkerLastRunMs"] = now_ms
        channel_state["WorkerRunMs"] = now_ms - run_started_ms
    for member in paths.CHANNEL_STATE_WORKER_MEMBERS:
        if channel_state.get(member) is not None:
            run_state["pending"].append((paths.channel_state(channel_name, member), channel_state[member]))
    _flush(run_state)
    _post_events(run_state, now_ms)


def _clamp_interval(run_state, severity):
    """
    Move ClampIntervalMs by severity rule 8.

    Args:
        run_state (dict): the run state ("failed_this_run" is True after a failure that set or kept Error).
        severity (int): the recomputed channel severity.

    Returns:
        int: 0 when severity is 0; RetryInterval0 on the first failure; then min(x factor, max) per failure.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B tag-and-data-model.md severity rule 8.
    """
    current_ms = run_state["channel_state"].get("ClampIntervalMs") or 0
    if severity == 0:
        return 0
    if not (run_state["failed_this_run"] and severity == 2):
        return current_ms
    retry_config = _retry_config(run_state)
    if current_ms == 0:
        return retry_config["RetryInterval0"]
    return min(current_ms * retry_config["RetryFactor"], retry_config["RetryIntervalMax"])


def _post_events(run_state, now_ms):
    """
    Post the queued events through runtime.journal.post; a journal failure is logged, never raised.

    Args:
        run_state (dict): the run state (its "events" list is emptied).
        now_ms (int): event time.

    Returns:
        None.

    Side effects: runtime.journal.post per event; logger line on a failure.  Tags written: none here.
    Errors: none raised.
    Design: Set B post-events page step 2 (one post function that applies the gate; callers never filter by level).
    """
    queued_events = run_state["events"]
    run_state["events"] = []
    for kind_name, code, text, area_name, position_index in queued_events:
        try:
            event = movulift.core.events.make_event(kind_name, code, text, area_name, position_index, now_ms)
            # The journal applies the log-level gate (WO_MVP_FIX2 item 2); the channel is named for channel events.
            movulift.runtime.journal.post(event, run_state["context"]["channel"])
        except movulift.io.log.boundary_errors() as error:
            movulift.io.log.log("error", "worker {0}: event {1} not posted: {2}".format(
                run_state["context"]["channel"], kind_name, movulift.io.log.describe_error(error)[1]))
