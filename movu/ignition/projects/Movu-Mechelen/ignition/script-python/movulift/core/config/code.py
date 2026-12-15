"""
movulift.core.config: defaults and validation of the Movu configuration (site, channels, areas, positions).

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 3 (tag table) and D7 (config fails closed); Set B reference/configuration-resources.md
        (start-up validation, :106) and how-to/manage-configuration.md; Set A reference/configuration.md (keys, ranges);
        Set A reference/positions.md (name grammar 12/18/21 characters).
Used by: movulift.runtime.lifecycle (start-up check), movulift.runtime.control (config snapshot).
Tags read/written: none (pure logic). The runtime reads the Movu/Config tags into the dict shape described below.

Shape of a config dict (what runtime.control builds from the Movu/Config tags):
    {"Site":    {Name, IntegrationHeartbeatMs, LogLevel},
     "Channel": {channel_name: {Enabled, Scheme, Host, Port, ConnectTimeoutMs, ReadTimeoutMs, CallWatchdogMs, HttpVersion,
                                RetryInterval0, RetryFactor, RetryIntervalMax, HealthInterval, UserAgent, LogLevel}},
     "Area":    {area_name: {Enabled, Kind, Channel, LiftId, GrantPollInterval, HeartbeatInterval, MoveTimeout, LoadTimeout,
                             ValidationFailLimit, ValidationRetryTime, PollOccupiedMs, PollEmptyMs, PositionCount, LogLevel,
                             "Pos": {slot_index (int): {Name, Level, Enabled, HasZone, StaleOnRestart, StaleOnCommLoss,
                                                        StaleOnHeartbeatLoss, StaleOnEmptyReply, EmptyReplyTimeMs}}}}}
"""
import re

# Reserved names: they are tag folders directly under Movu/ (DS-IGN-03 section 3, "Reserved names").
RESERVED_AREA_NAMES = ("config", "run", "channel")

# Set A configuration.md: connection name is 3-8 letters or digits; area name is letters or digits.
CHANNEL_NAME_PATTERN = r"^[A-Za-z0-9]{3,8}$"
AREA_NAME_PATTERN = r"^[A-Za-z][A-Za-z0-9]*$"

# Set A configuration.md: host is lowercase letters, digits, "." and "-".
HOST_PATTERN = r"^[a-z0-9.\-]+$"

# Set A positions.md section 1: segments of 3 upper-case alphanumerics, no separators.
LIFT_ID_LENGTH = 12
POSITION_NAME_LENGTHS = {"LPD": 18, "SPD": 18, "LOC": 21}
LIFT_KIND_CODE = "LFT"
NAME_CHARACTERS_PATTERN = r"^[A-Z0-9]+$"

# Set A configuration.md: a lift has up to 20 positions, non-lift up to 32.
MAX_LIFT_POSITIONS = 20
MAX_NONLIFT_POSITIONS = 32

# Defaults per DS-IGN-03 section 3. Entries the design leaves open are marked ARCHITECT-REVIEW.
CONFIG_DEFAULTS = {
    "Site": {
        "Name": "",
        "IntegrationHeartbeatMs": 1000,
        "LogLevel": 3,
    },
    "Channel": {
        # ARCHITECT-REVIEW: DS-IGN-03 gives no default for Enabled; true, so a configured channel runs.
        "Enabled": True,
        "Scheme": "http",
        # Host has no usable default: empty fails validation, so an unconfigured site never starts (D7, fail closed).
        "Host": "",
        # Port 10900 is the Set A bench value (configuration-resources.md :48); the site must set its own.
        "Port": 10900,
        "ConnectTimeoutMs": 3000,
        "ReadTimeoutMs": 10000,
        "CallWatchdogMs": 15000,
        "HttpVersion": "HTTP_1_1",
        "RetryInterval0": 1000,
        "RetryFactor": 2,
        "RetryIntervalMax": 30000,
        "HealthInterval": 2000,
        "UserAgent": "MovuLift-Ignition",
        "LogLevel": 3,
        # Bench-only mock lever (WO_MVP_FIX2 item 4; Set B HC-29: forced statuses only from a test hook, never outside test
        # configuration). "" = off. When set, requests of the routes in TestMockRoutes (comma list of route keys) carry the
        # header X-Mock-Status: <TestMockStatus>. Refused unless Site Name starts with "bench" (_check_test_levers).
        "TestMockStatus": "",
        "TestMockRoutes": "",
    },
    "Area": {
        "Enabled": True,  # ARCHITECT-REVIEW: no default in DS-IGN-03.
        "Kind": "lift",
        "Channel": "Main",  # Set A configuration.md: area default channel.
        "LiftId": "",  # full 12-character lift identifier (D11); required for kind lift
        "GrantPollInterval": 1000,
        "HeartbeatInterval": 500,
        "MoveTimeout": 10000,
        "LoadTimeout": 10000,
        "ValidationFailLimit": 3,
        "ValidationRetryTime": 5000,
        "PollOccupiedMs": 1000,
        "PollEmptyMs": 5000,
        "PositionCount": 0,
        "LogLevel": 3,
    },
    "Pos": {
        "Name": "",
        "Level": 0,
        "Enabled": True,
        "HasZone": False,  # ARCHITECT-REVIEW: no default in DS-IGN-03; false = no conveyor zone attached.
        "StaleOnRestart": True,
        "StaleOnCommLoss": True,
        "StaleOnHeartbeatLoss": True,
        "StaleOnEmptyReply": True,
        "EmptyReplyTimeMs": 10000,
        # DS-IGN-03 section 3 amendment 2026-12-12 (Architect message): 0 = not set.
        "Side": 0,
        "DefaultDirection": 0,
        "DirChangeAllowed": False,
        "Role": "",
    },
}

# Integer ranges (low, high). ARCHITECT-REVIEW: DS-IGN-03 gives defaults but no ranges; these follow Set A where it states
# one (log level 1..4, positions 0..20/32) and are otherwise sanity bounds that the 100 ms timers can honour.
SITE_INTEGER_RANGES = {
    "IntegrationHeartbeatMs": (100, 60000),
    "LogLevel": (1, 4),
}
CHANNEL_INTEGER_RANGES = {
    "Port": (1, 65535),
    "ConnectTimeoutMs": (100, 60000),
    "ReadTimeoutMs": (100, 120000),
    "CallWatchdogMs": (1000, 300000),
    "RetryInterval0": (100, 600000),
    "RetryFactor": (1, 10),
    "RetryIntervalMax": (100, 3600000),
    "HealthInterval": (100, 600000),
    "LogLevel": (1, 4),
}
AREA_INTEGER_RANGES = {
    "GrantPollInterval": (100, 600000),
    "HeartbeatInterval": (100, 600000),
    "MoveTimeout": (100, 3600000),
    "LoadTimeout": (100, 3600000),
    "ValidationFailLimit": (1, 100),
    "ValidationRetryTime": (0, 600000),
    "PollOccupiedMs": (100, 600000),
    "PollEmptyMs": (100, 600000),
    "PositionCount": (0, MAX_NONLIFT_POSITIONS),
    "LogLevel": (1, 4),
}
POS_INTEGER_RANGES = {
    "Level": (0, 999),
    "EmptyReplyTimeMs": (100, 3600000),
    "Side": (0, 2),  # 1 or 2; 0 = not set
    "DefaultDirection": (0, 2),  # 1 Inbound, 2 Outbound; 0 = not set
}
CHANNEL_TEXT_CHOICES = {
    "Scheme": ("http", "https"),
    "HttpVersion": ("HTTP_1_1", "HTTP_2"),
}
AREA_KINDS = ("lift", "nonlift")
CHANNEL_BOOLEANS = ("Enabled",)
AREA_BOOLEANS = ("Enabled",)
POS_BOOLEANS = ("Enabled", "HasZone", "StaleOnRestart", "StaleOnCommLoss", "StaleOnHeartbeatLoss", "StaleOnEmptyReply", "DirChangeAllowed")
USER_AGENT_MAX_LENGTH = 40  # Set A configuration.md: printable ASCII, at most 40

# Bench-only mock lever (WO_MVP_FIX2 item 4, HC-29). A status is three digits 100..599 (an HTTP status the mock may force;
# digits only, so the header value cannot carry anything else). The lever is accepted only on a site whose Name starts
# with this prefix (fail closed: case-sensitive).
TEST_MOCK_STATUS_PATTERN = r"^[1-5][0-9][0-9]$"
TEST_SITE_NAME_PREFIX = "bench"


def _is_text(value):
    """
    Tell whether value is text (str on CPython, str or unicode on Jython 2.7).

    Args:
        value (any): anything.
    Returns:
        bool.
    Side effects: none.  Tags written: none.
    Errors: none.
    Design: CODING_STANDARD section 4 (text from outside is unicode in Jython).
    """
    return type(value).__name__ in ("str", "unicode")


def _is_integer(value):
    """
    Tell whether value is an integer and not a bool (bool is a subclass of int, and a flag is not a number here).

    Args:
        value (any): anything.
    Returns:
        bool.
    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Jython 2.7 has int and long; the type name test works on both interpreters.
    """
    return type(value).__name__ in ("int", "long")


def _copy_with_defaults(raw_section, default_section):
    """
    Return a new dict: every default key, overridden by the raw value; keys not in the defaults are kept as they are.

    Args:
        raw_section (dict or None): values read from the tags (may be missing keys).
        default_section (dict): the defaults for this section.
    Returns:
        dict (new object).
    Side effects: none.  Tags written: none.
    Errors: none (a non-dict raw_section is treated as empty).
    Design: DS-IGN-03 section 3.
    """
    merged = dict(default_section)
    if isinstance(raw_section, dict):
        for key, value in raw_section.items():
            merged[key] = value
    return merged


def _normalise_slot_key(slot_key):
    """
    Turn a position slot key into an int when it is a whole number or its text; otherwise return it unchanged.

    Args:
        slot_key (any): key found in the raw "Pos" dict.
    Returns:
        int, or the original key when it is not a whole number.
    Side effects: none.  Tags written: none.
    Errors: none.
    Design: tag folder names are text ("0", "1"); the config dict uses int slot indexes.
    """
    if _is_integer(slot_key):
        return slot_key
    if _is_text(slot_key) and re.match(r"^[0-9]+$", slot_key):
        return int(slot_key)
    return slot_key


def merge_defaults(raw):
    """
    Build a complete config dict from raw values read from the Movu/Config tags, filling every missing key with its default.

    Args:
        raw (dict or None): {"Site": {...}, "Channel": {name: {...}}, "Area": {name: {..., "Pos": {k: {...}}}}} (see module doc).
    Returns:
        dict: new config dict; the input is not changed. Unknown keys are kept so that validate_config can report them.

    Side effects: none.  Tags written: none.
    Errors: none (a missing or malformed section becomes an empty one).
    Design: DS-IGN-03 section 3; Set B configuration-resources.md (defaults live in one place).
    """
    raw_config = raw if isinstance(raw, dict) else {}
    merged = {"Site": _copy_with_defaults(raw_config.get("Site"), CONFIG_DEFAULTS["Site"]), "Channel": {}, "Area": {}}
    raw_channels = raw_config.get("Channel")
    for channel_name, raw_channel in (raw_channels.items() if isinstance(raw_channels, dict) else []):
        merged["Channel"][channel_name] = _copy_with_defaults(raw_channel, CONFIG_DEFAULTS["Channel"])
    raw_areas = raw_config.get("Area")
    for area_name, raw_area in (raw_areas.items() if isinstance(raw_areas, dict) else []):
        raw_area_dict = raw_area if isinstance(raw_area, dict) else {}
        merged_area = _copy_with_defaults(
            dict((key, value) for key, value in raw_area_dict.items() if key != "Pos"), CONFIG_DEFAULTS["Area"])
        merged_area["Pos"] = {}
        merged_area["DuplicateSlots"] = []  # slot keys that collapsed onto one int ("1" and 1); validate_config reports them
        raw_positions = raw_area_dict.get("Pos")
        for slot_key, raw_position in sorted((raw_positions.items() if isinstance(raw_positions, dict) else []), key=str):
            normalised_key = _normalise_slot_key(slot_key)
            if normalised_key in merged_area["Pos"]:
                merged_area["DuplicateSlots"].append(normalised_key)
            merged_area["Pos"][normalised_key] = _copy_with_defaults(raw_position, CONFIG_DEFAULTS["Pos"])
        merged["Area"][area_name] = merged_area
    return merged


def _check_unknown_keys(section, defaults, label, problems, ignore_keys=()):
    """
    Add one problem per key in section that is not a known setting (Set A: nothing is silently ignored).

    Args:
        section (dict): merged section.
        defaults (dict): the known keys.
        label (str): text for the problem message, for example "Channel Main".
        problems (list): error texts, appended to.
        ignore_keys (tuple): keys handled elsewhere.
    Returns:
        None.
    Side effects: appends to problems.  Tags written: none.
    Errors: none.
    Design: Set A configuration.md "an unknown key ... stops the build"; Set B configuration-resources.md step 3.
    """
    for key in sorted(section.keys(), key=str):
        if key not in defaults and key not in ignore_keys:
            problems.append("{0}: unknown setting {1}".format(label, key))


def _check_integers(section, ranges, label, problems):
    """
    Check every integer setting named in ranges: present, an integer (not a bool), inside (low, high).

    Args:
        section (dict): merged section.
        ranges (dict): setting name -> (low, high), both inclusive.
        label (str): text for the problem message.
        problems (list): error texts, appended to.
    Returns:
        None.
    Side effects: appends to problems.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D7 (type and range checks; config fails closed).
    """
    for key in sorted(ranges.keys()):
        low, high = ranges[key]
        value = section.get(key)
        if not _is_integer(value):
            problems.append("{0}: {1} must be a whole number (got {2!r})".format(label, key, value))
        elif value < low or value > high:
            problems.append("{0}: {1} must be {2}..{3} (got {4})".format(label, key, low, high, value))


def _check_booleans(section, names, label, problems):
    """
    Check that each named setting is a real boolean.

    Args:
        section (dict): merged section.
        names (tuple): setting names.
        label (str): text for the problem message.
        problems (list): error texts, appended to.
    Returns:
        None.
    Side effects: appends to problems.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 3.
    """
    for key in names:
        if not isinstance(section.get(key), bool):
            problems.append("{0}: {1} must be true or false (got {2!r})".format(label, key, section.get(key)))


def check_position_name(name, expect_lift_identifier):
    """
    Check a service name against the Set A grammar and return a problem text, or "" when it fits.

    Args:
        name (str): the full name (lift identifier 12 characters, lift or static P&D 18, storage location 21).
        expect_lift_identifier (bool): True for a lift identifier (kind LFT, 12 characters), False for a position name.
    Returns:
        str: "" when valid, else a short reason.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set A reference/positions.md section 1: segments of 3 characters A-Z0-9; ZONE and AREA start with a letter;
            KIND is 3 letters (LFT, LPD, SPD, LOC); a name is never shortened or padded (DS-14:37).
    """
    if not _is_text(name):
        return "name must be text"
    if not re.match(NAME_CHARACTERS_PATTERN, name):
        return "name must use only A-Z and 0-9"
    kind_code = name[6:9]
    if expect_lift_identifier:
        if len(name) != LIFT_ID_LENGTH:
            return "lift identifier must be {0} characters (got {1})".format(LIFT_ID_LENGTH, len(name))
        if kind_code != LIFT_KIND_CODE:
            return "lift identifier must have kind {0} in characters 7-9".format(LIFT_KIND_CODE)
    else:
        if kind_code not in POSITION_NAME_LENGTHS:
            return "characters 7-9 must be a position kind ({0})".format(", ".join(sorted(POSITION_NAME_LENGTHS)))
        if len(name) != POSITION_NAME_LENGTHS[kind_code]:
            return "kind {0} needs {1} characters (got {2})".format(kind_code, POSITION_NAME_LENGTHS[kind_code], len(name))
    if not (name[0].isalpha() and name[3].isalpha()):
        return "ZONE and AREA (characters 1 and 4) must start with a letter"
    return ""


def _check_site(site, problems):
    """
    Validate the Site section.

    Args:
        site (dict): merged Site section.
        problems (list): error texts, appended to.
    Returns:
        None.
    Side effects: appends to problems.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 3 (Movu/Config/Site); D10 (IntegrationHeartbeatMs).
    """
    _check_unknown_keys(site, CONFIG_DEFAULTS["Site"], "Site", problems)
    _check_integers(site, SITE_INTEGER_RANGES, "Site", problems)
    if not _is_text(site.get("Name")):
        problems.append("Site: Name must be text")


def _check_channel(channel_name, channel, problems):
    """
    Validate one enabled channel: name, host, port, timeouts, retry, user agent.

    Args:
        channel_name (str): the channel's folder name.
        channel (dict): merged channel section.
        problems (list): error texts, appended to.
    Returns:
        None.
    Side effects: appends to problems.  Tags written: none.
    Errors: none.
    Design: Set A configuration.md "Service connection"; Set B configuration-resources.md (call must be shorter than the watchdog).
    """
    label = "Channel {0}".format(channel_name)
    _check_unknown_keys(channel, CONFIG_DEFAULTS["Channel"], label, problems)
    _check_booleans(channel, CHANNEL_BOOLEANS, label, problems)
    if not channel.get("Enabled") is True:
        return  # a disabled channel is not started; only its name and flags are checked
    _check_integers(channel, CHANNEL_INTEGER_RANGES, label, problems)
    for key, choices in sorted(CHANNEL_TEXT_CHOICES.items()):
        if channel.get(key) not in choices:
            problems.append("{0}: {1} must be one of {2} (got {3!r})".format(label, key, ", ".join(choices), channel.get(key)))
    host = channel.get("Host")
    if not _is_text(host) or host == "":
        problems.append("{0}: Host must not be empty".format(label))
    elif not re.match(HOST_PATTERN, host):
        problems.append("{0}: Host may contain only lowercase letters, digits, '.' and '-'".format(label))
    user_agent = channel.get("UserAgent")
    if not _is_text(user_agent) or user_agent == "" or len(user_agent) > USER_AGENT_MAX_LENGTH \
            or not re.match(r"^[\x20-\x7e]+$", user_agent):
        problems.append("{0}: UserAgent must be 1..{1} printable ASCII characters".format(label, USER_AGENT_MAX_LENGTH))
    _check_channel_relations(label, channel, problems)


def test_mock_routes(channel):
    """
    Split a channel's TestMockRoutes into route keys.

    Args:
        channel (dict): merged channel section.
    Returns:
        list of str: the route keys, stripped, empty entries left out ([] when TestMockRoutes is empty or not text).
    Side effects: none.  Tags written: none.
    Errors: none.
    Design: WO_MVP_FIX2 item 4 (TestMockRoutes is a comma list); used by _check_test_levers and runtime.worker.
    """
    routes_text = channel.get("TestMockRoutes")
    if not _is_text(routes_text):
        return []
    return [entry.strip() for entry in routes_text.split(",") if entry.strip()]


def _check_test_levers(site, channel_name, channel, problems):
    """
    Check the bench-only mock lever of one channel: a forced status only on a bench site, only a valid status, only known
    routes (fail closed).

    Args:
        site (dict): merged Site section (Name).
        channel_name (str): the channel's folder name.
        channel (dict): merged channel section (TestMockStatus, TestMockRoutes).
        problems (list): error texts, appended to.
    Returns:
        None.
    Side effects: appends to problems.  Tags written: none.
    Errors: none.
    Design: WO_MVP_FIX2 item 4 (b); Set B hardening checklist HC-29 (the X-Mock-Status header never appears outside test
        configuration); test-matrix rows T-13, T-15, T-16, T-50 need it; DS-IGN-03 D7 (config fails closed).
    """
    label = "Channel {0}".format(channel_name)
    status_text, routes_text = channel.get("TestMockStatus"), channel.get("TestMockRoutes")
    if not _is_text(status_text) or not _is_text(routes_text):
        problems.append("{0}: TestMockStatus and TestMockRoutes must be text".format(label))
        return
    for route_key in test_mock_routes(channel):
        if route_key not in movulift.core.routes.ROUTES:
            problems.append("{0}: TestMockRoutes names an unknown route {1!r}".format(label, route_key))
    if status_text == "":
        return
    site_name = site.get("Name")
    if not _is_text(site_name) or not site_name.startswith(TEST_SITE_NAME_PREFIX):
        problems.append("{0}: TestMockStatus is a bench-only test lever; refused because Site Name {1!r} does not start "
                        "with {2!r} (HC-29)".format(label, site_name, TEST_SITE_NAME_PREFIX))
    if not re.match(TEST_MOCK_STATUS_PATTERN, status_text):
        problems.append("{0}: TestMockStatus must be an HTTP status 100..599 (got {1!r})".format(label, status_text))
    if not test_mock_routes(channel):
        problems.append("{0}: TestMockStatus is set but TestMockRoutes names no route".format(label))


def _check_channel_relations(label, channel, problems):
    """
    Check the rules that tie several channel settings together (retry cap, watchdog above the call time).

    Args:
        label (str): text for the problem message.
        channel (dict): merged channel section (integers already range-checked elsewhere).
        problems (list): error texts, appended to.
    Returns:
        None.
    Side effects: appends to problems.  Tags written: none.
    Errors: none.
    Design: Set B configuration-resources.md :62 (timeouts must keep the call shorter than CallWatchdogMs 15000).
    """
    numbers = {}
    for key in ("ConnectTimeoutMs", "ReadTimeoutMs", "CallWatchdogMs", "RetryInterval0", "RetryIntervalMax"):
        if not _is_integer(channel.get(key)):
            return  # the type problem is already reported
        numbers[key] = channel[key]
    if numbers["ConnectTimeoutMs"] + numbers["ReadTimeoutMs"] >= numbers["CallWatchdogMs"]:
        problems.append("{0}: ConnectTimeoutMs + ReadTimeoutMs must be below CallWatchdogMs".format(label))
    if numbers["RetryIntervalMax"] < numbers["RetryInterval0"]:
        problems.append("{0}: RetryIntervalMax must not be below RetryInterval0".format(label))


def _check_area_basics(area_name, area, channels, problems):
    """
    Validate an enabled area's own settings (name rules, kind, channel link, lift id, ranges).

    Args:
        area_name (str): the area's folder name.
        area (dict): merged area section.
        channels (dict): merged Channel section (for the link check).
        problems (list): error texts, appended to.
    Returns:
        None.
    Side effects: appends to problems.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 D11 (areas are interface units), section 3 (reserved names); Set A configuration.md "Area".
    """
    label = "Area {0}".format(area_name)
    _check_unknown_keys(area, CONFIG_DEFAULTS["Area"], label, problems, ignore_keys=("Pos", "DuplicateSlots"))
    _check_booleans(area, AREA_BOOLEANS, label, problems)
    _check_integers(area, AREA_INTEGER_RANGES, label, problems)
    if area.get("Kind") not in AREA_KINDS:
        problems.append("{0}: Kind must be lift or nonlift (got {1!r})".format(label, area.get("Kind")))
    if area.get("Channel") not in channels:
        problems.append("{0}: Channel {1!r} is not configured".format(label, area.get("Channel")))
    if area.get("Kind") == "lift":
        reason = check_position_name(area.get("LiftId"), True)
        if reason:
            problems.append("{0}: LiftId {1}".format(label, reason))
        if _is_integer(area.get("PositionCount")) and area["PositionCount"] > MAX_LIFT_POSITIONS:
            problems.append("{0}: a lift has at most {1} positions".format(label, MAX_LIFT_POSITIONS))


def _check_positions(area_name, area, seen_names, problems):
    """
    Validate the position slots of an enabled area: slot indexes, names, uniqueness, flags.

    Args:
        area_name (str): the area's folder name.
        area (dict): merged area section with its "Pos" dict.
        seen_names (dict): position name -> "Area/slot" already used anywhere (updated; names must be unique in the system).
        problems (list): error texts, appended to.
    Returns:
        None.
    Side effects: appends to problems; updates seen_names.  Tags written: none.
    Errors: none.
    Design: Set A positions.md (a name is unique within the system, DS-13:104); DS-IGN-03 section 3 (Pos/<k>, k 0-based slot).
    """
    position_count = area.get("PositionCount") if _is_integer(area.get("PositionCount")) else 0
    positions = area.get("Pos", {})
    for duplicate_slot in area.get("DuplicateSlots", []):
        problems.append("Area {0}: position slot {1} is configured twice".format(area_name, duplicate_slot))
    for slot_index in sorted(positions.keys(), key=str):
        label = "Area {0} position {1}".format(area_name, slot_index)
        position = positions[slot_index]
        if not _is_integer(slot_index) or slot_index < 0 or slot_index >= position_count:
            problems.append("{0}: slot index must be a whole number 0..PositionCount-1 (PositionCount is {1})".format(
                label, position_count))
            continue
        _check_unknown_keys(position, CONFIG_DEFAULTS["Pos"], label, problems)
        _check_booleans(position, POS_BOOLEANS, label, problems)
        _check_integers(position, POS_INTEGER_RANGES, label, problems)
        if not _is_text(position.get("Role")):
            problems.append("{0}: Role must be text".format(label))
        if position.get("Enabled") is not True:
            continue
        reason = check_position_name(position.get("Name"), False)
        if reason:
            problems.append("{0}: Name {1}".format(label, reason))
        elif position["Name"] in seen_names:
            problems.append("{0}: Name {1} is already used by {2}".format(label, position["Name"], seen_names[position["Name"]]))
        else:
            seen_names[position["Name"]] = "{0}/{1}".format(area_name, slot_index)
    for slot_index in range(position_count):
        if slot_index not in positions:
            problems.append("Area {0}: position slot {1} is missing (PositionCount is {2})".format(
                area_name, slot_index, position_count))


def validate_config(config):
    """
    Check a merged config dict against the Set A rules and return every problem found (empty list = valid).

    Args:
        config (dict): result of merge_defaults.
    Returns:
        list of str: one error text per problem; [] when the configuration may start.

    Side effects: none.  Tags written: none.
    Errors: none; a malformed config yields problems, never an exception.
    Design: Set B configuration-resources.md :106 (start-up validation; a channel with invalid configuration stays stopped
            and posts config.alarm); DS-IGN-03 D7 (fails closed); reserved area names (DS-IGN-03 section 3).
    """
    problems = []
    if not isinstance(config, dict) or not isinstance(config.get("Channel"), dict) or not isinstance(config.get("Area"), dict):
        return ["config is not a dict with Site, Channel and Area sections"]
    _check_site(config.get("Site", {}), problems)
    channels = config["Channel"]
    for channel_name in sorted(channels.keys(), key=str):
        if not _is_text(channel_name) or not re.match(CHANNEL_NAME_PATTERN, channel_name):
            problems.append("Channel {0!r}: name must be 3-8 letters or digits".format(channel_name))
        _check_channel(channel_name, channels[channel_name], problems)
        _check_test_levers(config.get("Site", {}), channel_name, channels[channel_name], problems)
    lowered_area_names = {}
    seen_position_names = {}
    for area_name in sorted(config["Area"].keys(), key=str):
        area = config["Area"][area_name]
        if not _is_text(area_name) or not re.match(AREA_NAME_PATTERN, area_name):
            problems.append("Area {0!r}: name must be letters or digits, starting with a letter".format(area_name))
            continue
        if area_name.lower() in RESERVED_AREA_NAMES:
            problems.append("Area {0}: name is reserved (Config, Run, Channel)".format(area_name))
        if area_name.lower() in lowered_area_names:
            problems.append("Area {0}: name differs from {1} only by case".format(area_name, lowered_area_names[area_name.lower()]))
        lowered_area_names[area_name.lower()] = area_name
        if area.get("Enabled") is False:
            continue  # a disabled area is not started; nothing else about it is checked
        _check_area_basics(area_name, area, channels, problems)
        if area.get("Enabled") is True:
            _check_positions(area_name, area, seen_position_names, problems)
    return problems
