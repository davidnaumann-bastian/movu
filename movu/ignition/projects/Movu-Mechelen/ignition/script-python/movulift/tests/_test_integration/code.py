"""Integration tests for the live Ignition gateway and local Mockoon service."""

import unittest


class MovuGatewayIntegrationTests(unittest.TestCase):
	"""Exercise configuration, tags, and HTTP through the deployed gateway."""

	def setUp(self):
		"""Read the active configuration and require an enabled bench channel."""
		self.config = movulift.runtime.control.read_config()
		problems = movulift.core.config.validate_config(self.config)
		self.assertEqual([], problems, "Gateway configuration is invalid: " + repr(problems))
		site = self.config.get("Site", {})
		if not site.get("Name", "").startswith("bench"):
			raise unittest.SkipTest(
				"Movu integration tests only run against a bench site"
			)
		self.channels = [
			(name, channel)
			for name, channel in sorted(self.config["Channel"].items())
			if channel.get("Enabled") is True
		]
		if not self.channels:
			self.fail("No enabled Movu channel is configured")
		lift_areas = [
			(name, area)
			for name, area in sorted(self.config["Area"].items())
			if area.get("Enabled") is True and area.get("Kind") == "lift"
		]
		if not lift_areas:
			self.fail("No enabled lift area is configured")
		self.area_name, self.area = lift_areas[0]
		self.channel_name = self.area["Channel"]
		self.channel = self.config["Channel"][self.channel_name]

	def _send(self, route_key, body_text=""):
		"""Send a route through the same HTTP adapter used by the worker."""
		route = movulift.core.routes.ROUTES[route_key]
		return movulift.io.http.send(
			self.channel_name,
			self.channel,
			route["method"],
			route["path"],
			body_text,
			movulift.runtime.paths.global_http_client_key(self.channel_name)
		)

	def _assert_success(self, route_key, body_text=""):
		"""Assert transport, parsing, status, and classifier success."""
		result = self._send(route_key, body_text)
		self.assertEqual("none", result["transport_outcome"], result["detail"])
		self.assertFalse(result["body_truncated"])
		self.assertFalse(result["parse_failed"])
		self.assertTrue(
			200 <= result["status_code"] < 300,
			"{0} returned HTTP {1}: {2}".format(
				route_key, result["status_code"], result["body_text"]
			)
		)
		verdict = movulift.core.classify.classify(
			result["status_code"],
			result["transport_outcome"],
			result["body_truncated"],
			result["parse_failed"]
		)
		self.assertEqual(1, verdict["class_id"])
		return result

	def test_gateway_config_and_runtime_tags_are_readable(self):
		"""The deployed tag model agrees with the pure configuration reader."""
		paths = [
			movulift.runtime.paths.run_member("ConfigValid"),
			movulift.runtime.paths.run_member("ConfigErrors"),
			movulift.runtime.paths.run_member("Generation"),
		]
		values = movulift.io.tagio.read_values(paths)
		self.assertTrue(all(good for value, good in values))
		self.assertTrue(values[0][0])
		self.assertEqual("", values[1][0])
		self.assertTrue(values[2][0] > 0)

	def test_mockoon_health_contract_through_gateway_http_adapter(self):
		"""The real HTTP client decodes Mockoon's health response."""
		result = self._assert_success("health")
		health, error = movulift.core.replies.parse_health(result["parsed"])
		self.assertEqual(0, error)
		self.assertIn(health["ApiStatus"], ("Healthy", "Degraded", "Unhealthy"))
		self.assertIsInstance(health["Checks"], list)

	def test_all_movu_request_routes_are_reachable(self):
		"""Every route used by the worker accepts a deterministic contract body."""
		lift_id = self.area["LiftId"]
		position = self.area["Pos"][0]["Name"]
		mission = "42"
		bodies = [
			("lift-pickup", movulift.core.body.build_lift_pickup(lift_id)[0]),
			("lift-delivery", movulift.core.body.build_lift_delivery(
				lift_id, "INTEGRATION-PALLET"
			)[0]),
			("mission-validation", movulift.core.body.build_checkpoint(
				mission, lift_id, position, "Success", 0, ""
			)[0]),
			("lift-moved", movulift.core.body.build_checkpoint(
				mission, lift_id, position, "Success", 0, ""
			)[0]),
			("mission-result", movulift.core.body.build_checkpoint(
				mission, lift_id, position, "Success", 0, ""
			)[0]),
			("lift-status-update", movulift.core.body.build_lift_status_update(
				lift_id, "Running", False, False, "integration"
			)[0]),
			("position-status", movulift.core.body.build_position_status(
				position, "Empty", "", "", ""
			)[0]),
			("position-state-changed", movulift.core.body.build_position_state_changed(
				position, "Inbound", True, "integration"
			)[0]),
			("lift-load-moved", movulift.core.body.build_lift_load_moved(
				"INTEGRATION-PALLET", position, "ManualMove", lift_id
			)[0]),
		]
		for route_key, body_text in bodies:
			self.assertIsNotNone(body_text, route_key)
			self._assert_success(route_key, body_text)

	def test_lift_pickup_reply_matches_parser_contract(self):
		"""The Mockoon mission reply is compatible with the core parser."""
		result = self._assert_success(
			"lift-pickup",
			movulift.core.body.build_lift_pickup(self.area["LiftId"])[0]
		)
		fields, error = movulift.core.replies.parse_mission(result["parsed"])
		self.assertEqual(0, error)
		self.assertTrue(int(fields["MissionId"]) > 0)
		self.assertIn(fields["HandlingType"], (1, 2, 3))
