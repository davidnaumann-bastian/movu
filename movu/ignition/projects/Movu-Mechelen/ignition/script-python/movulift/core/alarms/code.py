"""
movulift.core.alarms: the held-alarm rule (post on entry, hold, re-post at most every 60 s, clear on success).

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.alarms); Set B how-to/alarms-with-flood-control.md "The rule" and step 2 (lines 44-95),
sketch on_failure/on_success; Set A DR-2026-11-29:13 (pin 6bf2802).
Used by: movulift.core.status (via the runtime), movulift.runtime.apply.
Tags read/written: none (pure logic; the caller keeps the Movu_HeldAlarm tags Active, Code, LastPostTime, Count).
"""

# Source: Set B alarms page "The rule": a failure while held posts again only after 60 s.
REPOST_INTERVAL_MS = 60000

# Class id of an HTTP 422 reply (Set A errors.md class table).
CLASS_UNPROCESSABLE = 2


def new_held_alarm():
    """
    Make an empty (clear) hold record.

    Args: none.

    Returns:
        dict {Active: False, Code: 0, LastPostTime: 0, Count: 0}.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B alarms page step 1 (Movu_HeldAlarm members).
    """
    return {"Active": False, "Code": 0, "LastPostTime": 0, "Count": 0}


def on_failure(held, code, now_ms):
    """
    Record one failure of a held-alarm cause and say whether to post config.alarm now.

    Args:
        held (dict): hold record with Active (bool), Code (int), LastPostTime (epoch ms), Count (int).
        code (int): the code of this failure (a build error code, or the HTTP status 422).
        now_ms (int): wall clock, epoch ms.

    Returns:
        tuple (held, post_now): a NEW hold record (the input is not changed) and True when config.alarm must be
        posted: when the alarm was clear, when the code differs from the held code, or when 60000 ms or more have
        passed since the last post. Count always grows by 1 (every failure counts, posted or not).

    Side effects: none.  Tags written: none.
    Errors: raises KeyError if held lacks a key.
    Design: Set B alarms page step 2; the re-post is evaluated at a failure, never on a free-running timer.
    """
    new_held = dict(held)
    new_held["Count"] = held["Count"] + 1
    post_now = (not held["Active"]
                or code != held["Code"]
                or now_ms - held["LastPostTime"] >= REPOST_INTERVAL_MS)
    if post_now:
        new_held["Active"] = True
        new_held["Code"] = code
        new_held["LastPostTime"] = now_ms
    return (new_held, post_now)


def on_success(held):
    """
    Clear a hold after the clearing outcome.

    Args:
        held (dict): hold record as for on_failure.

    Returns:
        tuple (held, cleared): a NEW record with Active False and Code 0 (Count and LastPostTime kept), and True
        when the alarm was active before (so the caller may log the clear).

    Side effects: none.  Tags written: none.
    Errors: raises KeyError if held lacks a key.
    Design: Set B alarms page step 2 ("On the clearing outcome: Active false and Code 0").
    """
    new_held = dict(held)
    cleared = bool(held["Active"])
    new_held["Active"] = False
    new_held["Code"] = 0
    return (new_held, cleared)


def outcome_clears_reply_422_hold(class_id):
    """
    Tell whether a finished call clears the heartbeat-422 hold.

    Args:
        class_id (int): class of the call that ended (1..12).

    Returns:
        bool: False for class 2 (still a 422), and for classes 5 and 8 (a 5xx or no reply is a call that did not
        complete; the request stays in backoff and the hold stays). True for every other class.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B alarms page "If it goes wrong" last row (user ruling 2026-12-11: a 5xx does not clear a 422 hold).
    ARCHITECT-REVIEW: public helper added beyond DS-IGN-03 section 2 so the rule has one tested home; the status
    module may call it or ignore it.
    """
    if class_id == CLASS_UNPROCESSABLE:
        return False
    return class_id not in (5, 8)
