"""
Application controller: the glue between the main window and the data layer.

`SVApp` creates the `SVGUI`, the `DataController`, the two plot controllers and the help controller, and connects
their signals. It is also the place for everything that needs both a widget and data: opening and loading files,
opening and saving projects, the metadata widgets, section creation, export dialogs, and the settings dialog.
`start.gui` creates exactly one instance.
"""

import contextlib
from collections.abc import Callable, Generator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import attrs
import numpy as np
import numpy.typing as npt
import pyside_config as qconfig
from loguru import logger
from PySide6 import QtCore, QtGui, QtWidgets

from signal_viewer import appearance
from signal_viewer.enum_defs import AppColorScheme, GraphLowerPanel, InputFileFormat, SectionChange, TimeAxisMode
from signal_viewer.help_texts import PARAMETER_REFERENCE_PAGE
from signal_viewer.sv_config import Config
from signal_viewer.sv_data.data_controller import Channel, DataController
from signal_viewer.sv_data.data_models import FileListModel
from signal_viewer.sv_data.file_io import (
    per_channel_xlsx_paths,
    write_xlsx,
    write_xlsx_per_channel,
)
from signal_viewer.sv_data.processing_config import (
    current_environment,
    slugify,
    write_config_file,
    write_json_atomic,
)
from signal_viewer.sv_data.project_file import (
    ARROW_COMPRESSION,
    PROJECT_SUFFIX,
    read_project,
    session_to_dict,
    write_project,
)
from signal_viewer.sv_data.section import describe_double_beat_windows
from signal_viewer.sv_gui import SVGUI
from signal_viewer.sv_help import HelpController
from signal_viewer.sv_plots.plot_controller import PlotController
from signal_viewer.sv_plots.result_plot import ResultPlotController
from signal_viewer.type_defs import (
    DoubleBeatSettings,
    MetadataDict,
    RateSettings,
    UpdatePeaksAction,
)
from signal_viewer.utils import app_version, safe_multi_disconnect

PROJECT_FILE_FILTER = f"Signal Viewer projects (*{PROJECT_SUFFIX})"


@contextlib.contextmanager
def wait_cursor() -> Generator[None]:
    """Shows the wait cursor while work runs on the GUI thread."""
    QtWidgets.QApplication.setOverrideCursor(QtGui.QCursor(QtCore.Qt.CursorShape.WaitCursor))
    try:
        yield
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()


if TYPE_CHECKING:
    from signal_viewer.sv_data.data_models import FileMetadata
    from signal_viewer.sv_data.processing_config import ProcessingConfig
    from signal_viewer.sv_data.section import Section


class SVApp(QtCore.QObject):
    """
    Routes GUI intent to `DataController` and refreshes views when the controller reports a change.

    Nothing here mutates a `Section` directly. Every data change goes through a `DataController` method, and every
    refresh comes back through `_on_section_changed`.

    Unsaved work is tracked here (`_dirty`): every section change, and creating or deleting a section, sets the
    flag; saving or opening a project clears it. Everything that would discard the loaded state asks
    `confirm_discard_changes` first.
    """

    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("SVApp")

        self.gui = SVGUI(self)
        self.thread_pool = QtCore.QThreadPool.globalInstance()
        # Set by "Do not show again in this session" of the manual-edit warning. Deliberately not a setting: the
        # warning is back after a restart.
        self._manual_edit_warning_suppressed = False
        # The project the loaded state was opened from or last saved to, the name shown in the window title, and
        # whether something changed since the last save.
        self._project_path: Path | None = None
        self._document: str | None = None
        self._dirty = False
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
        self.gui.ui.action_close_file.triggered.connect(self._on_close_file)
        self.gui.ui.action_show_user_guide.triggered.connect(self._on_show_user_guide)

        # `triggered` carries the checked state, which must not end up in the optional path argument.
        self.gui.action_open_project.triggered.connect(self._on_open_project)
        self.gui.action_save_project.triggered.connect(lambda: self.save_project())
        self.gui.action_save_project_as.triggered.connect(lambda: self.save_project_as())
        self.gui.action_export_configuration.triggered.connect(lambda: self.export_configuration())
        self.gui.action_export_session.triggered.connect(lambda: self.export_session())
        self.gui.action_export_raw_data.triggered.connect(lambda: self.export_raw_data())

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
        self.gui.ui.action_confirm_section.triggered.connect(self._on_confirm_section)
        self.gui.ui.action_cancel_section.triggered.connect(self._on_cancel_section)
        self.gui.ui.action_show_section_overview.toggled.connect(self.plot.set_regions_visible)

        # self.gui.ui.action_toggle_auto_scaling.triggered.connect(self.plot.fit_y_axis)

        # `activated` fires for a choice made by the user only, not when the code moves the dropdown.
        self.gui.combo_box_section.activated.connect(self._on_section_combo_activated)
        self.gui.ui.action_remove_section.triggered.connect(self._on_remove_active_section)
        self.gui.action_show_section_summary.triggered.connect(self._on_show_active_section_summary)
        self.gui.ui.action_mark_section_done.triggered.connect(self._lock_section)
        self.gui.ui.action_unlock_section.triggered.connect(self._unlock_section)

        # GUI -> controller. These go through thin `SVApp` slots rather than straight to `self.data`, because the
        # controller is replaced on `close_file` and the widgets' connections must survive that.
        self.gui.dock_parameters.ui.sig_run.connect(self.run_analysis)
        self.gui.dock_parameters.ui.sig_reset_data.connect(self.reset_signal_data)
        self.gui.dock_parameters.ui.sig_clear_peaks.connect(self.clear_peaks)
        self.gui.dock_parameters.ui.sig_update_rate.connect(self.update_rate)
        self.gui.dock_parameters.ui.sig_update_double_beats.connect(self.update_double_beats)

        self.gui.ui.action_find_peaks_in_selection.triggered.connect(self._on_find_peaks_in_selection)
        self.gui.ui.action_remove_peaks_in_selection.triggered.connect(self.plot.remove_peaks_in_selection)
        self.gui.ui.action_mark_selection.triggered.connect(lambda: self._set_markers_in_selection(True))
        self.gui.ui.action_unmark_selection.triggered.connect(lambda: self._set_markers_in_selection(False))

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
        """
        Opens the Settings dialog. OK and Apply assign the edits (each one reaches `_on_setting_changed`), Cancel
        drops them.
        """
        dialog = qconfig.SettingsDialog(self.gui)
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.resize(800, 600)
        dialog.open()

    @QtCore.Slot()
    def clear_peaks(self) -> None:
        """Removes every peak of the active section ("Clear Peaks")."""
        self.data.clear_peaks()

    @QtCore.Slot()
    def _on_find_peaks_in_selection(self) -> None:
        """
        "Find Peaks in Selection" (Ctrl+F): runs the detection steps of the configuration selected in the dock inside
        the Ctrl+drag rectangle and adds the peaks found to the existing ones. Counts as a manual edit.
        """
        rect = self.plot.get_selection_area()
        if rect is None or self.plot.block_clicks:
            self.plot.remove_selection_rect()
            return

        left, right = int(rect.left()), int(rect.right())
        self.plot.remove_selection_rect()

        if not self._confirm_manual_edit(self.data.active_section):
            return
        self.data.detect_peaks_in_range(left, right, self.gui.dock_parameters.ui.get_peak_detection_request())

    def _set_markers_in_selection(self, marked: bool) -> None:
        """
        "Mark Selection" (Ctrl+M) / "Remove Markers in Selection" (Ctrl+Shift+M): marks or unmarks every sample
        between the left and right edge of the Ctrl+drag rectangle. Markers annotate the recording and leave the
        peaks alone, so this is not a manual peak edit.
        """
        rect = self.plot.get_selection_area()
        self.plot.remove_selection_rect()
        if rect is None or not self.data.has_data:
            return
        self.data.set_markers_in_range(int(rect.left()), int(rect.right()), marked)

    @QtCore.Slot(str, object)
    def _on_sig_scatter_data_changed(self, action: UpdatePeaksAction, indices: npt.NDArray[np.intp]) -> None:
        """A click on the plot or "Remove Peaks in Selection" asks to add or remove peaks by hand."""
        if not self._confirm_manual_edit(self.data.active_section):
            return
        self.data.update_peaks(action, indices)

    def _confirm_manual_edit(self, section: Section) -> bool:
        """
        The gate in front of every manual peak edit. Returns whether the edit may go ahead.

        A section that was processed with a configuration and has no manual edit yet is exactly what the
        configuration produces. The first manual edit ends that, so the user is told once per Run (unless they
        ticked "Do not show again in this session"). The plot only reports intent, so declining needs no undo.
        """
        config = section.applied_config
        if config is None or self._manual_edit_warning_suppressed:
            return True
        edits = section.manual_peak_edits
        if edits.added or edits.removed:
            return True
        proceed, suppress = self.gui.confirm_manual_edit(config.name)
        if proceed and suppress:
            self._manual_edit_warning_suppressed = True
        return proceed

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

    @QtCore.Slot(object)
    def run_analysis(self, config: ProcessingConfig) -> None:
        """Forwards "Run": the controller applies `config` to the signal, then detects peaks on a worker thread."""
        self.data.run_config(config)

    @QtCore.Slot(object)
    def update_rate(self, rate: RateSettings) -> None:
        """Forwards "Update Rate": the active section's rate is recomputed with `rate`; signal and peaks stay."""
        self.data.update_rate(rate)

    @QtCore.Slot(object)
    def update_double_beats(self, settings: DoubleBeatSettings | None) -> None:
        """
        Forwards "Check Double Beats": the active section's peaks are rated with `settings`, or its marks removed
        for `None`; signal and peaks stay.
        """
        if self.data.has_data:
            self.data.update_double_beat_check(settings)

    @QtCore.Slot(object)
    def _on_double_beats_checked(self, section: Section) -> None:
        """Writes the outcome of a double beat check to the log: how many windows got which mark."""
        text = describe_double_beat_windows(section.double_beat_windows, section.double_beat_check)
        if text:
            logger.info(f"Double beat check of {section.section_id.pretty_name()}: {text}")

    @QtCore.Slot()
    def reset_signal_data(self) -> None:
        """Forwards "Reset Signal": the raw signal comes back, peaks are dropped."""
        self.data.reset_signal()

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
        # The first activation of a channel reads it from the file on this thread. When that fails, the controller
        # announces the active channel again and `_on_channel_changed` puts the dropdown back.
        with wait_cursor():
            self.data.set_active_channel(file_column)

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
        self.gui.set_section_model(channel.sections)
        self.result_plot.invalidate()  # its section provider now reads this channel's sections

    def _new_data_controller(self) -> None:
        """
        Replaces `self.data` with a fresh `DataController` and wires its signals.

        This is the only place a controller is constructed, so the wiring cannot be skipped by a new call path.
        """
        self.data = DataController(self, thread_pool=self.thread_pool)
        self._connect_data_controller_signals()

    def _connect_data_controller_signals(self) -> None:
        self.data.sig_user_input_required.connect(self.show_metadata_dialog)
        self.data.sig_new_metadata.connect(self._bind_metadata)
        self.data.sig_new_data.connect(self._on_sig_new_data)
        self.data.sig_channel_changed.connect(self._on_channel_changed)
        self.data.sig_active_section_changed.connect(self._on_active_section_changed)
        self.data.sig_section_changed.connect(self._on_section_changed)
        self.data.sig_section_changed.connect(self._on_data_changed)
        self.data.sig_double_beats_checked.connect(self._on_double_beats_checked)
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
            (sender.sig_section_changed, self._on_data_changed),
            (sender.sig_double_beats_checked, self._on_double_beats_checked),
            (sender.sig_task_started, self.gui.overlay_widget.show_overlay),
            (sender.sig_task_finished, self.gui.overlay_widget.hide_overlay),
            (sender.sig_task_failed, self._on_task_failed),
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
        self._set_dirty(True)
        self.plot.hide_region_selector()
        self.gui.show_section_confirm_cancel(False)
        self.gui.ui.action_create_new_section.setChecked(False)
        # The new section becomes the active one, ready to edit; the base section stays locked.
        new_index = self.data.sections.index(self.data.sections.rowCount() - 1)
        self.data.set_active_section(new_index)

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
        self._set_dirty(True)
        self.result_plot.invalidate()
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
        # Every way a section becomes active ends here: the dropdown, a click on a region, a new or deleted section,
        # another channel, an opened project (a channel remembers its active section, a project names one).
        self.gui.set_current_section(self.data.sections.index_of(section))
        self.gui.ui.table_view_import_data.setModel(self.data.active_section_model)

        # A newly active section is a complete change from the viewer's point of view.
        self._on_section_changed(section, SectionChange.ALL)
        # self.plot.fit_y_axis()

    @QtCore.Slot(object)
    def _on_sig_section_clicked(self, section: Section) -> None:
        """A section region was clicked on the plot: makes that section active."""
        index = self.data.sections.index_of(section)
        if not index.isValid():
            return
        self.data.set_active_section(index)

    @QtCore.Slot(int)
    def _on_section_combo_activated(self, row: int) -> None:
        """An entry of the section dropdown was chosen: makes that section active."""
        if row < 0 or not self.data.has_data:
            return
        self.data.set_active_section(self.data.sections.index(row))

    @QtCore.Slot()
    def _on_remove_active_section(self) -> None:
        """ "Remove Section": deletes the active section."""
        if self.data.has_data:
            self.delete_section(self.data.sections.index_of(self.data.active_section))

    @QtCore.Slot()
    def _on_show_active_section_summary(self) -> None:
        """ "Show Section Summary": opens the summary of the active section."""
        if self.data.has_data:
            self.show_section_summary(self.data.sections.index_of(self.data.active_section))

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
        # Not `metadata.file_format`: the source file of a project is only described, and may carry any extension.
        dialog.line_edit_file_type.setText(f".{metadata.file_info.suffix().lower()}")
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
        """ "Open File...": asks for a recording or a project, closes the open file and opens the chosen one."""
        if not self.confirm_discard_changes():
            return
        recordings = " ".join(f"*{fmt}" for fmt in InputFileFormat)
        path = self._ask_open_path(
            "Open File",
            f"Supported Files ({recordings} *{PROJECT_SUFFIX});;Recordings ({recordings});;{PROJECT_FILE_FILTER}",
        )
        if path is None:
            logger.info("File selection cancelled by user.")
            return
        self.open_path(path)

    @QtCore.Slot()
    def _on_open_project(self) -> None:
        """ "Open Project...": asks for a project file and opens it in place of what is loaded."""
        if not self.confirm_discard_changes():
            return
        path = self._ask_open_path("Open Project", PROJECT_FILE_FILTER)
        if path is not None:
            self.open_project(path)

    def open_path(self, file_path: Path | str) -> None:
        """
        Opens a recording, or a project when the name ends in `.svproj`, in place of what is loaded.

        Does not ask about unsaved work; the callers do that before the user picks a file.
        """
        if Path(file_path).suffix.lower() == PROJECT_SUFFIX:
            self.open_project(file_path)
            return
        self.close_file()
        self._on_file_opened(str(file_path))

    def _on_file_opened(self, file_path: str) -> None:
        """
        Opens `file_path`: reads its metadata (not its data), fills the Import page, binds the table models and adds the
        file to the recent-files list. Loading happens when the user presses "Load Data" (`read_data`).
        """
        fname = Path(file_path).name
        self.gui.ui.line_edit_active_file.setText(fname)
        self._document = fname
        self._update_window_title()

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
        if not file_path or not self.confirm_discard_changes():
            return
        self.open_path(file_path)

    @QtCore.Slot()
    def read_data(self) -> None:
        """
        "Load Data": reads the selected channel, sets the local-extrema radius defaults to half the sampling rate and
        switches to the Graph page.

        Loading again reads the recording anew and discards every section, so it asks about unsaved work first. It is
        refused when the recording is gone, which can happen with an opened project: the project's own copy of the
        data would be dropped with nothing to replace it.
        """
        reloading = self.data.has_data
        if reloading:
            if not self.data.metadata.file_exists:
                logger.warning(
                    f"'{self.data.metadata.file_name}' was not found at {self.data.metadata.file_path}, so the data "
                    "cannot be loaded again. The channels stored in the project stay loaded."
                )
                return
            if not self.confirm_discard_changes():
                return
            # The controller discards its sections itself, the plot has to follow.
            self.plot.reset()
            self.result_plot.clear()

        self.data.load_data()
        self._after_data_loaded()
        # A reload under an open project leaves a state the project file does not hold.
        self._set_dirty(reloading and self._project_path is not None)

        logger.info(f"Read data from file: {self.data.metadata.file_name}")

    def _after_data_loaded(self) -> None:
        """What follows loading from a recording and from a project alike: unlock the editing views, show the graph."""
        self.gui.ui.table_view_import_data.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        self.gui.set_sections_enabled(True)
        self._set_metadata_editable(False)
        self.gui.set_project_actions_enabled(self.data.has_data)
        self.gui.dock_parameters.ui.set_default_search_radius(self.data.metadata.sampling_rate // 2)
        self.gui.switch_to(self.gui.ui.tab_edit)

    @QtCore.Slot()
    def _on_close_file(self) -> None:
        """ "Close File": asks about unsaved work, then closes."""
        if self.confirm_discard_changes():
            self.close_file()

    @QtCore.Slot()
    def close_file(self) -> None:
        """
        Closes the file: clears every view, replaces the `DataController` by a fresh one and puts the window back into
        its start state. Does not ask: whatever was not saved in a project or exported is lost
        (`confirm_discard_changes` is the question to put first).
        """
        self.gui.ui.table_view_import_data.setModel(None)
        self.gui.ui.table_view_result_peaks.setModel(None)
        self.gui.ui.table_view_result_rate.setModel(None)
        self._clear_metadata_widgets()
        self.gui.set_section_model(None)
        self.gui.dock_parameters.setEnabled(False)
        self.gui.set_sections_enabled(False)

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
        self.gui.set_project_actions_enabled(False)
        self._project_path = None
        self._document = None
        self._set_dirty(False)
        self._update_window_title()

        logger.info("Closed file")

    # --- Projects ----------------------------------------------------------------------------------------------------

    def _update_window_title(self) -> None:
        """`SignalViewer - <file>`, with Qt's modified marker while there is unsaved work."""
        if self._document is None:
            self.gui.setWindowModified(False)
            self.gui.setWindowTitle("SignalViewer")
            return
        self.gui.setWindowTitle(f"SignalViewer - {self._document}[*]")
        self.gui.setWindowModified(self._dirty)

    def _set_dirty(self, dirty: bool) -> None:
        if dirty != self._dirty:
            self._dirty = dirty
            self._update_window_title()

    @QtCore.Slot(object, object)
    def _on_data_changed(self, section: Section, flags: SectionChange) -> None:
        """Any change to a section is unsaved work."""
        self._set_dirty(True)

    @property
    def has_unsaved_changes(self) -> bool:
        """Whether the loaded state differs from the last saved or opened project."""
        return self._dirty and self.data.has_data

    def confirm_discard_changes(self) -> bool:
        """
        The question in front of everything that discards the loaded state: Close File, opening another file or
        project, loading the data again, closing the window. Returns whether to go on.

        Nothing is asked while there is no unsaved work. Otherwise the user saves (going on only when the save
        succeeded), discards, or cancels.
        """
        if not self.has_unsaved_changes:
            return True
        answer = self.gui.ask_save_changes(self._document or "the analysis")
        if answer == "save":
            return self.save_project()
        return answer == "discard"

    def open_project(self, path: Path | str) -> bool:
        """
        Opens the project at `path` in place of what is loaded. Returns whether it was opened.

        A project with errors is not opened and whatever is loaded stays; the findings are shown. Warnings and
        notes (a section restored without its configuration, a missing source file) are shown after opening. Does
        not ask about unsaved work; the callers do.
        """
        path = Path(path)
        with wait_cursor():
            result = read_project(path)
        contents = result.contents
        if contents is None:
            self.gui.show_issue_report("Open Project", f"'{path.name}' cannot be opened.", result.issues)
            return False

        self.close_file()

        self._document = path.name
        self.gui.ui.line_edit_active_file.setText(path.name)
        self.gui.ui.action_close_file.setEnabled(True)
        self.gui.ui.action_edit_metadata.setEnabled(True)
        self.gui.ui.btn_close_file.setEnabled(True)
        self.gui.ui.table_view_result_peaks.setModel(self.data.result_model_peaks)
        self.gui.ui.table_view_result_rate.setModel(self.data.result_model_rate)

        with wait_cursor():
            # Emits what opening and loading a recording emit, so the views bind exactly as they do then.
            self.data.load_project(contents)
        self._after_data_loaded()

        self._project_path = path
        self._set_dirty(False)
        self._update_window_title()
        self.recent_data_files.add_file(path.as_posix())
        Config.internal.last_input_dir = path.parent.resolve().as_posix()
        logger.info(f"Opened project: {path}")

        if result.issues:
            reduced = any(issue.severity == "warning" for issue in result.issues)
            self.gui.show_issue_report(
                "Open Project",
                f"'{path.name}' was opened"
                + (", but not everything in it could be restored." if reduced else ". Notes on the file:"),
                result.issues,
            )
        return True

    def save_project(self, path: Path | str | None = None) -> bool:
        """
        Saves the loaded state as a project: to `path`, else to the project it was opened from or last saved to,
        else to a file the user is asked for. Returns whether the project was written.

        Runs on the GUI thread behind the wait cursor. A failed write is logged as an error and leaves the
        previous file intact.
        """
        if not self.data.has_data:
            return False
        if path is None:
            path = self._project_path
        if path is None:
            return self.save_project_as()
        path = Path(path)
        try:
            with wait_cursor():
                write_project(path, self.data.snapshot_project(path))
        except OSError as e:
            logger.error(f"The project was not saved to {path}.\n\n{e}\n\nA previous version of the file is unchanged.")
            return False

        self._project_path = path
        self._document = path.name
        self.gui.ui.line_edit_active_file.setText(path.name)
        self._dirty = False
        self._update_window_title()
        self.recent_data_files.add_file(path.as_posix())
        logger.info(f"Saved project: {path}")
        return True

    def save_project_as(self) -> bool:
        """ "Save Project As...": asks for a file name and saves there. Returns whether the project was written."""
        if not self.data.has_data:
            return False
        if self._project_path is not None:
            default = self._project_path.name
        else:
            default = f"{Path(self.data.metadata.file_name).stem}{PROJECT_SUFFIX}"
        path = self._ask_save_path("Save Project", default, PROJECT_FILE_FILTER)
        if path is None:
            return False
        if path.suffix.lower() != PROJECT_SUFFIX:
            path = path.with_name(path.name + PROJECT_SUFFIX)
        self._remember_output_dir(path.parent)
        return self.save_project(path)

    # One method per kind of prompt, so the tests can answer them without a modal dialog.

    def _ask_open_path(self, title: str, file_filter: str) -> Path | None:
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self.gui, title, Config.internal.last_input_dir, filter=file_filter
        )
        if not file_path:
            return None
        Config.internal.last_input_dir = Path(file_path).parent.resolve().as_posix()
        return Path(file_path)

    def _ask_save_path(self, title: str, file_name: str, file_filter: str) -> Path | None:
        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.gui, title, (self._output_dir / file_name).as_posix(), filter=file_filter
        )
        return Path(file_path) if file_path else None

    @QtCore.Slot(str, str, object)
    def _on_setting_changed(self, group: str, key: str, value: object) -> None:
        """
        Reacts to a changed setting (`pyside_config.signals().sig_value_changed`), whether from the Settings dialog
        or from an assignment in code.

        Only settings that are read once and cached need handling here; the rest are read from `Config` on use.
        Writes to the hidden "Internal" group (remembered directories, window geometry) are ignored.
        """
        if qconfig.group_info(group).hidden:
            return
        logger.info(f"Setting changed: {group}.{key} = {value!r}")

        if (group, key) == ("Data", "float_precision"):
            self.data.refresh_table_models()
        # The plot setters store their value in `Config` themselves (right-click menus), which lands here again:
        # only follow a value the plot does not show yet.
        elif (group, key) == ("Plot", "time_axis_mode") and self.plot.time_axis_mode != TimeAxisMode(str(value)):
            self.plot.set_time_axis_mode(TimeAxisMode(str(value)))  # also redraws the result plot
        elif (group, key) == ("Plot", "graph_lower_panel") and self.plot.lower_panel != GraphLowerPanel(str(value)):
            self.plot.set_lower_panel(GraphLowerPanel(str(value)))
        elif (group, key) == ("Appearance", "style"):
            appearance.apply_style(str(value))
        elif (group, key) == ("Appearance", "color_scheme"):
            appearance.apply_color_scheme(AppColorScheme(str(value)))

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

    def export_configuration(self, path: Path | str | None = None) -> Path | None:
        """
        Writes the configuration the active section was processed with, carrying the section's current rate
        settings, as a configuration file. Returns the path written, `None` when nothing was.

        A configuration this version could not read (kept from an opened project) is written back as it was stored.
        """
        if not self.data.has_data:
            return None
        section = self.data.active_section
        config, stored = section.applied_config, section.unreadable_config
        if config is None and stored is None:
            logger.warning(
                f"{section.section_id.pretty_name()} has no configuration to export: it was not processed with Run. "
                "To export a configuration of the library, use Export in the parameter dock."
            )
            return None
        name = config.name if config is not None else str((stored or {}).get("name") or "configuration")
        if path is None:
            path = self._ask_save_path("Export Configuration", f"{slugify(name)}.json", "Configuration (*.json)")
            if path is None:
                return None
        path = Path(path)
        try:
            if config is not None:
                if not config.environment:  # a template that was run as is
                    config = attrs.evolve(config, environment=current_environment())
                write_config_file(config, path)
            elif stored is not None:
                write_json_atomic(stored, path)
        except OSError as e:
            logger.error(f"The configuration was not written to {path}.\n\n{e}")
            return None
        return self._export_done(path)

    def export_session(self, path: Path | str | None = None) -> Path | None:
        """
        Writes the session state as JSON: per loaded channel the sections with bounds, lock state, rate settings,
        manual peak edits and configuration. No data. Returns the path written, `None` when nothing was.
        """
        if not self.data.has_data:
            return None
        if path is None:
            stem = Path(self._document or self.data.metadata.file_name).stem
            path = self._ask_save_path("Export Session State", f"{stem}_session.json", "Session state (*.json)")
            if path is None:
                return None
        path = Path(path)
        try:
            write_json_atomic(session_to_dict(self.data.snapshot_project().session), path)
        except OSError as e:
            logger.error(f"The session state was not written to {path}.\n\n{e}")
            return None
        return self._export_done(path)

    def export_raw_data(self, path: Path | str | None = None) -> Path | None:
        """
        Writes the raw data of the active channel (`index`, signal, info column, clock time): as CSV when the name ends in
        `.csv`, as Arrow IPC otherwise. Returns the path written, `None` when nothing was.
        """
        if not self.data.has_data:
            return None
        frame = self.data.base_df
        if path is None:
            stem = f"{Path(self.data.metadata.file_name).stem}_{self.data.get_base_section().signal_name}"
            path = self._ask_save_path("Export Raw Data", f"{stem}.arrow", "Arrow IPC (*.arrow);;CSV (*.csv)")
            if path is None:
                return None
        path = Path(path)
        try:
            with wait_cursor():
                if path.suffix.lower() == ".csv":
                    frame.write_csv(path)
                else:
                    frame.write_ipc(path, compression=ARROW_COMPRESSION)
        except OSError as e:
            logger.error(f"The raw data was not written to {path}.\n\n{e}")
            return None
        return self._export_done(path)

    def _export_done(self, path: Path) -> Path:
        self._remember_output_dir(path.parent)
        logger.info(f"Exported {path}")
        self._show_saved([path])
        return path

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
