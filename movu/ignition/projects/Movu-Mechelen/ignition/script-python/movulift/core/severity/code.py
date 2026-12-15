"""
movulift.core.severity: channel severity from the request records, CommOK, and the event for a change of severity.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.severity) and section 5 (CommOK = severity below 2); Set B reference/tag-and-data-model.md
"Channel severity rule" rules 2, 5 and 7 (lines 218-227) (pin 6bf2802).
Used by: movulift.runtime.worker, movulift.runtime.control.
Tags read/written: none (pure logic).
"""

# Severity values written to Movu_ChannelState.Severity (Set B tag-and-data-model.md rule 5).
SEVERITY_OK = 0
SEVERITY_WARNING = 1
SEVERITY_FAILING = 2


def channel_severity(records):
    """
    Compute the channel severity from the request records of one channel.

    Args:
        records (list of dict): each dict may hold "Failing" and "Warning" (truthy = set). Missing keys count as clear.
        A heartbeat failure sets only "Warning" (the worker decides that when it marks the record).

    Returns:
        int: 2 if any record is Failing, else 1 if any record has Warning, else 0.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B tag-and-data-model.md channel severity rule 5; rule 2 (heartbeat is Warning only).
    """
    any_warning = False
    for record in records:
        if record.get("Failing"):
            return SEVERITY_FAILING
        if record.get("Warning"):
            any_warning = True
    if any_warning:
        return SEVERITY_WARNING
    return SEVERITY_OK


def comm_ok(severity):
    """
    Tell whether the link counts as healthy for the machine.

    Args:
        severity (int): channel severity 0, 1 or 2.

    Returns:
        bool: True when severity is below 2 (only Failing drops CommOK; 400/404/3xx/422 never do).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 5 (CommOK = channel severity < 2).
    """
    return severity < SEVERITY_FAILING


def transition_event(previous, current):
    """
    Name the event to post when the channel severity changes (once per transition).

    Args:
        previous (int): the last posted severity (SevPosted).
        current (int): the newly computed severity.

    Returns:
        str or None: "comm.error" when current is 2 and rose, "comm.warning" when current is 1 and rose,
        "comm.cleared" when current fell, None when unchanged.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B tag-and-data-model.md rule 7: a rise posts comm.error (to 2) or comm.warning (to 1); a fall posts
    comm.cleared once (its Code = the new severity, set by the caller).
    """
    if current > previous:
        if current >= SEVERITY_FAILING:
            return "comm.error"
        return "comm.warning"
    if current < previous:
        return "comm.cleared"
    return None
