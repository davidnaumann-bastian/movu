"""
movulift.core.retry: backoff arithmetic for retried requests (no sleeping: the worker only compares times).

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.retry), section 5; Set B how-to/retry-and-backoff.md steps 3 and 9 (rules, lines 47-114),
Set A DS-03:42-45, DS-03:117 (pin 6bf2802).
Used by: movulift.runtime.worker.
Tags read/written: none (pure logic).
"""

# Source: Set B retry-and-backoff.md "The rules": each channel adds channel index x 97 ms to every wait [DS-03:117].
CHANNEL_OFFSET_MS = 97

# Source: Set B retry-and-backoff.md rules table: only classes 5 (server error) and 8 (no response) repeat [DS-03:44].
RETRIED_CLASSES = (5, 8)

# Keys the retry configuration must hold (Movu/Config/Channel/<ch>, DS-IGN-03 section 3).
RETRY_CONFIG_KEYS = ("RetryInterval0", "RetryFactor", "RetryIntervalMax")


def _require_retry_config(retry_config):
    """
    Check that retry_config holds the three keys with positive numbers.

    Args:
        retry_config (dict): keys RetryInterval0, RetryFactor, RetryIntervalMax.

    Returns:
        None.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError naming the first missing or non-positive key (config validation catches this at startup).
    Design: Set B retry-and-backoff.md step 1 (start-up validation refuses a zero or negative interval).
    """
    for key in RETRY_CONFIG_KEYS:
        if key not in retry_config:
            raise ValueError("retry_config is missing " + key)
        if retry_config[key] <= 0:
            raise ValueError("retry_config " + key + " must be positive")


def next_backoff(previous_interval_ms, channel_index, now_ms, retry_config):
    """
    Compute when a failed request may be sent again, and the interval after that.

    Args:
        previous_interval_ms (int): interval used for this attempt (RetryInterval0 on the first failure).
        channel_index (int): 0-based channel number, spreads channels apart (97 ms each).
        now_ms (int): wall clock, epoch milliseconds.
        retry_config (dict): keys RetryInterval0, RetryFactor, RetryIntervalMax (ms).

    Returns:
        tuple (not_before_ms, next_interval_ms): not_before = now + interval + channel_index x 97;
        next interval = the smaller of interval x factor and the cap.

    Side effects: none.  Tags written: none.
    Errors: raises ValueError if retry_config is missing a key or holds a non-positive value.
    Design: Set B retry-and-backoff.md step 3 (waits 1000, 2000, 4000, 8000, 16000, 30000 ms plus offset); HC-15.
    """
    _require_retry_config(retry_config)
    not_before_ms = now_ms + previous_interval_ms + channel_index * CHANNEL_OFFSET_MS
    grown_interval_ms = int(previous_interval_ms * retry_config["RetryFactor"])
    next_interval_ms = min(grown_interval_ms, retry_config["RetryIntervalMax"])
    return (not_before_ms, next_interval_ms)


def guard_not_before(not_before_ms, now_ms, interval_ms, retry_config):
    """
    Correct a not-before time that lies impossibly far ahead (the wall clock was stepped back).

    Args:
        not_before_ms (int): the stored earliest send time, epoch ms.
        now_ms (int): wall clock now, epoch ms.
        interval_ms (int): the request's current retry interval.
        retry_config (dict): keys RetryInterval0, RetryFactor, RetryIntervalMax (ms).

    Returns:
        int: not_before_ms unchanged, or now + interval when not_before is later than now + cap + interval.

    Side effects: none (the caller logs a line when the value changed).  Tags written: none.
    Errors: raises ValueError if retry_config is missing a key.
    Design: Set B retry-and-backoff.md step 9 (clock guard). ARCHITECT-REVIEW: the page says "RetryIntervalMax plus
    the offset"; the CORE-A order fixes the limit as now + cap + interval, which is what is built.
    """
    _require_retry_config(retry_config)
    latest_plausible_ms = now_ms + retry_config["RetryIntervalMax"] + interval_ms
    if not_before_ms > latest_plausible_ms:
        return now_ms + interval_ms
    return not_before_ms


def is_retried(class_id, is_poll):
    """
    Tell whether a request ending with this class is sent again.

    Args:
        class_id (int): reply class 1..12.
        is_poll (bool): True for a status or position poll (polls are never retried; the next due time is the retry).

    Returns:
        bool: True only for classes 5 and 8 on a non-poll request.

    Side effects: none.  Tags written: none.
    Errors: none.
    Design: Set B retry-and-backoff.md step 2; DS-IGN-03 D8 (polls are never retried).
    """
    if is_poll:
        return False
    return class_id in RETRIED_CLASSES
