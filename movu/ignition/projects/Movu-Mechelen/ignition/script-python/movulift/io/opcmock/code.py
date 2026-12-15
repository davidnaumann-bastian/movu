"""
movulift.io.opcmock: blocking OPC UA access for the bench-only Studio 5000 mock.

Target: Ignition 8.3, gateway scope, Jython 2.7. OPC paths are supplied by runtime.paths.
No writes are performed by this module unless a runtime command explicitly calls it.
"""


def read_program(program):
	"""Read every PLC mock member with quality, returning (values, good)."""
	paths = movulift.runtime.paths
	items = [paths.plc_mock_item(program, member) for member in paths.PLC_MOCK_MEMBERS]
	try:
		results = system.opc.readValues(paths.PLC_MOCK_OPC_SERVER, items)
	except movulift.io.log.boundary_errors() as error:
		description = movulift.io.log.describe_error(error)
		movulift.io.log.log("error", "PLC mock OPC read failed ({0}): {1}".format(description[0], description[1]))
		return ({}, False)
	if len(results) != len(items):
		movulift.io.log.log("error", "PLC mock OPC read returned {0} of {1} values".format(len(results), len(items)))
		return ({}, False)
	values = {}
	all_good = True
	for member, result in zip(paths.PLC_MOCK_MEMBERS, results):
		good = bool(result.quality.isGood())
		values[member] = result.value if good else None
		all_good = all_good and good
	return (values, all_good)


def read_mission(program):
	"""Read LiftOUT mission status used to gate mock pallet insertion."""
	paths = movulift.runtime.paths
	items = [paths.plc_mock_mission_item(program, member)
			 for member in paths.PLC_MOCK_MISSION_MEMBERS]
	try:
		results = system.opc.readValues(paths.PLC_MOCK_OPC_SERVER, items)
	except movulift.io.log.boundary_errors() as error:
		description = movulift.io.log.describe_error(error)
		movulift.io.log.log("error", "PLC mock mission read failed ({0}): {1}".format(
			description[0], description[1]))
		return ({}, False)
	if len(results) != len(items):
		return ({}, False)
	values = {}
	all_good = True
	for member, result in zip(paths.PLC_MOCK_MISSION_MEMBERS, results):
		good = bool(result.quality.isGood())
		values[member] = result.value if good else None
		all_good = all_good and good
	return (values, all_good)


def write_pallet_delete(program, value):
	"""Pulse the existing PLC HMI pallet-delete command without readback of the self-clearing input."""
	paths = movulift.runtime.paths
	item = paths.plc_mock_pallet_delete_item(program)
	try:
		quality = system.opc.writeValue(paths.PLC_MOCK_OPC_SERVER, item, bool(value))
	except movulift.io.log.boundary_errors() as error:
		description = movulift.io.log.describe_error(error)
		movulift.io.log.log("error", "PLC mock pallet delete write failed ({0}): {1}".format(
			description[0], description[1]))
		return False
	if not _write_good(quality):
		movulift.io.log.log("warn", "PLC mock pallet delete write bad quality: {0}".format(str(quality)))
		return False
	return True


def write_barcode(program, barcode, reason_code=1):
	"""Write one ASCII barcode into the PLC's two AB string tags."""
	paths = movulift.runtime.paths
	text = str(barcode or "")
	if len(text) > 64:
		raise ValueError("PLC mock barcode exceeds 64 characters")
	try:
		values = [ord(character) for character in text]
	except TypeError:
		raise ValueError("PLC mock barcode must be ASCII text")
	if any([value > 127 for value in values]):
		raise ValueError("PLC mock barcode must contain ASCII characters only")
	for root in paths.plc_mock_barcode_roots(program):
		for item, value in [(root + ".LEN", len(values))] + [
				(root + ".DATA[" + str(index) + "]", byte)
				for index, byte in enumerate(values)]:
			try:
				quality = system.opc.writeValue(paths.PLC_MOCK_OPC_SERVER, item, value)
			except movulift.io.log.boundary_errors() as error:
				description = movulift.io.log.describe_error(error)
				movulift.io.log.log("error", "PLC mock barcode write failed for {0} ({1}): {2}".format(
					item, description[0], description[1]))
				return False
			if not _write_good(quality):
				movulift.io.log.log("warn", "PLC mock barcode write bad quality: {0} ({1})".format(
					item, str(quality)))
				return False
	try:
		quality = system.opc.writeValue(
			paths.PLC_MOCK_OPC_SERVER, paths.plc_mock_reason_item(program), int(reason_code))
	except movulift.io.log.boundary_errors() as error:
		description = movulift.io.log.describe_error(error)
		movulift.io.log.log("error", "PLC mock reason write failed ({0}): {1}".format(
			description[0], description[1]))
		return False
	return _write_good(quality)





def _write_good(result):
	"""Normalize either a QualityCode or a QualifiedValue returned by writeValues."""
	quality = getattr(result, "quality", result)
	is_good = getattr(quality, "isGood", None)
	if is_good is not None:
		return bool(is_good())
	code = getattr(quality, "code", None)
	return bool(code == 0)


def write_program(program, values):
	"""Write selected PLC mock members and verify their committed values."""
	paths = movulift.runtime.paths
	items = []
	writes = []
	for member in paths.PLC_MOCK_MEMBERS:
		if member in values:
			items.append(paths.plc_mock_item(program, member))
			writes.append(values[member])
	if not items:
		return True
	for item, requested in zip(items, writes):
		try:
			quality = system.opc.writeValue(paths.PLC_MOCK_OPC_SERVER, item, requested)
		except movulift.io.log.boundary_errors() as error:
			description = movulift.io.log.describe_error(error)
			movulift.io.log.log("error", "PLC mock OPC write failed for {0} ({1}): {2}".format(
				item, description[0], description[1]))
			return False
		if not _write_good(quality):
			movulift.io.log.log("warn", "PLC mock OPC write bad quality: {0} ({1})".format(
				item, str(quality)))
			return False
		try:
			result = system.opc.readValue(paths.PLC_MOCK_OPC_SERVER, item)
		except movulift.io.log.boundary_errors() as error:
			description = movulift.io.log.describe_error(error)
			movulift.io.log.log("error", "PLC mock OPC readback failed for {0} ({1}): {2}".format(
				item, description[0], description[1]))
			return False
		if not result.quality.isGood() or result.value != requested:
			movulift.io.log.log("warn", "PLC mock OPC write did not commit: {0} expected={1} actual={2}".format(
				item, requested, result.value if result.quality.isGood() else "<bad quality>"))
			return False
	return True

