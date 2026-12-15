"""Unit tests for Movu request bodies, reply parsers, and mission validation."""

import unittest


LIFT_ID = "WH1INBLFT001"
POSITION = "WH1INBLPD001001001"


class MovuBodyBuilderUnitTests(unittest.TestCase):
	"""Verify exact request bytes and fail-closed body validation."""

	def test_all_request_builders_return_contract_key_order(self):
		"""Request bodies match the service contract without accidental key drift."""
		body = movulift.core.body
		self.assertEqual(
			('{"liftIdentifier":"WH1INBLFT001","barcode":""}', 0),
			body.build_lift_pickup(LIFT_ID)
		)
		self.assertEqual(
			('{"liftIdentifier":"WH1INBLFT001","barcode":"PALLET-1"}', 0),
			body.build_lift_delivery(LIFT_ID, "PALLET-1")
		)
		self.assertEqual(
			('{"missionId":42,"liftIdentifier":"WH1INBLFT001",'
			 '"position":"WH1INBLPD001001001","result":"Success"}', 0),
			body.build_checkpoint(42, LIFT_ID, POSITION, "Success", 0, None)
		)
		self.assertEqual(
			('{"missionId":42,"liftIdentifier":"WH1INBLFT001",'
			 '"position":"WH1INBLPD001001001","result":"Failure",'
			 '"errorDetails":[{"errorCode":"9053","message":"stalled"}]}', 0),
			body.build_checkpoint(
				"42", LIFT_ID, POSITION, "Failure", 9053, "stalled"
			)
		)
		self.assertEqual(
			('{"liftIdentifier":"WH1INBLFT001","currentStatus":"Running",'
			 '"eStopPulled":false,"alarmActive":false}', 0),
			body.build_lift_status_update(
				LIFT_ID, "Running", False, False, None
			)
		)
		self.assertEqual(
			('{"position":"WH1INBLPD001001001","currentStatus":"Occupied",'
			 '"liftIdentifier":"WH1INBLFT001","barcode":"PALLET-1","message":"Ready"}', 0),
			body.build_position_status(
				POSITION, "Occupied", "PALLET-1", "Ready", LIFT_ID
			)
		)
		self.assertEqual(
			('{"barcode":"PALLET-1","liftIdentifier":"WH1INBLFT001",'
			 '"position":"WH1INBLPD001001001","reason":"ManualMove"}', 0),
			body.build_lift_load_moved(
				"PALLET-1", POSITION, "ManualMove", LIFT_ID
			)
		)
		self.assertEqual(
			('{"position":"WH1INBLPD001001001","direction":"Outbound",'
			 '"enabled":true,"message":""}', 0),
			body.build_position_state_changed(POSITION, 2, True, None)
		)

	def test_optional_fields_are_omitted_only_for_contracted_blank_values(self):
		"""Blank nullable fields use the route-specific omission behavior."""
		status_body = movulift.core.body.build_lift_status_update(
			LIFT_ID, "Stopped", True, False, ""
		)[0]
		position_body = movulift.core.body.build_position_status(
			POSITION, "Empty", "", "", ""
		)[0]
		failure_body = movulift.core.body.build_checkpoint(
			42, LIFT_ID, "", "Failure", 9053, ""
		)[0]
		self.assertNotIn('"message"', status_body)
		self.assertEqual(
			'{"position":"WH1INBLPD001001001","currentStatus":"Empty"}',
			position_body
		)
		self.assertNotIn('"message"', failure_body)
		self.assertIn('"position":""', failure_body)

	def test_invalid_build_inputs_return_codes_without_bodies(self):
		"""Malformed or overlong input is never cut or sent."""
		body = movulift.core.body
		self.assertEqual((None, 9042), body.build_lift_pickup("bad"))
		self.assertEqual((None, 9042), body.build_lift_delivery(LIFT_ID, ""))
		self.assertEqual(
			(None, 9042),
			body.build_checkpoint(0, LIFT_ID, POSITION, "Success", 0, "")
		)
		self.assertEqual(
			(None, 9043),
			body.build_lift_status_update(LIFT_ID, "Unknown", False, False, "")
		)
		self.assertEqual(
			(None, 9031),
			body.build_position_status(POSITION, "Occupied", "x" * 65, "", LIFT_ID)
		)
		self.assertEqual(
			(None, 9057),
			body.build_lift_load_moved("x", POSITION, "x" * 33, LIFT_ID)
		)
		self.assertEqual(
			(None, 9058),
			body.build_position_state_changed(POSITION, 3, True, "")
		)


class MovuReplyParserUnitTests(unittest.TestCase):
	"""Verify strict service reply schemas and machine mappings."""

	def test_mission_reply_preserves_large_id_and_maps_handling_type(self):
		"""A decoded mission becomes exact machine-facing fields."""
		fields, error = movulift.core.replies.parse_mission({
			"missionId": 9223372036854775807,
			"destination": POSITION,
			"intendedDelivery": POSITION,
			"handlingType": "LoadedShuttle",
			"ignored": "value",
		})
		self.assertEqual(0, error)
		self.assertEqual("9223372036854775807", fields["MissionId"])
		self.assertEqual(3, fields["HandlingType"])
		self.assertFalse(fields["Truncated"])

	def test_mission_reply_rejects_missing_wrong_and_unknown_values(self):
		"""Missing fields, string IDs, unknown handling, and bool IDs are refused."""
		parse = movulift.core.replies.parse_mission
		base = {
			"missionId": 1,
			"destination": POSITION,
			"intendedDelivery": POSITION,
			"handlingType": "Pallet",
		}
		missing = dict(base)
		del missing["handlingType"]
		self.assertEqual(9045, parse(missing)[1])
		string_id = dict(base)
		string_id["missionId"] = "1"
		self.assertEqual(9046, parse(string_id)[1])
		unknown = dict(base)
		unknown["handlingType"] = "Box"
		self.assertEqual(9047, parse(unknown)[1])

	def test_unprocessable_reply_supports_object_and_string_routes(self):
		"""422 schemas are route-specific and preserve safe messages."""
		parse = movulift.core.replies.parse_unprocessable
		object_fields, error = parse({
			"reason": "Hold",
			"message": "position busy",
		}, "lift-pickup")
		string_fields, string_error = parse(
			"position unavailable", "mission-validation"
		)
		self.assertEqual(0, error)
		self.assertEqual(2, object_fields["Reason"])
		self.assertTrue(object_fields["HasMessage"])
		self.assertEqual(0, string_error)
		self.assertEqual("position unavailable", string_fields["Message"])
		self.assertEqual(9051, parse({"reason": "Other"}, "lift-pickup")[1])
		self.assertEqual(9048, parse("x" * 257, "health")[1])

	def test_health_and_position_replies_are_strict(self):
		"""Health checks and position details cannot carry malformed values."""
		replies = movulift.core.replies
		health, error = replies.parse_health({
			"apiStatus": "Healthy",
			"healthChecks": [{
				"name": "database",
				"status": "Healthy",
			}],
		})
		position, position_error = replies.parse_position_status({
			"disabled": True,
			"barcode": None,
		})
		self.assertEqual(0, error)
		self.assertEqual("Healthy", health["ApiStatus"])
		self.assertEqual(0, position_error)
		self.assertTrue(position["Disabled"])
		self.assertFalse(position["HasBarcode"])
		self.assertEqual(
			9034,
			replies.parse_position_status({"disabled": 1})[1]
		)


class MovuMissionValidationUnitTests(unittest.TestCase):
	"""Verify destination decoding and runtime refusal guards."""

	def _area(self):
		"""Return one configured lift position."""
		return {
			"LiftId": LIFT_ID,
			"Positions": [{
				"Name": POSITION,
				"Enabled": True,
				"Side": 1,
				"DefaultDirection": 2,
			}],
		}

	def _mission(self, leg_kind="pickup"):
		"""Return a structurally valid mission."""
		intended = POSITION if leg_kind == "deliver" else ""
		return {
			"MissionId": "42",
			"Destination": POSITION,
			"IntendedDelivery": intended,
			"HandlingType": 1,
			"Truncated": False,
		}

	def _lift_inputs(self):
		"""Return healthy lift inputs with a ready pickup position."""
		return {
			"EStopPulled": False,
			"AlarmActive": False,
			"LiftStatus": 2,
			"AutoMode": True,
			"Position": {
				"Alive": True,
				"State": 3,
				"Full": False,
				"PalletPresent": False,
				"CurrentDirection": 2,
				"DefaultDirection": 2,
				"DirCheck": True,
				"Role": 1,
				"DirChgAllowed": True,
				"RequireCNV": False,
				"RequireAOR": False,
				"RequestActive": False,
				"HmiRequest": False,
				"SendReq": False,
				"RestoreState": 0,
			},
		}

	def test_destination_decodes_only_this_configured_lift(self):
		"""Names decode to slot and identity or return a specific refusal."""
		decoded, error = movulift.core.mission.decode_destination(
			POSITION, LIFT_ID, self._area()["Positions"]
		)
		self.assertEqual(0, error)
		self.assertEqual(1, decoded["Pos"])
		self.assertEqual(0, decoded["PosIdx"])
		self.assertEqual(
			9126,
			movulift.core.mission.decode_destination(
				POSITION, "WH1INBLFT999", self._area()["Positions"]
			)[1]
		)

	def test_valid_pickup_and_delivery_pass_mission_validation(self):
		"""Healthy machine and position inputs permit both leg kinds."""
		mission = movulift.core.mission
		pickup = mission.validate_mission(
			self._mission("pickup"), "pickup", self._area(), self._lift_inputs()
		)
		inputs = self._lift_inputs()
		inputs["Position"]["State"] = 2
		inputs["Position"]["CurrentDirection"] = 1
		delivery = mission.validate_mission(
			self._mission("deliver"), "deliver", self._area(), inputs
		)
		self.assertEqual((True, 0, ""), pickup)
		self.assertEqual((True, 0, ""), delivery)

	def test_delivery_rejects_intended_destination_mismatch_first(self):
		"""Guard order prevents a wrong delivery from advancing."""
		mission_fields = self._mission("deliver")
		mission_fields["IntendedDelivery"] = "WH1INBLPD001001002"
		ok, code, text = movulift.core.mission.validate_mission(
			mission_fields, "deliver", self._area(), self._lift_inputs()
		)
		self.assertFalse(ok)
		self.assertEqual(9079, code)
		self.assertTrue(text.startswith("9079:"))

	def test_position_and_lift_guards_fail_closed(self):
		"""Missing link, estop, source state, and invalid mode are refusals."""
		guard = movulift.core.mission.guard_mission
		inputs = self._lift_inputs()
		inputs["EStopPulled"] = True
		self.assertEqual(9091, guard("pickup", self._mission(), inputs)[0])
		inputs = self._lift_inputs()
		inputs["Position"]["Alive"] = False
		self.assertEqual(9075, guard("pickup", self._mission(), inputs)[0])
		inputs = self._lift_inputs()
		inputs["Position"]["State"] = 2
		self.assertEqual(9074, guard("pickup", self._mission(), inputs)[0])
		inputs = self._lift_inputs()
		inputs["Position"]["CurrentDirection"] = 0
		inputs["Position"]["DefaultDirection"] = 0
		self.assertEqual(9076, guard("pickup", self._mission(), inputs)[0])

	def test_direction_change_is_reported_without_being_performed(self):
		"""The pure guard reports a permitted change and the caller owns I/O."""
		inputs = self._lift_inputs()
		inputs["Position"]["CurrentDirection"] = 1
		code, needs_change, direction = movulift.core.mission.guard_mission(
			"pickup", self._mission(), inputs
		)
		self.assertEqual(0, code)
		self.assertTrue(needs_change)
		self.assertEqual(2, direction)

	def test_destination_target_uses_configured_side_and_effective_mode(self):
		"""Machine outputs carry the decoded slot, side, and fallback direction."""
		target = movulift.core.mission.destination_target(
			self._mission(), self._area()
		)
		self.assertEqual(0, target["DestPosIdx"])
		self.assertEqual(1, target["DestSide"])
		self.assertEqual(2, target["DestMode"])
