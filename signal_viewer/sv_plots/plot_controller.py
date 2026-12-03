# pyright: reportOptionalMemberAccess=false

"""`PlotController`: the two linked pyqtgraph plots of the Graph page (signal with peaks above, rate below)."""

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, cast

import numpy as np
import numpy.typing as npt
import polars as pl
import pyqtgraph as pg
from loguru import logger
from pyqtgraph.graphicsItems.ViewBox import ViewBox
from PySide6 import QtCore, QtGui, QtWidgets

from signal_viewer.constants import (
    HEIGHT_STEP_COL,
    RATE_ELEVATED_COL,
    SECTION_INDEX_COL,
    SPACING_IRREGULAR_COL,
    SPACING_PATTERN_COL,
    TIMESTAMP_COL,
)
from signal_viewer.enum_defs import GraphLowerPanel, PointSymbols, SectionChange, SVGColors, TimeAxisMode
from signal_viewer.help_texts import enum_doc
from signal_viewer.sv_plots.result_plot import spacing_axis_top
from signal_viewer.sv_config import Config
from signal_viewer.sv_plots.graphic_items import (
    ClickableRegionItem,
    EditingViewBox,
    RangeStripItem,
    TimeDeltaAxisItem,
)
from signal_viewer.utils import make_qbrush, make_qpen, safe_disconnect

if TYPE_CHECKING:
    from pyqtgraph.GraphicsScene import mouseEvents

    from signal_viewer.sv_data.data_models import SectionListModel
    from signal_viewer.sv_data.section import Section
    from signal_viewer.sv_gui import SVGUI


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


DOUBLE_BEAT_STRIPS: dict[str, tuple[SVGColors, str]] = {
    HEIGHT_STEP_COL: (SVGColors.DarkOrange, "height steps"),
    SPACING_PATTERN_COL: (SVGColors.MediumSpringGreen, "spacing pattern"),
    SPACING_IRREGULAR_COL: (SVGColors.DeepPink, "irregular spacing"),
    RATE_ELEVATED_COL: (SVGColors.LightGrey, "elevated rate"),
}
"""Colour and name of the strip of each double beat mark, from the bottom of the plot upwards."""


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
        # Marks of the double beat check: per plot, one strip per mark (`DOUBLE_BEAT_STRIPS`). Created on first use.
        self.double_beat_strips: list[dict[str, RangeStripItem]] = []
        self._show_regions = False
        self._section_model: SectionListModel | None = None
        self._time_mode_actions: dict[TimeAxisMode, list[QtGui.QAction]] = {}
        self._time_menus: list[QtWidgets.QMenu] = []
        self._lower_panel = GraphLowerPanel(Config.plot.graph_lower_panel)
        self._lower_panel_actions: dict[GraphLowerPanel, QtGui.QAction] = {}
        self._lower_panel_section: Section | None = None  # what the lower plot shows; redrawn when the panel is switched

        self._setup_plot_widgets()
        self._setup_plot_items()
        self._setup_plot_data_items()

        self.block_clicks = False

    def _setup_plot_widgets(self) -> None:
        widget_layout = QtWidgets.QVBoxLayout()
        widget_layout.setContentsMargins(0, 0, 0, 0)
        widget_layout.setSpacing(2)
        main_plot_widget = pg.PlotWidget(viewBox=EditingViewBox(name="main_plot"))
        rate_plot_widget = pg.PlotWidget(viewBox=ViewBox(name="rate_plot"))

        widget_layout.addWidget(main_plot_widget)
        widget_layout.addWidget(rate_plot_widget)
        self._gui.ui.plot_container.setLayout(widget_layout)
        self.pw_main = main_plot_widget
        self.pw_rate = rate_plot_widget

    def _setup_plot_items(self) -> None:
        p_main = cast(pg.PlotItem, self.pw_main.getPlotItem())
        p_rate = cast(pg.PlotItem, self.pw_rate.getPlotItem())

        for plt_item in (p_main, p_rate):
            plt_item.setAxisItems({"top": TimeDeltaAxisItem(orientation="top")})
            plt_item.showGrid(x=False, y=True)
            plt_item.setDownsampling(auto=True)
            plt_item.setClipToView(True)
            plt_item.addLegend(colCount=3)
            plt_item.addLegend().anchor(itemPos=(0, 1), parentPos=(0, 1), offset=(5, -5))
            plt_item.setMouseEnabled(x=True, y=False)

        p_main.vb.enableAutoRange(EditingViewBox.YAxis, enable=True)
        p_main.vb.setAutoPan(y=True)

        p_rate.vb.enableAutoRange(ViewBox.YAxis, enable=True)
        p_rate.vb.setAutoVisible(y=False)

        for plot_widget in (self.pw_main, self.pw_rate):
            self._add_time_axis_menu(plot_widget)
        self.set_time_axis_mode(Config.plot.time_axis_mode)
        self._add_lower_panel_menu()

        p_main.vb.setXLink("rate_plot")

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
            self.pw_rate.plotItem.vb.enableAutoRange(ViewBox.YAxis, enable=True)  # pyrefly: ignore[missing-attribute]
        legend = self.pw_rate.plotItem.legend  # pyrefly: ignore[missing-attribute]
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
        self.pw_main.plotItem.vb.setLimits(xMin=-0.25 * len_data, xMax=1.25 * len_data, maxYRange=1e5, minYRange=0.1)  # pyrefly: ignore[missing-attribute]
        self.pw_rate.plotItem.vb.setLimits(xMin=-0.25 * len_data, xMax=1.25 * len_data, maxYRange=1e5, minYRange=0.1)  # pyrefly: ignore[missing-attribute]
        self.pw_main.plotItem.vb.setRange(xRange=(0, len_data), disableAutoRange=False)  # pyrefly: ignore[missing-attribute]
        self.pw_rate.plotItem.vb.setRange(xRange=(0, len_data), disableAutoRange=False)  # pyrefly: ignore[missing-attribute]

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
        self.double_beat_strips.clear()
        self._lower_panel_section = None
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
        """
        Returns the current bounds of the region selector.

        Returns
        -------
        tuple[float, float]
            The min and max boundaries of the region selector.
        """
        x1, x2 = int(self.region_selector.getRegion()[0]), int(self.region_selector.getRegion()[1])  # pyright: ignore[reportArgumentType]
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
        if SectionChange.DOUBLE_BEATS in flags:
            self.set_double_beat_ranges(section.double_beat_ranges())
        elif SectionChange.PEAKS in flags and self._shows_double_beats and not section.has_double_beat_check:
            self.set_double_beat_ranges({})  # new or reset peaks dropped the marks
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
        peaks = section.peaks_local.to_numpy().astype(np.int64)
        if peaks.size < 2:
            self._apply_lower_panel_style()
            self.rate_curve.clear()
            return
        spacing = np.diff(peaks) / section.sampling_rate
        top, n_above = spacing_axis_top(spacing)
        self._apply_lower_panel_style(f", {n_above} longer than {top:.3g} s not shown" if n_above else "")
        self.set_rate_data(x_data=peaks[1:], y_data=spacing)
        self.pw_rate.plotItem.vb.setYRange(0.0, top, padding=0.02)  # pyrefly: ignore[missing-attribute]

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
            action.setToolTip(enum_doc(panel))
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
        reference = clock_reference(section.data.get_column(TIMESTAMP_COL)) if TIMESTAMP_COL in section.data.columns else None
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
            (TimeAxisMode.Original, "Original (since section start)"),
            (TimeAxisMode.Elapsed, "Elapsed since file start"),
            (TimeAxisMode.TimeOfDay, "Time of day"),
        ):
            action = QtGui.QAction(text, submenu, checkable=True)
            action.setToolTip(enum_doc(mode))
            action.triggered.connect(lambda _checked=False, m=mode: self.set_time_axis_mode(m))
            group.addAction(action)
            submenu.addAction(action)
            self._time_mode_actions.setdefault(mode, []).append(action)
        menu.addSeparator()
        menu.addMenu(submenu)
        self._time_menus.append(submenu)  # keeps the Python wrapper alive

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
        Shows the marks of the double beat check as thin strips along the bottom of the signal plot and of the lower
        plot, one above the other in the order and colours of `DOUBLE_BEAT_STRIPS`. `ranges` maps the mark names
        (`constants.DOUBLE_BEAT_RESULT_COLS`) to inclusive section-index ranges; a missing name clears that strip.
        """
        if not self.double_beat_strips:
            thickness = 0.025  # of the plot height, per strip
            for plot_widget in (self.pw_main, self.pw_rate):
                strips: dict[str, RangeStripItem] = {}
                for row, (name, (color, label)) in enumerate(DOUBLE_BEAT_STRIPS.items()):
                    qcolor = color.qcolor()
                    qcolor.setAlpha(210)
                    strip = RangeStripItem(qcolor, row * thickness, (row + 1) * thickness)
                    strip.setToolTip(f"Double beat check: {label}")
                    plot_widget.addItem(strip, ignoreBounds=True)
                    strips[name] = strip
                self.double_beat_strips.append(strips)
        for strips in self.double_beat_strips:
            for name, strip in strips.items():
                strip.set_ranges(ranges.get(name, []))

    @property
    def _shows_double_beats(self) -> bool:
        return any(strip.n_ranges for strips in self.double_beat_strips for strip in strips.values())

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
            self.clear_peaks()

        self.signal_curve.setData(y_data)
        self.pw_main.plotItem.vb.menu.autoRange()  # calling autoRange() on the vb menu ignores the region when switching to base section, not sure why but it works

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
        vb: EditingViewBox = self.pw_main.plotItem.vb  # type: ignore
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
        return self.pw_main.plotItem.vb.mapped_selection_rect  # type: ignore

    @QtCore.Slot()
    def fit_y_axis(self) -> None:
        """Rescales both axes of the main plot to the data ("Scale y-axis")."""
        # TODO: Update implementation so that scaling and panning are independent and correctly communicated to the user
        # enable = 0.99
        # self.pw_main.getPlotItem().getViewBox().enableAutoRange(pg.ViewBox.YAxis, enable=enable)  # type: ignore
        self.pw_main.getPlotItem().getViewBox().autoRange()
        # self.pw_main.plotItem.vb.menu.autoRange()
