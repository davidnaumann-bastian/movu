"""Unit tests for Movu core text, retry, event, alarm, and configuration primitives."""

import unittest


class MovuTextAndTableUnitTests(unittest.TestCase):
	"""Verify deterministic primitives used by requests and journals."""

	def test_json_string_escapes_quotes_backslashes_and_controls(self):
		"""JSON text uses one deterministic escape path."""
		self.assertEqual(
			'"quote \\" slash \\\\ newline \\u000a"',
			movulift.core.jtext.json_str('quote " slash \\ newline \n')
		)

	def test_json_string_rejects_non_text(self):
		"""Request builders cannot accidentally stringify non-text values."""
		self.assertRaises(TypeError, movulift.core.jtext.json_str, 123)

	def test_int64_text_accepts_boundaries_and_rejects_unsafe_forms(self):
		"""Mission identifiers remain exact decimal int64 text."""
		jtext = movulift.core.jtext
		self.assertEqual("-9223372036854775808", jtext.int64_text(-9223372036854775808))
		self.assertEqual("9223372036854775807", jtext.int64_text("9223372036854775807"))
		self.assertIsNone(jtext.int64_text("9223372036854775808"))
		self.assertIsNone(jtext.int64_text("007"))
		self.assertIsNone(jtext.int64_text(1.5))
		self.assertIsNone(jtext.int64_text(True))

	def test_cap_text_marks_truncation_within_limit(self):
		"""Externally supplied log text is bounded and visibly shortened."""
		jtext = movulift.core.jtext
		self.assertEqual("abc", jtext.cap_text("abc", 10))
		self.assertEqual("abc...", jtext.cap_text("abcdefghi", 6))
		self.assertEqual("ab", jtext.cap_text("abcdef", 2))
		self.assertRaises(ValueError, jtext.cap_text, "abc", -1)

	def test_ascii_upper_alnum_is_strict_ascii(self):
		"""Identifiers reject lowercase, punctuation, Unicode, and empty values."""
		jtext = movulift.core.jtext
		self.assertTrue(jtext.is_ascii_upper_alnum("WH1INBLFT001"))
		self.assertFalse(jtext.is_ascii_upper_alnum("lower"))
		self.assertFalse(jtext.is_ascii_upper_alnum("A-1"))
		self.assertFalse(jtext.is_ascii_upper_alnum(""))
		self.assertFalse(jtext.is_ascii_upper_alnum(u"\u00c9"))

	def test_classifier_table_is_complete_and_priority_ordered(self):
		"""Every classifier input is covered and the fixed probes still match."""
		self.assertEqual([], movulift.core.classify.check_coverage())
		without_422 = tuple(
			row for row in movulift.core.codes.CLASS_ROWS
			if row[movulift.core.codes.ROW_NAME] != "HTTP422"
		)
		self.assertTrue(movulift.core.classify.check_coverage(without_422))

	def test_classifier_first_match_drives_status_and_transport_behavior(self):
		"""Specific statuses override generic ranges and retries are explicit."""
		classify = movulift.core.classify.classify
		success = classify(204, "none", False, False)
		unprocessable = classify(422, "none", False, False)
		server_error = classify(502, "none", False, False)
		no_response = classify(0, "watchdog", False, False)
		truncated = classify(200, "none", True, False)
		self.assertEqual(1, success["class_id"])
		self.assertEqual("HTTP422", unprocessable["row_name"])
		self.assertTrue(server_error["retry"])
		self.assertTrue(server_error["unknown"])
		self.assertEqual(9061, no_response["code"])
		self.assertEqual(10, truncated["class_id"])
		self.assertRaises(ValueError, classify, 200, "unknown", False, False)

	def test_retry_backoff_is_bounded_and_poll_requests_do_not_repeat(self):
		"""Workers get deterministic, bounded backoff and poll policy."""
		retry_config = {
			"RetryInterval0": 1000,
			"RetryFactor": 2,
			"RetryIntervalMax": 30000,
		}
		not_before, next_interval = movulift.core.retry.next_backoff(
			16000, 2, 100000, retry_config
		)
		self.assertEqual(116194, not_before)
		self.assertEqual(30000, next_interval)
		self.assertEqual(
			1001000,
			movulift.core.retry.guard_not_before(
				9999999, 1000000, 1000, retry_config
			)
		)
		self.assertTrue(movulift.core.retry.is_retried(5, False))
		self.assertFalse(movulift.core.retry.is_retried(5, True))
		self.assertFalse(movulift.core.retry.is_retried(3, False))

	def test_severity_and_alarm_flood_control_follow_hold_rules(self):
		"""Channel severity, held alarms, and clears behave independently."""
		severity = movulift.core.severity
		alarms = movulift.core.alarms
		self.assertEqual(2, severity.channel_severity([
			{"Warning": True},
			{"Failing": True},
		]))
		self.assertEqual(1, severity.channel_severity([{"Warning": True}]))
		self.assertTrue(severity.comm_ok(1))
		self.assertFalse(severity.comm_ok(2))
		self.assertEqual("comm.error", severity.transition_event(1, 2))
		self.assertEqual("comm.cleared", severity.transition_event(1, 0))
		held, post_now = alarms.on_failure(alarms.new_held_alarm(), 422, 1000)
		self.assertTrue(post_now)
		held, post_now = alarms.on_failure(held, 422, 60999)
		self.assertFalse(post_now)
		self.assertEqual(2, held["Count"])
		held, post_now = alarms.on_failure(held, 422, 61000)
		self.assertTrue(post_now)
		held, cleared = alarms.on_success(held)
		self.assertTrue(cleared)
		self.assertFalse(held["Active"])
		self.assertFalse(alarms.outcome_clears_reply_422_hold(2))
		self.assertFalse(alarms.outcome_clears_reply_422_hold(5))
		self.assertTrue(alarms.outcome_clears_reply_422_hold(1))

	def test_event_records_are_bounded_and_level_gated(self):
		"""Journal records use catalog metadata and capped free text."""
		events = movulift.core.events
		event = events.make_event(
			"request.failed", 9063, "x" * 250, "Lift1", None, 1234
		)
		self.assertEqual(20, event["kind_id"])
		self.assertEqual(1, event["severity"])
		self.assertEqual(200, len(event["text"]))
		self.assertTrue(event["text"].endswith("..."))
		self.assertEqual(-1, event["position_index"])
		self.assertTrue(events.passes_level("request.failed", 1))
		self.assertFalse(events.passes_level("poll.grant", 3))
		self.assertTrue(events.passes_level("poll.grant", 4))
		self.assertTrue(events.passes_severity(3, "bad-level"))
		self.assertEqual(
			"request.failed code=9063 area=Lift1 pos=-1 " + event["text"],
			events.format_line(event)
		)


class MovuConfigurationUnitTests(unittest.TestCase):
	"""Verify default merging and fail-closed configuration validation."""

	def _valid_raw_config(self):
		"""Build a minimal valid bench configuration."""
		return {
			"Site": {
				"Name": "bench-unit",
			},
			"Channel": {
				"Unit": {
					"Host": "localhost",
					"Port": 3006,
				},
			},
			"Area": {
				"Lift1": {
					"Kind": "lift",
					"Channel": "Unit",
					"LiftId": "WH1INBLFT001",
					"PositionCount": 1,
					"Pos": {
						"0": {
							"Name": "WH1INBLPD001001001",
						},
					},
				},
			},
		}

	def test_merge_defaults_normalizes_slot_names_without_mutating_input(self):
		"""Tag folder names become integer slots and raw input remains unchanged."""
		raw = self._valid_raw_config()
		merged = movulift.core.config.merge_defaults(raw)
		self.assertIn(0, merged["Area"]["Lift1"]["Pos"])
		self.assertEqual(1000, merged["Site"]["IntegrationHeartbeatMs"])
		self.assertEqual(
			"0", next(iter(raw["Area"]["Lift1"]["Pos"].keys()))
		)

	def test_minimal_bench_configuration_is_valid(self):
		"""A complete lift, channel, and position passes startup validation."""
		merged = movulift.core.config.merge_defaults(self._valid_raw_config())
		self.assertEqual([], movulift.core.config.validate_config(merged))

	def test_duplicate_position_slots_are_rejected(self):
		"""Configuration does not silently choose between conflicting slot keys."""
		raw = self._valid_raw_config()
		raw["Area"]["Lift1"]["Pos"][0] = {
			"Name": "WH1INBLPD001001002",
		}
		problems = movulift.core.config.validate_config(
			movulift.core.config.merge_defaults(raw)
		)
		self.assertTrue(any("configured twice" in problem for problem in problems))

	def test_production_sites_reject_mock_headers(self):
		"""The forced-status lever cannot be enabled outside a bench site."""
		raw = self._valid_raw_config()
		raw["Site"]["Name"] = "production"
		raw["Channel"]["Unit"]["TestMockStatus"] = "503"
		raw["Channel"]["Unit"]["TestMockRoutes"] = "health"
		problems = movulift.core.config.validate_config(
			movulift.core.config.merge_defaults(raw)
		)
		self.assertTrue(any("bench-only" in problem for problem in problems))

	def test_unknown_mock_route_is_rejected(self):
		"""Every forced-status route must exist in the route table."""
		raw = self._valid_raw_config()
		raw["Channel"]["Unit"]["TestMockStatus"] = "503"
		raw["Channel"]["Unit"]["TestMockRoutes"] = "health,not-a-route"
		problems = movulift.core.config.validate_config(
			movulift.core.config.merge_defaults(raw)
		)
		self.assertTrue(any("unknown route" in problem for problem in problems))

	def test_position_name_grammar_reports_specific_failures(self):
		"""Configuration catches lift kinds, lengths, and non-ASCII names."""
		check = movulift.core.config.check_position_name
		self.assertEqual("", check("WH1INBLFT001", True))
		self.assertEqual("", check("WH1INBLPD001001001", False))
		self.assertTrue(check("WH1INBLPD001", False))
		self.assertTrue(check("wh1INBLPD001001001", False))
