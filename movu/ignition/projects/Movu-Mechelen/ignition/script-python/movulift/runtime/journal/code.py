"""
movulift.runtime.journal: bounded in-memory event queue, drained into the Movu logger and the per-area Events/Journal dataset.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (runtime.journal: post, drain), section 3 (Movu/<area>/Events/Journal dataset 200 rows, Events/Dropped),
        D4 (the queue lives in getGlobals); Set B how-to/post-events-and-keep-a-journal.md (bounded ring, logger line per event).
Used by: any module that posts an event (runtime.apply, runtime.worker, runtime.lifecycle) -> post; runtime.control -> drain.
Tags written (one writer: this module): Movu/<area>/Events/Journal, Movu/<area>/Events/Dropped.

An event is the dict made by movulift.core.events.make_event (keys kind_id, kind_name, severity, code, text, time_ms, area_name,
position_index). post() applies the log-level gate (core.events.passes_level; WO_MVP_FIX2 item 2, bench T-46 FAIL): the effective
level is the area's LogLevel, else the LogLevel of the channel (the area's channel, or the channel the poster names), else the
Site LogLevel; an event below it is not queued (no logger line, no journal row) and counts in the area's Dropped. Error always
passes. The levels come from the last valid configuration (set_levels, called by runtime.control every tick); before the first
call every event is gated at the default level 3.
Events with no area go to the logger only (DS-IGN-03 section 3 has no channel-level journal tag).
"""

# Most events held between two drains; a post beyond this is counted as dropped, never blocks (CODING_STANDARD section 5, bounded).
MAX_QUEUED_EVENTS = 500

# Most events written out per drain call, so one tick never spends long on logging.
DRAIN_BATCH_SIZE = 50

# Rows kept in the Events/Journal dataset of one area (DS-IGN-03 section 3).
JOURNAL_ROWS = 200

JOURNAL_COLUMNS = ["Time", "Kind", "Name", "Severity", "Code", "Text", "PositionIdx"]

STORE_NAME = "journal"


def _store():
    """
    Return the journal's shared store with its three parts present.

    Args: none.
    Returns:
        dict with "queue" (list of events), "dropped" (area name -> count), "rows" (area name -> list of dataset rows) and
        "levels" (set_levels: "site", "channels", "areas", "area_channels"; empty until the first call).

    Side effects: creates the parts on first use.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D4 (survives library reloads because it lives in getGlobals).
    """
    store = movulift.io.tagio.shared_store(movulift.runtime.paths.global_store_key(STORE_NAME))
    for part_name, empty_value in (("queue", []), ("dropped", {}), ("rows", {}), ("levels", {})):
        if part_name not in store:
            store[part_name] = empty_value
    return store


def _plain_level(value):
    """
    Turn a LogLevel read from a tag into a plain int (a Jython long or a float with an integer value); other values stay.

    Args:
        value: the configured value (None when not set).
    Returns:
        int, None, or the value unchanged when it is not a whole number (passes_level then reads it as 3).

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: core.events.passes_level accepts only int; tag reads may give long (CODING_STANDARD section 4, integers).
    """
    is_number = isinstance(value, (int, float)) or type(value).__name__ == "long"
    if value is None or isinstance(value, bool) or not is_number:
        return value
    try:
        if int(value) == value:
            return int(value)
    except (TypeError, ValueError, OverflowError):
        pass
    return value


def set_levels(config):
    """
    Keep the log levels of a valid configuration for the gate in post().

    Args:
        config (dict): merged configuration (core.config shape): Site.LogLevel, Channel[ch].LogLevel, Area[a].LogLevel and
            Area[a].Channel. A missing or None value is kept as None (the next level down then applies).
    Returns:
        None.

    Side effects: replaces store["levels"].  Tags written: none.
    Errors: none.
    Design: Set B post-events page step 2 (one gate, the ring's level) [DS-03:159-161]; WO_MVP_FIX2 item 2 (area, else channel,
        else Site).
    """
    areas = config.get("Area") or {}
    channels = config.get("Channel") or {}
    _store()["levels"] = {
        "site": _plain_level((config.get("Site") or {}).get("LogLevel")),
        "channels": dict((name, _plain_level((section or {}).get("LogLevel"))) for name, section in channels.items()),
        "areas": dict((name, _plain_level((section or {}).get("LogLevel"))) for name, section in areas.items()),
        "area_channels": dict((name, (section or {}).get("Channel")) for name, section in areas.items()),
    }


def effective_level(area_name, channel_name=None):
    """
    The log level that gates an event of this area (or channel): area LogLevel, else channel LogLevel, else Site LogLevel.

    Args:
        area_name (str): area of the event ("" or None for a channel event).
        channel_name (str or None): the poster's channel, used when the area has no channel of its own (channel events).
    Returns:
        int or None: the first level that is set (not None); None when none is known (core.events.passes_level then reads
        it as 3). A set but out-of-range value is returned as it is: passes_level reads it as 3 (T-46), it does not fall
        through to the next level.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: WO_MVP_FIX2 item 2; Set B post-events page step 2 (a level outside 1..4 is read as 3).
    """
    levels = _store()["levels"]
    area_level = (levels.get("areas") or {}).get(area_name) if area_name else None
    if area_level is not None:
        return area_level
    area_channel = (levels.get("area_channels") or {}).get(area_name) if area_name else None
    channel_level = (levels.get("channels") or {}).get(area_channel or channel_name)
    if channel_level is not None:
        return channel_level
    return levels.get("site")


def post(event, channel_name=None):
    """
    Gate one event by the log level, then put it in the queue; a suppressed event, or one that finds the queue full, is
    counted as dropped instead.

    Args:
        event (dict): record from core.events.make_event.
        channel_name (str or None): the poster's channel (the worker passes it), for channel events with no area.
    Returns:
        bool: True when queued, False when suppressed by the level or dropped because the queue is full.

    Side effects: changes the shared store.  Tags written: none (drain writes them).
    Errors: none raised (the event was checked against the catalog by core.events.make_event).
    Design: Set B post-events page step 2: "journaled when its severity level is at or below the ring's log level; otherwise the
        ring's Dropped counter grows by 1 and nothing else happens" [DS-03:159-160]; Error is never suppressed
        [DR-2026-11-29:13]; DS-IGN-03 section 3 (Events/Dropped also counts what the bounded queue could not hold). T-46.
    """
    store = _store()
    area_name = event.get("area_name", "")
    level = effective_level(area_name, channel_name)
    # Gate on the event's own severity (catalog severity, or the poster's override, WO_MVP_FIX2 item 3).
    if not movulift.core.events.passes_severity(event["severity"], level) or len(store["queue"]) >= MAX_QUEUED_EVENTS:
        store["dropped"][area_name] = store["dropped"].get(area_name, 0) + 1
        return False
    store["queue"].append(event)
    return True


def _take_batch(store):
    """
    Remove and return up to DRAIN_BATCH_SIZE events from the front of the queue.

    Args:
        store (dict): the journal store.
    Returns:
        list of events, oldest first.

    Side effects: shortens store["queue"].  Tags written: none.
    Errors: none.
    Design: bounded work per tick (CODING_STANDARD section 5).
    """
    batch = []
    while len(batch) < DRAIN_BATCH_SIZE and store["queue"]:
        try:
            batch.append(store["queue"].pop(0))
        except IndexError:
            break  # another thread emptied the queue between the test and the pop
    return batch


def _row_for(event):
    """
    Turn an event into one journal dataset row (see JOURNAL_COLUMNS).

    Args:
        event (dict): record from core.events.make_event.
    Returns:
        list.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B tag-and-data-model.md Movu_Event members Kind, Name, Severity, Code, Text, Time, PositionIdx.
    """
    return [event["time_ms"], event["kind_id"], event["kind_name"], event["severity"], event["code"], event["text"],
            event["position_index"]]


def _log_event(event):
    """
    Write one event to the Movu logger at the level its severity names.

    Args:
        event (dict): record from core.events.make_event.
    Returns:
        None.

    Side effects: one logger line through movulift.io.log.  Tags written: none.
    Errors: none.
    Design: Set B post-events page step 3 (one logger line per event); core.events.SEVERITY_NAMES maps 1..4 to level names.
    """
    level_name = movulift.core.events.SEVERITY_NAMES.get(event["severity"], "info")
    movulift.io.log.log(level_name, movulift.core.events.format_line(event))


def _write_area_journals(store, changed_areas):
    """
    Write the dataset and the Dropped counter of every area whose journal changed, in one write call.

    Args:
        store (dict): the journal store.
        changed_areas (list of str): area names with new rows or a new Dropped count.
    Returns:
        None.

    Side effects: one write through movulift.io.tagio.  Tags written: Movu/<area>/Events/Journal, Movu/<area>/Events/Dropped.
    Errors: none raised (a failed write is logged and the rows stay in the store for the next change).
    Design: DS-IGN-03 section 3.
    """
    pairs = []
    for area_name in changed_areas:
        paths = movulift.runtime.paths
        pairs.append((paths.journal(area_name), movulift.io.tagio.make_dataset(JOURNAL_COLUMNS, store["rows"].get(area_name, []))))
        pairs.append((paths.events_dropped(area_name), store["dropped"].get(area_name, 0)))
    results = movulift.io.tagio.write_values(pairs)
    if not all(results):
        movulift.io.log.log("warn", "journal write failed for {0} of {1} tags".format(results.count(False), len(results)))


def drain():
    """
    Write queued events to the logger and the area journals (at most DRAIN_BATCH_SIZE per call).

    Args: none.
    Returns:
        int: number of events written out.

    Side effects: logger lines; one tag write when any area changed.  Tags written: Movu/<area>/Events/Journal and /Dropped.
    Errors: none raised.
    Design: DS-IGN-03 section 2 (runtime.journal.drain); Set B post-events page (bounded ring plus logger).
    """
    store = _store()
    batch = _take_batch(store)
    changed_areas = []
    for event in batch:
        _log_event(event)
        area_name = event.get("area_name", "")
        if area_name:
            rows = store["rows"].setdefault(area_name, [])
            rows.append(_row_for(event))
            del rows[:-JOURNAL_ROWS]  # keep only the newest JOURNAL_ROWS rows
            if area_name not in changed_areas:
                changed_areas.append(area_name)
    # A drop since the last write also needs its counter written, even when no new row arrived for that area.
    written = store.setdefault("dropped_written", {})
    for area_name, count in sorted(store["dropped"].items()):
        if area_name and written.get(area_name) != count and area_name not in changed_areas:
            changed_areas.append(area_name)
    if changed_areas:
        _write_area_journals(store, changed_areas)
        for area_name in changed_areas:
            written[area_name] = store["dropped"].get(area_name, 0)
    return len(batch)
