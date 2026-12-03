"""
Wiring test for the marker actions: the whole application off-screen, a Ctrl+drag rectangle placed on the plot,
then Plot > Mark Selection (Ctrl+M) and Remove Markers in Selection (Ctrl+Shift+M).
"""

from pathlib import Path

import numpy as np
import polars as pl
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from signal_viewer.constants import IS_MARKER_COL

FS = 100
N = FS * 30


@pytest.fixture
def app_with_section(qapp: QtWidgets.QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from signal_viewer.sv_app import SVApp
    from signal_viewer.sv_gui import SVGUI

    # Warnings open a modal box (`exec`), which nobody closes off-screen and would hang the run.
    monkeypatch.setattr(SVGUI, "maybe_show_error_dialog", lambda self, *args, **kwargs: None)

    t = np.arange(N) / FS
    path = tmp_path / "recording.csv"
    pl.DataFrame({"time": t, "sig": np.sin(2 * np.pi * t)}).write_csv(path)

    sv_app = SVApp()
    sv_app._on_file_opened(str(path))
    sv_app.data.update_metadata(signal_col="sig")
    sv_app.read_data()
    sv_app.data.create_section(0, N - 1)
    sv_app.data.set_active_section(sv_app.data.sections.index(1))
    yield sv_app
    sv_app.close_file()
    sv_app.gui.close()  # also unregisters the log window's loguru sink


def test_closing_the_window_unregisters_the_log_sink(app_with_section) -> None:
    """A sink left behind would route every later warning into a dead window's error dialog."""
    log_window = app_with_section.gui.dock_status_log.log_text_box
    received: list[str] = []
    log_window.sig_log_message.connect(lambda message, level, record: received.append(str(message)))

    app_with_section.gui.close()
    from loguru import logger

    logger.warning("after close")
    assert received == []


def select(sv_app, left: float, right: float) -> None:
    sv_app.plot.pw_main.plotItem.vb.mapped_selection_rect = QtCore.QRectF(left, -10.0, right - left, 20.0)


def marked_rows(sv_app) -> list[int]:
    return np.flatnonzero(sv_app.data.active_section.data.get_column(IS_MARKER_COL).to_numpy()).tolist()


def test_shortcuts_are_in_the_plot_menu(app_with_section) -> None:
    gui = app_with_section.gui
    assert gui.action_mark_selection.shortcut() == QtGui.QKeySequence("Ctrl+M")
    assert gui.action_unmark_selection.shortcut() == QtGui.QKeySequence("Ctrl+Shift+M")
    assert gui.action_mark_selection in gui.ui.menu_plot.actions()
    assert gui.action_unmark_selection in gui.ui.menu_plot.actions()


def test_ctrl_m_marks_and_ctrl_shift_m_unmarks_the_selection(app_with_section) -> None:
    sv_app = app_with_section

    select(sv_app, 100.4, 200.6)
    sv_app.gui.action_mark_selection.trigger()

    assert marked_rows(sv_app) == list(range(100, 201))
    assert sv_app.plot.get_selection_area() is None, "the rectangle is consumed"
    assert len(sv_app.plot.marker_regions) == 1, "the marked span is drawn on the signal plot"
    assert region_spans(sv_app.plot.rate_marker_regions) == [(100, 200)], "and on the bpm plot below"
    assert all(r in sv_app.plot.pw_rate.plotItem.items for r in sv_app.plot.rate_marker_regions)

    select(sv_app, 150, 400)
    sv_app.gui.action_unmark_selection.trigger()

    assert marked_rows(sv_app) == list(range(100, 150))
    assert len(sv_app.plot.marker_regions) == 1
    assert region_spans(sv_app.plot.rate_marker_regions) == [(100, 149)]

    sv_app.data.set_active_section(sv_app.data.base_section_index)
    assert sv_app.plot.marker_regions == [] and sv_app.plot.rate_marker_regions == [], "base section has none"


def region_spans(regions) -> list[tuple[int, int]]:
    return [tuple(int(round(v)) for v in r.getRegion()) for r in regions]


def test_ctrl_m_without_a_selection_does_nothing(app_with_section) -> None:
    sv_app = app_with_section
    sv_app.gui.action_mark_selection.trigger()
    assert marked_rows(sv_app) == []
