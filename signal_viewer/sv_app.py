"""
Application controller: the glue between the main window and the data layer.

`SVApp` creates the `SVGUI`, the `DataController`, the two plot controllers and the help controller, and connects
their signals. It is also the place for everything that needs both a widget and data: opening and loading files,
the metadata widgets, section creation, export dialogs, and the settings dialog. `start.gui` creates exactly one
instance.
"""

import contextlib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
import numpy.typing as npt
import pyside_config as qconfig
from loguru import logger
from PySide6 import QtCore, QtGui, QtWidgets

from signal_viewer.enum_defs import GraphLowerPanel, InputFileFormat, SectionChange, TimeAxisMode
from signal_viewer.help_texts import PARAMETER_REFERENCE_PAGE
from signal_viewer.sv_config import Config
from signal_viewer.sv_data.data_controller import Channel, DataController
from signal_viewer.sv_data.data_models import FileListModel
from signal_viewer.sv_data.file_io import (
    per_channel_xlsx_paths,
    write_xlsx,
    write_xlsx_per_channel,
)
from signal_viewer.sv_gui import SVGUI
from signal_viewer.sv_help import HelpController
from signal_viewer.sv_plots.plot_controller import PlotController
from signal_viewer.sv_plots.result_plot import ResultPlotController
from signal_viewer.type_defs import (
    DoubleBeatParams,
    MetadataDict,
    PeakDetectionRequest,
    ProcessingRequest,
    RollingRateKwargs,
    UpdatePeaksAction,
)
from signal_viewer.utils import app_version, safe_multi_disconnect

if TYPE_CHECKING:
    from signal_viewer.sv_data.data_models import FileMetadata
    from signal_viewer.sv_data.section import Section


class SVApp(QtCore.QObject):
    """
    Routes GUI intent to `DataController` and refreshes views when the controller reports a change.

    Nothing here mutates a `Section` directly. Every data change goes through a `DataController` method, and every
    refresh comes back through `_on_section_changed`.
    """

    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("SVApp")

        self.gui = SVGUI(self)
        self.thread_pool = QtCore.QThreadPool.globalInstance()
        self.data: DataController
        self._new_data_controller()
        self.plot = PlotController(self, self.gui)
        self.result_plot = ResultPlotController(
            self.gui.ui.mpl_widget, lambda: self.data.sections.editable_sections, parent=self
        )
        self.result_plot.set_time_mode(Config.plot.time_axis_mode)
        self.help = HelpController(self)

        self.recent_data_files = FileListModel(Config.internal.recent_files, parent=self)
        self.gui.ui.lview_data_files.setModel(self.recent_data_files)

        self._connect_signals()

    def _connect_signals(self) -> None:
        qconfig.signals().sig_value_changed.connect(self._on_setting_changed)
        self.gui.ui.action_show_settings.triggered.connect(self._on_show_settings)
        self.gui.ui.action_open_file.triggered.connect(self._on_open_file)
        self.gui.ui.action_edit_metadata.triggered.connect(self.show_metadata_dialog)
        self.gui.ui.action_about_qt.triggered.connect(QtWidgets.QApplication.aboutQt)
        self.gui.ui.action_about_app.triggered.connect(self._on_show_about)
        self.gui.ui.action_close_file.triggered.connect(self.close_file)
        self.gui.ui.action_show_user_guide.triggered.connect(self._on_show_user_guide)

        self.gui.dialog_meta.sig_property_has_changed.connect(self.update_metadata)

        self.gui.ui.btn_load_data.clicked.connect(self.read_data)

        self.gui.ui.combo_box_signal_column_import_page.currentTextChanged.connect(self.update_signal_column)
        self.gui.ui.combo_box_info_column_import_page.currentTextChanged.connect(self.update_info_column)
        self.gui.ui.spin_box_sampling_rate_import_page.editingFinished.connect(self.update_sampling_rate)

        self.gui.ui.lview_data_files.doubleClicked.connect(self._open_recent_file)

        self.gui.combo_box_channel.currentTextChanged.connect(self._on_channel_combo_changed)

        self.gui.sig_export_result.connect(self.export_result)

        # Section actions
        self.gui.ui.action_create_new_section.toggled.connect(self._on_create_new_section)
        self.gui.dock_sections.btn_confirm.clicked.connect(self._on_confirm_section)
        self.gui.dock_sections.btn_cancel.clicked.connect(self._on_cancel_section)
        self.gui.ui.action_show_section_overview.toggled.connect(self.plot.set_regions_visible)

        self.gui.ui.action_toggle_auto_scaling.triggered.connect(self.plot.fit_y_axis)

        self.gui.dock_sections.list_view.sig_delete_item.connect(self.delete_section)
        self.gui.dock_sections.list_view.sig_show_summary.connect(self.show_section_summary)
        self.gui.ui.action_mark_section_done.triggered.connect(self._lock_section)
        self.gui.ui.action_unlock_section.triggered.connect(self._unlock_section)

        # GUI -> controller. These go through thin `SVApp` slots rather than straight to `self.data`, because the
        # controller is replaced on `close_file` and the widgets' connections must survive that.
        self.gui.dock_parameters.ui.sig_run_processing.connect(self.run_processing)
        self.gui.dock_parameters.ui.sig_reset_data.connect(self.reset_signal_data)
        self.gui.dock_parameters.ui.sig_run_peak_detection.connect(self.run_peak_detection)
        self.gui.dock_parameters.ui.sig_clear_peaks.connect(self.clear_peaks)
        self.gui.dock_parameters.ui.sig_check_double_beats.connect(self.check_double_beats)
        self.gui.dock_parameters.ui.sig_clear_double_beats.connect(self.clear_double_beats)
        self.gui.dock_parameters.ui.sig_rate_params_changed.connect(self._on_rate_params_changed)

        self.gui.ui.action_find_peaks_in_selection.triggered.connect(self._on_find_peaks_in_selection)
        self.gui.ui.action_remove_peaks_in_selection.triggered.connect(self.plot.remove_peaks_in_selection)
        self.gui.action_mark_selection.triggered.connect(lambda: self._set_markers_in_selection(True))
        self.gui.action_unmark_selection.triggered.connect(lambda: self._set_markers_in_selection(False))

        self.plot.sig_scatter_data_changed.connect(self._on_sig_scatter_data_changed)
        self.plot.sig_section_clicked.connect(self._on_sig_section_clicked)
        self.plot.sig_time_axis_mode_changed.connect(self.result_plot.set_time_mode)

        # The result figure is only drawn once its tab is actually shown
        self.gui.ui.tab_widget_main.currentChanged.connect(self.result_plot.refresh)
        self.gui.ui.tab_widget_result_views.currentChanged.connect(self.result_plot.refresh)
        self.gui.combo_box_result_plot_scope.currentIndexChanged.connect(
            lambda: self.result_plot.set_scope(self.gui.combo_box_result_plot_scope.currentData())
        )
        self.gui.combo_box_result_plot_lower.currentIndexChanged.connect(
            lambda: self.result_plot.set_lower_panel(self.gui.combo_box_result_plot_lower.currentData())
        )
        self.gui.combo_box_result_plot_fit.currentIndexChanged.connect(
            lambda: self.result_plot.set_fit_model(self.gui.combo_box_result_plot_fit.currentData())
        )
        self.gui.spin_box_result_plot_spline_k.valueChanged.connect(self._on_spline_k_changed)

    #### Event handlers ==========

    @QtCore.Slot(int)
    def _on_spline_k_changed(self, value: int) -> None:
        spin_box = self.gui.spin_box_result_plot_spline_k
        self.result_plot.set_spline_k(None if value == spin_box.minimum() else value)

    @QtCore.Slot()
    def _on_show_user_guide(self) -> None:
        """
        Opens the user guide at the page matching what the user is looking at (F1, Help menu, help toolbar).

        The parameter dock wins when it has keyboard focus; otherwise the active main page decides.
        """
        focus = QtWidgets.QApplication.focusWidget()
        if focus is not None and self.gui.dock_parameters.isAncestorOf(focus):
            self.help.show_page(PARAMETER_REFERENCE_PAGE)
            return
        pages = {
            self.gui.ui.tab_import: "user_guide/getting_started.html",
            self.gui.ui.tab_edit: "user_guide/sections.html",
            self.gui.ui.tab_export: "user_guide/results.html",
        }
        self.help.show_page(pages.get(self.gui.ui.tab_widget_main.currentWidget(), "index.html"))

    @QtCore.Slot()
    def _on_show_about(self) -> None:
        """Shows the About box: version, purpose, how to reach the user guide, where the source lives."""
        QtWidgets.QMessageBox.about(
            self.gui,
            "About SignalViewer",
            f"<h3>SignalViewer {app_version()}</h3>"
            "<p>Peak detection and rate calculation for physiological signals such as ECG and PPG.</p>"
            "<p>Press <b>F1</b> for the user guide, or <b>Shift+F1</b> and then click a control to read what it "
            "does.</p>"
            '<p>Source code and releases: <a href="https://github.com/fred-kr/signal-viewer">'
            "github.com/fred-kr/signal-viewer</a></p>",
        )

    @QtCore.Slot()
    def _on_show_settings(self) -> None:
        """Opens the Settings dialog. OK applies the edits (each one reaches `_on_setting_changed`), Cancel drops them."""
        qconfig.create_editor(self.gui).open()

    @QtCore.Slot()
    def clear_peaks(self) -> None:
        """Removes every peak of the active section ("Reset Peaks")."""
        self.data.clear_peaks()

    @QtCore.Slot(object)
    def check_double_beats(self, params: DoubleBeatParams) -> None:
        """Runs the double beat check on the active section ("Check") and shows its outcome in the dock."""
        if not self.data.has_data:
            return
        windows = self.data.check_double_beats(params)
        if not windows:
            return
        total = len(windows)
        rated = [w.measures for w in windows if w.rated]

        def line(colour: str, label: str, count: int, values: list[float], threshold: float) -> str:
            # Median and 90th percentile of the measure tell which threshold separates what in this recording.
            spread = ""
            if values:
                mid, high = np.nanquantile(np.array(values), [0.5, 0.9])
                spread = f" Measure: half the windows below {mid:.0%}, nine in ten below {high:.0%}."
            state = f"{count} windows ({count / total:.1%})" if threshold > 0 else "off"
            return f"{label} ({colour} strip): {state}.{spread}"

        pattern2 = sum(w.spacing_pattern == 2 for w in windows)
        pattern3 = sum(w.spacing_pattern == 3 for w in windows)
        text = "\n".join(
            [
                f"{total} windows of {params['window_length']:g} s checked, {len(rated)} with enough peaks to rate.",
                line(
                    "orange",
                    "Height steps",
                    sum(w.height_step for w in windows),
                    [m.height_change for m in rated],
                    params["height_difference"],
                ),
                line(
                    "green",
                    "Spacing pattern",
                    pattern2 + pattern3,
                    [m.spacing_change for m in rated],
                    params["spacing_difference"],
                )
                + f" Of two: {pattern2}, of three: {pattern3}.",
                line(
                    "pink",
                    "Irregular spacing",
                    sum(w.spacing_irregular for w in windows),
                    [m.spacing_spread for m in rated],
                    params["irregularity"],
                ),
                line("grey", "Elevated rate", sum(w.elevated for w in windows), [], params["rate_factor"]),
                "No peak was changed.",
            ]
        )
        self.gui.dock_parameters.ui.set_double_beat_result(text)
        logger.info("Double beat check: " + text.replace("\n", " "))

    @QtCore.Slot()
    def clear_double_beats(self) -> None:
        """Removes the marks of the double beat check from the active section ("Remove Marks")."""
        if self.data.has_data:
            self.data.clear_double_beat_check()

    @QtCore.Slot()
    def _on_find_peaks_in_selection(self) -> None:
        """
        "Find Peaks in Selection" (Ctrl+F): runs the selected detection method inside the Ctrl+drag rectangle and adds
        the peaks found to the existing ones. Needs a method selected in the parameter dock.
        """
        rect = self.plot.get_selection_area()
        if rect is None or self.plot.block_clicks:
            self.plot.remove_selection_rect()
            return

        left, right = int(rect.left()), int(rect.right())
        self.plot.remove_selection_rect()

        request = self.gui.dock_parameters.ui.get_peak_detection_request()
        if request is None:
            logger.warning("Select a peak detection method first.")
            return

        self.data.detect_peaks_in_range(left, right, request)

    def _set_markers_in_selection(self, marked: bool) -> None:
        """
        "Mark Selection" (Ctrl+M) / "Remove Markers in Selection" (Ctrl+Shift+M): marks or unmarks every sample
        between the left and right edge of the Ctrl+drag rectangle.
        """
        rect = self.plot.get_selection_area()
        self.plot.remove_selection_rect()
        if rect is None or not self.data.has_data:
            return
        self.data.set_markers_in_range(int(rect.left()), int(rect.right()), marked)

    @QtCore.Slot(str, object)
    def _on_sig_scatter_data_changed(self, action: UpdatePeaksAction, indices: npt.NDArray[np.intp]) -> None:
        self.data.update_peaks(action, indices)

    @QtCore.Slot(dict)
    def _on_rate_params_changed(self, params: RollingRateKwargs) -> None:
        self.data.set_rate_params(params)

    @QtCore.Slot(object, object)
    def _on_section_changed(self, section: Section, flags: SectionChange) -> None:
        """
        The single refresh point. Redraws only what `flags` names, and only for the active section.

        Every controller method currently reports the active section; the identity check guards against a future
        emitter reporting a background one.
        """
        if section is not self.data.active_section:
            return

        self.plot.refresh_section(section, flags)

        if SectionChange.SIGNAL in flags:
            self.update_status_indicators()
        if flags & (SectionChange.DOUBLE_BEATS | SectionChange.PEAKS) and not section.has_double_beat_check:
            self.gui.dock_parameters.ui.set_double_beat_result(None)
        if flags & (SectionChange.SIGNAL | SectionChange.PEAKS | SectionChange.MARKERS | SectionChange.DOUBLE_BEATS):
            # `Section` reassigns `data` on every change, so the table model has to be handed the new frame.
            self.data.active_section_model.set_df(section.data)
        if SectionChange.LOCK in flags:
            self._update_lock_dependent_states(section)
            self.result_plot.invalidate()
        if SectionChange.RESULT in flags:
            self.update_result_views()

    def _update_lock_dependent_states(self, section: Section) -> None:
        """Enables the editing actions and the parameter dock only for an unlocked, non-base section."""
        is_base = section is self.data.get_base_section()
        editable = not is_base and not section.is_locked

        self.gui.ui.action_remove_section.setEnabled(editable)
        self.gui.ui.action_mark_section_done.setEnabled(editable)
        self.gui.ui.action_unlock_section.setEnabled(not is_base and section.is_locked)
        self.gui.dock_parameters.setEnabled(editable)

    def update_status_indicators(self) -> None:
        """Syncs the three status check marks of the preprocessing tab with the processing flags of the active section."""
        self.gui.dock_parameters.ui.ui.status_filter.setChecked(self.data.active_section.is_filtered)
        self.gui.dock_parameters.ui.ui.status_filter.setToolTip(f"Times filtered: {self.data.active_section.n_filters}")

        self.gui.dock_parameters.ui.ui.status_pipeline.setChecked(self.data.active_section.is_processed)
        self.gui.dock_parameters.ui.ui.status_standardization.setChecked(self.data.active_section.is_standardized)

    @QtCore.Slot(object)
    def run_processing(self, request: ProcessingRequest) -> None:
        """Forwards an "Apply to Signal" request to the controller."""
        self.data.apply_processing(request)

    @QtCore.Slot()
    def reset_signal_data(self) -> None:
        """Forwards "Reset Signal": the raw signal comes back, peaks are dropped."""
        self.data.reset_signal()

    @QtCore.Slot(object)
    def run_peak_detection(self, request: PeakDetectionRequest) -> None:
        """Forwards a "Run detection" request; the controller runs it on a worker thread."""
        self.data.detect_peaks(request)

    @QtCore.Slot(object)
    def _on_task_failed(self, exc: Exception) -> None:
        # Routed through loguru so the status dock and the error dialog (`SVGUI.maybe_show_error_dialog`) pick it up.
        logger.opt(exception=exc).error(f"Background task failed: {exc}")

    @QtCore.Slot()
    def _on_sig_new_data(self) -> None:
        """
        A file was loaded. Fills the channel dropdown; the sections arrive through `sig_channel_changed` right after.

        The controller has no active channel yet at this point, so nothing here may touch `self.data.sections`.
        """
        combo = self.gui.combo_box_channel
        with QtCore.QSignalBlocker(combo):
            combo.clear()
            combo.addItems(self.data.channels)
        combo.setEnabled(True)
        self.plot.update_time_axis_scale(self.data.metadata.sampling_rate)

    @QtCore.Slot(str)
    def _on_channel_combo_changed(self, file_column: str) -> None:
        if not file_column or not self.data.has_data:
            return
        # The first activation of a channel reads it from the file on this thread.
        QtWidgets.QApplication.setOverrideCursor(QtGui.QCursor(QtCore.Qt.CursorShape.WaitCursor))
        try:
            self.data.set_active_channel(file_column)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    @QtCore.Slot(object)
    def _on_channel_changed(self, channel: Channel) -> None:
        """
        Binds every section view to the now-active channel.

        The controller emits `sig_active_section_changed` right after this, and `_on_active_section_changed` then
        redraws the plot, tables, label and action states for the channel's active section.
        """
        with QtCore.QSignalBlocker(self.gui.combo_box_channel):
            self.gui.combo_box_channel.setCurrentText(channel.file_column)

        self._on_cancel_section()  # a half-finished region selection belongs to the previous channel

        self.plot.reset()
        self.plot.bind_section_model(channel.sections)
        self.gui.dock_sections.list_view.setModel(channel.sections)
        self.gui.dock_sections.list_view.setCurrentIndex(self.data.base_section_index)
        self.result_plot.invalidate()  # its section provider now reads this channel's sections

    def _new_data_controller(self) -> None:
        """
        Replaces `self.data` with a fresh `DataController` and wires its signals.

        This is the only place a controller is constructed, so the wiring cannot be skipped by a new call path.
        """
        self.data = DataController(self, thread_pool=self.thread_pool)
        self._connect_data_controller_signals()
        # Initial sync; later changes arrive through `sig_rate_params_changed`.
        self.data.set_rate_params(self.gui.dock_parameters.ui.get_rate_params())

    def _connect_data_controller_signals(self) -> None:
        self.data.sig_user_input_required.connect(self.show_metadata_dialog)
        self.data.sig_new_metadata.connect(self._bind_metadata)
        self.data.sig_new_data.connect(self._on_sig_new_data)
        self.data.sig_channel_changed.connect(self._on_channel_changed)
        self.gui.dock_sections.list_view.pressed.connect(self.data.set_active_section)
        self.data.sig_active_section_changed.connect(self._on_active_section_changed)
        self.data.sig_section_changed.connect(self._on_section_changed)
        self.data.sig_task_started.connect(self.gui.overlay_widget.show_overlay)
        self.data.sig_task_finished.connect(self.gui.overlay_widget.hide_overlay)
        self.data.sig_task_failed.connect(self._on_task_failed)

    def _disconnect_data_controller_signals(self) -> None:
        sender = self.data
        signal_slot_pairs: list[tuple[QtCore.SignalInstance, QtCore.Slot | Callable[..., Any]]] = [
            (sender.sig_user_input_required, self.show_metadata_dialog),
            (sender.sig_new_metadata, self._bind_metadata),
            (sender.sig_new_data, self._on_sig_new_data),
            (sender.sig_channel_changed, self._on_channel_changed),
            (sender.sig_active_section_changed, self._on_active_section_changed),
            (sender.sig_section_changed, self._on_section_changed),
            (sender.sig_task_started, self.gui.overlay_widget.show_overlay),
            (sender.sig_task_finished, self.gui.overlay_widget.hide_overlay),
            (sender.sig_task_failed, self._on_task_failed),
            (self.gui.dock_sections.list_view.pressed, sender.set_active_section),
        ]
        safe_multi_disconnect(sender, signal_slot_pairs)

    @QtCore.Slot(bool)
    def _on_create_new_section(self, checked: bool) -> None:
        """
        "New Section" toggled on: shows the region selector on the plot, placed right after the previous section with
        the same length, together with the Confirm / Cancel buttons. Toggled off: hides both.
        """
        self.gui.show_section_confirm_cancel(checked)
        if not checked:
            self.plot.hide_region_selector()
            return
        bounds = (0, self.data.base_df.height - 1)
        initial_range = None
        if len(self.data.sections.editable_sections) > 0:
            prev_section = self.data.sections.editable_sections[-1]
            range_start = prev_section.global_bounds[1] + 1
            range_end = min(range_start + prev_section.data.height, bounds[1])
            initial_range = (range_start, range_end)
        self.plot.show_region_selector(bounds, initial_range)

    @QtCore.Slot()
    def _on_confirm_section(self) -> None:
        """
        Creates a section from the bounds of the region selector, leaves section-creation mode and makes the new
        section active (select the base section again to create another one).
        """
        if self.plot.region_selector is None:
            return
        if not self.plot.region_selector.isVisible():
            return
        start, stop = self.plot.get_region_bounds()
        self.data.create_section(start, stop)  # the plot draws the region from the model's rowsInserted
        self.plot.hide_region_selector()
        self.gui.show_section_confirm_cancel(False)
        self.gui.ui.action_create_new_section.setChecked(False)
        # The new section becomes the active one, ready to edit; the base section stays locked.
        new_index = self.data.sections.index(self.data.sections.rowCount() - 1)
        self.data.set_active_section(new_index)
        self.gui.dock_sections.list_view.setCurrentIndex(new_index)

    @QtCore.Slot()
    def _on_cancel_section(self) -> None:
        """Leaves section-creation mode without creating a section."""
        self.plot.hide_region_selector()
        self.gui.show_section_confirm_cancel(False)
        self.gui.ui.action_create_new_section.setChecked(False)

    @QtCore.Slot(QtCore.QModelIndex)
    def delete_section(self, index: QtCore.QModelIndex) -> None:
        """Deletes the section at `index` (never the base section) and makes the base section active."""
        section = self.data.sections.get_section(index)
        if section is None or section is self.data.get_base_section():
            return
        name = section.section_id.pretty_name()
        self.data.delete_section(index)  # the plot removes the region from the model's rowsAboutToBeRemoved
        self.result_plot.invalidate()
        self.gui.dock_sections.list_view.setCurrentIndex(self.data.base_section_index)
        logger.info(f"Deleted {name}")

    @QtCore.Slot(QtCore.QModelIndex)
    def show_section_summary(self, index: QtCore.QModelIndex) -> None:
        """Opens the summary dialog for the section at `index`."""
        s = self.data.sections.get_section(index)
        if s is None:
            return
        summary = s.get_summary()
        self.gui.show_section_summary_box(summary)

    @QtCore.Slot(object)
    def _on_active_section_changed(self, section: Section) -> None:
        """
        A section became active: enables the base-section-only actions (New Section, Section Overview), updates the
        labels and redraws every view from the section.
        """
        is_base_section = section is self.data.get_base_section()

        self.gui.ui.action_create_new_section.setEnabled(is_base_section)
        self.gui.ui.action_show_section_overview.setEnabled(is_base_section)
        self.gui.ui.action_show_section_overview.setChecked(is_base_section)
        self.gui.set_active_section_label(section.section_id.pretty_name())
        self.gui.ui.table_view_import_data.setModel(self.data.active_section_model)

        # A newly active section is a complete change from the viewer's point of view.
        self._on_section_changed(section, SectionChange.ALL)
        self.plot.fit_y_axis()

    @QtCore.Slot(object)
    def _on_sig_section_clicked(self, section: Section) -> None:
        """A section region was clicked on the plot: makes that section active."""
        index = self.data.sections.index_of(section)
        if not index.isValid():
            return
        self.data.set_active_section(index)
        self.gui.dock_sections.list_view.setCurrentIndex(index)

    @QtCore.Slot(dict)
    def update_metadata(self, metadata_dict: MetadataDict) -> None:
        """Applies the values the File Metadata dialog reported (sampling rate, signal and info column)."""
        sampling_rate = metadata_dict.get("sampling_rate", None)
        info_col = metadata_dict.get("info_column", None)
        signal_col = metadata_dict.get("signal_column", None)
        self.data.update_metadata(sampling_rate, signal_col, info_col)

    # --- Metadata widgets -------------------------------------------------------------------------------------------
    # The import page and the metadata dialog show the same three values. `_bind_metadata` is the only code that
    # writes `FileMetadata` into them; user edits in either place flow back through `DataController.update_metadata`,
    # which re-emits `sig_new_metadata`, so both widget sets always agree.

    @property
    def _signal_column_combos(self) -> tuple[QtWidgets.QComboBox, ...]:
        return (self.gui.ui.combo_box_signal_column_import_page, self.gui.dialog_meta.combo_box_signal_column)

    @property
    def _info_column_combos(self) -> tuple[QtWidgets.QComboBox, ...]:
        return (self.gui.ui.combo_box_info_column_import_page, self.gui.dialog_meta.combo_box_info_column)

    @property
    def _sampling_rate_spin_boxes(self) -> tuple[QtWidgets.QSpinBox, ...]:
        return (self.gui.ui.spin_box_sampling_rate_import_page, self.gui.dialog_meta.spin_box_sampling_rate)

    @staticmethod
    def _set_combo_items(combo: QtWidgets.QComboBox, items: list[str], current: str) -> None:
        """Replaces the combo box items only when they differ, then selects `current`, without emitting signals."""
        with QtCore.QSignalBlocker(combo):
            if [combo.itemText(i) for i in range(combo.count())] != items:
                combo.clear()
                combo.addItems(items)
            combo.setCurrentText(current)

    @QtCore.Slot(object)
    def _bind_metadata(self, metadata: FileMetadata) -> None:
        """Pushes `metadata` into every widget that displays it."""
        for combo in self._signal_column_combos:
            self._set_combo_items(combo, metadata.valid_columns, metadata.signal_column)
        for combo in self._info_column_combos:
            self._set_combo_items(combo, metadata.column_names, metadata.info_column)
        for spin_box in self._sampling_rate_spin_boxes:
            with QtCore.QSignalBlocker(spin_box):
                spin_box.setValue(metadata.sampling_rate)

        dialog = self.gui.dialog_meta
        dialog.line_edit_file_name.setText(metadata.file_name)
        dialog.line_edit_file_type.setText(metadata.file_format)
        dialog.validate()  # the combos were filled with signals blocked, so the dialog did not see the change

        # The import page reports the metadata's own view of what is missing and blocks loading until it is complete.
        missing = metadata.missing_fields_text()
        self.gui.label_metadata_status.setText(missing)
        self.gui.ui.btn_load_data.setEnabled(not missing)
        self.gui.ui.btn_load_data.setToolTip(missing or "")

        self.gui.data_tree_widget_additional_metadata.set_data(metadata.other_info, hide_root=True)
        self.gui.data_tree_widget_additional_metadata.collapseAll()

        self.plot.update_time_axis_scale(metadata.sampling_rate)

    def _clear_metadata_widgets(self) -> None:
        for combo in self._signal_column_combos + self._info_column_combos:
            with QtCore.QSignalBlocker(combo):
                combo.clear()
        for spin_box in self._sampling_rate_spin_boxes:
            with QtCore.QSignalBlocker(spin_box):
                spin_box.setValue(0)
        self.gui.dialog_meta.line_edit_file_name.clear()
        self.gui.dialog_meta.line_edit_file_type.clear()
        self.gui.data_tree_widget_additional_metadata.clear()
        self.gui.label_metadata_status.clear()
        with QtCore.QSignalBlocker(self.gui.combo_box_channel):
            self.gui.combo_box_channel.clear()
        self.gui.combo_box_channel.setEnabled(False)

    def _set_metadata_editable(self, editable: bool) -> None:
        """Metadata can be changed between opening a file and loading its data, not afterwards."""
        for widget in self._signal_column_combos + self._info_column_combos + self._sampling_rate_spin_boxes:
            widget.setEnabled(editable)

    @QtCore.Slot()
    @QtCore.Slot(set)
    def show_metadata_dialog(self, required_fields: set[str] | None = None) -> None:
        """
        Opens the File Metadata dialog. Also the handler of `sig_user_input_required`, which fires when a freshly opened
        file lacks a sampling rate or a usable signal column.
        """
        # The dialog's widgets are kept current by `_bind_metadata`; nothing to fill here.
        self.gui.dialog_meta.open()

    @QtCore.Slot()
    def update_sampling_rate(self) -> None:
        """Pushes the sampling rate entered on the Import page into the metadata."""
        sampling_rate = self.gui.ui.spin_box_sampling_rate_import_page.value()
        self.data.update_metadata(sampling_rate=sampling_rate)
        logger.info(f"Sampling rate set to {sampling_rate} Hz.")

    @QtCore.Slot(str)
    def update_signal_column(self, signal_column: str) -> None:
        """Pushes the signal channel chosen on the Import page into the metadata."""
        self.data.update_metadata(signal_col=signal_column)
        logger.info(f"Signal column set to '{signal_column}'.")

    @QtCore.Slot(str)
    def update_info_column(self, info_column: str) -> None:
        """Pushes the info channel chosen on the Import page into the metadata."""
        self.data.update_metadata(info_col=info_column)
        logger.info(f"Info column set to '{info_column}'.")

    @QtCore.Slot()
    def _on_open_file(self) -> None:
        """ "Open File...": asks for a file, closes the open one and opens the chosen file."""
        default_data_dir = Config.internal.last_input_dir
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self.gui,
            "Open File",
            default_data_dir,
            filter="Supported Files (" + " ".join(f"*{fmt}" for fmt in InputFileFormat) + ")",
        )
        if not file_path:
            logger.info("File selection cancelled by user.")
            return

        self.close_file()

        Config.internal.last_input_dir = Path(file_path).parent.resolve().as_posix()
        self._on_file_opened(file_path)

    def _on_file_opened(self, file_path: str) -> None:
        """
        Opens `file_path`: reads its metadata (not its data), fills the Import page, binds the table models and adds the
        file to the recent-files list. Loading happens when the user presses "Load Data" (`read_data`).
        """
        fname = Path(file_path).name
        self.gui.ui.line_edit_active_file.setText(fname)
        self.gui.setWindowTitle(f"SignalViewer - {fname}")

        self.gui.ui.action_close_file.setEnabled(True)
        self.gui.ui.action_edit_metadata.setEnabled(True)
        self.gui.ui.btn_close_file.setEnabled(True)

        # Fills the metadata widgets and enables "Load data" through sig_new_metadata -> _bind_metadata.
        self.data.open_file(file_path)
        self.gui.ui.table_view_import_data.setModel(self.data.active_section_model)  # filled by `load_data`
        self.gui.ui.table_view_result_peaks.setModel(self.data.result_model_peaks)
        self.gui.ui.table_view_result_rate.setModel(self.data.result_model_rate)

        self.recent_data_files.add_file(file_path)
        self.gui.switch_to(self.gui.ui.tab_import)

        logger.info(f"Opened file: {file_path}")

    @QtCore.Slot(QtCore.QModelIndex)
    def _open_recent_file(self, index: QtCore.QModelIndex) -> None:
        """Opens the double-clicked entry of the recent-files list."""
        file_path = self.recent_data_files.data(index, QtCore.Qt.ItemDataRole.UserRole)
        self.close_file()
        self._on_file_opened(file_path)

    @QtCore.Slot()
    def read_data(self) -> None:
        """
        "Load Data": reads the selected channel, sets the local-extrema radius defaults to half the sampling rate and
        switches to the Graph page. Loading again discards the sections of an earlier load.
        """
        if self.data.has_data:
            # Reloading the same file: the controller discards its sections itself, the plot has to follow.
            self.plot.reset()
            self.result_plot.clear()

        self.data.load_data()
        self.gui.ui.table_view_import_data.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.Stretch
        )

        self.gui.dock_sections.setEnabled(True)
        self._set_metadata_editable(False)

        _val = self.data.metadata.sampling_rate // 2
        for kind in ("localmax", "localmin", "slopemax", "slopemin"):
            radius = getattr(self.gui.dock_parameters.ui.ui, f"peak_{kind}_radius")
            radius.setProperty("defaultValue", _val)
            radius.setValue(_val)
        self.gui.dock_parameters.ui.refresh_help_texts()  # the tooltips quote the default

        logger.info(f"Read data from file: {self.data.metadata.file_name}")

        self.gui.switch_to(self.gui.ui.tab_edit)

    @QtCore.Slot()
    def close_file(self) -> None:
        """
        Closes the file: clears every view, replaces the `DataController` by a fresh one and puts the window back into
        its start state. Results that were not exported are lost.
        """
        self.gui.ui.table_view_import_data.setModel(None)
        self.gui.ui.table_view_result_peaks.setModel(None)
        self.gui.ui.table_view_result_rate.setModel(None)
        self._clear_metadata_widgets()
        self.gui.dock_sections.list_view.setModel(None)
        self.gui.dock_parameters.setEnabled(False)
        self.gui.dock_sections.setEnabled(False)

        with contextlib.suppress(Exception):
            self._disconnect_data_controller_signals()
            self.data.setParent(None)

        self._new_data_controller()

        self.plot.reset()
        self.result_plot.clear()

        self.gui.ui.action_close_file.setEnabled(False)
        self.gui.ui.action_edit_metadata.setEnabled(False)
        self.gui.ui.btn_close_file.setEnabled(False)
        self.gui.ui.btn_load_data.setEnabled(False)

        self.gui.set_active_section_label("-")
        self.gui.ui.line_edit_active_file.clear()

        self._set_metadata_editable(True)
        self.gui.setWindowTitle("SignalViewer")

        logger.info("Closed file")

    @QtCore.Slot(str, str, object)
    def _on_setting_changed(self, group: str, key: str, value: object) -> None:
        """
        Reacts to a changed setting (`pyside_config.signals().sig_value_changed`), whether from the Settings dialog
        or from an assignment in code.

        Only settings that are read once and cached need handling here; the rest are read from `Config` on use.
        Writes to the hidden "Internal" group (remembered directories, window geometry) are ignored.
        """
        if type(qconfig.get_config(group)).__hidden__:
            return
        logger.info(f"Setting changed: {group}.{key} = {value!r}")

        if (group, key) == ("Processing", "rate_computation_method"):
            self.data.recompute_rate_all()
        elif (group, key) == ("Data", "float_precision"):
            self.data.refresh_table_models()
        # The plot setters store their value in `Config` themselves (right-click menus), which lands here again:
        # only follow a value the plot does not show yet.
        elif (group, key) == ("Plot", "time_axis_mode"):
            if self.plot.time_axis_mode != TimeAxisMode(value):
                self.plot.set_time_axis_mode(TimeAxisMode(value))  # also redraws the Results figure
        elif (group, key) == ("Plot", "graph_lower_panel"):
            if self.plot.lower_panel != GraphLowerPanel(value):
                self.plot.set_lower_panel(GraphLowerPanel(value))

    @QtCore.Slot()
    def update_result_views(self) -> None:
        """Fills the result tables and the result plot from the result frames of the active section."""
        self.data.result_model_peaks.set_df(self.data.active_section.peak_data)
        self.data.result_model_rate.set_df(self.data.active_section.rate_data)
        self.result_plot.set_section(self.data.active_section)

    @QtCore.Slot()
    def _lock_section(self) -> None:
        """ "Lock Section": computes the result of the active section in the background and locks it."""
        self.data.lock_active()

    @QtCore.Slot()
    def _unlock_section(self) -> None:
        """ "Unlock Section": makes the active section editable again."""
        self.data.unlock_active()

    # --- Export ------------------------------------------------------------------------------------------------------

    @logger.catch()
    @QtCore.Slot(str)
    def export_result(self, format: str) -> None:
        """
        Exports results as `format`: `"csv"` writes the result table currently shown, `"xlsx"` every section of every
        loaded channel (see `_export_xlsx` for the dialogs involved).
        """
        if format == "csv":
            self._export_csv()
        elif format == "xlsx":
            self._export_xlsx()
        else:
            raise NotImplementedError

    def _export_csv(self) -> None:
        """Writes the result table currently shown (peaks or rate) of the active section."""
        if self.gui.ui.tab_widget_result_views.currentIndex() == 0:
            df = self.data.active_section.peak_data
        elif self.gui.ui.tab_widget_result_views.currentIndex() == 1:
            df = self.data.active_section.rate_data
        else:
            raise NotImplementedError

        default = self._output_dir / f"{self._result_stem(self.data.active_section.signal_name)}.csv"
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.gui, "Export CSV", default.as_posix(), filter="CSV files (*.csv)"
        )
        if not out_path:
            return
        self._remember_output_dir(Path(out_path).parent)
        df.write_csv(out_path)
        self._show_saved([Path(out_path)])

    def _export_xlsx(self) -> None:
        """
        Writes the sections of every loaded channel: one workbook, or one workbook per channel.

        The layout question is only asked when more than one channel has sections.
        """
        by_channel = self.data.channel_sections()
        if not self._confirm_xlsx_export(by_channel):
            return
        layout = self._ask_xlsx_layout(list(by_channel))
        if layout is None:
            return

        text, ok = QtWidgets.QInputDialog.getText(
            self.gui,
            "Add grouping column?",
            "Optional label for a 'group_var' column.<br>Useful when combining results from multiple files,<br>e.g. to perform further analysis in R.",
        )
        group_var = text if ok else None
        stem = Path(self.data.metadata.file_path).stem

        if layout == "single":
            if len(by_channel) == 1:
                # Same name as before channels existed: the signal name is part of it.
                default = self._output_dir / f"{self._result_stem(next(iter(by_channel.values()))[0].signal_name)}.xlsx"
            else:
                default = self._output_dir / f"Result_{stem}.xlsx"
            out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self.gui, "Export XLSX", default.as_posix(), filter="XLSX files (*.xlsx)"
            )
            if not out_path:
                return
            self._remember_output_dir(Path(out_path).parent)
            write_xlsx(by_channel, out_path, group_var)
            self._show_saved([Path(out_path)])
            return

        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self.gui, "Export one XLSX per channel", self._output_dir.as_posix()
        )
        if not directory:
            return
        existing = [p for p in per_channel_xlsx_paths(by_channel, directory, stem).values() if p.exists()]
        if existing:
            answer = QtWidgets.QMessageBox.question(
                self.gui,
                "Overwrite files?",
                "These files exist and will be replaced:\n\n" + "\n".join(p.name for p in existing) + "\n\nContinue?",
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        self._remember_output_dir(Path(directory))
        self._show_saved(write_xlsx_per_channel(by_channel, directory, stem, group_var))

    def _confirm_xlsx_export(self, by_channel: Mapping[str, Sequence[Section]]) -> bool:
        """
        Checks that there is something to export and warns about unlocked sections of any channel.

        Returns `False` when the export should be aborted.
        """
        if not by_channel:
            logger.warning("Nothing to export. Create at least one section, detect peaks, and lock it first.")
            return False

        unlocked = [
            f"{channel}: {s.section_id.pretty_name()}"
            for channel, sections in by_channel.items()
            for s in sections
            if not s.is_locked
        ]
        if not unlocked:
            return True

        answer = QtWidgets.QMessageBox.question(
            self.gui,
            "Unlocked sections",
            "The following sections are not locked. Their peak and rate results are incomplete or missing:\n\n"
            + "\n".join(unlocked)
            + "\n\nExport anyway?",
        )
        return answer == QtWidgets.QMessageBox.StandardButton.Yes

    def _ask_xlsx_layout(self, channels: Sequence[str]) -> Literal["single", "per_channel"] | None:
        """One workbook or one per channel; `None` when the user cancels. Not asked for a single channel."""
        if len(channels) <= 1:
            return "single"
        box = QtWidgets.QMessageBox(self.gui)
        box.setIcon(QtWidgets.QMessageBox.Icon.Question)
        box.setWindowTitle("Export layout")
        box.setText(
            f"Sections exist for {len(channels)} channels:\n\n"
            + "\n".join(channels)
            + "\n\nWrite one workbook holding all channels (with a 'channel' column), or one workbook per channel?"
        )
        btn_single = box.addButton("One file", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        btn_per_channel = box.addButton("One file per channel", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(btn_single)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_single:
            return "single"
        if clicked is btn_per_channel:
            return "per_channel"
        return None

    @property
    def _output_dir(self) -> Path:
        return Path(Config.internal.last_output_dir)

    @staticmethod
    def _remember_output_dir(directory: Path) -> None:
        Config.internal.last_output_dir = directory.resolve().as_posix()

    def _result_stem(self, signal_name: str) -> str:
        return f"Result_{signal_name.title()}_{Path(self.data.metadata.file_path).stem}"

    def _show_saved(self, paths: Sequence[Path]) -> None:
        QtWidgets.QMessageBox.information(self.gui, "Success!", "Saved to:\n\n" + "\n".join(str(p) for p in paths))
