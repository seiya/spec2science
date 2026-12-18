"""Report the outer pytest session's call-phase failures to mutation_check.py."""

import inspect
import os
import sys
import tempfile
import traceback
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest


_BODY_NOT_RUN = object()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    case = getattr(item, "instance", None)
    if not isinstance(case, unittest.TestCase):
        yield
        return

    # pytest includes unittest setup, teardown and cleanups in its call phase.
    # Observe only unittest's dispatch of the test method. A subtest reports
    # synchronously here; an ordinary exception is reported after teardown.
    dispatch = case._callTestMethod
    item._mutation_body_result = _BODY_NOT_RUN
    item._mutation_in_body = False

    def run_body(method):
        item._mutation_in_body = True
        try:
            result = dispatch(method)
        except BaseException as exc:
            item._mutation_body_result = exc
            raise
        else:
            item._mutation_body_result = None
            return result
        finally:
            item._mutation_in_body = False

    with patch.object(case, "_callTestMethod", run_body):
        yield


def _strict_xpass(report):
    return isinstance(report.longrepr, str) and report.longrepr.startswith("[XPASS(strict)]")


def _unittest_body_failed(item, call, report):
    if getattr(item, "_mutation_in_body", False):
        return True  # Synchronous subtest report.
    result = getattr(item, "_mutation_body_result", _BODY_NOT_RUN)
    if result is not None:
        return call.excinfo is not None and call.excinfo.value is result
    # The test method returned normally. Either pytest turned that return into
    # a strict XPASS, or unittest reported it via its unexpected-success callback.
    if call.excinfo is None:
        return _strict_xpass(report)
    callback = getattr(item, "addUnexpectedSuccess", None)
    code = getattr(callback, "__code__", None)
    return any(frame.f_code is code for frame, _ in traceback.walk_tb(call.excinfo.tb))


def _python_body_failed(item, call, report):
    if not isinstance(item, pytest.Function):
        return False
    if call.excinfo is None:
        # With strict xfail, pytest turns the successful call into a failed report.
        return _strict_xpass(report)
    function = inspect.unwrap(item.obj)
    while isinstance(function, partial):
        function = inspect.unwrap(function.func)
    code = getattr(function, "__code__", None)
    if code is None:
        return False
    if any(frame.f_code is code for frame, _ in traceback.walk_tb(call.excinfo.tb)):
        return True
    # A subtest can catch an exception inside a helper, before it unwinds through
    # the test. pytest makes that report synchronously while the test is on the stack.
    return any(frame.f_code is code for frame, _ in traceback.walk_stack(sys._getframe()))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when != "call" or not report.failed:
        return
    if isinstance(getattr(item, "instance", None), unittest.TestCase):
        if not _unittest_body_failed(item, call, report):
            return
    elif not _python_body_failed(item, call, report):
        return
    report.mutation_check_body_failed = True


class _SessionReport:
    def __init__(self, directory: str) -> None:
        # Separate files also support a shell command that starts several pytest sessions.
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as report:
            self.path = Path(report.name)
        self.failed = False

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.failed and getattr(report, "mutation_check_body_failed", False):
            self.failed = True

    def pytest_sessionfinish(self, exitstatus: int) -> None:
        status = "passed" if exitstatus == 0 else "error"
        if self.failed and exitstatus == 1:
            status = "failed"
        self.path.write_text(status)


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> None:
    directory = os.environ.pop("MUTATION_CHECK_PYTEST_REPORTS", None)
    worker = bool(os.environ.get("PYTEST_XDIST_WORKER"))
    if directory is None and not worker:
        return
    if directory:
        early_config.pluginmanager.register(_SessionReport(directory))
    options = early_config.known_args_namespace
    if not worker and (getattr(options, "numprocesses", None) or getattr(options, "tx", [])):
        # Workers must qualify their own tracebacks before xdist serializes reports.
        # The controller alone has the report directory.
        if directory:
            early_config.add_cleanup(lambda: os.environ.update(MUTATION_CHECK_PYTEST_REPORTS=directory))
        return
    # A pytest subprocess launched by a test must use its own environment. Remove
    # the two prefixes the runner supplied before loading the project's conftests.
    restore = {"MUTATION_CHECK_PYTEST_REPORTS": directory} if directory else {}
    for key, prefix, sep in (("PYTEST_PLUGINS", __name__, ","),
                             ("PYTHONPATH", str(Path(__file__).resolve().parent), os.pathsep)):
        value = os.environ.get(key, "")
        if value == prefix:
            del os.environ[key]
        elif value.startswith(prefix + sep):
            os.environ[key] = value[len(prefix + sep):]
        else:
            continue
        restore[key] = value
    # A wrapper may call pytest.main() again in this same process.
    early_config.add_cleanup(lambda: os.environ.update(restore))
