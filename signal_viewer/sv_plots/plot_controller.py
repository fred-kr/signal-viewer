"""
`PlotController`: the pyqtgraph plots of the Graph page. From the top: the signal with its peaks, the double beat
track (only for a section with a double beat check), the rate or peak spacing, and the collapsible overview of the
whole section, which repeats the double beat marks along its bottom edge. The first three share the time axis.
"""

import datetime as dt
import warnings
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, cast

import numpy as np
import numpy.typing as npt
import polars as pl
import pyqtgraph as pg
from loguru import logger
from pyqtgraph.graphicsItems.ViewBox import ViewBox
from PySide6 import QtCore, QtGui, QtWidgets
from pyside_widgets import CollapsibleWidget

from signal_viewer.constants import (
    HEIGHT_STEP_COL,
    RATE_ELEVATED_COL,
    SECTION_INDEX_COL,
    SPACING_IRREGULAR_COL,
    SPACING_PATTERN_COL,
    TIMESTAMP_COL,
)
from signal_viewer.enum_defs import GraphLowerPanel, PointSymbols, SectionChange, SVGColors, TimeAxisMode
from signal_viewer.help_texts import enum_tooltip
from signal_viewer.sv_config import Config
from signal_viewer.sv_plots.graphic_items import (
    ClickableRegionItem,
    EditingViewBox,
    OverviewViewBox,
    RangeStripItem,
    ScrollingViewBox,
    TimeDeltaAxisItem,
)
from signal_viewer.sv_plots.result_plot import spacing_axis_top
from signal_viewer.utils import make_qbrush, make_qpen, safe_disconnect

if TYPE_CHECKING:
    from pyqtgraph.GraphicsScene import mouseEvents

    from signal_viewer.sv_data.data_models import SectionListModel
    from signal_viewer.sv_data.section import Section
    from signal_viewer.sv_gui import SVGUI


DOUBLE_BEAT_STRIPS: dict[str, tuple[SVGColors, str, str]] = {
    HEIGHT_STEP_COL: (SVGColors.DarkOrange, "height steps", "height"),
    SPACING_PATTERN_COL: (SVGColors.MediumSpringGreen, "spacing pattern", "pattern"),
    SPACING_IRREGULAR_COL: (SVGColors.DeepPink, "irregular spacing", "irregular"),
    RATE_ELEVATED_COL: (SVGColors.LightGrey, "elevated rate", "rate"),
}
"""
Colour, name (strip tooltip) and row label (left axis of the track) of each double beat mark, from the top
downwards. The double beat track shows them as labelled rows, the overview as thin rows along its bottom edge.
"""

TRACK_HEIGHT = 64
"""Height in pixels of the double beat track between the two plots."""
OVERVIEW_HEIGHT = 80
"""Height in pixels of the overview plot under the two plots, for a section without a double beat check."""
OVERVIEW_BAND_HEIGHT = 16
"""Height in pixels the rows of the double beat marks add to the overview: 4 px per mark."""
OVERVIEW_BAND_SHARE = OVERVIEW_BAND_HEIGHT / (OVERVIEW_HEIGHT + OVERVIEW_BAND_HEIGHT)
"""Share of the overview's height, from its bottom edge, that those rows take. The signal is drawn above it."""


def left_axis_width(font: QtGui.QFont | None = None) -> int:
    """
    Width in pixels shared by the left axes of all plots on the Graph page, so their x-axes line up: room for the
    widest row label of the double beat track and for a tick label like `-000000.0`.
    """
    metrics = QtGui.QFontMetrics(font or QtWidgets.QApplication.font())
    texts = ["-000000.0", *(short for _, _, short in DOUBLE_BEAT_STRIPS.values())]
    return max(metrics.horizontalAdvance(text) for text in texts) + 15  # tick mark and text offset


def clock_reference(stamps: pl.Series) -> tuple[dt.datetime, float] | None:
    """
    The clock time of sample 0 and the seconds per sample of a timestamp column, from its first and last present
    time; `None` when no time is present. Missing times at either end (or in between) do not matter.
    """
    present = stamps.is_not_null()
    if not present.any():
        return None
    positions = np.flatnonzero(present.to_numpy())
    first, last = int(positions[0]), int(positions[-1])
    t_first, t_last = stamps[first], stamps[last]
    seconds_per_sample = (t_last - t_first).total_seconds() / (last - first) if last > first else 1.0
    return t_first - dt.timedelta(seconds=first * seconds_per_sample), seconds_per_sample


class PlotController(QtCore.QObject):
    """
    Draws the active section and reports user intent.

    The plot never edits data itself: a click on a peak or on the curve only emits `sig_scatter_data_changed`, and
    the redraw comes back through `refresh_section` once the model has changed. Section regions are driven by the
    `SectionListModel` passed to `bind_section_model`; nothing else adds or removes them.
    """

    sig_scatter_data_changed = QtCore.Signal(str, object)  # (UpdatePeaksAction, section indices)
    sig_section_clicked = QtCore.Signal(object)  # the clicked Section
    sig_time_axis_mode_changed = QtCore.Signal(object)  # TimeAxisMode chosen in the right-click menu

    def __init__(self, parent: QtCore.QObject | None, gui: SVGUI) -> None:
        super().__init__(parent)

        self._gui = gui
        self.regions: list[ClickableRegionItem] = []
        self.marker_regions: list[pg.LinearRegionItem] = []  # on the signal plot
        self.rate_marker_regions: list[pg.LinearRegionItem] = []  # the same spans on the rate (bpm) plot
        # Marks of the double beat check: one strip per mark (`DOUBLE_BEAT_STRIPS`) in the double beat track.
        self.double_beat_strips: dict[str, RangeStripItem] = {}
        # The same marks over the whole section, as thin rows along the bottom edge of the overview.
        self.overview_strips: dict[str, RangeStripItem] = {}
        self._overview_band = False  # whether the overview keeps its bottom band free for those rows
        self._syncing_overview = False  # set while the overview window and the plots' x-range follow each other
        self._show_regions = False
        self._section_model: SectionListModel | None = None
        self._time_mode_actions: dict[TimeAxisMode, list[QtGui.QAction]] = {}
        self._time_menus: list[QtWidgets.QMenu] = []
        self._lower_panel = GraphLowerPanel(Config.plot.graph_lower_panel)
        self._lower_panel_actions: dict[GraphLowerPanel, QtGui.QAction] = {}
        self._lower_panel_section: Section | None = None

        self._setup_plot_widgets()
        self._setup_plot_items()
        self._setup_plot_data_items()

        self.block_clicks = False

    def _setup_plot_widgets(self) -> None:
        widget_layout = QtWidgets.QVBoxLayout()
        widget_layout.setContentsMargins(0, 0, 0, 0)
        widget_layout.setSpacing(2)
        main_plot_widget = pg.PlotWidget(viewBox=EditingViewBox(name="main_plot"))
        track_widget = pg.PlotWidget(viewBox=ScrollingViewBox(name="db_track"))
        track_widget.setFixedHeight(TRACK_HEIGHT)
        track_widget.setVisible(False)
        rate_plot_widget = pg.PlotWidget(viewBox=ScrollingViewBox(name="rate_plot"))
        overview_widget = pg.PlotWidget(viewBox=OverviewViewBox())
        overview_widget.setFixedHeight(OVERVIEW_HEIGHT)
        overview_widget.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Fixed)
        overview_panel = CollapsibleWidget(
            title="Overview", content_widget=overview_widget, expanded=Config.internal.overview_expanded, animated=False
        )
        overview_panel.setToolTip(
            "The whole active section; the shaded window is the span shown in the plots above. With a double beat "
            "check, the rows along the bottom edge are those of the double beat track."
        )
        overview_panel.sig_expanded_changed.connect(self._on_overview_expanded_changed)

        widget_layout.addWidget(main_plot_widget)
        widget_layout.addWidget(track_widget)
        widget_layout.addWidget(rate_plot_widget)
        widget_layout.addWidget(overview_panel)
        self._gui.ui.plot_container.setLayout(widget_layout)
        self.pw_main = main_plot_widget
        self.pw_track = track_widget
        self.pw_rate = rate_plot_widget
        self.pw_overview = overview_widget
        self.overview_panel = overview_panel

    def _setup_plot_items(self) -> None:
        p_main = cast(pg.PlotItem, self.pw_main.getPlotItem())
        p_rate = cast(pg.PlotItem, self.pw_rate.getPlotItem())

        for plt_item in (p_main, p_rate):
            plt_item.setAxisItems({"top": TimeDeltaAxisItem(orientation="top")})
            plt_item.showGrid(x=False, y=True)
            plt_item.setDownsampling(auto=True)
            plt_item.setClipToView(True)
            plt_item.addLegend(colCount=3)
            cast(pg.LegendItem, plt_item.addLegend()).anchor(itemPos=(0, 0), parentPos=(0, 0), offset=(5, 5))
            plt_item.setMouseEnabled(x=True, y=False)
            plt_item.setMenuEnabled(enableMenu=False, enableViewBoxMenu=True)

        if p_main.vb:
            p_main.vb.enableAutoRange(EditingViewBox.YAxis, enable=True)
            p_main.vb.setAutoVisible(x=False, y=True)

        if p_rate.vb:
            p_rate.vb.enableAutoRange(ViewBox.YAxis, enable=True)
            p_rate.vb.setAutoVisible(y=False)

        for plot_widget in (self.pw_main, self.pw_rate):
            self._add_time_axis_menu(plot_widget)
        self.set_time_axis_mode(Config.plot.time_axis_mode)
        self._add_lower_panel_menu()
        for plot_widget in (self.pw_main, self.pw_rate):
            self._add_image_actions(plot_widget)

        p_main.vb.setXLink("rate_plot")
        self._setup_double_beat_track()
        self._setup_overview()
        width = left_axis_width()
        for plot_widget in (self.pw_main, self.pw_track, self.pw_rate, self.pw_overview):
            plot_widget.getPlotItem().getAxis("left").setWidth(width)

    def _setup_double_beat_track(self) -> None:
        """
        The double beat track: one labelled row per mark of `DOUBLE_BEAT_STRIPS`, x-linked to the plots. It scrolls and
        zooms along the time axis like them; its y-range is fixed to 0..1, one quarter per row.
        """
        plot_item = cast(pg.PlotItem, self.pw_track.getPlotItem())
        plot_item.hideAxis("bottom")
        plot_item.hideButtons()
        plot_item.setMenuEnabled(False)
        vb = cast(ScrollingViewBox, plot_item.vb)
        self._track_vb = vb
        vb.setMouseEnabled(x=True, y=False)
        vb.enableAutoRange(x=False, y=False)
        vb.setYRange(0.0, 1.0, padding=0.0)
        vb.setXLink("main_plot")

        n = len(DOUBLE_BEAT_STRIPS)
        self.double_beat_strips = self._add_double_beat_strips(plot_item, band_height=1.0, gap=0.08 / n)
        ticks = [((n - row - 0.5) / n, short) for row, (_, _, short) in enumerate(DOUBLE_BEAT_STRIPS.values())]
        axis = plot_item.getAxis("left")
        axis.setTicks([ticks])
        axis.setStyle(tickLength=0)
        axis.setToolTip(
            "Double beat check, from the top: "
            + ", ".join(label for _, label, _ in DOUBLE_BEAT_STRIPS.values())
            + ". A row is filled where its mark is set."
        )

    @staticmethod
    def _add_double_beat_strips(plot_item: pg.PlotItem, band_height: float, gap: float) -> dict[str, RangeStripItem]:
        """
        Adds one strip per mark of `DOUBLE_BEAT_STRIPS` to `plot_item`, stacked in that order from the top of a band
        that takes `band_height` of the view height, from its bottom edge. `gap` (also a share of the view height)
        is left free above and below every strip. Returns the strips by mark name.
        """
        n = len(DOUBLE_BEAT_STRIPS)
        strips: dict[str, RangeStripItem] = {}
        for row, (name, (color, label, _)) in enumerate(DOUBLE_BEAT_STRIPS.items()):
            bottom, top = band_height * (n - row - 1) / n, band_height * (n - row) / n
            qcolor = color.qcolor()
            qcolor.setAlpha(230)
            strip = RangeStripItem(qcolor, bottom + gap, top - gap)
            strip.setToolTip(f"Double beat check: {label}")
            plot_item.addItem(strip, ignoreBounds=True)
            strips[name] = strip
        return strips

    def _setup_overview(self) -> None:
        """
        The overview under the plots: the whole signal of the active section and a window over the span the plots
        show. Dragging the window (or its edges), clicking, dragging or wheeling on the overview moves the plots, and
        the plots move the window. Along its bottom edge it has one thin row per double beat mark, in the order and
        colours of the double beat track; `_set_overview_band_shown` makes room for them.
        """
        plot_item = cast(pg.PlotItem, self.pw_overview.getPlotItem())
        plot_item.hideAxis("bottom")
        plot_item.hideButtons()
        plot_item.getAxis("left").setStyle(showValues=False, tickLength=0)
        vb = cast(OverviewViewBox, plot_item.vb)
        # Auto-range pads both ends alike, so it cannot keep the band of the rows free: `_fit_overview_y` sets the range.
        vb.enableAutoRange(x=False, y=False)
        self.overview_strips = self._add_double_beat_strips(plot_item, band_height=OVERVIEW_BAND_SHARE, gap=0.0)

        self.overview_curve = pg.PlotDataItem(
            pen=make_qpen(SVGColors.DodgerBlue, width=1),
            skipFiniteCheck=True,
            autoDownsample=True,
            downsampleMethod="subsample",  # since it's just an overview, no need for accuracy
        )
        plot_item.addItem(self.overview_curve)

        brush_color = SVGColors.LightGrey.qcolor()
        brush_color.setAlpha(70)
        hover_color = SVGColors.LightGrey.qcolor()
        hover_color.setAlpha(110)
        self.overview_window = pg.LinearRegionItem(
            brush=make_qbrush(brush_color),
            hoverBrush=make_qbrush(hover_color),
            pen=make_qpen(SVGColors.DarkGrey, width=2),
            hoverPen=make_qpen(SVGColors.GreenYellow, width=3),
        )
        self.overview_window.setZValue(10)
        plot_item.addItem(self.overview_window, ignoreBounds=True)

        self.overview_window.sigRegionChanged.connect(self._on_overview_window_moved)
        self.pw_main.getPlotItem().vb.sigXRangeChanged.connect(self._sync_overview_window)
        vb.sig_clicked.connect(self._center_view_at)
        vb.sig_wheel.connect(self._scroll_view)

    def _setup_plot_data_items(self) -> None:
        self._setup_signal_curve()
        self._setup_peak_scatter()
        self._setup_rate_curve()
        self._setup_region_selector()

    def _remove_plot_data_items(self) -> None:
        self._remove_signal_curve()
        self._remove_peak_scatter()
        self._remove_rate_curve()
        self._remove_region_selector()

    def _setup_signal_curve(self) -> None:
        pen = make_qpen(SVGColors.DodgerBlue, width=1)
        click_width = Config.plot.line_click_width
        signal = pg.PlotDataItem(
            pen=pen,
            skipFiniteCheck=True,
            autoDownsample=True,
            name="Signal",
        )
        signal.setCurveClickable(True, width=click_width)
        signal.sigClicked.connect(self._on_curve_clicked)
        signal.sigPlotChanged.connect(self.set_view_limits)
        self.signal_curve = signal
        self.pw_main.addItem(self.signal_curve)

    def _remove_signal_curve(self) -> None:
        if self.signal_curve is None:
            return
        self.signal_curve.sigClicked.disconnect(self._on_curve_clicked)
        self.signal_curve.sigPlotChanged.disconnect(self.set_view_limits)
        self.pw_main.removeItem(self.signal_curve)
        self.signal_curve.setParent(None)
        self.signal_curve = None

    def _setup_peak_scatter(self) -> None:
        brush = make_qbrush(SVGColors.GoldenRod)
        hover_brush = make_qbrush(SVGColors.Red)
        hover_pen = make_qpen(SVGColors.Black, width=1)

        scatter = pg.PlotDataItem(
            pxMode=True,
            symbolSize=10,
            pen=None,
            symbolPen=None,
            symbolBrush=brush,
            useCache=True,
            name="Peaks",
        )
        scatter.scatter.opts.update(
            {
                "hoverable": True,
                "hoverPen": hover_pen,
                "hoverSymbol": PointSymbols.Cross,
                "hoverBrush": hover_brush,
                "hoverSize": 14,
                "tip": None,
            }
        )
        scatter.setZValue(60)
        scatter.sigPointsClicked.connect(self._on_scatter_clicked)
        self.peak_scatter = scatter
        self.pw_main.addItem(self.peak_scatter)

    def _remove_peak_scatter(self) -> None:
        if self.peak_scatter is None:
            return
        self.peak_scatter.sigPointsClicked.disconnect(self._on_scatter_clicked)
        self.pw_main.removeItem(self.peak_scatter)
        self.peak_scatter.setParent(None)
        self.peak_scatter = None

    def _setup_rate_curve(self) -> None:
        pen = make_qpen(SVGColors.IndianRed, width=1)
        rate_curve = pg.PlotDataItem(
            pen=pen,
            skipFiniteCheck=True,
            autoDownsample=True,
            name="Rate",
        )
        self.rate_curve = rate_curve
        self.pw_rate.addItem(self.rate_curve)
        self._apply_lower_panel_style()

    def _apply_lower_panel_style(self, spacing_note: str = "") -> None:
        """
        Styles `rate_curve`, which carries whatever the lower plot shows, for the current panel: a line for the rate,
        dots for the peak spacing, with the matching legend text and y-axis behaviour. `spacing_note` is added to the
        legend text of the peak spacing.
        """
        if self.rate_curve is None:
            return
        spacing = self._lower_panel == GraphLowerPanel.PeakSpacing
        if spacing:
            self.rate_curve.setPen(None)
            self.rate_curve.setSymbol("o")
            self.rate_curve.setSymbolSize(3)
            self.rate_curve.setSymbolPen(None)
            self.rate_curve.setSymbolBrush(make_qbrush(SVGColors.IndianRed))
        else:
            self.rate_curve.setSymbol(None)
            self.rate_curve.setPen(make_qpen(SVGColors.IndianRed, width=1))
            self.pw_rate.plotItem.vb.enableAutoRange(ViewBox.YAxis, enable=True)
        legend = self.pw_rate.plotItem.legend
        label = legend.getLabel(self.rate_curve) if legend is not None else None
        if label is not None:
            label.setText(f"Peak spacing [s]{spacing_note}" if spacing else "Rate")

    def _remove_rate_curve(self) -> None:
        if self.rate_curve is None:
            return
        self.pw_rate.removeItem(self.rate_curve)
        self.rate_curve.setParent(None)
        self.rate_curve = None

    def _setup_region_selector(self) -> None:
        brush_col = SVGColors.LightGrey.qcolor()
        hover_brush_col = brush_col
        hover_brush_col.setAlpha(60)

        brush = make_qbrush(brush_col)
        line_pen = make_qpen(SVGColors.DarkGrey, width=3)

        hover_brush = make_qbrush(hover_brush_col)
        hover_pen = make_qpen(SVGColors.GreenYellow, width=5)
        self.region_selector = pg.LinearRegionItem(
            brush=brush,
            pen=line_pen,
            hoverBrush=hover_brush,
            hoverPen=hover_pen,
        )
        self.region_selector.setVisible(False)
        self.region_selector.setZValue(1e3)
        for line in self.region_selector.lines:
            line.addMarker("<|>", position=0.5, size=15)

        self.pw_main.addItem(self.region_selector)

    def _remove_region_selector(self) -> None:
        if self.region_selector:
            self.pw_main.removeItem(self.region_selector)
            self.region_selector.setParent(None)
            self.region_selector = None

    # --- Overview ----------------------------------------------------------------------------------------------------

    @QtCore.Slot(bool)
    def _on_overview_expanded_changed(self, expanded: bool) -> None:
        Config.internal.overview_expanded = expanded

    @QtCore.Slot(object, object)
    def _sync_overview_window(self, _vb: object = None, x_range: Sequence[float] | None = None) -> None:
        """Moves the overview window onto the x-range of the plots."""
        if self._syncing_overview:
            return
        if x_range is None:
            x_range = self.pw_main.getPlotItem().vb.viewRange()[0]
        self._syncing_overview = True
        try:
            self.overview_window.setRegion((float(x_range[0]), float(x_range[1])))
        finally:
            self._syncing_overview = False

    @QtCore.Slot(object)
    def _on_overview_window_moved(self, _region: object = None) -> None:
        """Shows the span of the overview window in the plots."""
        if self._syncing_overview:
            return
        x0, x1 = self.overview_window.getRegion()
        if x1 <= x0:
            return
        self._syncing_overview = True
        try:
            self.pw_main.getPlotItem().vb.setXRange(x0, x1, padding=0.0)
        finally:
            self._syncing_overview = False

    @QtCore.Slot(float)
    def _center_view_at(self, x: float) -> None:
        """Centres the span shown in the plots on `x`, keeping its width."""
        (x0, x1), _ = self.pw_main.getPlotItem().vb.viewRange()
        half = (x1 - x0) / 2
        self.pw_main.getPlotItem().vb.setXRange(x - half, x + half, padding=0.0)

    @QtCore.Slot(float)
    def _scroll_view(self, notches: float) -> None:
        """Scrolls the plots along the time axis like the mouse wheel over them (`ScrollingViewBox`)."""
        vb = self.pw_main.getPlotItem().vb
        (x0, x1), _ = vb.viewRange()
        vb.translateBy(x=-notches * ScrollingViewBox.scroll_fraction * (x1 - x0))

    def _set_overview_data(self, y_data: npt.ArrayLike | None) -> None:
        """Shows `y_data` in the overview, whole, and puts the window over the span of the plots."""
        if y_data is None:
            self.overview_curve.clear()
            return
        self.overview_curve.setData(y_data)
        n_samples = self.overview_curve.xData.size if self.overview_curve.xData is not None else 0
        if n_samples == 0:
            return
        self.overview_window.setBounds((0, n_samples))
        self.pw_overview.getPlotItem().vb.setXRange(0, n_samples, padding=0.0)
        self._fit_overview_y()

    def _fit_overview_y(self) -> None:
        """
        Fits the y-range of the overview to its signal, with 5 % of the signal's span free above and below. While the
        rows of the double beat marks show, the signal ends above them: the bottom `OVERVIEW_BAND_SHARE` stays free.
        """
        y_data = self.overview_curve.yData
        if y_data is None or y_data.size == 0:
            return
        with np.errstate(invalid="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # "All-NaN slice encountered"
            low, high = float(np.nanmin(y_data)), float(np.nanmax(y_data))
        if not (np.isfinite(low) and np.isfinite(high)):
            return
        span = (high - low) or 1.0
        top = high + 0.05 * span
        band = OVERVIEW_BAND_SHARE if self._overview_band else 0.0
        height = 1.1 * span / (1.0 - band)
        self.pw_overview.getPlotItem().vb.setYRange(top - height, top, padding=0.0)

    def _set_overview_band_shown(self, shown: bool) -> None:
        """
        Shows or hides the band of the double beat rows along the bottom edge of the overview. The band adds its
        height to the overview, so the signal above it keeps the height it has without a check.
        """
        self._overview_band = shown
        self.pw_overview.setFixedHeight(OVERVIEW_HEIGHT + (OVERVIEW_BAND_HEIGHT if shown else 0))
        self._fit_overview_y()

    @QtCore.Slot(int)
    def update_time_axis_scale(self, sampling_rate: int) -> None:
        """Makes the top axes show seconds for `sampling_rate` samples per second. Ignored while the rate is unknown (0)."""
        if sampling_rate == 0:
            return
        for plt_item in (self.pw_main.getPlotItem(), self.pw_rate.getPlotItem()):
            if plt_item is None:
                continue
            plt_item.getAxis("top").setScale(1 / sampling_rate)

    @QtCore.Slot(object)
    def set_view_limits(self, plt_data_item: pg.PlotDataItem) -> None:
        """
        Sets the plot view limits to fit the data.

        Parameters
        ----------
        plt_data_item : pg.PlotDataItem
            The plot data item used to determine the view limits.
        """
        if plt_data_item.xData is None or plt_data_item.xData.size == 0:
            return
        len_data = plt_data_item.xData.size
        self.pw_main.plotItem.vb.setLimits(xMin=-0.25 * len_data, xMax=1.25 * len_data, maxYRange=1e5, minYRange=0.1)
        self.pw_rate.plotItem.vb.setLimits(xMin=-0.25 * len_data, xMax=1.25 * len_data, maxYRange=1e5, minYRange=0.1)
        self._track_vb.setLimits(xMin=-0.25 * len_data, xMax=1.25 * len_data)
        for plot_widget in (self.pw_main, self.pw_rate):
            cast(ScrollingViewBox, plot_widget.getPlotItem().vb).full_x_range = (0, len_data)
        self.pw_main.plotItem.vb.setRange(xRange=(0, len_data), disableAutoRange=False)
        self.pw_rate.plotItem.vb.setRange(xRange=(0, len_data), disableAutoRange=False)

    def reset(self) -> None:
        """Resets all plot items, regions, and data items to initial state."""
        self.pw_main.clear()

        if self.pw_main.plotItem.legend:
            self.pw_main.plotItem.legend.clear()
        self.pw_rate.clear()

        if self.pw_rate.plotItem.legend:
            self.pw_rate.plotItem.legend.clear()

        self.unbind_section_model()
        self.clear_regions()
        # `pw_main.clear()` / `pw_rate.clear()` above already removed them from the plots
        self.marker_regions.clear()
        self.rate_marker_regions.clear()
        # The track and the overview are separate plots, which keep their items.
        self.set_double_beat_ranges({})
        self.pw_track.setVisible(False)
        self._set_overview_band_shown(False)
        self._set_overview_data(None)
        self._lower_panel_section = None
        for plot_widget in (self.pw_main, self.pw_rate):
            cast(ScrollingViewBox, plot_widget.getPlotItem().vb).full_x_range = None
        self._remove_plot_data_items()
        self._setup_plot_data_items()

    # --- Section regions ---------------------------------------------------------------------------------------------

    def bind_section_model(self, model: SectionListModel) -> None:
        """
        Mirrors `model` as regions on the main plot: one region per editable section, kept in sync with the model's
        row insertions, removals, renames and resets. Replaces any previous binding.
        """
        self.unbind_section_model()
        self._section_model = model
        model.rowsInserted.connect(self._on_sections_inserted)
        model.rowsAboutToBeRemoved.connect(self._on_sections_about_to_be_removed)
        model.modelReset.connect(self.clear_regions)
        model.dataChanged.connect(self._on_sections_data_changed)

        self.clear_regions()
        for section in model.editable_sections:
            self.mark_region(section)

    def unbind_section_model(self) -> None:
        """Disconnects from the bound `SectionListModel`, if any. The regions stay until `clear_regions`."""
        model = self._section_model
        if model is None:
            return
        safe_disconnect(model, model.rowsInserted, self._on_sections_inserted)
        safe_disconnect(model, model.rowsAboutToBeRemoved, self._on_sections_about_to_be_removed)
        safe_disconnect(model, model.modelReset, self.clear_regions)
        safe_disconnect(model, model.dataChanged, self._on_sections_data_changed)
        self._section_model = None

    @QtCore.Slot(QtCore.QModelIndex, int, int)
    def _on_sections_inserted(self, parent: QtCore.QModelIndex, first: int, last: int) -> None:
        if self._section_model is None:
            return
        base = self._section_model.get_base_section()
        for row in range(first, last + 1):
            section = self._section_model.get_section(self._section_model.index(row))
            if section is not None and section is not base:
                self.mark_region(section)

    @QtCore.Slot(QtCore.QModelIndex, int, int)
    def _on_sections_about_to_be_removed(self, parent: QtCore.QModelIndex, first: int, last: int) -> None:
        if self._section_model is None:
            return
        for row in range(first, last + 1):
            section = self._section_model.get_section(self._section_model.index(row))
            if section is not None:
                self.remove_region(section)

    @QtCore.Slot(QtCore.QModelIndex, QtCore.QModelIndex, object)
    def _on_sections_data_changed(
        self, top_left: QtCore.QModelIndex, bottom_right: QtCore.QModelIndex, roles: object = None
    ) -> None:
        for region in self.regions:
            region.refresh_tooltip()

    @QtCore.Slot(bool)
    def set_regions_visible(self, visible: bool) -> None:
        """Shows or hides every section region ("Section Overview"); new regions follow the same state."""
        for region in self.regions:
            region.setVisible(visible)
        self._show_regions = visible

    def _find_region(self, section: Section) -> ClickableRegionItem | None:
        return next((r for r in self.regions if r.section is section), None)

    def remove_region(self, section: Section) -> None:
        """Removes the region marking `section`, if there is one."""
        region = self._find_region(section)
        if region is None:
            return
        safe_disconnect(region, region.sig_clicked, self._on_region_clicked)
        self.regions.remove(region)
        self.pw_main.removeItem(region)
        region.setParent(None)

    def clear_regions(self) -> None:
        """Removes all regions from the plot and list of regions."""
        for region in self.regions:
            region.setParent(None)
            if region in self.pw_main.plotItem.items:
                safe_disconnect(region, region.sig_clicked, self._on_region_clicked)
                self.pw_main.removeItem(region)
        self.regions.clear()

    @QtCore.Slot(object)
    def _on_region_clicked(self, section: Section) -> None:
        self.sig_section_clicked.emit(section)

    def show_region_selector(
        self, bounds: tuple[float, float], selected_range: tuple[float, float] | None = None
    ) -> None:
        """
        Shows the region selector.

        Parameters
        ----------
        bounds : tuple[float, float]
            The min and max boundaries in plot coordinates in which the region selector is allowed.
        selected_range : tuple[float, float] | None or None
            The initial selected region, defaults to the lower third of the plot's x-axis.
        """
        if not self.region_selector:
            return

        self.region_selector.setBounds(bounds)
        view_range = self.pw_main.plotItem.vb.viewRange()[0]
        span = view_range[1] - view_range[0]
        initial_region = selected_range or (view_range[0], view_range[0] + 0.33 * span)
        self.region_selector.setRegion(initial_region)
        if self.region_selector not in self.pw_main.plotItem.items:
            self.pw_main.addItem(self.region_selector)

        self.region_selector.setVisible(True)

    def hide_region_selector(self) -> None:
        """Hides the region selector."""
        if self.region_selector:
            self.region_selector.setVisible(False)

    def mark_region(self, section: Section) -> None:
        """Draws a region spanning `section.global_bounds` on the main plot. Idempotent per section."""
        if self._find_region(section) is not None:
            return
        x1, x2 = section.global_bounds
        brush_color = SVGColors.Aquamarine.qcolor()
        brush_color.setAlpha(50)
        brush = make_qbrush(brush_color)

        hover_brush = make_qbrush(brush_color.lighter(180))

        pen_color = SVGColors.Orange.qcolor()
        pen = make_qpen(pen_color, width=3, style=QtCore.Qt.PenStyle.DashLine)

        hover_pen = make_qpen(pen_color.darker(200), width=5, style=QtCore.Qt.PenStyle.DashLine)

        marked_region = ClickableRegionItem(
            values=(x1, x2),
            brush=brush,
            hoverBrush=hover_brush,
            pen=pen,
            hoverPen=hover_pen,
            movable=False,
            section=section,
        )
        marked_region.setVisible(self._show_regions)
        marked_region.setZValue(10)
        marked_region.sig_clicked.connect(self._on_region_clicked)
        self.regions.append(marked_region)
        self.pw_main.addItem(marked_region)

    def get_region_bounds(self) -> tuple[int, int]:
        """Returns the current bounds of the region selector."""
        x1, x2 = int(self.region_selector.getRegion()[0]), int(self.region_selector.getRegion()[1])
        return x1, x2

    def refresh_section(self, section: Section, flags: SectionChange) -> None:
        """
        Redraws the parts of `section` named by `flags`.

        This is the only entry point `SVApp` uses after a model change; the individual `set_*` methods stay public for
        tests and for the initial draw.
        """
        if SectionChange.SIGNAL in flags:
            self.set_signal_data(section.processed_signal)
            self.set_time_reference_from_section(section)
        if SectionChange.PEAKS in flags:
            pos = section.get_peak_pos()
            self.set_peak_data(pos.get_column(SECTION_INDEX_COL), pos.get_column(section.processed_signal_name))
        if flags & (SectionChange.PEAKS | SectionChange.RATE):
            self._lower_panel_section = section
            if SectionChange.RATE in flags or self._lower_panel == GraphLowerPanel.PeakSpacing:
                self._draw_lower_panel(section)
        if SectionChange.MARKERS in flags:
            self.set_marker_ranges(section.marker_ranges())
        # The marks describe the peaks, so a peak change moves them too. The track and the rows of the overview show
        # only for a checked section.
        if flags & (SectionChange.DOUBLE_BEATS | SectionChange.PEAKS):
            checked = section.has_double_beat_check
            self.set_double_beat_ranges(section.double_beat_ranges() if checked else {})
            self.pw_track.setVisible(checked)
            if checked != self._overview_band:
                self._set_overview_band_shown(checked)
        if SectionChange.LOCK in flags:
            # The base section is created locked, so this also blocks edits on it.
            self.block_clicks = section.is_locked

    def _draw_lower_panel(self, section: Section) -> None:
        """Fills the lower plot from `section`: its rate, or the seconds between its peaks."""
        if self.rate_curve is None:
            return
        if self._lower_panel == GraphLowerPanel.PeakSpacing:
            self._draw_peak_spacing(section)
            return
        self._apply_lower_panel_style()
        rate = section.rate_data
        if rate.is_empty() or "rate_bpm" not in rate.columns:
            self.rate_curve.clear()
        else:
            self.set_rate_data(x_data=rate.get_column(SECTION_INDEX_COL), y_data=rate.get_column("rate_bpm"))

    def _draw_peak_spacing(self, section: Section) -> None:
        if self.rate_curve is None:
            return
        peaks = section.peaks_local.to_numpy().astype(np.int64)
        if peaks.size < 2:
            self._apply_lower_panel_style()
            self.rate_curve.clear()
            return
        spacing = np.diff(peaks) / section.sampling_rate
        top, n_above = spacing_axis_top(spacing)
        self._apply_lower_panel_style(f", {n_above} longer than {top:.3g} s not shown" if n_above else "")
        self.set_rate_data(x_data=peaks[1:], y_data=spacing)
        self.pw_rate.plotItem.vb.setYRange(0.0, top, padding=0.02)

    @property
    def lower_panel(self) -> GraphLowerPanel:
        """What the lower plot shows; stored in `Config.plot.graph_lower_panel`."""
        return self._lower_panel

    @QtCore.Slot(object)
    def set_lower_panel(self, panel: GraphLowerPanel | str) -> None:
        """Switches the lower plot (and the menu check marks) to `panel`, remembers it and redraws."""
        panel = GraphLowerPanel(panel)
        self._lower_panel = panel
        Config.plot.graph_lower_panel = panel
        for action_panel, action in self._lower_panel_actions.items():
            action.setChecked(action_panel == panel)
        self._apply_lower_panel_style()
        if self._lower_panel_section is not None:
            self._draw_lower_panel(self._lower_panel_section)

    def _add_lower_panel_menu(self) -> None:
        """Adds "Lower plot > Rate (bpm) / Peak spacing" to the right-click menu of the lower plot."""
        menu = self.pw_rate.getPlotItem().vb.menu
        submenu = QtWidgets.QMenu("Lower plot", menu)
        group = QtGui.QActionGroup(submenu)
        group.setExclusive(True)
        for panel, text in ((GraphLowerPanel.Rate, "Rate (bpm)"), (GraphLowerPanel.PeakSpacing, "Peak spacing")):
            action = QtGui.QAction(text, submenu, checkable=True)
            action.setToolTip(enum_tooltip(panel))
            action.setChecked(panel == self._lower_panel)
            action.triggered.connect(lambda _checked=False, p=panel: self.set_lower_panel(p))
            group.addAction(action)
            submenu.addAction(action)
            self._lower_panel_actions[panel] = action
        menu.addMenu(submenu)
        self._time_menus.append(submenu)  # keeps the Python wrapper alive

    @property
    def time_axes(self) -> list[TimeDeltaAxisItem]:
        """The top axes of the signal and the rate plot."""
        axes = [pw.getPlotItem().getAxis("top") for pw in (self.pw_main, self.pw_rate)]
        return [axis for axis in axes if isinstance(axis, TimeDeltaAxisItem)]

    def set_time_reference_from_section(self, section: Section) -> None:
        """
        Hands both top axes the time of `section`: the clock time of its first sample (from the `timestamp` column;
        `None` when the file has none), the seconds per sample, and the seconds from the file start to the section
        start. The seconds per sample come from the section's first and last timestamp, so the axis matches the
        file's clock at both ends however far the logger's rate is off.
        """
        start, seconds_per_sample = None, 1 / max(section.sampling_rate, 1)
        elapsed_offset = section.global_bounds[0] * seconds_per_sample
        reference = (
            clock_reference(section.data.get_column(TIMESTAMP_COL)) if TIMESTAMP_COL in section.data.columns else None
        )
        if reference is not None:
            start, seconds_per_sample = reference
            file_start = self._file_start_time()
            elapsed_offset = (
                (start - file_start).total_seconds()
                if file_start is not None
                else section.global_bounds[0] * seconds_per_sample
            )
        for axis in self.time_axes:
            axis.set_time_reference(start, seconds_per_sample, elapsed_offset)

    def _file_start_time(self) -> dt.datetime | None:
        """Clock time of the file's first row: the first timestamp of the base section, if there is one."""
        base = self._section_model.get_base_section() if self._section_model is not None else None
        if base is None or TIMESTAMP_COL not in base.data.columns:
            return None
        reference = clock_reference(base.data.get_column(TIMESTAMP_COL))
        return reference[0] if reference is not None else None

    @property
    def time_axis_mode(self) -> TimeAxisMode:
        """What the time axes show; stored in `Config.plot.time_axis_mode`."""
        return self._time_axis_mode

    @QtCore.Slot(object)
    def set_time_axis_mode(self, mode: TimeAxisMode | str) -> None:
        """
        Switches both time axes (and the menu check marks) to `mode` and remembers it in the settings. Emits
        `sig_time_axis_mode_changed` so the Results figure follows.
        """
        mode = TimeAxisMode(mode)
        changed = mode != getattr(self, "_time_axis_mode", None)
        self._time_axis_mode = mode
        Config.plot.time_axis_mode = mode
        for axis in self.time_axes:
            axis.set_mode(mode)
        for action_mode, actions in self._time_mode_actions.items():
            for action in actions:
                action.setChecked(action_mode == mode)
        if changed:
            self.sig_time_axis_mode_changed.emit(mode)

    def _add_time_axis_menu(self, plot_widget: pg.PlotWidget) -> None:
        """Adds "Time axis > Time of day / Elapsed since file start" to the plot's right-click menu."""
        menu = plot_widget.getPlotItem().vb.menu
        submenu = QtWidgets.QMenu("Time axis", menu)
        group = QtGui.QActionGroup(submenu)
        group.setExclusive(True)
        for mode, text in (
            (TimeAxisMode.Original, "Elapsed since section start"),
            (TimeAxisMode.Elapsed, "Elapsed since file start"),
            (TimeAxisMode.TimeOfDay, "Time of day"),
        ):
            action = QtGui.QAction(text, submenu, checkable=True)
            action.setToolTip(enum_tooltip(mode))
            action.triggered.connect(lambda _checked=False, m=mode: self.set_time_axis_mode(m))
            group.addAction(action)
            submenu.addAction(action)
            self._time_mode_actions.setdefault(mode, []).append(action)
        menu.addSeparator()
        menu.addMenu(submenu)
        self._time_menus.append(submenu)  # keeps the Python wrapper alive

    def _add_image_actions(self, plot_widget: pg.PlotWidget) -> None:
        """Adds "Copy image" and "Save image as..." for this plot alone to its right-click menu."""
        menu = plot_widget.getPlotItem().vb.menu
        menu.addSeparator()
        copy_action = menu.addAction("Copy image")
        copy_action.setToolTip("Copy this plot, as shown, to the clipboard as an image.")
        copy_action.triggered.connect(lambda: QtWidgets.QApplication.clipboard().setPixmap(plot_widget.grab()))
        save_action = menu.addAction("Save image as...")
        save_action.setToolTip("Save this plot, as shown, as a PNG or JPEG image.")
        save_action.triggered.connect(lambda: self._save_plot_image(plot_widget))

    def _save_plot_image(self, plot_widget: pg.PlotWidget) -> None:
        """Asks for a file name and saves `plot_widget` as shown there; PNG unless the name ends in .jpg or .jpeg."""
        plot_name = "signal" if plot_widget is self.pw_main else self._lower_panel.value
        section = self._lower_panel_section
        stem = f"{section.signal_name}_{plot_name}" if section is not None else plot_name
        start = Path(Config.internal.last_output_dir) / f"{stem}.png"
        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._gui, "Save plot image", start.as_posix(), "PNG image (*.png);;JPEG image (*.jpg *.jpeg)"
        )
        if not file_path:
            return
        path = Path(file_path)
        if path.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
            path = path.with_suffix(".png")
        if not plot_widget.grab().save(path.as_posix()):
            QtWidgets.QMessageBox.warning(self._gui, "Save plot image", f"Could not save the image to:\n\n{path}")
            return
        Config.internal.last_output_dir = path.parent.resolve().as_posix()
        logger.info(f"Saved plot image to {path}")

    def set_marker_ranges(self, ranges: Sequence[tuple[int, int]]) -> None:
        """
        Draws one shaded, non-interactive band per marked range (inclusive section indices) behind the signal and
        behind the rate curve, replacing the bands drawn before. Both plots share the section-index x-axis.
        """
        for plot_widget, regions in ((self.pw_main, self.marker_regions), (self.pw_rate, self.rate_marker_regions)):
            for region in regions:
                plot_widget.removeItem(region)
                region.setParent(None)
            regions.clear()
            for start, stop in ranges:
                region = self._make_marker_region(start, stop)
                regions.append(region)
                plot_widget.addItem(region)

    def set_double_beat_ranges(self, ranges: Mapping[str, Sequence[tuple[int, int]]]) -> None:
        """
        Fills the rows of the double beat track and of the overview (`DOUBLE_BEAT_STRIPS`) with the marks of the
        double beat check. `ranges` maps the mark names (`constants.DOUBLE_BEAT_RESULT_COLS`) to inclusive
        section-index ranges; a missing name clears that row. Showing or hiding the rows is up to the caller.
        """
        for strips in (self.double_beat_strips, self.overview_strips):
            for name, strip in strips.items():
                strip.set_ranges(ranges.get(name, []))

    @staticmethod
    def _make_marker_region(start: int, stop: int) -> pg.LinearRegionItem:
        brush_color = SVGColors.Crimson.qcolor()
        brush_color.setAlpha(45)
        pen_color = SVGColors.Crimson.qcolor()
        pen_color.setAlpha(120)
        region = pg.LinearRegionItem(
            values=(start, stop),
            brush=make_qbrush(brush_color),
            pen=make_qpen(pen_color, width=1),
            movable=False,
        )
        region.setZValue(-10)  # behind the curve, so clicks still reach it for adding peaks
        region.setAcceptHoverEvents(False)
        region.setToolTip(f"Marker: samples {start} to {stop}")
        return region

    def set_signal_data(self, y_data: npt.ArrayLike, clear: bool = False) -> None:
        """
        Sets the values of the signal curve.

        Parameters
        ----------
        y_data : ArrayLike
            1D array of signal values
        clear : bool, default False
            Whether to clear the existing signal and peak data before setting, by default False
        """
        if self.signal_curve is None:
            return
        if clear:
            self.signal_curve.clear()
            self.overview_curve.clear()
            self.clear_peaks()

        # The overview first: drawing the signal resets the x-range, which moves the overview window within its bounds.
        self._set_overview_data(y_data)
        self.signal_curve.setData(y_data)
        self._sync_overview_window()

    def set_rate_data(self, y_data: npt.ArrayLike, x_data: npt.ArrayLike | None = None, clear: bool = False) -> None:
        """
        Sets the values of the rate curve.

        Parameters
        ----------
        y_data : ArrayLike
            1D array of rate values
        x_data : ArrayLike or None, default None
            1D array of same length as `y_data`. If `None`, x is automatically set to `np.arange(len(y_data))`, by
            default `None`
        clear : bool, default False
            If `True`, explicitly calls `clear()` on the rate curve before setting, by default False
        """
        if self.rate_curve is None:
            return
        if clear:
            self.rate_curve.clear()

        if x_data is not None:
            self.rate_curve.setData(x_data, y_data)
        else:
            self.rate_curve.setData(y_data)

    def set_peak_data(self, x_data: npt.ArrayLike, y_data: npt.ArrayLike) -> None:
        """
        Sets the values of the peak scatter plot.

        Parameters
        ----------
        x_data : ArrayLike
            1D array of x-axis positions of the peaks
        y_data : ArrayLike
            1D array of y-axis positions of the peaks
        """
        if self.peak_scatter is None:
            return
        self.peak_scatter.setData(x=x_data, y=y_data)

    @QtCore.Slot()
    def clear_peaks(self) -> None:
        """Clears the peak scatter plot and rate curve."""
        if self.peak_scatter is None:
            return
        self.peak_scatter.clear()
        if self.rate_curve is not None:
            self.rate_curve.clear()
        # ? Unclear if this is a good way of forcing a redraw
        self.pw_main.invalidateScene()
        self.pw_rate.invalidateScene()

    def remove_selection_rect(self) -> None:
        """Removes the Ctrl+drag selection rectangle and forgets its bounds."""
        vb: EditingViewBox = self.pw_main.plotItem.vb
        vb.selection_box = None
        vb.mapped_selection_rect = None

    @QtCore.Slot(object, object, object)
    def _on_scatter_clicked(
        self,
        sender: pg.PlotDataItem,
        points: Sequence[pg.SpotItem],
        ev: mouseEvents.MouseClickEvent,
    ) -> None:
        """
        Handles click events on the peak scatter plot.

        Emits `sig_scatter_data_changed("remove", [x])` for the clicked point. The scatter itself is redrawn by
        `refresh_section` once the model has removed the peak.

        Parameters
        ----------
        sender : pg.PlotDataItem
            The scatter plot item that was clicked. Not used.
        points : Sequence[pg.SpotItem]
            A sequence of spot items that were under the cursor when the click occurred.
        ev : mouseEvents.MouseClickEvent
            The mouse click event.
        """
        ev.accept()
        if not self.peak_scatter or len(points) == 0 or self.block_clicks:
            return

        point_x = int(points[0].pos().x())
        self.sig_scatter_data_changed.emit("remove", np.array([point_x], dtype=np.int32))

    def _nearest_extreme_point(self, pos: QtCore.QPointF) -> tuple[int | float, int | float] | None:
        """
        Returns the x and y coordinates of the nearest point on the signal curve to the given position.

        Parameters
        ----------
        pos : QtCore.QPointF
            The position to find the nearest point to

        Returns
        -------
        tuple[int | float, int | float] | None
            The x and y coordinates of the nearest point, or `None` if no point is found
        """
        if self.signal_curve is None or self.block_clicks:
            return None

        radius_px = Config.plot.click_radius

        w = h = radius_px
        px, py = self.signal_curve.curve.pixelVectors()
        px = 0 if px is None else px.length()
        py = 0 if py is None else py.length()

        w *= px
        h *= py

        x = pos.x()
        y = pos.y()

        x_data, y_data = self.signal_curve.getOriginalDataset()
        if x_data is None or y_data is None:
            return None

        mask = (x_data + w > x) & (x_data - w < x) & (y_data + h > y) & (y_data - h < y)

        if not np.any(mask):
            return None

        closest_index = np.argmin(np.abs(y_data[mask] - y))

        x_pos = x_data[mask][closest_index]
        if self.peak_scatter is not None:
            peak_x, _ = self.peak_scatter.getOriginalDataset()
            if peak_x is not None and x_pos in peak_x:
                return None

        return x_pos, y_data[mask][closest_index]

    @QtCore.Slot(object, object)
    def _on_curve_clicked(self, sender: pg.PlotCurveItem, ev: mouseEvents.MouseClickEvent) -> None:
        """
        Handles click events on the signal curve.

        Searches for the nearest peak/valley to the click position. If one is found, emits
        `sig_scatter_data_changed("add", [x])`. The scatter is redrawn by `refresh_section` once the model has added
        the peak.

        Parameters
        ----------
        sender : pg.PlotCurveItem
            The curve item that was clicked. Not used.
        ev : mouseEvents.MouseClickEvent
            The mouse click event.
        """
        ev.accept()
        if self.block_clicks:
            logger.info("Click interaction is blocked for this section.")
            return
        if self.peak_scatter is None:
            return

        closest_extreme = self._nearest_extreme_point(ev.pos())
        if closest_extreme is None:
            logger.info("No peaks found within click radius.")
            return

        x_new, _ = closest_extreme
        self.sig_scatter_data_changed.emit("add", np.array([x_new], dtype=np.int32))

    @QtCore.Slot()
    def remove_peaks_in_selection(self) -> None:
        """
        Emits `sig_scatter_data_changed("remove", xs)` for every peak inside the selection rectangle, then clears the
        rectangle.
        """
        r = self.get_selection_area()
        if r is None or self.peak_scatter is None or self.block_clicks:
            self.remove_selection_rect()
            return

        rx, ry, rw, rh = r.x(), r.y(), r.width(), r.height()

        # The full peak set, not `self.peak_scatter.scatter.getData()`: the child scatter holds the auto-downsampled
        # points, so when zoomed out it misses most peaks inside the rectangle.
        scatter_x, scatter_y = self.peak_scatter.getOriginalDataset()
        if scatter_x is None or scatter_y is None:
            self.remove_selection_rect()
            return

        inside = (scatter_x >= rx) & (scatter_x <= rx + rw) & (scatter_y >= ry) & (scatter_y <= ry + rh)

        self.remove_selection_rect()
        if np.any(inside):
            self.sig_scatter_data_changed.emit("remove", scatter_x[inside].astype(np.int32))

    def get_selection_area(self) -> QtCore.QRectF | None:
        """
        Get the current selection rectangle.

        Returns
        -------
        QtCore.QRectF | None
            The selection rectangle, or `None` if no selection rectangle is currently active.
        """
        return self.pw_main.plotItem.vb.mapped_selection_rect

    # @QtCore.Slot()
    # def fit_y_axis(self) -> None:
    #     """Rescales both axes of the main plot to the data ("Scale y-axis")."""
    #     # enable = 0.99
    #     # self.pw_main.getPlotItem().getViewBox().enableAutoRange(pg.ViewBox.YAxis, enable=enable)
    #     self.pw_main.getPlotItem().getViewBox().autoRange()
    #     # self.pw_main.plotItem.vb.menu.autoRange()
