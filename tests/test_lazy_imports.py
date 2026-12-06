"""
Guards the startup gain from `__lazy_modules__`: building the application must not load the deferred scientific stack.

Runs in a fresh interpreter, because the test session has already imported everything.
"""

import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.version_info < (3, 15), reason="lazy imports (PEP 810) need Python 3.15")

DEFERRED = ("neurokit2", "sklearn", "pandas", "wfdb")

_SCRIPT = f"""
import sys
from PySide6 import QtWidgets

app = QtWidgets.QApplication([])
app.setOrganizationName("devduck-tests")
app.setApplicationName("SignalViewer - lazy import test")
import signal_viewer.sv_app

print(",".join(name for name in {DEFERRED!r} if name in sys.modules))
"""


def test_importing_the_app_does_not_load_the_deferred_modules() -> None:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT], env=env, capture_output=True, text=True, timeout=120, check=True
    )
    loaded = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    assert loaded == "", f"loaded at startup: {loaded}. A module imports one of them without `__lazy_modules__`."
