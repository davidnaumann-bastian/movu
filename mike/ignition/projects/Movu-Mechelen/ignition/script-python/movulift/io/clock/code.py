"""
movulift.io.clock: the one wall clock of the integration layer, in integer epoch milliseconds.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (io.clock), D7 (clock guard lives in core.retry); Set B retry-and-backoff.md step 9 and
reference/ignition-facts.md 2.6 ("system.date.now() returns a java.util.Date"; no monotonic clock) (pin 6bf2802);
S0_FACTS.md Q6 (GATEWAY-OBSERVED 8.3.11: toMillis gives epoch ms).
Used by: movulift.runtime.worker, movulift.runtime.apply, movulift.runtime.control, movulift.io.http.
Tags read/written: none.
"""


def now_ms():
    """
    Read the gateway wall clock as an integer count of epoch milliseconds.

    Args: none.

    Returns:
        int (Jython: int or long): milliseconds since 1970-01-01 UTC.

    Side effects: none.  Tags written: none.
    Errors: none expected; a failure of system.date.now() propagates to the caller's run guard.
    Design: Set B DP-21 (clock source = system.date.now()). Conversion OBSERVED on movu-bench 8.3.11 (S0_FACTS.md Q6,
    run 2026-12-11_stage-a-24h): system.date.toMillis(system.date.now()) gives epoch ms on the same clock as
    java.lang.System.currentTimeMillis(). This is a wall clock: a clock step moves it (core.retry.guard_not_before).
    """
    return int(system.date.toMillis(system.date.now()))
