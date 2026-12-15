"""
movulift.runtime.plcmock: explicit bench commands for the Lift1 Studio 5000 mock.

Target: Ignition 8.3, gateway/Perspective gateway-script scope, Jython 2.7.
Use from a button or gateway console. reset_cycle disables and clears the PLC state;
start_cycle resets, enables, and pulses Mock_Start; status reads all mock values.
"""
import time

DEFAULT_PROGRAM = "Lift1"
DEFAULT_BARCODE = "PALLET-1"
MIN_PULSE_MS = 50
MAX_PULSE_MS = 2000
DEFAULT_GRANT_WAIT_MS = 15000
GRANT_POLL_MS = 100


def _check_program(program):
	if program not in movulift.runtime.paths.PLC_MOCK_PROGRAMS:
		raise ValueError("unsupported PLC mock program " + repr(program))


def _delay_ms(milliseconds):
	bounded = max(MIN_PULSE_MS, min(MAX_PULSE_MS, int(milliseconds)))
	time.sleep(bounded / 1000.0)


def status(program=DEFAULT_PROGRAM):
	"""Return all mock values, or raise RuntimeError when any OPC read is bad."""
	_check_program(program)
	values, good = movulift.io.opcmock.read_program(program)
	if not good:
		raise RuntimeError("could not read every PLC mock tag for " + program)
	return values


def wait_for_pickup_grant(program=DEFAULT_PROGRAM, timeout_ms=DEFAULT_GRANT_WAIT_MS):
	"""Wait until Ignition/MOVU has published a pickup MissionReady to LiftOUT."""
	_check_program(program)
	timeout = max(GRANT_POLL_MS, int(timeout_ms))
	deadline = time.time() + (timeout / 1000.0)
	last_values = None
	while time.time() < deadline:
		last_values, good = movulift.io.opcmock.read_mission(program)
		if good and bool(last_values.get("MissionReady")):
			return last_values
		time.sleep(GRANT_POLL_MS / 1000.0)
	phase = last_values.get("Phase") if last_values else None
	raise RuntimeError("pickup grant not published to PLC within {0} ms (phase={1})".format(
		timeout, phase))


def reset_cycle(program=DEFAULT_PROGRAM, pulse_ms=250):
	"""Reset the PLC mock and discard stale retained Ignition state for this area."""
	_check_program(program)
	if not movulift.io.opcmock.write_program(program, {
			"Mock_Enable": False, "Mock_Start": False,
			"Mock_AutoCycle": False, "Mock_Reset": True}):
		raise RuntimeError("could not assert PLC mock reset for " + program)
	_delay_ms(pulse_ms)
	if not movulift.io.opcmock.write_program(program, {"Mock_Reset": False}):
		raise RuntimeError("could not clear PLC mock reset for " + program)
	if not movulift.io.opcmock.write_pallet_delete(program, True):
		raise RuntimeError("could not assert PLC pallet-delete command for " + program)
	_delay_ms(pulse_ms)
	if not movulift.io.opcmock.write_pallet_delete(program, False):
		raise RuntimeError("could not clear PLC pallet-delete command for " + program)
	if not movulift.io.opcmock.write_barcode(program, "", 0):
		raise RuntimeError("could not clear PLC mock barcode for " + program)
	_reset_gateway_legs()
	_delay_ms(pulse_ms)
	return status(program)


def start_cycle(program=DEFAULT_PROGRAM, auto_cycle=False, reset=True, pulse_ms=250,
		grant_wait_ms=DEFAULT_GRANT_WAIT_MS):
	"""
	Reset, enable and pulse Start for the PLC mock.

	The PLC routine performs the conveyor-to-lift sequence and reports progress
	through Mock_Busy, Mock_Complete, Mock_Error and Mock_State.
	"""
	_check_program(program)
	if reset:
		reset_cycle(program, pulse_ms)
	if not movulift.io.opcmock.write_barcode(program, DEFAULT_BARCODE, 1):
		raise RuntimeError("could not publish PLC mock barcode for " + program)
	wait_for_pickup_grant(program, grant_wait_ms)
	if not movulift.io.opcmock.write_program(program, {
			"Mock_Reset": False, "Mock_Enable": True,
			"Mock_AutoCycle": bool(auto_cycle), "Mock_Start": True}):
		raise RuntimeError("could not start PLC mock for " + program)
	_delay_ms(pulse_ms)
	if not movulift.io.opcmock.write_program(program, {"Mock_Start": False}):
		raise RuntimeError("could not clear PLC mock start pulse for " + program)
	return status(program)


def stop_cycle(program=DEFAULT_PROGRAM):
	"""Reset the mock so simulated LiftIN handshake bits are left clear."""
	_check_program(program)
	return reset_cycle(program)


def _reset_gateway_legs():
	"""Advance StartId so the gateway timer rebuilds all retained area states."""
	path = movulift.runtime.paths.run_member("StartId")
	((start_id, good),) = movulift.io.tagio.read_values([path])
	if not good or not isinstance(start_id, (int, type(2 ** 70))):
		raise RuntimeError("could not read Movu Run StartId")
	next_start_id = int(start_id) + 1
	if not movulift.io.tagio.write_values([(path, next_start_id)])[0]:
		raise RuntimeError("could not advance Movu Run StartId")
	return next_start_id


def reset_if_requested_from_plc():
	"""Clear gateway mission state while the PLC bench reset input is asserted."""
	values, good = movulift.io.opcmock.read_program(DEFAULT_PROGRAM)
	store = movulift.runtime.control._store()
	reset_level = bool(good and values.get("Mock_Reset"))
	previous = bool(store.get("mock_reset_seen"))
	store["mock_reset_seen"] = reset_level
	if not reset_level:
		return False
	if previous:
		return True
	store["areas"].pop(DEFAULT_PROGRAM, None)
	if not movulift.io.opcmock.write_pallet_delete(DEFAULT_PROGRAM, True):
		movulift.io.log.log("warn", "PLC mock reset could not clear conveyor pallet")
	if not movulift.io.opcmock.write_barcode(DEFAULT_PROGRAM, "", 0):
		movulift.io.log.log("warn", "PLC mock reset could not clear barcode inputs")
	return True

