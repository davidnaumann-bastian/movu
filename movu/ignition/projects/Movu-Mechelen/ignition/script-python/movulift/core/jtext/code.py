"""
movulift.core.jtext: the small text helpers every request body and log line goes through.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.jtext), CODING_STANDARD section 4 and 5 (json_str is the only escape helper;
int64 values travel as text); Set B how-to/routes/index.md shared conventions.
Used by: movulift.core.body, movulift.core.replies, movulift.core.config, movulift.core.events.
Tags read/written: none (pure logic).
"""

import re

# Source: RFC 8259 section 7: characters U+0000 to U+001F must be escaped inside a JSON string.
FIRST_PRINTABLE_CODE = 32

# Source: Set B routes/index.md: missionId is an unquoted int64 built from text. Regex from the CORE-A order:
# optional minus, then 0 or a number without leading zeros.
INT64_TEXT_PATTERN = re.compile(r"^-?(0|[1-9][0-9]*)$")
INT64_MIN = -9223372036854775808
INT64_MAX = 9223372036854775807

# Cap marker used by cap_text when it must shorten a text (CODING_STANDARD section 5: cap and mark with "...").
CAP_MARKER = "..."


def _is_text(value):
    """
    Tell whether value is a text string (str, or unicode in Jython 2.7).

    Args:
        value (object): anything.

    Returns:
        bool.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: CODING_STANDARD section 4 (text from outside is unicode in Jython); u"" has the right type on both runtimes.
    """
    return isinstance(value, (str, type(u"")))


def json_str(text):
    """
    Turn text into a quoted JSON string literal (RFC 8259 escaping). The only escape helper for request bodies.

    Args:
        text (str): the text to quote. Must be a text string.

    Returns:
        str: the text between double quotes, with quote and backslash escaped and every control character
        (U+0000 to U+001F) written as backslash-u00XX (lower-case hex, four digits).

    Side effects: none.  Tags written: none.
    Errors: raises TypeError if text is not a string (a caller bug: bodies are built from checked values).
    Design: CODING_STANDARD section 5 (bodies built through json_str); RFC 8259 section 7.
    """
    if not _is_text(text):
        raise TypeError("json_str needs a text string")
    escaped_pieces = []
    for character in text:
        if character == '"':
            escaped_pieces.append('\\"')
        elif character == "\\":
            escaped_pieces.append("\\\\")
        elif ord(character) < FIRST_PRINTABLE_CODE:
            # Control characters always use the six-character form, so the same text always gives the same bytes.
            escaped_pieces.append("\\u{0:04x}".format(ord(character)))
        else:
            escaped_pieces.append(character)
    return '"' + "".join(escaped_pieces) + '"'


def int64_text(value):
    """
    Check that value is a decimal int64 and return its text, so it can be written into a body unquoted.

    Args:
        value (str or int): decimal text such as "123456789012", or an integer.

    Returns:
        str or None: the text when it matches ^-?(0|[1-9][0-9]*)$ and lies in -2^63..2^63-1, else None.
        (Floats, booleans, empty text, "+5", "007" and "1e3" all give None.)

    Side effects: none.  Tags written: none.
    Errors: none (bad input returns None, the caller maps it to its error code).
    Design: CODING_STANDARD section 4 (int64 travels as text, never as float); Set B routes/index.md missionId rule.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return None
    if not _is_text(value):
        # Integer (int or Jython long): turn it into its decimal text; anything else is refused.
        try:
            value = str(int(value))
        except (TypeError, ValueError):
            return None
    if INT64_TEXT_PATTERN.match(value) is None:
        return None
    number = int(value)
    if number < INT64_MIN or number > INT64_MAX:
        return None
    return value


def cap_text(text, max_len):
    """
    Shorten text to at most max_len characters, marking a cut with "..." (never a silent cut).

    Args:
        text (str): the text to limit.
        max_len (int): longest allowed result, in characters; must be 0 or more.

    Returns:
        str: text unchanged if it fits; else its start plus "..." (total length max_len). If max_len is
        shorter than the marker, the first max_len characters (no room for a marker).

    Side effects: none.  Tags written: none.
    Errors: raises TypeError if text is not a string, ValueError if max_len is negative.
    Design: CODING_STANDARD section 5 (bounded text, cap and mark only where the design allows).
    """
    if not _is_text(text):
        raise TypeError("cap_text needs a text string")
    if max_len < 0:
        raise ValueError("max_len must not be negative")
    if len(text) <= max_len:
        return text
    if max_len < len(CAP_MARKER) + 1:
        return text[:max_len]
    return text[:max_len - len(CAP_MARKER)] + CAP_MARKER


def is_ascii_upper_alnum(text):
    """
    Tell whether text is non-empty and made only of the characters A-Z and 0-9.

    Args:
        text (str): the text to check (position names, area codes).

    Returns:
        bool: True for "LIFT01A", False for "", "lift", "A-1" or non-text input.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-13:100 naming grammar (A-Z0-9 only); checked by explicit character test, not str.isalnum, because
    isalnum accepts letters outside ASCII.
    """
    if not _is_text(text) or len(text) == 0:
        return False
    for character in text:
        is_upper_letter = "A" <= character <= "Z"
        is_digit = "0" <= character <= "9"
        if not (is_upper_letter or is_digit):
            return False
    return True
