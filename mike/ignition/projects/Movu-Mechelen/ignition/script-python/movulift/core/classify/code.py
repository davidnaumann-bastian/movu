"""
movulift.core.classify: turn one finished HTTP call into a reply class, using the ordered table in movulift.core.codes.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.classify), section 5 (classification by the table only, never by body text);
Set B how-to/classify-replies-from-a-table.md steps 1, 2 and 4 (pin 6bf2802).
Used by: movulift.runtime.worker, and at startup (check_coverage) by movulift.runtime.lifecycle.
Tags read/written: none (pure logic).
"""

# Transport outcomes the worker can report. "none" means a reply with a status arrived (Set B classify step 2).
TRANSPORT_NONE = "none"
TRANSPORT_NO_RESPONSE = "no_response"
TRANSPORT_WATCHDOG = "watchdog"
TRANSPORT_EXCEPTION = "exception"
TRANSPORT_OUTCOMES = (TRANSPORT_NONE, TRANSPORT_NO_RESPONSE, TRANSPORT_WATCHDOG, TRANSPORT_EXCEPTION)

# Coverage check range: every status from -1 to 600 (Set B classify step 1).
COVERAGE_STATUS_FIRST = -1
COVERAGE_STATUS_LAST = 600

# Probe inputs for check_coverage: (status, transport, truncated, parse_failed, row name, class, retry, unknown).
# A deleted or reordered row that still matches something is caught here (Set B classify step 1: "fixed list of probes").
COVERAGE_PROBES = (
    (200, "none", False, False, "OK2XX", 1, 0, 0),
    (302, "none", False, False, "REDIR3XX", 7, 0, 0),
    (400, "none", False, False, "HTTP400", 3, 0, 0),
    (404, "none", False, False, "HTTP404", 4, 0, 0),
    (422, "none", False, False, "HTTP422", 2, 0, 0),
    (500, "none", False, False, "HTTP500", 5, 1, 0),
    (503, "none", False, False, "HTTP503", 5, 1, 0),
    (401, "none", False, False, "HTTP4XX", 3, 0, 1),
    (409, "none", False, False, "HTTP4XX", 3, 0, 1),
    (418, "none", False, False, "HTTP4XX", 3, 0, 1),
    (502, "none", False, False, "HTTP5XX", 5, 1, 1),
    (507, "none", False, False, "HTTP5XX", 5, 1, 1),
    (599, "none", False, False, "HTTP5XX", 5, 1, 1),
    (0, "none", False, False, "NORESULT", 6, 0, 0),
    (-1, "none", False, False, "STATNEG", 6, 0, 1),
    (150, "none", False, False, "STATOTHER", 6, 0, 1),
    (600, "none", False, False, "STATOTHER", 6, 0, 1),
    (0, "no_response", False, False, "NORESP_LIB", 8, 1, 0),
    (0, "watchdog", False, False, "NORESP_WD", 8, 1, 0),
    (0, "exception", False, False, "EXCEPTION", 6, 0, 1),
    (200, "none", False, True, "PARSE", 9, 0, 0),
    (200, "none", True, False, "TRUNC", 10, 0, 0),
)


def _status_in_range(status_code, status_low, status_high):
    """
    Tell whether a status lies in an inclusive range where None means unbounded on that side.

    Args:
        status_code (int): the HTTP status.
        status_low (int or None): lowest status that matches, None = no lower limit.
        status_high (int or None): highest status that matches, None = no upper limit.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B classify page, matcher sketch (_in).
    """
    if status_low is not None and status_code < status_low:
        return False
    if status_high is not None and status_code > status_high:
        return False
    return True


def _row_matches(row, status_code, transport_outcome, body_truncated, parse_failed):
    """
    Tell whether one table row matches the inputs of a finished call.

    Args:
        row (tuple): one entry of movulift.core.codes.CLASS_ROWS (read with the ROW_* index constants).
        status_code (int): HTTP status, 0 if none.
        transport_outcome (str): one of TRANSPORT_OUTCOMES.
        body_truncated (bool): the reply was longer than the cap.
        parse_failed (bool): the reply that had to be JSON was not.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B classify step 4 (match on kind and fields only, never on body text).
    """
    codes = movulift.core.codes
    kind = row[codes.ROW_KIND]
    if kind == "truncated":
        return bool(body_truncated)
    if kind == "parse":
        return bool(parse_failed)
    if kind == "transport":
        return transport_outcome == row[codes.ROW_TRANSPORT]
    # kind == "status": only when a reply arrived, so transport is "none"
    if transport_outcome != TRANSPORT_NONE:
        return False
    return _status_in_range(status_code, row[codes.ROW_STATUS_LOW], row[codes.ROW_STATUS_HIGH])


def _first_matching_row(rows, status_code, transport_outcome, body_truncated, parse_failed):
    """
    Walk rows in order and return the first that matches.

    Args:
        rows (sequence): table rows in priority order.
        status_code (int): HTTP status, 0 if none.
        transport_outcome (str): one of TRANSPORT_OUTCOMES.
        body_truncated (bool): reply longer than the cap.
        parse_failed (bool): reply not valid for its route.

    Returns:
        tuple or None: the first matching row, None if no row matches (a table defect).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B classify step 4 (first match wins).
    """
    for row in rows:
        if _row_matches(row, status_code, transport_outcome, body_truncated, parse_failed):
            return row
    return None


def _result_from_row(row):
    """
    Build the public result dict from a table row.

    Args:
        row (tuple): a matched CLASS_ROWS entry.

    Returns:
        dict with class_id, retry (bool), unknown (bool), code (int), row_name (str).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 2 (classify return shape).
    """
    codes = movulift.core.codes
    return {
        "class_id": row[codes.ROW_CLASS],
        "retry": row[codes.ROW_RETRY] == 1,
        "unknown": row[codes.ROW_UNKNOWN] == 1,
        "code": row[codes.ROW_CODE],
        "row_name": row[codes.ROW_NAME],
    }


def classify(status_code, transport_outcome, body_truncated, parse_failed):
    """
    Classify one finished call: first matching row of the table decides class, retry flag, unknown flag and code.

    Args:
        status_code (int): HTTP status; 0 when no reply arrived. Ignored for transport outcomes other than "none".
        transport_outcome (str): "none" (a reply arrived), "no_response", "watchdog" or "exception".
        body_truncated (bool): the reply was longer than the reply cap (class 10).
        parse_failed (bool): a 2xx reply that had to be JSON was not (class 9; the requester sets it for 2xx only).

    Returns:
        dict {class_id (int), retry (bool), unknown (bool), code (int), row_name (str)}.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError for an unknown transport_outcome, or if no row matches (a table defect that
    check_coverage reports at startup; never treated as success).
    Design: Set B classify steps 2 and 4; DS-IGN-03 section 5 (never classify by body text).
    """
    if transport_outcome not in TRANSPORT_OUTCOMES:
        raise ValueError("unknown transport outcome: " + str(transport_outcome))
    matched_row = _first_matching_row(
        movulift.core.codes.CLASS_ROWS, status_code, transport_outcome, body_truncated, parse_failed)
    if matched_row is None:
        raise ValueError("no classify row matches status {0} transport {1}".format(status_code, transport_outcome))
    return _result_from_row(matched_row)


def _coverage_inputs():
    """
    List every input combination the coverage check must cover.

    Args: none.

    Returns:
        list of (status_code, transport_outcome, body_truncated, parse_failed).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B classify step 1 (statuses -1..600 with transport none; each other transport; each flag).
    """
    inputs = []
    for status_code in range(COVERAGE_STATUS_FIRST, COVERAGE_STATUS_LAST + 1):
        inputs.append((status_code, TRANSPORT_NONE, False, False))
    for transport_outcome in TRANSPORT_OUTCOMES:
        if transport_outcome != TRANSPORT_NONE:
            inputs.append((0, transport_outcome, False, False))
    inputs.append((200, TRANSPORT_NONE, True, False))
    inputs.append((200, TRANSPORT_NONE, False, True))
    # Far outside the range: the unbounded rows must still catch these.
    inputs.append((-1000, TRANSPORT_NONE, False, False))
    inputs.append((100000, TRANSPORT_NONE, False, False))
    return inputs


def _check_row_shape(rows):
    """
    Check the static rules of the table: retry only on class 5 or 8, one code per row, unique names.

    Args:
        rows (sequence): table rows.

    Returns:
        list of str: problems (empty = fine).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B classify step 1 (every retry 1 row has class 5 or 8; unique names).
    """
    codes = movulift.core.codes
    problems = []
    seen_names = []
    for row in rows:
        name = row[codes.ROW_NAME]
        if name in seen_names:
            problems.append("duplicate row name " + name)
        seen_names.append(name)
        if row[codes.ROW_RETRY] == 1 and row[codes.ROW_CLASS] not in (5, 8):
            problems.append("row {0} retries but is class {1}".format(name, row[codes.ROW_CLASS]))
    return problems


def _check_probes(rows):
    """
    Run the fixed probe list against the table.

    Args:
        rows (sequence): table rows.

    Returns:
        list of str: one problem per probe that gives a different row, class, retry or unknown flag than expected.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B classify step 1 (probe inputs catch a deleted row that still matches something).
    """
    codes = movulift.core.codes
    problems = []
    for (status_code, transport_outcome, truncated, parse_failed,
         expected_name, expected_class, expected_retry, expected_unknown) in COVERAGE_PROBES:
        row = _first_matching_row(rows, status_code, transport_outcome, truncated, parse_failed)
        if row is None:
            problems.append("probe status {0} transport {1}: no row matches".format(status_code, transport_outcome))
        elif (row[codes.ROW_NAME] != expected_name or row[codes.ROW_CLASS] != expected_class
              or row[codes.ROW_RETRY] != expected_retry or row[codes.ROW_UNKNOWN] != expected_unknown):
            problems.append("probe status {0} transport {1}: expected {2} class {3}, got {4} class {5}".format(
                status_code, transport_outcome, expected_name, expected_class,
                row[codes.ROW_NAME], row[codes.ROW_CLASS]))
    return problems


def check_coverage(rows=None):
    """
    Prove the table covers every input with a first-match row, has no shadowed row, and gives the expected probe results.

    Args:
        rows (sequence or None): table to check; None = movulift.core.codes.CLASS_ROWS. A test passes a copy with
        a row removed (negative control).

    Returns:
        list of str: problems found; an empty list means the table is sound.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B classify step 1 and test T-20; HC-8. A failed check stops the channel and posts config.alarm
    (done by the caller, movulift.runtime.lifecycle).
    """
    codes = movulift.core.codes
    if rows is None:
        rows = codes.CLASS_ROWS
    problems = _check_row_shape(rows)
    used_row_names = []
    for (status_code, transport_outcome, truncated, parse_failed) in _coverage_inputs():
        row = _first_matching_row(rows, status_code, transport_outcome, truncated, parse_failed)
        if row is None:
            problems.append("no row matches status {0} transport {1} truncated {2} parse {3}".format(
                status_code, transport_outcome, truncated, parse_failed))
        else:
            used_row_names.append(row[codes.ROW_NAME])
    for row in rows:
        # A row that is never the first match is shadowed by an earlier row (a table defect).
        if row[codes.ROW_NAME] not in used_row_names:
            problems.append("row {0} is never the first match (shadowed)".format(row[codes.ROW_NAME]))
    problems.extend(_check_probes(rows))
    return problems
