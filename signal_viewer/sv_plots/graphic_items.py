"""
pyqtgraph items customized for the editing plot: a view box with Ctrl+drag selection and a trimmed right-click menu,
a time axis showing the time of day or the elapsed time, and a clickable region marking a section.
"""

import datetime as dt
import weakref
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Literal, cast

import numpy as np
import numpy.typing as npt
import pyqtgraph as pg
from pyqtgraph.functions import BrushKeywordArgs, PenKeywordArgs
from pyqtgraph.graphicsItems.ViewBox import ViewBox
from pyqtgraph.GraphicsScene import mouseEvents
from pyqtgraph.Point import Point
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtGui import QBrush, QPen

from signal_viewer.enum_defs import MouseButtons, TimeAxisMode

if TYPE_CHECKING:
    from pyqtgraph.GraphicsScene import mouseEvents

    from signal_viewer.sv_data.section import Section


def _get_button_type(ev: mouseEvents.MouseDragEvent) -> MouseButtons:
    if ev.button() == QtCore.Qt.MouseButton.MiddleButton:
        return MouseButtons.MiddleButton
    elif ev.button() == QtCore.Qt.MouseButton.LeftButton:
        if ev.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier:
            return MouseButtons.LeftButtonWithControl
        else:
            return MouseButtons.LeftButton
    elif ev.button() == QtCore.Qt.MouseButton.RightButton:
        return MouseButtons.RightButton
    else:
        return MouseButtons.Unknown


class PlotContextMenu(QtWidgets.QMenu):
    """
    Right-click menu of a `ScrollingViewBox`: "View all", the "Y axis" options and whatever the plot controller adds
    after them. Replaces pyqtgraph's `ViewBoxMenu`, whose axis range, axis link and mouse mode controls the Graph
    page does not use.
    """

    def __init__(self, view: ScrollingViewBox) -> None:
        super().__init__()
        self._view = weakref.ref(view)  # the view owns the menu; a strong reference would keep both alive
        self.action_view_all = QtGui.QAction("View all", self)
        self.action_view_all.setToolTip("Zoom out to the whole signal.")
        self.action_view_all.triggered.connect(self._view_all)
        self.addAction(self.action_view_all)

        # pyqtgraph's own y-axis options, with its tooltips. The view box keeps the state; the menu only shows it.
        self.menu_y_axis = QtWidgets.QMenu("Y axis", self)
        self.menu_y_axis.setToolTipsVisible(True)
        self.action_y_auto_pan = QtGui.QAction("Auto pan only", self.menu_y_axis, checkable=True)
        self.action_y_auto_pan.setToolTip(
            "When checked, the axis will automatically pan to center on the current data, but the scale along this "
            "axis will not change."
        )
        self.action_y_auto_pan.toggled.connect(self._set_y_auto_pan)
        self.action_y_visible_only = QtGui.QAction("Visible data only", self.menu_y_axis, checkable=True)
        self.action_y_visible_only.setToolTip(
            "When checked, the axis will only auto-scale to data that is visible along the orthogonal axis."
        )
        self.action_y_visible_only.toggled.connect(self._set_y_visible_only)
        self.menu_y_axis.addActions([self.action_y_auto_pan, self.action_y_visible_only])
        self.addMenu(self.menu_y_axis)
        self.aboutToShow.connect(self.sync_y_axis_actions)

    @QtCore.Slot()
    def _view_all(self) -> None:
        view = self._view()
        if view is not None:
            view.view_all()

    @QtCore.Slot()
    def sync_y_axis_actions(self) -> None:
        """Sets the check marks of the "Y axis" options from the view box, which code may have changed since."""
        view = self._view()
        if view is None:
            return
        state = cast("dict[str, list[bool]]", view.state)
        for action, checked in (
            (self.action_y_auto_pan, state["autoPan"][1]),
            (self.action_y_visible_only, state["autoVisibleOnly"][1]),
        ):
            with QtCore.QSignalBlocker(action):
                action.setChecked(bool(checked))

    @QtCore.Slot(bool)
    def _set_y_auto_pan(self, checked: bool) -> None:
        view = self._view()
        if view is not None:
            view.setAutoPan(y=checked)

    @QtCore.Slot(bool)
    def _set_y_visible_only(self, checked: bool) -> None:
        view = self._view()
        if view is not None:
            view.setAutoVisible(y=checked)

    def setViewList(self, views: Sequence[ViewBox]) -> None:
        """Called by `ViewBox.updateViewLists` for the axis link controls, which this menu does not have."""


class ScrollingViewBox(ViewBox):
    """
    `pyqtgraph.ViewBox.ViewBox` whose mouse wheel scrolls along the time axis instead of zooming it.

    Wheel: scroll by `scroll_fraction` of the visible time span per notch. Ctrl+wheel: zoom the time axis around the
    cursor (pyqtgraph's own wheel). The view limits set with `setLimits` stop the scrolling at the ends of the data.

    Right click: `PlotContextMenu`, without the entries pyqtgraph adds from parent items and the scene ("Export...").
    """

    scroll_fraction = 0.1

    def __init__(self, *args: Any, **kargs: Any) -> None:
        super().__init__(*args, **kargs)
        self.full_x_range: tuple[float, float] | None = None
        """The x-range of the whole data, shown by `view_all`. Set by the owner when the data changes."""
        self._applyMenuEnabled()  # `ViewBox.__init__` creates a `ViewBoxMenu` without going through it

    def view_all(self) -> None:
        """
        Shows `full_x_range` and leaves the y-range to its own rule. Without `full_x_range`, falls back to pyqtgraph's
        `autoRange`, which with clip-to-view curves only fits the samples currently drawn.
        """
        if self.full_x_range is None:
            self.autoRange()
            return
        self.setXRange(*self.full_x_range)

    def suggestPadding(self, axis: int) -> float:
        """No padding along the time axis, so the signal reaches both edges of the plot. The y-axis keeps pyqtgraph's."""
        if axis == ViewBox.XAxis:
            return 0.0
        return super().suggestPadding(axis)

    def _applyMenuEnabled(self) -> None:
        if self.menuEnabled():
            if not isinstance(self.menu, PlotContextMenu):
                self.menu = PlotContextMenu(self)
        elif self.menu is not None:
            self.menu.setParent(None)
            self.menu = None

    def raiseContextMenu(self, ev: mouseEvents.MouseClickEvent) -> None:
        if self.menu is not None:
            self.menu.popup(ev.screenPos().toPoint())

    def wheelEvent(self, ev: QtWidgets.QGraphicsSceneWheelEvent, axis: int | None = None) -> None:
        zoom = bool(ev.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier)
        x_enabled = cast("list[bool]", self.state["mouseEnabled"])[0]
        if zoom or axis == 1 or not x_enabled:
            super().wheelEvent(ev, axis)
            return
        (x_min, x_max), _ = self.viewRange()
        notches = ev.delta() / 120  # 120 per notch of a standard wheel; trackpads send fractions of it
        self._resetTarget()
        self.translateBy(x=-notches * self.scroll_fraction * (x_max - x_min))
        ev.accept()
        self.sigRangeChangedManually.emit(self.state["mouseEnabled"])


class OverviewViewBox(ViewBox):
    """
    View box of the overview under the Graph page plots. It never pans or zooms itself; it reports what the mouse
    does so the plot controller can move the editing plots.

    Left click or left drag on empty space: `sig_clicked` with the x-value under the cursor, again for every drag step.
    Wheel: `sig_wheel` with the number of notches (fractions from trackpads).
    """

    sig_clicked = QtCore.Signal(float)
    sig_wheel = QtCore.Signal(float)

    def __init__(self, *args: Any, **kargs: Any) -> None:
        super().__init__(*args, **kargs)
        self.setMouseEnabled(x=False, y=False)
        self.setMenuEnabled(False)

    def mouseClickEvent(self, ev: mouseEvents.MouseClickEvent) -> None:
        if ev.button() != QtCore.Qt.MouseButton.LeftButton:
            ev.ignore()
            return
        ev.accept()
        self.sig_clicked.emit(float(self.mapSceneToView(ev.scenePos()).x()))

    def mouseDragEvent(self, ev: mouseEvents.MouseDragEvent, axis: int | None = None) -> None:
        if ev.button() != QtCore.Qt.MouseButton.LeftButton:
            ev.ignore()
            return
        ev.accept()
        self.sig_clicked.emit(float(self.mapSceneToView(ev.scenePos()).x()))

    def wheelEvent(self, ev: QtWidgets.QGraphicsSceneWheelEvent, axis: int | None = None) -> None:
        ev.accept()
        self.sig_wheel.emit(ev.delta() / 120)


class PlotIconButton(pg.ButtonItem):
    """
    `pyqtgraph.ButtonItem` that paints an icon of the dark icon theme (white on transparent). The plots keep
    pyqtgraph's black background in both colour schemes, so the button takes the dark theme's icon whatever theme
    the window uses, like pyqtgraph's own "A" button. The SVG is painted at the screen's resolution on every repaint.
    """

    def __init__(self, icon_name: str, width: int, parent_item: QtWidgets.QGraphicsItem, tooltip: str) -> None:
        import signal_viewer.generated.rc_icon_themes  # noqa: F401  registers :/icon-themes (`appearance.install` does too)

        super().__init__(width=width, parentItem=parent_item)
        self.icon = QtGui.QIcon(f":/icon-themes/dark/scalable/{icon_name}.svg")
        self.setToolTip(tooltip)

    def paint(self, p: QtGui.QPainter, *args: Any) -> None:
        self.icon.paint(p, self.boundingRect().toRect())


class SignalPlotItem(pg.PlotItem):
    """
    `pyqtgraph.PlotItem` of the Graph page plots. Above pyqtgraph's "A" button in the lower left corner, it stacks a
    zoom-in and a zoom-out button for the time axis, shown while the mouse is over the plot. The "A" button shows the
    whole signal ("View all") and is enlarged to the size of the zoom buttons.
    """

    zoom_factor = 2.0
    """How much one click on a zoom button narrows or widens the visible time span."""
    _BUTTON_SIZE = 20  # pyqtgraph draws the "A" button at 14 px; 20 px is its pixmap's own size, so it stays sharp
    _BUTTON_GAP = 4

    def __init__(self, *args: Any, **kargs: Any) -> None:
        self.zoom_buttons: list[PlotIconButton] = []  # `PlotItem.__init__` already calls `updateButtons`
        super().__init__(*args, **kargs)
        self.zoom_in_btn = PlotIconButton("ZoomIn", self._BUTTON_SIZE, self, "Zoom in on the time axis.")
        self.zoom_in_btn.clicked.connect(lambda: self.zoom_time_axis(1 / self.zoom_factor))
        self.zoom_out_btn = PlotIconButton("ZoomOut", self._BUTTON_SIZE, self, "Zoom out on the time axis.")
        self.zoom_out_btn.clicked.connect(lambda: self.zoom_time_axis(self.zoom_factor))
        self.zoom_buttons = [self.zoom_in_btn, self.zoom_out_btn]
        if self.autoBtn is not None:
            self.autoBtn.setToolTip("Show the whole signal.")
            # `PlotItem.resizeEvent` places the button by its mapped height, so a scale keeps it in the corner
            self.autoBtn.setScale(self._BUTTON_SIZE / self.autoBtn.boundingRect().width())
        self.resizeEvent(None)
        self.updateButtons()

    def zoom_time_axis(self, factor: float) -> None:
        """Scales the visible time span by `factor` around its centre: below 1 zooms in, above 1 zooms out."""
        vb = self.vb
        if vb is None:
            return
        vb.scaleBy(x=factor)
        vb.sigRangeChangedManually.emit(vb.state["mouseEnabled"])

    def autoBtnClicked(self) -> None:
        vb = self.vb
        if isinstance(vb, ScrollingViewBox):
            vb.view_all()
            vb.enableAutoRange(y=True)
            vb.sigRangeChangedManually.emit(vb.state["mouseEnabled"])
        else:
            super().autoBtnClicked()

    def updateButtons(self) -> None:
        super().updateButtons()
        try:
            shown = self._exportOpts is False and self.mouseHovering and not self.buttonsHidden
            for button in self.zoom_buttons:
                button.setVisible(shown)
        except RuntimeError:
            pass  # the plot has been deleted

    def resizeEvent(self, ev: QtWidgets.QGraphicsSceneResizeEvent | None) -> None:
        super().resizeEvent(ev)
        self._place_zoom_buttons()

    def _place_zoom_buttons(self) -> None:
        """Stacks the zoom buttons above the "A" button, which pyqtgraph keeps in the lower left corner: zoom in on top."""
        if self.autoBtn is None:
            return
        x = self.autoBtn.pos().x()
        y = self.size().height() - self._BUTTON_SIZE
        for button in reversed(self.zoom_buttons):
            y -= self._BUTTON_SIZE + self._BUTTON_GAP
            button.setPos(x, y)


class EditingViewBox(ScrollingViewBox):
    """
    `ScrollingViewBox` that makes selection of data easier.
    """

    def __init__(self, *args: Any, **kargs: Any) -> None:
        super().__init__(*args, **kargs)
        self._selection_box: QtWidgets.QGraphicsRectItem | None = None
        self.mapped_selection_rect: QtCore.QRectF | None = None

    @property
    def selection_box(self) -> QtWidgets.QGraphicsRectItem:
        """The translucent rectangle drawn while Ctrl+dragging. Created on first access, hidden by default."""
        if self._selection_box is None:
            selection_box = QtWidgets.QGraphicsRectItem(0, 0, 1, 1)
            pen = pg.mkPen((100, 255, 100, 255))
            brush = pg.mkBrush((100, 255, 100, 100))
            selection_box.setPen(pen)
            selection_box.setBrush(brush)
            selection_box.setZValue(1e9)
            selection_box.hide()
            self._selection_box = selection_box
            self.addItem(selection_box, ignoreBounds=True)
        return self._selection_box

    @selection_box.setter
    def selection_box(self, selection_box: QtWidgets.QGraphicsRectItem | None) -> None:
        if self._selection_box is not None:
            self.removeItem(self._selection_box)
        self._selection_box = selection_box
        if selection_box is None:
            return
        selection_box.setZValue(1e9)
        selection_box.hide()
        self.addItem(selection_box, ignoreBounds=True)
        return

    def mouseDragEvent(self, ev: mouseEvents.MouseDragEvent, axis: int | None = None) -> None:
        ev.accept()

        pos = ev.pos()
        last_pos = ev.lastPos()
        dif: Point = (pos - last_pos) * np.array([-1, -1])

        mouse_enabled = np.array(self.state["mouseEnabled"], dtype=np.float64)
        mask = mouse_enabled.copy()
        if axis is not None:
            mask[1 - axis] = 0.0

        button_type = _get_button_type(ev)

        if button_type in {MouseButtons.MiddleButton, MouseButtons.LeftButtonWithControl}:
            if ev.isFinish():
                r = QtCore.QRectF(ev.pos(), ev.buttonDownPos())
                self.mapped_selection_rect = self.mapToView(r).boundingRect()
            else:
                self.updateSelectionBox(ev.pos(), ev.buttonDownPos())
                self.mapped_selection_rect = None
        elif button_type == MouseButtons.LeftButton:
            if self.state["mouseMode"] == ViewBox.RectMode and axis is None:
                if ev.isFinish():
                    self._on_left_mouse_drag_finished(ev, pos)
                else:
                    self.updateScaleBox(ev.buttonDownPos(), ev.pos())
            else:
                self._on_left_mouse_drag(dif, mask)
        elif button_type == MouseButtons.RightButton:
            self._on_right_mouse_drag(mask, ev, mouse_enabled)

    def _on_right_mouse_drag(
        self,
        mask: npt.NDArray[np.float64],
        ev: mouseEvents.MouseDragEvent,
        mouse_enabled: npt.NDArray[np.float64],
    ) -> None:
        if self.state["aspectLocked"] is not False:
            mask[0] = 0

        dif = np.array(
            [
                -(ev.screenPos().x() - ev.lastScreenPos().x()),
                ev.screenPos().y() - ev.lastScreenPos().y(),
            ]
        )
        s = ((mask * 0.02) + 1) ** dif

        tr = pg.invertQTransform(self.childGroup.transform())

        x = s[0] if mouse_enabled[0] == 1 else None
        y = s[1] if mouse_enabled[1] == 1 else None

        center = Point(tr.map(ev.buttonDownPos(QtCore.Qt.MouseButton.RightButton)))
        self._resetTarget()
        self.scaleBy(x=x, y=y, center=center)
        self.sigRangeChangedManually.emit(self.state["mouseEnabled"])

    def _on_left_mouse_drag(self, dif: Point, mask: npt.NDArray[np.float64]) -> None:
        tr = pg.invertQTransform(self.childGroup.transform())
        tr = tr.map(dif * mask) - tr.map(Point(0, 0))

        x = tr.x() if mask[0] == 1 else None
        y = tr.y() if mask[1] == 1 else None

        self._resetTarget()
        if x is not None or y is not None:
            self.translateBy(x=x, y=y)
        self.sigRangeChangedManually.emit(self.state["mouseEnabled"])

    def _on_left_mouse_drag_finished(self, ev: mouseEvents.MouseDragEvent, pos: Point) -> None:
        self.rbScaleBox.hide()
        ax = QtCore.QRectF(Point(ev.buttonDownPos(ev.button())), Point(pos))
        ax = self.childGroup.mapRectFromParent(ax)
        self.showAxRect(ax)
        self.axHistoryPointer += 1
        self.axHistory = self.axHistory[: self.axHistoryPointer] + [ax]

    def updateSelectionBox(self, pos1: Point, pos2: Point) -> None:
        """Resizes the selection rectangle to span `pos1` and `pos2` (view coordinates) and shows it."""
        rect = QtCore.QRectF(pos1, pos2)
        rect = self.childGroup.mapRectFromParent(rect)
        self.selection_box.setPos(rect.topLeft())
        tr = QtGui.QTransform.fromScale(rect.width(), rect.height())
        self.selection_box.setTransform(tr)
        self.selection_box.show()


_EPOCH = dt.datetime(1970, 1, 1)
_MINUTE, _HOUR = 60, 3600

# Tick spacings in seconds, finest first. The axis takes the finest one whose labels still fit next to each other.
TICK_SPACINGS = (
    0.01, 0.02, 0.05, 0.1, 0.2, 0.5,
    1, 2, 5, 10, 15, 30,
    60, 120, 300, 600, 900, 1800,
    3600, 7200, 10800, 21600, 43200, 86400, 2 * 86400, 7 * 86400,
)  # fmt: skip
_LABEL_GAP_PX = 14
FILE_ELAPSED_LABEL = "Elapsed time since file start"
SECTION_ELAPSED_LABEL = "Elapsed time since section start"
_NO_CLOCK_LABEL = "Elapsed time since file start (no date-time column in the file, so no time of day)"


def format_time_of_day(seconds_since_epoch: float, spacing: float) -> str:
    """Clock label for a tick: `HH` for hour spacings, `HH:MM` for minutes, `HH:MM:SS.mmm` below a minute."""
    when = _EPOCH + dt.timedelta(seconds=round(seconds_since_epoch, 3))
    if spacing >= _HOUR:
        return f"{when:%H}"
    if spacing >= _MINUTE:
        return f"{when:%H:%M}"
    return f"{when:%H:%M:%S}.{when.microsecond // 1000:03d}"


def format_elapsed(seconds: float, spacing: float) -> str:
    """Elapsed-time label: `30 h` for hour spacings, `30:15` for minutes, `30:15:02.250` below a minute."""
    sign = "-" if seconds < -5e-4 else ""
    millis = round(abs(seconds) * 1000)
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, ms = divmod(rest, 1000)
    if spacing >= _HOUR:
        return f"{sign}{hours} h"
    if spacing >= _MINUTE:
        return f"{sign}{hours}:{minutes:02d}"
    return f"{sign}{hours}:{minutes:02d}:{secs:02d}.{ms:03d}"


class TimeDeltaAxisItem(pg.AxisItem):
    """
    Time axis of the editing plots, in one of three `TimeAxisMode`s.

    - `SectionElapsed`: the time since the section start, 0 at sample 0. `30 h`, `30:15`, `30:15:02.250`.
    - `TimeOfDay`: the clock time, `clock_start` being the time of sample 0. `HH:MM:SS.mmm` close up, `HH:MM`, and
      only the full hour (`06`, `18`) when zoomed out; the label names the visible dates.
    - `FileElapsed`: the time since the file start, `elapsed_offset` seconds at sample 0. Formatted like
      `SectionElapsed`.

    Without a clock (`clock_start is None`), `TimeOfDay` shows the time since the file start. Values are sample
    indices; sample `x` lies `x * seconds_per_sample` after sample 0. Ticks sit on whole multiples of their spacing
    (full hours, full minutes, ...), and the spacing is the finest whose labels, measured in the axis' own font, do
    not touch.
    """

    def __init__(self, orientation: Literal["left", "right", "top", "bottom"] = "bottom", **kwargs: Any) -> None:
        super().__init__(orientation, **kwargs)
        self.autoSIPrefix = False
        self.clock_start: dt.datetime | None = None
        self.seconds_per_sample = 1.0
        self.elapsed_offset = 0.0
        self.mode = TimeAxisMode.TimeOfDay
        self._metrics: QtGui.QFontMetrics | None = None
        self._set_label_text(FILE_ELAPSED_LABEL)
        self._refresh()

    # --- configuration -------------------------------------------------------------------------------------------

    def set_time_reference(
        self, clock_start: dt.datetime | None, seconds_per_sample: float, elapsed_offset: float = 0.0
    ) -> None:
        """
        Sets the clock time of sample 0 (`None`: the file has none), the seconds between samples and the seconds
        from the file start to sample 0. `PlotController.set_time_reference_from_section` derives them from the
        section's timestamps, so the axis stays right over days even when the logger runs slightly fast or slow.
        """
        self.clock_start = clock_start
        self.seconds_per_sample = seconds_per_sample
        self.elapsed_offset = elapsed_offset
        self._refresh()

    def set_mode(self, mode: TimeAxisMode) -> None:
        """Switches between the time of day and the elapsed time since the section or the file start."""
        self.mode = TimeAxisMode(mode)
        self._refresh()

    @property
    def shows_time_of_day(self) -> bool:
        """Whether the ticks are clock times: the mode asks for it and the file has a clock."""
        return self.mode == TimeAxisMode.TimeOfDay and self.clock_start is not None

    def _refresh(self) -> None:
        self.showLabel(True)
        if self.mode == TimeAxisMode.SectionElapsed:
            self._set_label_text(SECTION_ELAPSED_LABEL)
        elif self.mode == TimeAxisMode.TimeOfDay and self.clock_start is None:
            self._set_label_text(_NO_CLOCK_LABEL)
        elif self.mode == TimeAxisMode.FileElapsed:
            self._set_label_text(FILE_ELAPSED_LABEL)
        self.picture = None
        self.update()

    def _set_label_text(self, text: str) -> None:
        if text != self.labelText or self.labelUnits:
            self.labelUnits = ""
            self.labelText = text
            self._updateLabel()

    # --- ticks ---------------------------------------------------------------------------------------------------

    def _seconds(self, sample: float) -> float:
        """
        The axis' time of `sample`: seconds since 1970 on the file's clock, since the section start, or since the
        file start.
        """
        if self.shows_time_of_day:
            assert self.clock_start is not None
            return (self.clock_start - _EPOCH).total_seconds() + sample * self.seconds_per_sample
        if self.mode == TimeAxisMode.SectionElapsed:
            return sample * self.seconds_per_sample  # sample 0 is the first sample of the section
        return self.elapsed_offset + sample * self.seconds_per_sample

    def _format(self, seconds: float, spacing: float) -> str:
        if self.shows_time_of_day:
            return format_time_of_day(seconds, spacing)
        return format_elapsed(seconds, spacing)

    def label_width(self, text: str) -> int:
        """Pixel width of `text` in the axis' tick font (measured from the painter once the axis was drawn)."""
        if self._metrics is None:
            self._metrics = QtGui.QFontMetrics(self._tick_font() or self.font())
        return self._metrics.horizontalAdvance(text)

    def _tick_font(self) -> QtGui.QFont | None:
        """The font set with `setTickFont`, if any. pyqtgraph keeps it in its `style` dictionary."""
        return cast("dict[str, Any]", self.style)["tickFont"]

    def generateDrawSpecs(self, p: QtGui.QPainter) -> Any:
        tick_font = self._tick_font()
        if tick_font is not None:
            p.setFont(tick_font)
        self._metrics = p.fontMetrics()  # the real font, including the screen's scaling
        return super().generateDrawSpecs(p)

    def tickValues(self, minVal: float, maxVal: float, size: float) -> list[tuple[float, list[float]]]:
        minVal, maxVal = sorted((minVal, maxVal))
        t_min, t_max = self._seconds(minVal), self._seconds(maxVal)
        if t_max <= t_min or size <= 0:
            return []
        px_per_second = size / (t_max - t_min)
        spacing = TICK_SPACINGS[-1]
        for candidate in TICK_SPACINGS:
            # The widest label of this spacing (late in the range: hour 23, many elapsed hours) must fit.
            sample_text = self._format(t_max, candidate)
            if candidate * px_per_second >= self.label_width(sample_text) + _LABEL_GAP_PX:
                spacing = candidate
                break
        first = np.ceil(t_min / spacing - 1e-9) * spacing
        ticks = np.arange(first, t_max + spacing * 1e-9, spacing)
        if self.shows_time_of_day:
            self._set_date_label(t_min, t_max)
        origin = self._seconds(0.0)
        return [(spacing, ((ticks - origin) / self.seconds_per_sample).tolist())]

    def _set_date_label(self, t_min: float, t_max: float) -> None:
        first = _EPOCH + dt.timedelta(seconds=t_min)
        last = _EPOCH + dt.timedelta(seconds=t_max)
        dates = f"{first:%d.%m.%Y}" if first.date() == last.date() else f"{first:%d.%m.%Y} to {last:%d.%m.%Y}"
        self._set_label_text(f"Time of day, {dates}")

    def tickStrings(self, values: list[float], scale: float, spacing: float) -> list[str]:
        return [self._format(self._seconds(v), spacing) for v in values]


class ClickableRegionItem(pg.LinearRegionItem):
    """
    A clickable region item marking one `Section` on the plot.

    The item holds the `Section` it stands for, so it survives the renumbering of section ids when another section is
    deleted. `sig_clicked` carries that `Section`.
    """

    sig_clicked = QtCore.Signal(object)  # the Section this region marks

    def __init__(
        self,
        values: Sequence[float] = (0, 1),
        orientation: Literal["vertical", "horizontal"] = "vertical",
        brush: BrushKeywordArgs | QBrush | None = None,
        pen: PenKeywordArgs | QPen | None = None,
        hoverBrush: BrushKeywordArgs | QBrush | None = None,
        hoverPen: PenKeywordArgs | QPen | None = None,
        movable: bool = True,
        bounds: Sequence[float] | None = None,
        span: Sequence[float] = (0, 1),
        swapMode: Literal["block", "push", "sort"] = "sort",
        clipItem: pg.GraphicsObject | None = None,
        section: Section | None = None,
    ) -> None:
        super().__init__(
            values, orientation, brush, pen, hoverBrush, hoverPen, movable, bounds, span, swapMode, clipItem
        )

        self.section = section
        self.refresh_tooltip()

    def refresh_tooltip(self) -> None:
        """Re-reads the section's id; call after sections were renumbered."""
        if self.section is not None:
            self.setToolTip(self.section.section_id.pretty_name())

    def mouseClickEvent(self, ev: mouseEvents.MouseClickEvent) -> None:
        if ev.button() == QtCore.Qt.MouseButton.LeftButton:
            self.sig_clicked.emit(self.section)
            ev.accept()
        else:
            super().mouseClickEvent(ev)

    def hoverEvent(self, ev: mouseEvents.HoverEvent) -> None:
        if (not ev.isExit()) and ev.acceptDrags(QtCore.Qt.MouseButton.LeftButton):
            self.setMouseHover(True)
        else:
            self.setMouseHover(False)


def pixel_runs(
    starts: npt.NDArray[np.float64],
    stops: npt.NDArray[np.float64],
    left: float,
    right: float,
    n_px: int,
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """
    Merges the ranges `starts[i]..stops[i]` (sorted, not overlapping, stop exclusive) into runs of whole pixel
    columns, for a view from `left` to `right` that is `n_px` columns wide.

    A column belongs to a run when a range overlaps it, however little. Returns the left and the right x-value of
    every run. So no run is narrower than one column (a range far narrower than a pixel still shows), and there are
    at most `n_px / 2 + 1` runs however many ranges there are.
    """
    edges = np.linspace(left, right, max(n_px, 1) + 1)
    # Per column: the first range that ends after its left edge, and how many ranges start before its right edge.
    first = np.searchsorted(stops, edges[:-1], side="right")
    n_started = np.searchsorted(starts, edges[1:], side="left")
    change = np.diff((first < n_started).astype(np.int8), prepend=0, append=0)
    return edges[np.flatnonzero(change == 1)], edges[np.flatnonzero(change == -1)]


class RangeStripItem(pg.GraphicsObject):
    """
    A horizontal strip at a fixed height of a plot, filled over a list of x-ranges.

    Used for the rows of the double beat track and for their copies along the bottom edge of the overview. A long
    recording has thousands of marks: one item paints all of them, merged into runs of whole pixel columns
    (`pixel_runs`), so a mark narrower than a pixel still shows as one column. The strip keeps its place and
    thickness on screen (fractions of the view height), whatever the y-range; its bounding rectangle (and so its
    tooltip) covers only its own band. Add it with `ignoreBounds=True` so it does not take part in auto-ranging.
    """

    def __init__(self, color: QtGui.QColor, bottom: float, top: float) -> None:
        super().__init__()
        self._brush = QtGui.QBrush(color)
        self._bottom, self._top = bottom, top  # fractions of the view height, measured from the bottom edge
        self._starts = np.empty(0, dtype=np.float64)
        self._stops = np.empty(0, dtype=np.float64)
        self.setZValue(-5)
        self.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)

    def set_ranges(self, ranges: Sequence[tuple[int, int]]) -> None:
        """Replaces the ranges (inclusive `(start, stop)` x-values, sorted, not overlapping)."""
        self.prepareGeometryChange()
        self._starts = np.array([r[0] for r in ranges], dtype=np.float64)
        self._stops = np.array([r[1] for r in ranges], dtype=np.float64) + 1.0  # inclusive stop
        self.update()

    @property
    def n_ranges(self) -> int:
        """How many ranges the strip holds."""
        return int(self._starts.size)

    def viewRangeChanged(self) -> None:  # called by pyqtgraph on the view's children
        self.prepareGeometryChange()
        self.update()

    def _band(self, view: QtCore.QRectF) -> tuple[float, float]:
        """The lower edge and the height of the strip in item coordinates, for the view rectangle `view`."""
        # y grows upwards in a plot, so the bottom edge of the view is `view.top()` in item coordinates.
        return view.top() + self._bottom * view.height(), (self._top - self._bottom) * view.height()

    def boundingRect(self) -> QtCore.QRectF:
        view = self.viewRect()
        if view is None or self._starts.size == 0:
            return QtCore.QRectF()
        y0, height = self._band(view)
        return QtCore.QRectF(self._starts[0], y0, self._stops[-1] - self._starts[0], height)

    def paint(
        self,
        painter: QtGui.QPainter,
        option: QtWidgets.QStyleOptionGraphicsItem,
        widget: QtWidgets.QWidget | None = None,
    ) -> None:
        view = self.viewRect()
        if view is None or self._starts.size == 0:
            return
        y0, height = self._band(view)
        view_box = self.getViewBox()
        n_px = round(view_box.width()) if view_box is not None else 1
        lefts, rights = pixel_runs(self._starts, self._stops, view.left(), view.right(), n_px)
        if lefts.size == 0:
            return
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(self._brush)
        painter.drawRects(
            [
                QtCore.QRectF(run_left, y0, run_right - run_left, height)
                for run_left, run_right in zip(lefts.tolist(), rights.tolist(), strict=True)
            ]
        )
