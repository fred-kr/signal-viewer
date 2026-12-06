"""
Wiring tests for the marker actions: the whole application off-screen, a Ctrl+drag rectangle placed on the plot,
then Plot > Mark selection (Ctrl+M) and Remove markers in selection (Ctrl+Shift+M).

What a marker does to the data and the export is covered in `test_markers.py`; this module covers the actions, the
bands on the two plots, that marking counts as unsaved work, and that markers come back from a saved project.
"""

from collections.abc import Iterator
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from loguru import logger
from PySide6 import QtCore, QtGui, QtWidgets

from signal_viewer.constants import IS_MARKER_COL
from signal_viewer.sv_app import SVApp
from signal_viewer.sv_gui import SVGUI

FS = 100
N = FS * 30


@pytest.fixture
def sv_app(qapp: QtWidgets.QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SVApp]:
    """The application with a 30 s recording loaded and one section over all of it active."""
    # Warnings open a modal box (`exec`), which nobody closes off-screen and would hang the run.
    monkeypatch.setattr(SVGUI, "maybe_show_error_dialog", lambda self, *args, **kwargs: None)

    t = np.arange(N) / FS
    path = tmp_path / "recording.csv"
    pl.DataFrame({"time": t, "sig": np.sin(2 * np.pi * t)}).write_csv(path)

    app = SVApp()
    # The question about unsaved work would block as well.
    monkeypatch.setattr(app.gui, "ask_save_changes", lambda name: "discard")
    monkeypatch.setattr(app, "_show_saved", lambda paths: None)
    app._on_file_opened(str(path))
    app.data.update_metadata(signal_col="sig")
    app.read_data()
    app.data.create_section(0, N - 1)
    app.data.set_active_section(app.data.sections.index(1))
    yield app
    app.close_file()
    app.gui.close()  # also unregisters the log window's loguru sink
    app.gui.deleteLater()


def select(sv_app: SVApp, left: float, right: float) -> None:
    """Places the Ctrl+drag rectangle over the x-range `[left, right]` of the signal plot."""
    sv_app.plot.pw_main.plotItem.vb.mapped_selection_rect = QtCore.QRectF(left, -10.0, right - left, 20.0)


def marked_rows(sv_app: SVApp) -> list[int]:
    return np.flatnonzero(sv_app.data.active_section.data.get_column(IS_MARKER_COL).to_numpy()).tolist()


def region_spans(regions: list) -> list[tuple[int, ...]]:
    return [tuple(round(v) for v in r.getRegion()) for r in regions]


def test_closing_the_window_unregisters_the_log_sink(sv_app: SVApp) -> None:
    """A sink left behind would route every later warning into a dead window's error dialog."""
    log_window = sv_app.gui.dock_status_log.log_text_box
    received: list[str] = []
    log_window.sig_log_message.connect(lambda message, level, record: received.append(str(message)))

    sv_app.gui.close()
    logger.warning("after close")

    assert received == []
    log_window.remove_sink()  # a second call is harmless


def test_shortcuts_are_in_the_plot_menu(sv_app: SVApp) -> None:
    ui = sv_app.gui.ui
    assert ui.action_mark_selection.shortcut() == QtGui.QKeySequence("Ctrl+M")
    assert ui.action_unmark_selection.shortcut() == QtGui.QKeySequence("Ctrl+Shift+M")
    assert ui.action_mark_selection in ui.menu_plot.actions()
    assert ui.action_unmark_selection in ui.menu_plot.actions()


def test_ctrl_m_marks_and_ctrl_shift_m_unmarks_the_selection(sv_app: SVApp) -> None:
    select(sv_app, 100.4, 200.6)
    sv_app.gui.ui.action_mark_selection.trigger()

    assert marked_rows(sv_app) == list(range(100, 201))
    assert sv_app.plot.get_selection_area() is None, "the rectangle is consumed"
    assert len(sv_app.plot.marker_regions) == 1, "the marked span is drawn on the signal plot"
    assert region_spans(sv_app.plot.rate_marker_regions) == [(100, 200)], "and on the lower plot"
    assert all(r in sv_app.plot.pw_rate.plotItem.items for r in sv_app.plot.rate_marker_regions)

    select(sv_app, 150, 400)
    sv_app.gui.ui.action_unmark_selection.trigger()

    assert marked_rows(sv_app) == list(range(100, 150))
    assert len(sv_app.plot.marker_regions) == 1
    assert region_spans(sv_app.plot.rate_marker_regions) == [(100, 149)]

    sv_app.data.set_active_section(sv_app.data.base_section_index)
    assert sv_app.plot.marker_regions == [] and sv_app.plot.rate_marker_regions == [], "base section has none"


def test_ctrl_m_without_a_selection_does_nothing(sv_app: SVApp) -> None:
    sv_app.gui.ui.action_mark_selection.trigger()

    assert marked_rows(sv_app) == []
    assert not sv_app.has_unsaved_changes


def test_the_section_table_shows_the_marker_column(sv_app: SVApp) -> None:
    select(sv_app, 10, 19)
    sv_app.gui.ui.action_mark_selection.trigger()

    shown = sv_app.data.active_section_model.df
    assert shown.get_column(IS_MARKER_COL).sum() == 10, "the table is handed the frame with the new marks"


def test_marking_is_unsaved_work_and_comes_back_from_a_project(sv_app: SVApp, tmp_path: Path) -> None:
    assert not sv_app.has_unsaved_changes
    select(sv_app, 500, 699)
    sv_app.gui.ui.action_mark_selection.trigger()
    select(sv_app, 2000, 2000)
    sv_app.gui.ui.action_mark_selection.trigger()
    assert sv_app.has_unsaved_changes

    project = tmp_path / "marked.svproj"
    assert sv_app.save_project(project)
    assert not sv_app.has_unsaved_changes
    sv_app.close_file()
    assert sv_app.open_project(project)
    sv_app.data.set_active_section(sv_app.data.sections.index(1))

    assert marked_rows(sv_app) == [*range(500, 700), 2000]
    assert region_spans(sv_app.plot.marker_regions) == [(500, 699), (2000, 2000)], "drawn again after opening"
