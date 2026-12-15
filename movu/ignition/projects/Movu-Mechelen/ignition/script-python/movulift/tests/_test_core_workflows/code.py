"""Unit tests for Movu pure requester and polling workflows."""

import unittest


LIFT_ID = "WH1INBLFT001"


class MovuStatusWorkflowUnitTests(unittest.TestCase):
	"""Verify heartbeat and health state machines without tag I/O."""

	def _idle_record(self):
		"""Return a free request record."""
		return {"State": "Idle", "Class": 0, "HttpStatus": 0, "Code": 0}

	def test_heartbeat_submits_once_then_releases_finished_record(self):
		"""A due heartbeat submits exact route data and accounts for completion."""
		inputs = {
			"IN": {
				"LiftStatus": 2,
				"EStopPulled": False,
				"AlarmActive": False,
			},
			"requests": {
				"status": self._idle_record(),
			},
		}
		config = {
			"LiftId": LIFT_ID,
			"HeartbeatInterval": 500,
		}
		state, actions = movulift.core.status.step_status(
			movulift.core.status.initial_status_state(),
			inputs,
			config,
			1000
		)
		self.assertEqual("waiting", state["Phase"])
		self.assertEqual(1500, state["NextHeartbeatMs"])
		self.assertEqual("lift-status-update", actions[0][2])
		self.assertIn('"currentStatus":"Running"', actions[0][3])
		inputs["requests"]["status"] = {
			"State": "Done",
			"Class": 1,
			"HttpStatus": 200,
			"Code": 0,
		}
		state, actions = movulift.core.status.step_status(
			state, inputs, config, 1100
		)
		self.assertEqual("releasing", state["Phase"])
		self.assertEqual(1, state["HbCount"])
		self.assertEqual(0, state["HbConsecFails"])
		self.assertIn(("release", "status"), actions)

	def test_heartbeat_bad_status_holds_alarm_without_submitting(self):
		"""Unreadable machine status produces a build hold, not an HTTP call."""
		state, actions = movulift.core.status.step_status(
			movulift.core.status.initial_status_state(),
			{
				"IN": {
					"LiftStatus": 0,
					"EStopPulled": False,
					"AlarmActive": False,
				},
				"requests": {"status": self._idle_record()},
			},
			{"LiftId": LIFT_ID, "HeartbeatInterval": 500},
			1000
		)
		self.assertEqual("idle", state["Phase"])
		self.assertEqual(1, state["HbFailCount"])
		self.assertTrue(state["HbBuildHeld"])
		self.assertEqual(("alarm", "HbBuild", "fail", 9043), actions[0])

	def test_heartbeat_422_is_held_but_eventual_success_clears_it(self):
		"""A completed 422 remains visible until a later completed non-422."""
		initial = movulift.core.status.initial_status_state()
		initial["Phase"] = "waiting"
		state, actions = movulift.core.status.step_status(
			initial,
			{"requests": {"status": {
				"State": "Error",
				"Class": 2,
				"HttpStatus": 422,
				"Code": 9064,
			}}},
			{"LiftId": LIFT_ID, "HeartbeatInterval": 500},
			1000
		)
		self.assertTrue(state["HbReply422Held"])
		self.assertIn(("alarm", "HbReply422", "fail", 422), actions)
		state["Phase"] = "waiting"
		state, actions = movulift.core.status.step_status(
			state,
			{"requests": {"status": {
				"State": "Done",
				"Class": 1,
				"HttpStatus": 200,
				"Code": 0,
			}}},
			{"LiftId": LIFT_ID, "HeartbeatInterval": 500},
			2000
		)
		self.assertFalse(state["HbReply422Held"])
		self.assertIn(("alarm", "HbReply422", "ok", 0), actions)

	def test_health_result_changes_service_health_only_when_call_ends(self):
		"""Backoff preserves the last result; 2xx and errors publish true/false."""
		state = movulift.core.status.initial_health_state()
		inputs = {"requests": {"health": self._idle_record()}}
		config = {"HealthInterval": 2000}
		state, actions = movulift.core.status.step_health(
			state, inputs, config, 1000
		)
		self.assertEqual("waiting", state["Phase"])
		self.assertIn(("submit", "health", "health", "", -1), actions)
		state["ServiceHealthy"] = True
		inputs["requests"]["health"] = {
			"State": "Backoff",
			"Class": 0,
			"HttpStatus": 0,
			"Code": 9063,
		}
		state, actions = movulift.core.status.step_health(
			state, inputs, config, 1100
		)
		self.assertTrue(state["ServiceHealthy"])
		self.assertEqual([], actions)
		inputs["requests"]["health"] = {
			"State": "Error",
			"Class": 3,
			"HttpStatus": 400,
			"Code": 9065,
		}
		state, actions = movulift.core.status.step_health(
			state, inputs, config, 1200
		)
		self.assertFalse(state["ServiceHealthy"])
		self.assertEqual(1, state["HealthFailCount"])
		self.assertIn(("release", "health"), actions)


class MovuLoadMovedWorkflowUnitTests(unittest.TestCase):
	"""Verify the operator request handshake without writing tags."""

	def _inputs(self):
		"""Return a complete, good-quality load-moved request."""
		return {
			"lift_in": {
				"AutoMode": True,
				"LoadPresent": True,
				"LoadCurrentPosition": "POS-A",
				"LoadCurrentBarcode": "PALLET-1",
				"LoadLastSentPosition": "POS-B",
				"LoadLastSentBarcode": "PALLET-1",
				"LoadMoved_Req": True,
				"LoadMoved_Decline": False,
				"LoadMoved_ReasonCode": 1,
			},
			"lift_out": {
				"LoadMovedPrompt": False,
				"LoadMoved_Done": False,
				"LoadMoved_Failure": False,
			},
			"mission_owner": "",
			"request": {"State": "Idle", "Class": 0, "HttpStatus": 0},
		}

	def test_valid_request_submits_once_and_waits_for_completion(self):
		"""A valid held request creates one deterministic API submission."""
		state, actions = movulift.core.loadmoved.step_load_moved(
			None, self._inputs(), {"LiftId": LIFT_ID}, 1000
		)
		self.assertEqual("requested", state["phase"])
		submits = [action for action in actions if action[0] == "submit"]
		self.assertEqual(1, len(submits))
		self.assertEqual("lift-load-moved", submits[0][2])
		self.assertIn('"barcode":"PALLET-1"', submits[0][3])
		state, actions = movulift.core.loadmoved.step_load_moved(
			state, self._inputs(), {"LiftId": LIFT_ID}, 1100
		)
		self.assertEqual([], [action for action in actions if action[0] == "submit"])

	def test_bad_quality_waits_without_consuming_request(self):
		"""A held request waits for trustworthy input rather than refusing early."""
		inputs = self._inputs()
		inputs["lift_in"]["LoadCurrentBarcode"] = None
		state, actions = movulift.core.loadmoved.step_load_moved(
			None, inputs, {"LiftId": LIFT_ID}, 1000
		)
		self.assertEqual("idle", state["phase"])
		self.assertFalse(state["request_handled"])
		self.assertEqual([], actions)

	def test_active_mission_refuses_and_preserves_handshake_result(self):
		"""Mission ownership blocks a load-moved report with operator-facing text."""
		inputs = self._inputs()
		inputs["mission_owner"] = "pickup"
		state, actions = movulift.core.loadmoved.step_load_moved(
			None, inputs, {"LiftId": LIFT_ID}, 1000
		)
		self.assertEqual("result", state["phase"])
		self.assertTrue(state["request_handled"])
		self.assertIn(
			("write", "LiftOUT/LoadMoved_Failure", True), actions
		)
		error_writes = [
			action[2] for action in actions
			if action[:2] == ("write", "LiftOUT/LoadMoved_Error")
		]
		self.assertEqual("", error_writes[0])
		self.assertTrue(error_writes[-1].startswith("9057:"))

	def test_completed_success_sets_done_then_releases(self):
		"""A 2xx completion writes Done and frees the channel record."""
		state, actions = movulift.core.loadmoved.step_load_moved(
			None, self._inputs(), {"LiftId": LIFT_ID}, 1000
		)
		inputs = self._inputs()
		inputs["request"] = {
			"State": "Done",
			"Class": 1,
			"HttpStatus": 200,
		}
		state, actions = movulift.core.loadmoved.step_load_moved(
			state, inputs, {"LiftId": LIFT_ID}, 1100
		)
		self.assertEqual("result", state["phase"])
		self.assertIn(("write", "LiftOUT/LoadMoved_Done", True), actions)
		self.assertIn(("event", "load.moved.sent", 200, "", -1), actions)
		self.assertIn(("release", "loadmoved"), actions)
