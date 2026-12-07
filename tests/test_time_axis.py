"""
Tests for the time axes: the top axis of the Graph page plots and the time axis of the Results figure.

Three modes, switched in the plots' right-click menu ("Time axis") or in Settings > Plot:

- Elapsed time since section start: `30 h` zoomed out, `30:15`, and `30:15:02.250` close up.
- Elapsed time since file start: the same format, counted from the first row of the file.
- Time of day (default, needs the file's date-time column): `HH:MM:SS.mmm` close up, `HH:MM`, and only the full
  hour (`06`, `18`) zoomed out; the axis label names the visible dates.
"""

import datetime as dt
import re
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from signal_viewer.enum_defs import GraphLowerPanel, TimeAxisMode
from signal_viewer.sv_config import Config

FS = 20
N = FS * 300
START = dt.datetime(2026, 8, 5, 17, 0, 0, 275_000)  # noqa: DTZ001  (a logger writes local time without a zone)
DAY = 24 * 3600 * FS  # samples per day


@pytest.fixture
def axis(qapp: QtWidgets.QApplication):
    from signal_viewer.sv_plots.graphic_items import TimeDeltaAxisItem

    item = TimeDeltaAxisItem(orientation="top")
    item.set_time_reference(START, 1 / FS, elapsed_offset=0.0)
    item.set_mode(TimeAxisMode.TimeOfDay)
    return item


def ticks(axis, first_sample: float, last_sample: float, pixels: int = 1000) -> tuple[list[float], list[str]]:
    levels = axis.tickValues(first_sample, last_sample, pixels)
    assert levels, "no ticks"
    spacing, values = levels[0]
    return values, axis.tickStrings(values, axis.scale, spacing)


def sample_at(when: dt.datetime) -> float:
    return (when - START).total_seconds() * FS


# --- Time of day -------------------------------------------------------------------------------------------------------


def test_time_of_day_zoomed_out_shows_full_hours(axis) -> None:
    values, texts = ticks(axis, 0, 5 * DAY)
    assert len(texts) >= 4
    assert all(re.fullmatch(r"\d\d", t) for t in texts), texts
    first_hour = int(texts[0])
    day = START.date() if first_hour > START.hour else START.date() + dt.timedelta(days=1)
    assert values[0] == pytest.approx(sample_at(dt.datetime.combine(day, dt.time(first_hour))), abs=1e-3)
    assert not all(t == "00" for t in texts), "several hours of the day, not only midnight"


def test_time_of_day_zoomed_in_shows_hours_and_minutes(axis) -> None:
    _, texts = ticks(axis, 0, 2 * 3600 * FS)
    assert all(re.fullmatch(r"\d\d:\d\d", t) for t in texts), texts
    assert "18:00" in texts


def test_time_of_day_close_up_shows_milliseconds(axis) -> None:
    _, texts = ticks(axis, 0, 30 * FS)
    assert all(re.fullmatch(r"\d\d:\d\d:\d\d\.\d{3}", t) for t in texts), texts
    assert "17:00:10.000" in texts
    _, texts = ticks(axis, 0, 2 * FS)
    assert any(not t.endswith(".000") for t in texts), f"sub-second ticks when very close: {texts}"


def test_time_of_day_label_names_the_visible_dates(axis) -> None:
    ticks(axis, 0, 3 * DAY)
    assert axis.labelText.startswith("Time of day")
    assert "05.08.2026" in axis.labelText and "08.08.2026" in axis.labelText
    ticks(axis, 0, 3600 * FS)
    assert "05.08.2026" in axis.labelText and "08.08" not in axis.labelText


def test_labels_do_not_collide_at_any_zoom(axis) -> None:
    """With the axis' real font, neighbouring labels never overlap, from days down to a second."""
    for span in (5 * DAY, DAY, 6 * 3600 * FS, 3600 * FS, 600 * FS, 60 * FS, 10 * FS, FS):
        values, texts = ticks(axis, 0, span, pixels=900)
        px_per_tick = 900 / span * (values[1] - values[0]) if len(values) > 1 else 900
        widest = max(axis.label_width(t) for t in texts)
        assert px_per_tick >= widest, (span, texts)


# --- Elapsed since file start --------------------------------------------------------------------------------------------


def test_elapsed_zoomed_out_shows_hours(axis) -> None:
    axis.set_mode(TimeAxisMode.FileElapsed)
    _, texts = ticks(axis, 0, 5 * DAY)
    assert all(re.fullmatch(r"\d+ h", t) for t in texts), texts
    assert texts[0] == "0 h"
    assert axis.labelText == "Elapsed time since file start"


def test_elapsed_counts_from_the_file_start_not_the_section_start(axis) -> None:
    axis.set_time_reference(START + dt.timedelta(days=1), 1 / FS, elapsed_offset=24 * 3600.0)
    axis.set_mode(TimeAxisMode.FileElapsed)
    _, texts = ticks(axis, 0, 2 * DAY)
    assert texts[0] == "24 h", texts


def test_elapsed_zoomed_in_and_close_up(axis) -> None:
    axis.set_mode(TimeAxisMode.FileElapsed)
    _, texts = ticks(axis, 0, 2 * 3600 * FS)
    assert all(re.fullmatch(r"\d+:\d\d", t) for t in texts), texts
    assert "1:00" in texts
    _, texts = ticks(axis, 0, 30 * FS)
    assert all(re.fullmatch(r"\d+:\d\d:\d\d\.\d{3}", t) for t in texts), texts
    assert "0:00:10.000" in texts


# --- Elapsed since section start -----------------------------------------------------------------------------------------


def test_section_elapsed_counts_from_the_section_start(axis) -> None:
    """A section starting a day into the file still starts at 0 on this axis."""
    axis.set_time_reference(START + dt.timedelta(days=1), 1 / FS, elapsed_offset=24 * 3600.0)
    axis.set_mode(TimeAxisMode.SectionElapsed)
    _, texts = ticks(axis, 0, 2 * DAY)
    assert texts[0] == "0 h", texts
    assert axis.labelText == "Elapsed time since section start"
    assert axis.label.isVisible()


def test_section_elapsed_has_the_file_elapsed_format(axis) -> None:
    axis.set_mode(TimeAxisMode.SectionElapsed)
    _, texts = ticks(axis, 0, 2 * 3600 * FS)
    assert all(re.fullmatch(r"\d+:\d\d", t) for t in texts), texts
    assert "1:00" in texts
    _, texts = ticks(axis, 0, 30 * FS)
    assert "0:00:10.000" in texts


def test_section_elapsed_reads_the_old_setting_value() -> None:
    """Settings saved before the rename store "original"; they load as the time since the section start."""
    assert TimeAxisMode("original") is TimeAxisMode.SectionElapsed


def test_switching_modes_sets_the_label(axis) -> None:
    for mode, label in (
        (TimeAxisMode.SectionElapsed, "Elapsed time since section start"),
        (TimeAxisMode.FileElapsed, "Elapsed time since file start"),
        (TimeAxisMode.TimeOfDay, "Time of day"),
    ):
        axis.set_mode(mode)
        ticks(axis, 0, 5 * FS)
        assert axis.labelText.startswith(label), mode
        assert axis.labelUnits == ""


def test_time_of_day_without_clock_says_why(qapp: QtWidgets.QApplication) -> None:
    from signal_viewer.sv_plots.graphic_items import TimeDeltaAxisItem

    item = TimeDeltaAxisItem(orientation="top")
    item.set_time_reference(None, 1 / FS)
    item.set_mode(TimeAxisMode.TimeOfDay)
    assert "no date-time column" in item.labelText


def test_without_clock_time_of_day_falls_back_to_elapsed(qapp: QtWidgets.QApplication) -> None:
    from signal_viewer.sv_plots.graphic_items import TimeDeltaAxisItem

    item = TimeDeltaAxisItem(orientation="top")
    item.set_time_reference(None, 1 / FS, elapsed_offset=0.0)
    item.set_mode(TimeAxisMode.TimeOfDay)
    _, texts = ticks(item, 0, 3600 * FS)
    assert all(re.fullmatch(r"\d+:\d\d", t) for t in texts), texts
    assert texts[0] == "0:00", "no negative or shifted start like the old axis"
    assert item.labelText.startswith("Elapsed time since file start")


# --- Graph page: right-click menu and settings ----------------------------------------------------------------------


def timestamps(n: int = N) -> list[dt.datetime]:
    return [START + dt.timedelta(milliseconds=50 * i) for i in range(n)]


@pytest.fixture
def sv_app(qapp: QtWidgets.QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from signal_viewer.sv_app import SVApp
    from signal_viewer.sv_gui import SVGUI

    monkeypatch.setattr(SVGUI, "maybe_show_error_dialog", lambda self, *args, **kwargs: None)
    previous = Config.plot.time_axis_mode
    Config.plot.time_axis_mode = TimeAxisMode.TimeOfDay
    t = np.arange(N) / FS
    path = tmp_path / "mussels.csv"
    pl.DataFrame(
        {
            "time": [s.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] for s in timestamps()],
            "Sensor_5": 300 * np.sin(2 * np.pi * t / 3),
        }
    ).write_csv(path)
    app = SVApp()
    app._on_file_opened(str(path))
    app.data.update_metadata(signal_col="Sensor_5")
    app.read_data()
    yield app
    app.close_file()
    app.gui.close()
    Config.plot.time_axis_mode = previous


def top_axes(sv_app):
    return [pw.getPlotItem().getAxis("top") for pw in (sv_app.plot.pw_main, sv_app.plot.pw_rate)]


def time_menu_actions(plot_widget) -> dict[str, QtGui.QAction]:
    menu = plot_widget.getPlotItem().vb.menu
    submenus = [a.menu() for a in menu.actions() if a.menu() is not None and a.text() == "Time axis"]
    assert len(submenus) == 1, [a.text() for a in menu.actions()]
    return {a.text(): a for a in submenus[0].actions()}


def test_right_click_menu_switches_the_time_axis(sv_app) -> None:
    main_actions = time_menu_actions(sv_app.plot.pw_main)
    rate_actions = time_menu_actions(sv_app.plot.pw_rate)
    assert list(main_actions) == ["Elapsed time since section start", "Elapsed time since file start", "Time of day"]
    assert main_actions["Time of day"].isChecked() and not main_actions["Elapsed time since file start"].isChecked()
    assert all(axis.mode == TimeAxisMode.TimeOfDay for axis in top_axes(sv_app))
    assert all(axis.clock_start == START for axis in top_axes(sv_app))

    main_actions["Elapsed time since file start"].trigger()

    assert all(axis.mode == TimeAxisMode.FileElapsed for axis in top_axes(sv_app)), "both plots follow"
    assert rate_actions["Elapsed time since file start"].isChecked(), "the other plot's menu shows the choice too"
    assert Config.plot.time_axis_mode == TimeAxisMode.FileElapsed, "remembered for the next start"

    rate_actions["Elapsed time since section start"].trigger()
    assert all(axis.mode == TimeAxisMode.SectionElapsed for axis in top_axes(sv_app))
    assert Config.plot.time_axis_mode == TimeAxisMode.SectionElapsed

    rate_actions["Time of day"].trigger()
    assert all(axis.mode == TimeAxisMode.TimeOfDay for axis in top_axes(sv_app))
    assert main_actions["Time of day"].isChecked()


def test_a_confirmed_section_is_selected_and_editable(sv_app) -> None:
    """After New section > Confirm the new section is active, so it can be edited at once (base section is locked)."""
    sv_app.gui.ui.action_create_new_section.setChecked(True)
    sv_app.plot.region_selector.setRegion((1000, 3000))
    sv_app._on_confirm_section()

    section = sv_app.data.active_section
    assert section is sv_app.data.sections.get_section(sv_app.data.sections.index(1))
    assert not section.is_locked
    assert sv_app.gui.dock_parameters.isEnabled()
    assert not sv_app.plot.block_clicks
    assert sv_app.gui.combo_box_section.currentIndex() == 1, "the dropdown shows the selection too"


def test_a_section_knows_its_distance_from_the_file_start(sv_app) -> None:
    sv_app.data.create_section(1000, 2999)
    sv_app.data.set_active_section(sv_app.data.sections.index(1))
    for axis in top_axes(sv_app):
        assert axis.clock_start == timestamps()[1000]
        assert axis.elapsed_offset == pytest.approx(1000 / FS)


def test_settings_dialog_choice_is_applied(sv_app) -> None:
    Config.plot.time_axis_mode = TimeAxisMode.FileElapsed  # what the dialog does on OK; reaches `_on_setting_changed`
    assert all(axis.mode == TimeAxisMode.FileElapsed for axis in top_axes(sv_app))
    assert time_menu_actions(sv_app.plot.pw_main)["Elapsed time since file start"].isChecked()
    assert sv_app.result_plot.time_mode == TimeAxisMode.FileElapsed


@pytest.fixture
def section_with_peaks(sv_app):
    """An editable section with peaks 3 s apart; the lower plot is back on the rate afterwards."""
    sv_app.data.create_section(0, N - 1)
    sv_app.data.set_active_section(sv_app.data.sections.index(sv_app.data.sections.rowCount() - 1))
    sv_app.data.update_peaks("add", np.arange(15, N - 1, 3 * FS, dtype=np.intp))
    yield sv_app.data.active_section
    sv_app.plot.set_lower_panel(GraphLowerPanel.Rate)


def lower_legend(sv_app) -> str:
    return sv_app.plot.pw_rate.plotItem.legend.getLabel(sv_app.plot.rate_curve).text


def lower_panel_actions(sv_app) -> dict[str, QtGui.QAction]:
    menu = sv_app.plot.pw_rate.getPlotItem().vb.menu
    submenus = [a.menu() for a in menu.actions() if a.menu() is not None and a.text() == "Lower plot"]
    assert len(submenus) == 1, [a.text() for a in menu.actions()]
    return {a.text(): a for a in submenus[0].actions()}


def test_right_click_menu_switches_the_lower_plot_to_peak_spacing(sv_app, section_with_peaks) -> None:
    curve = sv_app.plot.rate_curve
    actions = lower_panel_actions(sv_app)
    assert actions["Rate (bpm)"].isChecked() and lower_legend(sv_app) == "Rate"
    rate_x = curve.getData()[0].copy()

    actions["Peak spacing"].trigger()
    x, y = curve.getData()
    peaks = section_with_peaks.peaks_local.to_numpy()
    assert sv_app.plot.lower_panel == GraphLowerPanel.PeakSpacing
    assert Config.plot.graph_lower_panel == GraphLowerPanel.PeakSpacing
    assert np.array_equal(x, peaks[1:]) and np.allclose(y, 3.0)
    assert curve.opts["symbol"] == "o" and curve.opts["pen"].style() == QtCore.Qt.PenStyle.NoPen
    assert lower_legend(sv_app) == "Peak spacing [s]"
    assert sv_app.plot.pw_rate.plotItem.vb.viewRange()[1][0] < 0.5, "the axis starts at zero"

    actions["Rate (bpm)"].trigger()
    assert np.array_equal(curve.getData()[0], rate_x)
    assert curve.opts["symbol"] is None and curve.opts["pen"].style() != QtCore.Qt.PenStyle.NoPen
    assert lower_legend(sv_app) == "Rate"
    assert sv_app.plot.pw_rate.plotItem.vb.autoRangeEnabled()[1], "the rate scales its axis itself again"


def test_peak_spacing_follows_peak_edits(sv_app, section_with_peaks) -> None:
    sv_app.plot.set_lower_panel(GraphLowerPanel.PeakSpacing)
    before = sv_app.plot.rate_curve.getData()[1].size
    sv_app.data.update_peaks("add", np.array([15 + FS], dtype=np.intp))
    _x, y = sv_app.plot.rate_curve.getData()
    assert y.size == before + 1
    assert y[0] == pytest.approx(1.0) and y[1] == pytest.approx(2.0)


def test_a_long_pause_does_not_flatten_the_lower_plot(sv_app, section_with_peaks) -> None:
    pause = section_with_peaks.peaks_local.to_numpy()[40:60]
    sv_app.data.update_peaks("remove", pause.astype(np.int32))
    sv_app.plot.set_lower_panel(GraphLowerPanel.PeakSpacing)
    assert sv_app.plot.rate_curve.getData()[1].max() == pytest.approx(63.0)
    assert sv_app.plot.pw_rate.plotItem.vb.viewRange()[1][1] < 30
    assert "1 longer than" in lower_legend(sv_app)


def test_settings_dialog_choice_switches_the_lower_plot(sv_app, section_with_peaks) -> None:
    Config.plot.graph_lower_panel = GraphLowerPanel.PeakSpacing  # what the dialog does on OK
    assert sv_app.plot.lower_panel == GraphLowerPanel.PeakSpacing
    assert lower_panel_actions(sv_app)["Peak spacing"].isChecked()


# --- Right-click menu ----------------------------------------------------------------------------------------------------


def menu_texts(plot_widget) -> list[str]:
    return [a.text() or "---" for a in plot_widget.getPlotItem().vb.menu.actions()]


def test_right_click_menu_has_only_view_all_and_the_app_entries(sv_app) -> None:
    common = ["View all", "Y axis", "---", "Time axis"]
    images = ["---", "Copy image", "Save image as..."]
    assert menu_texts(sv_app.plot.pw_main) == [*common, *images]
    assert menu_texts(sv_app.plot.pw_rate) == [*common, "Lower plot", *images]


@pytest.mark.parametrize("plot", ["pw_main", "pw_rate"])
def test_y_axis_options_switch_the_view_box(sv_app, plot: str) -> None:
    vb = getattr(sv_app.plot, plot).getPlotItem().vb
    menu = vb.menu
    assert [a.text() for a in menu.menu_y_axis.actions()] == ["Auto pan only", "Visible data only"]
    menu.sync_y_axis_actions()  # what opening the menu does

    menu.action_y_auto_pan.setChecked(True)
    assert vb.state["autoPan"][1]
    menu.action_y_auto_pan.setChecked(False)
    assert not vb.state["autoPan"][1]

    menu.action_y_visible_only.setChecked(not vb.state["autoVisibleOnly"][1])
    assert vb.state["autoVisibleOnly"][1] == menu.action_y_visible_only.isChecked()


def test_y_axis_options_show_the_state_set_in_code(sv_app) -> None:
    """The main plot scales its y-axis to the visible data from the start; the rate plot does not."""
    main_menu = sv_app.plot.pw_main.getPlotItem().vb.menu
    rate_menu = sv_app.plot.pw_rate.getPlotItem().vb.menu
    for menu in (main_menu, rate_menu):
        menu.sync_y_axis_actions()
    assert main_menu.action_y_visible_only.isChecked()
    assert not rate_menu.action_y_visible_only.isChecked()

    sv_app.plot.pw_main.getPlotItem().vb.setAutoPan(y=True)
    main_menu.sync_y_axis_actions()
    assert main_menu.action_y_auto_pan.isChecked()


def test_right_click_adds_no_pyqtgraph_entries(sv_app) -> None:
    """pyqtgraph appends the scene's "Export..." when the menu opens; the plots' menus stay as built."""

    class Event:
        def screenPos(self) -> QtCore.QPointF:
            return QtCore.QPointF(10, 10)

    for plot_widget in (sv_app.plot.pw_main, sv_app.plot.pw_rate):
        vb = plot_widget.getPlotItem().vb
        before = menu_texts(plot_widget)
        vb.raiseContextMenu(Event())
        vb.menu.close()
        assert menu_texts(plot_widget) == before


def test_view_all_shows_the_whole_signal(sv_app) -> None:
    vb = sv_app.plot.pw_main.getPlotItem().vb
    vb.setXRange(1000, 1200, padding=0.0)
    vb.menu.action_view_all.trigger()
    x0, x1 = vb.viewRange()[0]
    assert x0 == pytest.approx(0) and x1 == pytest.approx(N - 1), "edge to edge, no padding"


def test_no_empty_space_beside_the_signal(sv_app) -> None:
    view_boxes = [pw.getPlotItem().vb for pw in (sv_app.plot.pw_main, sv_app.plot.pw_rate)]
    for vb in view_boxes:
        x0, x1 = vb.viewRange()[0]
        assert x0 == pytest.approx(0) and x1 == pytest.approx(N - 1), "after loading"
    for vb in view_boxes:
        vb.setXRange(-500, 1000, padding=0.0)
        assert vb.viewRange()[0][0] >= 0, "the view stops at the first sample"
        vb.translateBy(x=10 * N)
        assert vb.viewRange()[0][1] <= N - 1, "and at the last"


# --- Zoom buttons --------------------------------------------------------------------------------------------------------


def test_zoom_buttons_only_on_the_editing_plots(sv_app) -> None:
    from signal_viewer.sv_plots.graphic_items import SignalPlotItem

    assert isinstance(sv_app.plot.pw_main.getPlotItem(), SignalPlotItem)
    assert isinstance(sv_app.plot.pw_rate.getPlotItem(), SignalPlotItem)
    assert not isinstance(sv_app.plot.pw_track.getPlotItem(), SignalPlotItem)
    assert not isinstance(sv_app.plot.pw_overview.getPlotItem(), SignalPlotItem)


def test_zoom_buttons_show_while_hovering(sv_app) -> None:
    item = sv_app.plot.pw_main.getPlotItem()
    item.mouseHovering = False
    item.updateButtons()
    assert not any(b.isVisible() for b in item.zoom_buttons)
    item.mouseHovering = True
    item.updateButtons()
    assert all(b.isVisible() for b in item.zoom_buttons)
    a_rect = item.mapRectFromItem(item.autoBtn, item.autoBtn.boundingRect())
    assert a_rect.width() == pytest.approx(item.zoom_in_btn.boundingRect().width()), "the A button matches the size"
    assert a_rect.bottom() == pytest.approx(item.size().height()), "the A button stays in the lower left corner"
    out_bottom = item.zoom_out_btn.pos().y() + item.zoom_out_btn.boundingRect().height()
    in_bottom = item.zoom_in_btn.pos().y() + item.zoom_in_btn.boundingRect().height()
    assert out_bottom < a_rect.top() and in_bottom < item.zoom_out_btn.pos().y(), "stacked above it, zoom in on top"
    assert item.zoom_in_btn.pos().x() == item.zoom_out_btn.pos().x() == pytest.approx(item.autoBtn.pos().x())


def test_zoom_buttons_zoom_the_time_axis(sv_app) -> None:
    item = sv_app.plot.pw_main.getPlotItem()
    vb = item.vb
    vb.setXRange(1000, 3000, padding=0.0)
    item.zoom_in_btn.clicked.emit(item.zoom_in_btn)
    x0, x1 = vb.viewRange()[0]
    assert x1 - x0 == pytest.approx(1000) and (x0 + x1) / 2 == pytest.approx(2000)
    rate_x0, rate_x1 = sv_app.plot.pw_rate.getPlotItem().vb.viewRange()[0]
    assert (rate_x0, rate_x1) == pytest.approx((x0, x1)), "the lower plot follows"
    for _ in range(10):
        item.zoom_out_btn.clicked.emit(item.zoom_out_btn)
    x0, x1 = vb.viewRange()[0]
    assert x0 >= 0 and x1 <= N - 1, "zooming out stops at the data"


def test_auto_button_shows_the_whole_signal(sv_app) -> None:
    item = sv_app.plot.pw_main.getPlotItem()
    item.vb.setXRange(1000, 1200, padding=0.0)
    item.autoBtnClicked()
    x0, x1 = item.vb.viewRange()[0]
    assert x0 == pytest.approx(0) and x1 == pytest.approx(N - 1)
    assert item.vb.autoRangeEnabled()[1], "the y-axis scales itself again"


def menu_action(plot_widget, text: str) -> QtGui.QAction:
    return next(a for a in plot_widget.getPlotItem().vb.menu.actions() if a.text() == text)


def test_copy_image_puts_the_plot_on_the_clipboard(sv_app) -> None:
    clipboard = QtWidgets.QApplication.clipboard()
    clipboard.clear()
    menu_action(sv_app.plot.pw_rate, "Copy image").trigger()
    image = clipboard.image()
    assert not image.isNull()
    assert image.width() == sv_app.plot.pw_rate.grab().width()


def test_save_image_writes_the_plot(sv_app, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    previous = Config.internal.last_output_dir
    target = tmp_path / "plot"  # no suffix: saved as PNG
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (target.as_posix(), ""))
    try:
        menu_action(sv_app.plot.pw_main, "Save image as...").trigger()
        saved = target.with_suffix(".png")
        assert saved.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert Path(Config.internal.last_output_dir) == tmp_path.resolve()
    finally:
        Config.internal.last_output_dir = previous


# --- Results figure ------------------------------------------------------------------------------------------------------


def locked_section(sv_app, start: int = 0, stop: int = N - 1):
    sv_app.data.create_section(start, stop)
    sv_app.data.set_active_section(sv_app.data.sections.index(sv_app.data.sections.rowCount() - 1))
    sv_app.data.update_peaks("add", np.arange(15, stop - start, 3 * FS, dtype=np.intp))
    sv_app.data.lock_active()
    section = sv_app.data.active_section
    # The app locks on a worker thread; its result arrives through the event loop.
    import time

    deadline = time.monotonic() + 30
    while not section.is_locked and time.monotonic() < deadline:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)
    assert section.is_locked
    return section


def test_lower_plot_combo_switches_the_result_panel(sv_app) -> None:
    from signal_viewer.sv_plots.result_plot import ResultLowerPanel

    combo = sv_app.gui.combo_box_result_plot_lower
    assert combo.currentData() == ResultLowerPanel.PeakAmplitude
    assert sv_app.result_plot.lower_panel == ResultLowerPanel.PeakAmplitude
    combo.setCurrentIndex(combo.findData(ResultLowerPanel.PeakSpacing))
    assert sv_app.result_plot.lower_panel == ResultLowerPanel.PeakSpacing


def draw_results(sv_app, mode: TimeAxisMode):
    from pyqtgraph.widgets.MatplotlibWidget import MatplotlibWidget

    from signal_viewer.sv_plots.result_plot import ResultPlotController

    widget = MatplotlibWidget()
    widget.show()
    controller = ResultPlotController(widget, lambda: sv_app.data.sections.editable_sections)
    controller.set_time_mode(mode)
    controller.set_section(sv_app.data.active_section)
    fig = widget.getFigure()
    fig.canvas.draw()
    return widget, [ax for ax in fig.axes if not ax.get_title(loc="left").startswith("Rate vs.")]


def test_results_figure_in_time_of_day(sv_app) -> None:
    import matplotlib.dates as mdates

    section = locked_section(sv_app, 1000, N - 1)
    widget, axes = draw_results(sv_app, TimeAxisMode.TimeOfDay)
    try:
        bottom = axes[-1]
        assert bottom.get_xlabel().startswith("Time of day, 05.08.2026")
        x, _ = axes[0].get_lines()[0].get_data()
        window_starts = section.rate_data.get_column("section_index").to_numpy()
        expected = mdates.date2num([timestamps()[1000 + i] for i in window_starts])
        assert np.allclose(x, expected)
        labels = [t.get_text() for t in bottom.get_xticklabels() if t.get_text()]
        assert labels and all(re.fullmatch(r"\d\d:\d\d(:\d\d\.\d{3})?|\d\d", t) for t in labels), labels
    finally:
        widget.close()


def test_results_figure_elapsed_since_file_start(sv_app) -> None:
    section = locked_section(sv_app, 1000, N - 1)
    widget, axes = draw_results(sv_app, TimeAxisMode.FileElapsed)
    try:
        assert axes[-1].get_xlabel().startswith("Elapsed time since file start")
        x, _ = axes[0].get_lines()[0].get_data()
        window_starts = section.rate_data.get_column("section_index").to_numpy()
        assert np.allclose(x, (window_starts + 1000) / FS), "seconds since the file start, not the section start"
    finally:
        widget.close()


def test_results_figure_elapsed_since_section_start(sv_app) -> None:
    """Seconds since the section start, in the format of the elapsed time since the file start."""
    section = locked_section(sv_app, 1000, N - 1)
    widget, axes = draw_results(sv_app, TimeAxisMode.SectionElapsed)
    try:
        assert axes[-1].get_xlabel() == "Elapsed time since section start"
        x, _ = axes[0].get_lines()[0].get_data()
        window_starts = section.rate_data.get_column("section_index").to_numpy()
        assert np.allclose(x, window_starts / FS)
        labels = [t.get_text() for t in axes[-1].get_xticklabels() if t.get_text()]
        assert labels and all(re.fullmatch(r"\d+ h|\d+:\d\d(:\d\d\.\d{3})?", t) for t in labels), labels
    finally:
        widget.close()
