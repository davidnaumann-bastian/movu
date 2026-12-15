"""
movulift.core.events: build event records, apply the log-level gate, and format a log line.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.events); Set B how-to/post-events-and-keep-a-journal.md steps 1-3 (lines 73-92);
Set A DS-03:159-161 (log level gate) (pin 6bf2802).
Used by: movulift.runtime.apply, movulift.runtime.journal, movulift.runtime.worker.
Tags read/written: none (pure logic; the journal module writes the records).
"""

# Source: Set B post-events page step 2: a level outside 1..4 is read as 3 [DS-03:161].
LEVEL_ERROR = 1
LEVEL_TRACE = 4
DEFAULT_LEVEL = 3

# Source: CODING_STANDARD section 5: log lines never carry more than 200 characters of free text.
LOG_TEXT_LIMIT = 200

# Position index meaning "no position" (Set B post-events page, member table: -1 for none).
NO_POSITION = -1

# Severity number -> logger method name (Set B post-events page step 3).
SEVERITY_NAMES = {1: "error", 2: "warn", 3: "info", 4: "trace"}


def _kind_entry(kind_name):
    """
    Look up one event kind in the catalog table.

    Args:
        kind_name (str): catalog name such as "checkpoint.ok".

    Returns:
        tuple (kind_id, severity, meaning).

    Side effects: none.  Tags written: none.
    Errors: raises ValueError if the name is not in the catalog (a kind not in the catalog is reported, never invented).
    Design: Set B post-events page step 1 (kinds by name only, never by number).
    """
    table = movulift.core.codes.EVENT_KINDS
    if kind_name not in table:
        raise ValueError("unknown event kind: " + str(kind_name))
    return table[kind_name]


def make_event(kind_name, code, text, area_name, position_index, now_ms, severity_override=None):
    """
    Build one event record from a catalog kind.

    Args:
        kind_name (str): catalog name, e.g. "request.failed".
        code (int): the code, meaning depends on the kind.
        text (str): free text, may be empty; capped to 200 characters (marked with "...") when longer.
        area_name (str or None): area folder name; None or "" for a channel event.
        position_index (int or None): 0-based position slot; None for none (stored as -1).
        now_ms (int): wall clock, epoch ms (the caller reads the clock).
        severity_override (int or None): 1..4 to post this one event at another severity than the catalog's (None = the
            catalog severity). WO_MVP_FIX2 item 3: error.entered after a validation failure below the limit is a Warning
            in the PLC build (MovuLift sequences.json step 85/65).

    Returns:
        dict with keys kind_id, kind_name, severity, code, text, time_ms, area_name, position_index.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError for a kind not in the catalog, or a severity_override that is not an int 1..4.
    Design: Set B post-events page member table (Kind, Name, Severity, Code, Text, Time, Area, Position).
    """
    kind_id, severity, _meaning = _kind_entry(kind_name)
    if severity_override is not None:
        if severity_override not in SEVERITY_NAMES or isinstance(severity_override, bool):
            raise ValueError("severity_override must be 1..4: " + str(severity_override))
        severity = severity_override
    return {
        "kind_id": kind_id,
        "kind_name": kind_name,
        "severity": severity,
        "code": code,
        "text": movulift.core.jtext.cap_text(text if text is not None else "", LOG_TEXT_LIMIT),
        "time_ms": now_ms,
        "area_name": area_name if area_name else "",
        "position_index": NO_POSITION if position_index is None else position_index,
    }


def passes_level(kind_name, log_level):
    """
    Apply the log-level gate: is this kind journaled at this level?

    Args:
        kind_name (str): catalog name.
        log_level (int): 1 Error, 2 Warning, 3 Info, 4 Trace. Outside 1..4 (or not a number) is read as 3.

    Returns:
        bool: True when the kind's severity number is at or below the level. Error (1) always passes.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError for a kind not in the catalog.
    Design: Set B post-events page step 2 [DS-03:159-161]; T-46.
    """
    _kind_id, severity, _meaning = _kind_entry(kind_name)
    return passes_severity(severity, log_level)


def passes_severity(severity, log_level):
    """
    Apply the log-level gate to a severity number (the event's own, which may differ from its catalog severity).

    Args:
        severity (int): 1 Error, 2 Warning, 3 Info, 4 Trace.
        log_level (int): as for passes_level; outside 1..4 (or not a number) is read as 3.

    Returns:
        bool: True when severity is at or below the level. Error (1) always passes.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B post-events page step 2 [DS-03:159-161]; T-46; WO_MVP_FIX2 item 3 (runtime.journal gates on the event's
        severity, so an overridden severity is gated as what it is posted as).
    """
    if severity == LEVEL_ERROR:
        return True
    effective_level = log_level
    if not isinstance(effective_level, int) or isinstance(effective_level, bool) or not (1 <= effective_level <= 4):
        effective_level = DEFAULT_LEVEL
    return severity <= effective_level


def format_line(event):
    """
    Format one event as a single log line.

    Args:
        event (dict): a record from make_event.

    Returns:
        str: "kind_name code=<n> area=<name> pos=<n> text" (text omitted when empty; text already capped).

    Side effects: none.  Tags written: none.
    Errors: raises KeyError if event lacks a make_event key.
    Design: Set B post-events page step 3 (the line holds kind name, code, area, position and text).
    """
    line = "{0} code={1} area={2} pos={3}".format(
        event["kind_name"], event["code"], event["area_name"] or "-", event["position_index"])
    if event["text"]:
        line = line + " " + event["text"]
    return line
