"""
movulift.runtime.apply: apply the action list a core step function returned (writes, flush, submit, cancel, release,
event, alarm).

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 4 (action model), D13 (requests: one writer per member); Set B how-to/alarms-with-flood-control.md
step 2 (held alarm update, config.alarm post), how-to/post-events-and-keep-a-journal.md step 2 (one post function)
(pin 6bf2802).
Used by: movulift.runtime.control.
Tags read: Movu/Config/Area/<area>/Channel (once per call, only when a request action is present),
Movu/<area>/Alarms/<name>/* (for an alarm action).
Tags written: Movu/<area>/<relative_path> of every ("write", ...) action; Movu/<area>/Alarms/<name>/{Active, Code,
LastPostTime, Count}; request records through runtime.requests (requester members only).
"""

# Event kind posted when a held alarm is entered or re-posted (Set B alarms page "Post on entry": config.alarm).
ALARM_EVENT_KIND = "config.alarm"

# Request actions that need the area's channel.
REQUEST_ACTIONS = ("submit", "submit_next", "cancel", "release")


def apply_actions(area_name, actions, channel_name=None):
    """
    Apply core actions in order. Writes are grouped: one writeBlocking per group, a group ends at ("flush",) or at the
    end of the list (Set B write order: the data group before the MissionReady/Phase group).

    Args:
        area_name (str): area folder name ("Lift1"). For channel-level actions (role "health") the area may be "".
        actions (list of tuple): DS-IGN-03 section 4 tuples:
            ("write", relative_path, value)   relative to Movu/<area>/; "X[k]" is translated to the tag form
            ("flush",)
            ("submit", role, route_key, body_text, position_index)
            ("submit_next", role, route_key, body_text, position_index)   direct submit on the finished record (poll only,
                DS-IGN-03 D8/D13 amendment 2026-12-12; ARCHITECT-REVIEW: action name added to the section 4 action model)
            ("cancel", role)   ("release", role)
            ("event", kind_name, code, text, position_index[, severity_override])   the optional 6th element posts the
                event at another severity than the catalog's (None = catalog; WO_MVP_FIX2 item 3)
            ("alarm", alarm_name, "fail" | "ok", code)
        channel_name (str or None): the channel of the area; read from Movu/Config/Area/<area>/Channel when None.
            ARCHITECT-REVIEW: optional argument added so runtime.control can apply channel-level health actions.

    Returns:
        dict {"writes_failed" (int), "refused" (list of str: roles whose submit was refused or failed),
        "unknown" (list of str: action names not recognised)}.

    Side effects: tag writes, request record writes, events through runtime.journal, logger lines.
    Tags written: see module header.
    Errors: none raised for a failed write or refused submit (reported in the result and logged); an exception from a
    core function propagates to the caller's run guard.
    Design: DS-IGN-03 section 4.
    """
    summary = {"writes_failed": 0, "refused": [], "unknown": []}
    pending_writes = []
    context = {"area": area_name, "channel": channel_name}
    for action in actions:
        action_name = action[0]
        if action_name == "write":
            pending_writes.append((movulift.runtime.paths.area_path(area_name, action[1]), action[2]))
        elif action_name == "flush":
            summary["writes_failed"] += _write_group(pending_writes)
            pending_writes = []
        elif action_name in REQUEST_ACTIONS:
            _apply_request_action(context, action, summary)
        elif action_name == "event":
            post_event(area_name, action[1], action[2], action[3], action[4], action[5] if len(action) > 5 else None)
        elif action_name == "alarm":
            _apply_alarm(area_name, action[1], action[2], action[3])
        else:
            summary["unknown"].append(str(action_name))
            movulift.io.log.log("error", "apply {0}: unknown action {1}".format(area_name, action_name))
    summary["writes_failed"] += _write_group(pending_writes)
    return summary


def _write_group(pending_writes):
    """
    Write one group of area writes in one writeBlocking call.

    Args:
        pending_writes (list of (path, value)).

    Returns:
        int: number of writes that were not Good (io.tagio logs them).

    Side effects: one writeBlocking when the group is not empty.  Tags written: the group's paths.
    Errors: none raised.
    Design: DS-IGN-03 section 4 ("one writeBlocking per group").
    """
    if not pending_writes:
        return 0
    return len([ok for ok in movulift.io.tagio.write_values(pending_writes) if not ok])


def _channel_of(context):
    """
    The channel of the area in context, read once and cached in context.

    Args:
        context (dict): {"area", "channel"}.

    Returns:
        str or None: channel name, None when it cannot be read.

    Side effects: at most one readBlocking.  Tags written: none.
    Errors: none raised.
    Design: DS-IGN-03 section 3 (Movu/Config/Area/<area>/Channel).
    """
    if context["channel"]:
        return context["channel"]
    (value, is_good), = movulift.io.tagio.read_values([movulift.runtime.paths.config_area(context["area"], "Channel")])
    if is_good and value:
        context["channel"] = str(value)
    return context["channel"]


def _role_key(area_name, role):
    """
    Record name of an area role; the channel health role maps to the fixed health record.

    Args:
        area_name (str): area name.
        role (str): request role ("pickup", ..., or "health").

    Returns:
        str.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 3 (Requests/<area>_<role>, Channel_health) and D9 (health is channel-level).
    """
    if role == "health":
        return movulift.runtime.paths.HEALTH_RECORD_NAME
    return movulift.runtime.paths.record_name(area_name, role)


def _apply_request_action(context, action, summary):
    """
    Apply one submit, cancel or release action through runtime.requests.

    Args:
        context (dict): {"area", "channel"}.
        action (tuple): the action.
        summary (dict): apply summary; "refused" gets the role on a refused or failed request write.

    Returns:
        None.

    Side effects: request record writes; logger lines.  Tags written: requester members of the record.
    Errors: raises KeyError for an unknown route key (programming error).
    Design: DS-IGN-03 section 4; priority and method from core.routes.ROUTES; "submit_next" = D8/D13 amendment 2026-12-12.
    """
    action_name, role = action[0], action[1]
    channel_name = _channel_of(context)
    if channel_name is None:
        summary["refused"].append(role)
        movulift.io.log.log("error", "apply {0}: no channel configured, {1} {2} dropped".format(
            context["area"], action_name, role))
        return
    role_key = _role_key(context["area"], role)
    requests = movulift.runtime.requests
    if action_name in ("submit", "submit_next"):
        route_entry = movulift.core.routes.ROUTES[action[2]]
        submit_function = requests.submit if action_name == "submit" else requests.submit_next
        accepted = submit_function(channel_name, role_key, route_entry["method"], action[2], action[3],
                                   route_entry["priority"], context["area"], action[4])
    elif action_name == "cancel":
        accepted = requests.cancel(channel_name, role_key)
    else:
        accepted = requests.release(channel_name, role_key)
    if not accepted:
        summary["refused"].append(role)


def post_event(area_name, kind_name, code, text, position_index, severity_override=None):
    """
    Build one event and hand it to runtime.journal.post; failures are logged, never raised.

    Args:
        area_name (str): area name ("" for a channel event).
        kind_name (str): catalog name.
        code (int): event code.
        text (str): event text.
        position_index (int or None): slot, None or -1 for none.
        severity_override (int or None): 1..4 to post at another severity than the catalog's; None = catalog severity.

    Returns:
        None.

    Side effects: runtime.journal.post; logger line on a failure.  Tags written: none here.
    Errors: none raised.
    Design: Set B post-events page step 2 (one post function; callers never filter by level).
    ARCHITECT-REVIEW: public helper added beyond DS-IGN-03 section 2 (shared by apply and alarm handling).
    """
    try:
        event = movulift.core.events.make_event(kind_name, code, text, area_name, position_index,
                                                movulift.io.clock.now_ms(), severity_override)
        movulift.runtime.journal.post(event)
    except movulift.io.log.boundary_errors() as error:
        movulift.io.log.log("error", "apply {0}: event {1} not posted: {2}".format(
            area_name, kind_name, movulift.io.log.describe_error(error)[1]))


def _apply_alarm(area_name, alarm_name, verdict, code):
    """
    Update one held alarm (flood rule) and post config.alarm when the rule says so.

    Args:
        area_name (str): area name.
        alarm_name (str): "HbBuild", "HbReply422" or "HealthBuild".
        verdict (str): "fail" or "ok".
        code (int): failure code (ignored for "ok").

    Returns:
        None.

    Side effects: one readBlocking, at most one writeBlocking, an event on a post.
    Tags written: Movu/<area>/Alarms/<alarm_name>/{Active, Code, LastPostTime, Count}.
    Errors: none raised for a failed read: unreadable members start from a clear hold (core.alarms.new_held_alarm).
    Design: Set B alarms page step 2 (post on entry, hold, re-post at most every 60 s, count every failure, clear on
    success); core.alarms.on_failure / on_success. LastPostTime is epoch ms (int).
    """
    paths = movulift.runtime.paths
    member_names = paths.HELD_ALARM_MEMBERS
    results = movulift.io.tagio.read_values([paths.alarm(area_name, alarm_name, member) for member in member_names])
    held = movulift.core.alarms.new_held_alarm()
    for member, (value, is_good) in zip(member_names, results):
        if is_good and value is not None:
            held[member] = value
    if verdict == "fail":
        new_held, post_now = movulift.core.alarms.on_failure(held, code, movulift.io.clock.now_ms())
    else:
        new_held, post_now = movulift.core.alarms.on_success(held)[0], False
    changed_pairs = [(paths.alarm(area_name, alarm_name, member), new_held[member])
                     for member in member_names if new_held[member] != held[member]]
    movulift.io.tagio.write_values(changed_pairs)
    if post_now:
        post_event(area_name, ALARM_EVENT_KIND, code, alarm_name, None)
