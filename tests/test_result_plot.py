"""
Tests for the Results page figure: the lower panel shows the peak amplitude (processed signal at each peak) or the
peak spacing (seconds since the previous peak), and marked ranges (Ctrl+M) appear as red bands on every time panel,
for the active section and for all locked sections.

The signal is a 1 Hz sine at 100 Hz whose amplitude grows linearly, so every peak has its own height.
"""

import numpy as np
import polars as pl
import pytest
from matplotlib.figure import Figure
from pyqtgraph.widgets.MatplotlibWidget import MatplotlibWidget
from PySide6 import QtWidgets

from signal_viewer.constants import INDEX_COL
from signal_viewer.sv_data.section import Section
from signal_viewer.sv_data.workers import SectionResultWorker
from signal_viewer.sv_plots.result_plot import (
    MARKER_GID,
    ResultLowerPanel,
    ResultPlotController,
    ResultPlotScope,
    _label_spacing_panel,
)

FS = 100
N = FS * 120


def make_locked(start: int = 0, marker: tuple[int, int] | None = None, with_info: bool = True) -> Section:
    t = np.arange(N) / FS
    cols = {
        INDEX_COL: np.arange(start, start + N, dtype=np.uint32),
        "sig": np.linspace(1.0, 3.0, N) * np.sin(2 * np.pi * t),
    }
    if with_info:
        cols["temp"] = np.linspace(20.0, 30.0, N)
    section = Section(pl.DataFrame(cols), "sig", FS, info_column="temp" if with_info else None)
    section.set_peaks(np.arange(25, N, FS), update_rate=False)
    if marker is not None:
        section.set_marker_range(*marker, True)
    result = SectionResultWorker(section).compute()  # how the app locks
    section.apply_lock_result(result.peak_data, result.rate_data)
    return section


@pytest.fixture
def widget(qapp: QtWidgets.QApplication):
    w = MatplotlibWidget()
    w.show()  # the controller only draws while the widget is visible
    yield w
    w.close()


def axis_by_title(widget: MatplotlibWidget, prefix: str):
    matches = [ax for ax in widget.getFigure().axes if ax.get_title(loc="left").startswith(prefix)]
    assert len(matches) == 1, [ax.get_title(loc="left") for ax in widget.getFigure().axes]
    return matches[0]


def time_axes(widget: MatplotlibWidget):
    return [ax for ax in widget.getFigure().axes if not ax.get_title(loc="left").startswith("Rate vs.")]


def marker_spans(ax) -> list[tuple[float, float]]:
    spans = []
    for patch in ax.patches:
        if patch.get_gid() == MARKER_GID:
            x0 = patch.get_x()
            spans.append((round(x0, 6), round(x0 + patch.get_width(), 6)))
    return sorted(spans)


def draw(widget: MatplotlibWidget, sections: list[Section], scope: ResultPlotScope) -> ResultPlotController:
    controller = ResultPlotController(widget, lambda: sections)
    controller.set_scope(scope)
    controller.set_section(sections[0])
    return controller


def test_lower_panel_shows_peak_amplitude(widget: MatplotlibWidget) -> None:
    section = make_locked()
    draw(widget, [section], ResultPlotScope.ActiveSection)

    titles = [ax.get_title(loc="left") for ax in widget.getFigure().axes]
    assert not any("Interval" in t for t in titles), titles

    ax = axis_by_title(widget, "Peak amplitude")
    (line,) = ax.get_lines()
    x, y = line.get_data()
    expected = section.peak_data.get_column(section.processed_signal_name).to_numpy()
    assert np.allclose(y, expected)
    assert np.allclose(x, section.peak_data.get_column("section_index").to_numpy() / FS)
    assert y.size == 120, "one point per peak, not one per interval"
    assert "Amplitude" in ax.get_ylabel()


def test_lower_panel_can_show_peak_spacing(widget: MatplotlibWidget) -> None:
    section = make_locked(marker=(1000, 1099))
    controller = draw(widget, [section], ResultPlotScope.ActiveSection)
    controller.set_lower_panel(ResultLowerPanel.PeakSpacing)

    ax = axis_by_title(widget, "Peak spacing")
    assert not any(a.get_title(loc="left").startswith("Peak amplitude") for a in widget.getFigure().axes)
    (line,) = ax.get_lines()
    x, y = line.get_data()
    peaks = section.peak_data.get_column("section_index").to_numpy()
    assert np.allclose(y, 1.0), "peaks 100 samples apart at 100 Hz"
    assert np.allclose(x, peaks[1:] / FS), "drawn at the later peak of each pair"
    assert y.size == 119, "one point per interval"
    assert ax.get_ylabel() == "Peak spacing [s]"
    assert ax.get_title(loc="left") == "Peak spacing (n = 119)", "nothing lies above the axis"
    assert marker_spans(ax) == [(10.0, 11.0)]

    controller.set_lower_panel(ResultLowerPanel.PeakAmplitude)
    assert len(axis_by_title(widget, "Peak amplitude").get_lines()) == 1


def test_a_long_pause_does_not_flatten_the_spacing_axis() -> None:
    spacing = np.r_[np.full(500, 4.0), 3000.0]
    fig = Figure()
    ax = fig.add_subplot()
    _label_spacing_panel(ax, spacing)
    assert ax.get_ylim() == (0.0, 5.0)
    assert ax.get_title(loc="left") == "Peak spacing (n = 501), 1 longer than 5 s not shown"


def test_spacing_panel_with_a_single_peak_is_empty_but_drawn() -> None:
    ax = Figure().add_subplot()
    _label_spacing_panel(ax, np.array([]))
    assert ax.get_title(loc="left") == "Peak spacing (n = 0)"


def test_spacing_does_not_bridge_two_sections(widget: MatplotlibWidget) -> None:
    sections = [make_locked(), make_locked(start=2 * N)]
    controller = draw(widget, sections, ResultPlotScope.AllLockedSections)
    controller.set_lower_panel(ResultLowerPanel.PeakSpacing)
    ax = axis_by_title(widget, "Peak spacing")
    assert [line.get_ydata().size for line in ax.get_lines()] == [119, 119]
    assert all(np.allclose(line.get_ydata(), 1.0) for line in ax.get_lines())


def test_markers_are_drawn_on_every_time_panel(widget: MatplotlibWidget) -> None:
    section = make_locked(marker=(1000, 1099))
    draw(widget, [section], ResultPlotScope.ActiveSection)

    axes = time_axes(widget)
    assert len(axes) == 3, "rate, info and amplitude panels"
    for ax in axes:
        assert marker_spans(ax) == [(10.0, 11.0)], ax.get_title(loc="left")
    scatter = axis_by_title(widget, "Rate vs.")
    assert marker_spans(scatter) == [], "the scatter has no time axis"


def test_markers_without_info_channel(widget: MatplotlibWidget) -> None:
    section = make_locked(marker=(500, 549), with_info=False)
    draw(widget, [section], ResultPlotScope.ActiveSection)

    axes = time_axes(widget)
    assert len(axes) == 2
    for ax in axes:
        assert marker_spans(ax) == [(5.0, 5.5)]


def test_no_markers_no_bands(widget: MatplotlibWidget) -> None:
    draw(widget, [make_locked()], ResultPlotScope.ActiveSection)
    for ax in widget.getFigure().axes:
        assert marker_spans(ax) == []


def test_all_locked_sections_place_markers_on_the_file_axis(widget: MatplotlibWidget) -> None:
    first = make_locked(start=0, marker=(1000, 1099))
    second = make_locked(start=N, marker=(200, 299))
    draw(widget, [first, second], ResultPlotScope.AllLockedSections)

    for ax in time_axes(widget):
        assert marker_spans(ax) == [(10.0, 11.0), (122.0, 123.0)], ax.get_title(loc="left")
