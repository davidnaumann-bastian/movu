"""Ignition entry points for Movu unit and integration test libraries."""

import unittest

import movulift.tests._test_core_primitives as primitive_unit_tests
import movulift.tests._test_protocol as protocol_unit_tests
import movulift.tests._test_core_workflows as workflow_unit_tests
import movulift.tests._test_integration as integration_tests


def _run(test_suite, description):
	"""Run a suite and raise when any test fails."""
	test_result = unittest.TextTestRunner(verbosity=2).run(test_suite)
	if not test_result.wasSuccessful():
		raise AssertionError(description + " failed")
	return test_result


def _unit_test_suite():
	"""Build the side-effect-free Movu unit test suite."""
	test_loader = unittest.TestLoader()
	test_suite = test_loader.loadTestsFromModule(primitive_unit_tests)
	test_suite.addTests(test_loader.loadTestsFromModule(protocol_unit_tests))
	test_suite.addTests(test_loader.loadTestsFromModule(workflow_unit_tests))
	return test_suite


def _integration_test_suite():
	"""Build the live gateway and Mockoon integration suite."""
	test_loader = unittest.TestLoader()
	return test_loader.loadTestsFromModule(integration_tests)


def run_unit_tests():
	"""Run all Movu unit tests without external services or tag writes."""
	return _run(_unit_test_suite(), "Movu unit tests")


def run_integration_tests():
	"""Run gateway, tag, and Mockoon integration tests."""
	return _run(_integration_test_suite(), "Movu integration tests")


def run_all_tests():
	"""Run both libraries in one invocation."""
	test_suite = _unit_test_suite()
	test_suite.addTests(_integration_test_suite())
	return _run(test_suite, "Movu unit and integration tests")


def main():
	"""Run the complete Movu test library."""
	return run_all_tests()
