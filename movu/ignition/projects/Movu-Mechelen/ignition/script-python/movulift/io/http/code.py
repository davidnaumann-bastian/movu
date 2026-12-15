"""
movulift.io.http: one HTTP client per channel and one bounded call (connect timeout, read timeout, call watchdog).

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (io.http), D7 (timeouts, watchdog, redirect NEVER, reply cap 65536 bytes -> class 10, HTTP
only in the worker); Set B how-to/build-the-request-queue-and-worker.md steps 2 and 6 (:104, :126-130),
how-to/classify-replies-from-a-table.md steps 2-3, reference/ignition-facts.md 2.5 and 2.6 (pin 6bf2802).
Used by: movulift.runtime.worker only (no other module calls HTTP, HC-34).
Tags read/written: none. Globals: one client per channel under the key the caller passes.
"""

# The getGlobals key of a channel's client is spelled by movulift.runtime.paths.global_http_client_key and passed in by the
# caller (DS-IGN-04 D8: two projects must not share a key; io does not import runtime).

# Longest reply body kept, in bytes; a longer reply is marked truncated (class 10), never cut silently (D7).
REPLY_CAP_BYTES = 65536

# Every client is built with redirects off (fact base 2.5: "NEVER"; a redirect is class 7, a configuration error).
REDIRECT_POLICY = "NEVER"

# Java exception types OBSERVED on movu-bench 8.3.11 (S0_FACTS.md Q7, run 2026-12-11_stage-a-24h, against the mock):
#   Promise.get(ms) past the watchdog       -> java.util.concurrent.TimeoutException
#   refused (async)                          -> ExecutionException <- java.net.ConnectException <- ClosedChannelException
#   connect timeout                          -> (IOException <-) HttpConnectTimeoutException <- java.net.ConnectException
#   read timeout                             -> (IOException <-) java.net.http.HttpTimeoutException
# The cause chain is walked from the outer throwable inward; wrappers are skipped; the first listed name decides.
# A chain with no listed name is "exception" (class 6, journaled with its type: Set B classify step 2).
EXCEPTION_OUTCOMES = {
    "java.util.concurrent.TimeoutException": "watchdog",
    "java.net.http.HttpConnectTimeoutException": "no_response",
    "java.net.http.HttpTimeoutException": "no_response",
    "java.net.ConnectException": "no_response",
    "java.nio.channels.ClosedChannelException": "no_response",
}
WRAPPER_EXCEPTIONS = ("java.util.concurrent.ExecutionException", "java.io.IOException")
DEFAULT_THROW_OUTCOME = "exception"

# Deepest cause chain followed (bounded work, D7).
CAUSE_CHAIN_LIMIT = 6

# Tolerance when deciding that a throw from Promise.get was the watchdog by elapsed time (ms).
WATCHDOG_ELAPSED_TOLERANCE_MS = 50


def _client_signature(channel_config):
    """
    Build the tuple of constructor settings; a change in any of them builds a new client.

    Args:
        channel_config (dict): channel configuration (ConnectTimeoutMs, HttpVersion).

    Returns:
        tuple (connect_timeout_ms, http_version, redirect_policy).

    Side effects: none.  Tags written: none.
    Errors: raises KeyError if a key is missing (the caller passes a validated configuration).
    Design: Set B worker step 2 (connect timeout, redirect NEVER and version on the constructor).
    """
    return (int(channel_config["ConnectTimeoutMs"]), str(channel_config["HttpVersion"]), REDIRECT_POLICY)


def get_client(client_key, channel_config):
    """
    Return the channel's HTTP client, building it on first use or when its constructor settings changed.

    Args:
        client_key (str): getGlobals key of this channel's client (movulift.runtime.paths.global_http_client_key).
        channel_config (dict): needs ConnectTimeoutMs and HttpVersion ("HTTP_1_1" or "HTTP_2").

    Returns:
        the JythonHttpClient of the channel.

    Side effects: may create a client and store (signature, client) in getGlobals under
    client_key. Tags written: none.
    Errors: a constructor failure propagates (send() catches it at the boundary).
    Design: Set B worker step 2 (one client per channel, created inside a function, reused; never at module level);
    fact base 2.5 (clients are heavyweight; timeout = connect timeout; no bypass_cert_validation).
    """
    globals_dict = movulift.io.tagio.get_globals()
    globals_key = client_key
    signature = _client_signature(channel_config)
    cached = globals_dict.get(globals_key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    client = system.net.httpClient(timeout=signature[0], redirect_policy=REDIRECT_POLICY, version=signature[1])
    globals_dict[globals_key] = (signature, client)
    movulift.io.log.log("info", "http client built for key {0}: connect {1} ms, {2}, redirect {3}".format(
        client_key, signature[0], signature[1], REDIRECT_POLICY))
    return client


def _new_result():
    """
    Make the empty result dict of send().

    Args: none.

    Returns:
        dict with every key send() documents, set to "nothing happened yet".

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: DS-IGN-03 section 2 (send result keys).
    """
    return {"status_code": 0, "transport_outcome": "none", "body_text": "", "body_truncated": False,
            "parsed": None, "parse_failed": False, "duration_ms": 0, "detail": ""}


def _base_url(channel_config):
    """
    Build "scheme://host:port" from the channel configuration.

    Args:
        channel_config (dict): Scheme, Host, Port.

    Returns:
        str: the base URL without a trailing slash.

    Side effects: none.  Tags written: none.
    Errors: raises KeyError if a key is missing.
    Design: Set B worker step 6 ("the channel's base URL http://<host>:<port> with Resource appended").
    """
    return "{0}://{1}:{2}".format(channel_config["Scheme"], channel_config["Host"], int(channel_config["Port"]))


def _start_call(client, channel_config, method, url, body_text, extra_headers=None):
    """
    Start one asynchronous call and return its promise.

    Args:
        client: the channel's JythonHttpClient.
        channel_config (dict): ReadTimeoutMs, UserAgent.
        method (str): "GET" or "POST".
        url (str): full URL.
        body_text (str): JSON text for a POST (sent unchanged, so a repeat is byte-identical, T-7); ignored for GET.
        extra_headers (dict or None): further request headers (only the bench mock lever X-Mock-Status, set by
            runtime.worker; WO_MVP_FIX2 item 4).

    Returns:
        the Promise of getAsync / postAsync.

    Side effects: starts network I/O.  Tags written: none.
    Errors: raises ValueError for another method; client errors propagate to send().
    Design: Set B worker step 6 (GET -> getAsync, POST -> postAsync, explicit Content-Type application/json, read
    timeout on every request). S0_FACTS.md Q7 OBSERVED: post(url, data=<str>, headers={...}) delivers the header and the
    exact body bytes; getAsync returns a Promise whose get(timeout) takes milliseconds.
    """
    read_timeout_ms = int(channel_config["ReadTimeoutMs"])
    headers = {"User-Agent": str(channel_config["UserAgent"])}
    for header_name, header_value in sorted((extra_headers or {}).items()):
        headers[str(header_name)] = str(header_value)
    if method == "GET":
        return client.getAsync(url, headers=headers, timeout=read_timeout_ms)
    if method == "POST":
        # A text body goes out as text/plain unless a Content-Type header is given (fact base 2.5).
        headers["Content-Type"] = "application/json"
        return client.postAsync(url, data=body_text, headers=headers, timeout=read_timeout_ms)
    raise ValueError("unsupported HTTP method: " + str(method))


def _cause_names(error):
    """
    List the Java class names of a throwable and its causes, outermost first.

    Args:
        error: the caught throwable (or Python exception: then one Python type name).

    Returns:
        list of str, at most CAUSE_CHAIN_LIMIT names.

    Side effects: none.  Tags written: none.
    Errors: none raised.
    Design: S0_FACTS.md Q7 (failures arrive wrapped: classify by the cause chain).
    """
    names = []
    current = error
    while current is not None and len(names) < CAUSE_CHAIN_LIMIT:
        names.append(movulift.io.log.describe_error(current)[0])
        try:
            next_cause = current.getCause()
        except (AttributeError, TypeError):
            next_cause = None
        current = None if next_cause is current else next_cause
    return names


def _outcome_of_throw(cause_names, elapsed_ms, watchdog_ms):
    """
    Map a throwable raised while waiting for the reply to a transport outcome.

    Args:
        cause_names (list of str): Java class names of the throwable and its causes, outermost first.
        elapsed_ms (int): time from the start of the call to the throw.
        watchdog_ms (int): CallWatchdogMs used for Promise.get.

    Returns:
        str: "watchdog", "no_response" or "exception".

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: S0_FACTS.md Q7 types (EXCEPTION_OUTCOMES); Set B worker step 6 (watchdog expiry = class 8, code 9061);
    elapsed time at or past the watchdog is a second witness for "watchdog".
    """
    mapped_outcome = DEFAULT_THROW_OUTCOME
    for name in cause_names:
        if name in WRAPPER_EXCEPTIONS:
            continue
        if name in EXCEPTION_OUTCOMES:
            mapped_outcome = EXCEPTION_OUTCOMES[name]
            break
    if mapped_outcome != "watchdog" and elapsed_ms >= watchdog_ms - WATCHDOG_ELAPSED_TOLERANCE_MS:
        mapped_outcome = "watchdog"
    return mapped_outcome


def _cancel_quietly(promise):
    """
    Cancel a promise after its wait failed; never raise.

    Args:
        promise: the Promise of the call.

    Returns:
        None.

    Side effects: Promise.cancel(True); a debug logger line if cancel itself fails.  Tags written: none.
    Errors: none raised.
    Design: Set B worker step 6 ("On that throw call cancel on the promise"); whether cancel aborts the network exchange
    is not in the fact base.
    """
    try:
        promise.cancel(True)
    except movulift.io.log.boundary_errors() as error:
        movulift.io.log.log("debug", "promise cancel failed: " + movulift.io.log.describe_error(error)[1])


def decode_json(text):
    """
    Decode JSON text with system.util.jsonDecode and say whether it failed.

    Args:
        text (str or None): reply body text.

    Returns:
        tuple (parsed, parse_failed): (None, False) for empty text; (value, False) for valid JSON (a JSON string
        literal decodes to its text); (None, True) when the text is not JSON.

    Side effects: none.  Tags written: none.
    Errors: none raised.
    Design: fact base 2.6 (jsonDecode returns the input string for invalid JSON, no exception), Set B classify step 3.
    ARCHITECT-REVIEW: public helper added beyond DS-IGN-03 section 2 so runtime.requests can give step functions the
    parsed reply without calling system.* itself. Whether jsonDecode keeps a 19-digit integer exact is S0 Q6.
    """
    if text is None or len(text.strip()) == 0:
        return (None, False)
    try:
        decoded = system.util.jsonDecode(text)
    except movulift.io.log.boundary_errors():
        return (None, True)
    if isinstance(decoded, movulift.io.log.basestring_type()):
        stripped_text = text.strip()
        if decoded == text or stripped_text[:1] in ("{", "["):
            # jsonDecode handed text back: invalid JSON, or an object/array body that did not decode as one.
            return (None, True)
    try:
        return (to_plain(decoded, 0), False)
    except ValueError:
        return (None, True)


# Deepest nesting to_plain follows; deeper replies are refused as not parseable (bounded work, D7).
PLAIN_MAX_DEPTH = 20


def to_plain(value, depth):
    """
    Convert a decoded JSON value to plain Python types: dict, list, text, bool, int, float, None.

    Args:
        value: what jsonDecode returned (Jython may hand back Java maps, lists, numbers or strings).
        depth (int): current nesting depth (callers pass 0).

    Returns:
        the same value built only from dict, list, text (unicode in Jython), bool, int/long, float and None.
        Dict keys become text. An integral Java number (Long, BigInteger, BigDecimal without fraction) becomes an int
        through its decimal text, so a 19-digit id stays exact.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError when nesting exceeds PLAIN_MAX_DEPTH or a value has an unknown type.
    Design: Architect interface note 2026-12-12 (core.replies parsers expect plain Python types; io converts).
    S0_FACTS.md Q6 OBSERVED: jsonDecode keeps a 19-digit integer exact (long) and returns text as str/unicode; Java map
    or list types are converted duck-typed in case a reply produces them.
    """
    if depth > PLAIN_MAX_DEPTH:
        raise ValueError("reply nesting deeper than {0}".format(PLAIN_MAX_DEPTH))
    text_type = movulift.io.log.basestring_type()
    if value is None or isinstance(value, (bool, text_type, float)):
        return value
    if isinstance(value, int) or type(value).__name__ == "long":
        return value
    if isinstance(value, dict) or hasattr(value, "keySet"):
        is_python_dict = hasattr(value, "keys")
        plain_dict = {}
        for key in (value.keys() if is_python_dict else value.keySet()):
            member_value = value[key] if is_python_dict else value.get(key)
            plain_dict[key if isinstance(key, text_type) else str(key)] = to_plain(member_value, depth + 1)
        return plain_dict
    if isinstance(value, (list, tuple)) or hasattr(value, "toArray"):
        return [to_plain(item, depth + 1) for item in value]
    if hasattr(value, "booleanValue"):
        return bool(value.booleanValue())
    if hasattr(value, "doubleValue"):
        number_text = str(value)
        try:
            return int(number_text)
        except ValueError:
            return float(number_text)
    raise ValueError("unknown decoded type " + type(value).__name__)


def _read_response(response, result):
    """
    Copy status and body of a reply into the result, applying the reply cap.

    Args:
        response: the Response returned by Promise.get.
        result (dict): send() result being filled.

    Returns:
        None (result is changed in place).

    Side effects: none.  Tags written: none.
    Errors: none raised for a missing body (empty text).
    Design: D7 reply cap 65536 bytes -> body_truncated (class 10, checked first by classify); a reply is never cut
    silently: a truncated body keeps its first REPLY_CAP_BYTES characters for the journal and is not parsed.
    """
    result["status_code"] = int(response.statusCode)
    body_text = response.text
    if body_text is None:
        body_text = ""
    body_bytes = response.body
    body_size = len(body_bytes) if body_bytes is not None else len(body_text)
    if body_size > REPLY_CAP_BYTES:
        result["body_truncated"] = True
        result["body_text"] = body_text[:REPLY_CAP_BYTES]
        return
    result["body_text"] = body_text
    parsed, parse_failed = decode_json(body_text)
    result["parsed"] = parsed
    result["parse_failed"] = parse_failed


def send(channel_name, channel_config, method, resource, body_text, client_key, extra_headers=None):
    """
    Send one call and wait for it at most CallWatchdogMs; every outcome comes back as a dict, nothing is raised.

    Args:
        channel_name (str): channel folder name (selects the client).
        channel_config (dict): Scheme, Host, Port, ConnectTimeoutMs, ReadTimeoutMs, CallWatchdogMs, HttpVersion,
            UserAgent (Movu/Config/Channel/<ch>).
        method (str): "GET" or "POST".
        resource (str): path from the base path on, e.g. "/movu-api/lift/v1/lift-moved".
        body_text (str): JSON body for a POST, "" for a GET.
        client_key (str): getGlobals key of the channel client (movulift.runtime.paths.global_http_client_key).
        extra_headers (dict or None): further request headers (bench mock lever only; WO_MVP_FIX2 item 4).

    Returns:
        dict {status_code (int, 0 when no reply), transport_outcome ("none", "no_response", "watchdog", "exception"),
        body_text (str), body_truncated (bool), parsed (decoded JSON or None), parse_failed (bool, non-JSON text),
        duration_ms (int), detail (str: exception type and message, "" on a reply)}.

    Side effects: network I/O; may build the channel client; one warn logger line per exception. Tags written: none.
    Errors: none raised: every exception is caught at this boundary and classified (Set B classify step 2).
    Design: Set B worker step 6 (async + Promise.get(CallWatchdogMs), cancel on the throw), D7.
    """
    result = _new_result()
    started_ms = movulift.io.clock.now_ms()
    watchdog_ms = int(channel_config["CallWatchdogMs"])
    try:
        client = get_client(client_key, channel_config)
        promise = _start_call(client, channel_config, method, _base_url(channel_config) + resource, body_text,
                              extra_headers)
    except movulift.io.log.boundary_errors() as error:
        type_name, detail_text = movulift.io.log.describe_error(error)
        result["transport_outcome"] = "exception"
        result["detail"] = detail_text
        result["duration_ms"] = movulift.io.clock.now_ms() - started_ms
        movulift.io.log.log("warn", "http {0} {1} {2} not started: {3}".format(channel_name, method, resource, detail_text))
        return result
    try:
        response = promise.get(watchdog_ms)
    except movulift.io.log.boundary_errors() as error:
        _cancel_quietly(promise)
        type_name, detail_text = movulift.io.log.describe_error(error)
        elapsed_ms = movulift.io.clock.now_ms() - started_ms
        result["transport_outcome"] = _outcome_of_throw(_cause_names(error), elapsed_ms, watchdog_ms)
        result["detail"] = detail_text
        result["duration_ms"] = elapsed_ms
        movulift.io.log.log("warn", "http {0} {1} {2} -> {3} after {4} ms ({5})".format(
            channel_name, method, resource, result["transport_outcome"], elapsed_ms, detail_text))
        return result
    _read_response(response, result)
    result["duration_ms"] = movulift.io.clock.now_ms() - started_ms
    return result
