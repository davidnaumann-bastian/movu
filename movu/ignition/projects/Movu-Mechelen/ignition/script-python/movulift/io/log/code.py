"""
movulift.io.log: write one line to the gateway logger `Movu`.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (io.log); Set B how-to/post-events-and-keep-a-journal.md step 3 (logger `Movu`, method by
severity; never `print`); reference/ignition-facts.md 2.6 (getLogger methods) (pin 6bf2802).
Used by: every runtime and io module (events go through runtime.journal, which also logs here).
Tags read/written: none.
"""

# Logger name (Set B post-events page step 3).
LOGGER_NAME = "Movu-Mechelen"  # GENERATED: site ProjectName

# Longest text written in one line; longer text is cut and marked. Bounded logs (CODING_STANDARD section 5).
LOG_LINE_LIMIT = 1000

# Accepted level names -> logger method name. Event severity words map to the same methods.
LEVEL_METHODS = {
    "error": "error",
    "warn": "warn",
    "warning": "warn",
    "info": "info",
    "debug": "debug",
    "trace": "trace",
}


def log(level_name, text):
    """
    Write one line to the `Movu` logger at the named level.

    Args:
        level_name (str): "error", "warn" (or "warning"), "info", "debug" or "trace"; any case. Unknown names log at info
            with the name prefixed, so nothing is lost.
        text (str): the line. Longer than 1000 characters: cut and ended with "...". Callers never pass a credential
            and never a request body longer than 200 characters (CODING_STANDARD section 5).

    Returns:
        None.

    Side effects: one logger line.  Tags written: none.
    Errors: none raised; a logger failure is ignored only because there is no lower place to report it.
    Design: Set B post-events page step 3.
    """
    level_key = str(level_name).lower()
    method_name = LEVEL_METHODS.get(level_key)
    line_text = text if isinstance(text, basestring_type()) else str(text)
    if method_name is None:
        method_name = "info"
        line_text = "[" + str(level_name) + "] " + line_text
    if len(line_text) > LOG_LINE_LIMIT:
        line_text = line_text[:LOG_LINE_LIMIT - 3] + "..."
    logger = system.util.getLogger(LOGGER_NAME)
    getattr(logger, method_name)(line_text)


def boundary_errors():
    """
    Return the exception types an io boundary catches: Python Exception plus java.lang.Throwable.

    Args: none.

    Returns:
        tuple of types, for `except movulift.io.log.boundary_errors() as error:`.

    Side effects: imports java.lang (Jython) on first use.  Tags written: none.
    Errors: none; without a java package (plain CPython, no fake) only Exception is returned.
    Design: CODING_STANDARD section 4 (catching Exception and java.lang.Throwable only at the io boundary).
    Whether Jython 2.7's `except Exception` also catches a Java throwable is not in the fact base, so both are named.
    ARCHITECT-REVIEW: public helper added beyond DS-IGN-03 section 2 (one place for the boundary types).
    """
    try:
        from java.lang import Throwable
    except ImportError:
        return (Exception,)
    return (Exception, Throwable)


def describe_error(error):
    """
    Give a short "<type>: <message>" text for a Python exception or a Java throwable.

    Args:
        error (BaseException or java.lang.Throwable): the caught object.

    Returns:
        tuple (type_name, text): type_name is the Java class name when available (getClass().getName()), else the
        Python type name; text is "type_name: message", cut to 200 characters.

    Side effects: none.  Tags written: none.
    Errors: none (any failure while describing falls back to the Python type name).
    Design: Set B classify step 2 ("Record the exception's type and message for the journal").
    """
    type_name = type(error).__name__
    message_text = ""
    try:
        type_name = error.getClass().getName()
        message_text = error.getMessage()
    except (AttributeError, TypeError):
        message_text = str(error)
    if message_text is None:
        message_text = ""
    text = type_name + ": " + (message_text if isinstance(message_text, basestring_type()) else str(message_text))
    if len(text) > 200:
        text = text[:197] + "..."
    return (type_name, text)


def basestring_type():
    """
    Return the base text type of the running interpreter (basestring in Jython 2.7, str in CPython 3 tests).

    Args: none.

    Returns:
        type.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: CODING_STANDARD section 4 (text from outside is unicode in Jython; compare as text).
    """
    try:
        return basestring  # noqa: F821 (Jython 2.7 name)
    except NameError:
        return str
