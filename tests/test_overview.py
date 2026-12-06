"""
The overview under the plots of the Graph page: it shows the whole active section, its window follows the span the
plots show, and moving the window (or clicking and wheeling on the overview) moves the plots.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from PySide6 import QtWidgets

from signal_viewer.sv_app import SVApp
from signal_viewer.sv_config import Config
from signal_viewer.sv_gui import SVGUI
from signal_viewer.sv_plots.graphic_items import ScrollingViewBox

FS = 100
N_SAMPLES = 60 * FS


@pytest.fixture
def sv_app(qapp: QtWidgets.QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SVApp]:
    """The application with a 60 s sine loaded and one section over all of it active."""
    monkeypatch.setattr(SVGUI, "maybe_show_error_dialog", lambda self, *args, **kwargs: None)
    time = np.arange(N_SAMPLES) / FS
    path = tmp_path / "sine.csv"
    pl.DataFrame({"time": time, "sig": np.sin(2 * np.pi * time)}).write_csv(path)

    app = SVApp()
    monkeypatch.setattr(app.gui, "ask_save_changes", lambda name: "discard")
    app._on_file_opened(str(path))
    app.data.update_metadata(signal_col="sig")
    app.read_data()
    app.data.create_section(0, N_SAMPLES - 1)
    app.data.set_active_section(app.data.sections.index(1))
    yield app
    app.close_file()
    app.gui.close()
    app.gui.deleteLater()


def main_x_range(sv_app: SVApp) -> tuple[float, float]:
    x0, x1 = sv_app.plot.pw_main.getPlotItem().vb.viewRange()[0]
    return x0, x1


def test_the_overview_shows_the_whole_signal(sv_app: SVApp) -> None:
    plot = sv_app.plot
    assert plot.signal_curve is not None
    np.testing.assert_array_equal(plot.overview_curve.yData, plot.signal_curve.yData)
    x0, x1 = plot.pw_overview.getPlotItem().vb.viewRange()[0]
    assert (x0, x1) == pytest.approx((0, N_SAMPLES))


def test_the_window_follows_the_plots(sv_app: SVApp) -> None:
    sv_app.plot.pw_main.getPlotItem().vb.setXRange(1000, 2500, padding=0.0)
    assert sv_app.plot.overview_window.getRegion() == pytest.approx((1000, 2500))


def test_moving_the_window_moves_both_plots(sv_app: SVApp) -> None:
    sv_app.plot.overview_window.setRegion((3000, 4000))
    assert main_x_range(sv_app) == pytest.approx((3000, 4000))
    assert sv_app.plot.pw_rate.getPlotItem().vb.viewRange()[0] == pytest.approx([3000, 4000])


def test_a_click_centres_the_span_on_the_clicked_point(sv_app: SVApp) -> None:
    sv_app.plot.pw_main.getPlotItem().vb.setXRange(1000, 2000, padding=0.0)
    sv_app.plot.pw_overview.getPlotItem().vb.sig_clicked.emit(4000.0)
    assert main_x_range(sv_app) == pytest.approx((3500, 4500))
    assert sv_app.plot.overview_window.getRegion() == pytest.approx((3500, 4500))


def test_the_wheel_on_the_overview_scrolls_like_the_plots(sv_app: SVApp) -> None:
    sv_app.plot.pw_main.getPlotItem().vb.setXRange(1000, 2000, padding=0.0)
    sv_app.plot.pw_overview.getPlotItem().vb.sig_wheel.emit(-2.0)  # two notches towards the user
    step = 2 * ScrollingViewBox.scroll_fraction * 1000
    assert main_x_range(sv_app) == pytest.approx((1000 + step, 2000 + step))


def test_the_expanded_state_is_remembered(qapp: QtWidgets.QApplication) -> None:
    Config.internal.overview_expanded = True
    app = SVApp()
    try:
        assert app.plot.overview_panel.get_expanded()
        app.plot.overview_panel.collapse()
        assert Config.internal.overview_expanded is False
    finally:
        app.gui.close()
        app.gui.deleteLater()

    app = SVApp()
    try:
        assert not app.plot.overview_panel.get_expanded()
    finally:
        app.gui.close()
        app.gui.deleteLater()
        Config.internal.overview_expanded = True


def test_the_left_axes_line_up(sv_app: SVApp) -> None:
    plot = sv_app.plot
    widths = {
        pw.getPlotItem().getAxis("left").width() for pw in (plot.pw_main, plot.pw_track, plot.pw_rate, plot.pw_overview)
    }
    assert len(widths) == 1
