"""
The main window.

`SVGUI` assembles the window from `generated/ui_main_window.py` (three pages: Import, Graph, Results), the dock
widgets (`InputsDock`, `StatusMessageDock`), the toolbars (file and help actions with the channel and section
dropdowns, and the section commands) and menus, and owns the small dialogs it shows (section summary, error box). It holds no data: every action is wired to `SVApp`, which talks to the
`DataController`. Window geometry and dock layout are stored in `Config.internal` on close.
"""

import os
import traceback
from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal

import pyside_config as qconfig
from loguru import logger
from PySide6 import QtCore, QtGui, QtWidgets
from pyside_widgets import OverlayWidget, ResizableMessageBox, SearchableDataTreeWidget

from signal_viewer.enum_defs import LogLevel
from signal_viewer.generated.ui_main_window import Ui_MainWindow
from signal_viewer.sv_config import Config
from signal_viewer.sv_data.data_models import DataFrameModel
from signal_viewer.sv_data.processing_config import Issue, has_errors
from signal_viewer.sv_plots.result_plot import (
    SPLINE_K_MAX,
    SPLINE_K_MIN,
    ResultFitModel,
    ResultLowerPanel,
    ResultPlotScope,
)
from signal_viewer.sv_widgets.dlg_metadata import MetadataDialog
from signal_viewer.sv_widgets.dock_log_window import StatusMessageDock
from signal_viewer.sv_widgets.dock_param_inputs import InputsDock, format_issues
from signal_viewer.sv_widgets.section_callout import SectionConfirmCallout
from signal_viewer.type_defs import LogRecordDict, SectionSummaryDict
from signal_viewer.utils import get_app

if TYPE_CHECKING:
    from signal_viewer.sv_app import SVApp


class SVGUI(QtWidgets.QMainWindow):
    """
    Main window of SignalViewer.

    Widgets defined in Qt Designer are reachable through `self.ui`; widgets created in code (channel and section
    switcher, result plot controls, docks, the project and export actions of the File menu) are attributes of the
    window.
    `sig_export_result` is the only signal of its own: it carries the export format chosen through the result
    export actions or the "Save to Excel" button.

    Closing the window asks `SVApp.confirm_discard_changes` first, so unsaved work is not lost silently.
    """

    sig_export_result = QtCore.Signal(str)  # "csv" | "xlsx"

    def __init__(self, sv_app: SVApp, version: str = "0.0.0") -> None:
        super().__init__()

        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)

        self.setObjectName("SVGUI")

        self.sv_app = sv_app

        self._setup_window()

        self.overlay_widget = OverlayWidget(self)
        self.overlay_widget.hide()

        self._setup_docks()
        self._setup_actions()
        self._setup_toolbars()
        self._setup_menus()
        self._setup_widgets()
        self._finalize_setup()
        if os.environ.get("DEV", "0") == "1":
            self._add_console_dock()

    def _setup_window(self) -> None:
        self.setWindowTitle("SignalViewer")
        self.setWindowIcon(QtGui.QIcon("://icons/app_icon.ico"))

        desktop = QtWidgets.QApplication.primaryScreen().availableGeometry()
        w, h = desktop.width(), desktop.height()
        if w < 1600 or h < 900:
            self.setWindowState(QtCore.Qt.WindowState.WindowMaximized)
        else:
            self.move(w // 2 - self.width() // 2, h // 2 - self.height() // 2)

    def switch_to(self, widget: QtWidgets.QWidget) -> None:
        """Shows the main page `widget` (one of `ui.tab_import`, `ui.tab_edit`, `ui.tab_export`)."""
        self.ui.tab_widget_main.setCurrentWidget(widget)

    def _setup_widgets(self) -> None:
        self.dialog_meta = MetadataDialog(self)

        self.ui.table_view_import_data.horizontalHeader().setDefaultAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.ui.table_view_import_data.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)

        self.ui.table_view_result_peaks.horizontalHeader().setDefaultAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.ui.table_view_result_peaks.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        self.ui.table_view_result_peaks.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.ui.table_view_result_peaks.customContextMenuRequested.connect(self.show_result_view_context_menu)

        self.ui.table_view_result_rate.horizontalHeader().setDefaultAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.ui.table_view_result_rate.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.ui.table_view_result_rate.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.ui.table_view_result_rate.customContextMenuRequested.connect(self.show_result_view_context_menu)

        layout = QtWidgets.QVBoxLayout()
        data_tree_widget = SearchableDataTreeWidget()
        data_tree_widget.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
        data_tree_widget.setToolTip("Metadata stored in the file itself, e.g. the EDF header. Read-only.")
        layout.addWidget(data_tree_widget)
        self.dialog_meta.container_additional_metadata.setLayout(layout)
        self.data_tree_widget_additional_metadata = data_tree_widget

        # Names the required metadata that is still missing; `SVApp._bind_metadata` keeps it current.
        self.label_metadata_status = QtWidgets.QLabel()
        self.label_metadata_status.setObjectName("label_metadata_status")
        self.label_metadata_status.setWordWrap(True)
        self.ui.formLayout.addRow(self.label_metadata_status)  # the form of `grp_box_required_info`

        self.combo_box_result_plot_scope = QtWidgets.QComboBox()
        self.combo_box_result_plot_scope.addItem("Active section", ResultPlotScope.ActiveSection)
        self.combo_box_result_plot_scope.addItem("All locked sections", ResultPlotScope.AllLockedSections)
        self.combo_box_result_plot_scope.setToolTip(
            "Show the result of the active section only, or of every locked section on the file's time axis."
        )
        scope_row = QtWidgets.QHBoxLayout()
        scope_row.addWidget(QtWidgets.QLabel("Show:"))
        scope_row.addWidget(self.combo_box_result_plot_scope)

        self.combo_box_result_plot_lower = QtWidgets.QComboBox()
        self.combo_box_result_plot_lower.addItem("Peak amplitude", ResultLowerPanel.PeakAmplitude)
        self.combo_box_result_plot_lower.addItem("Peak spacing", ResultLowerPanel.PeakSpacing)
        self.combo_box_result_plot_lower.setToolTip(
            "What the lowest panel shows: the processed signal value at each peak, or the seconds since the "
            "previous peak."
        )
        self.combo_box_result_plot_lower.setWhatsThis(
            "<p>What the lowest panel of the plot shows.</p>"
            "<p>Peak amplitude: the processed signal value at each peak. Peak spacing: the seconds since the previous "
            "peak, drawn at the later peak of each pair. A double-counted beat shows up as two alternating bands. "
            "The axis ends just above the usual spacing so that long pauses do not flatten the rest; the title "
            "counts the points above it.</p>"
            '<p><a href="help:user_guide/results.html#plot">Open the user guide</a></p>'
        )
        scope_row.addSpacing(12)
        scope_row.addWidget(QtWidgets.QLabel("Lower plot:"))
        scope_row.addWidget(self.combo_box_result_plot_lower)

        self.combo_box_result_plot_fit = QtWidgets.QComboBox()
        self.combo_box_result_plot_fit.addItem("Exponential (Gamma GLM, log link)", ResultFitModel.LogLinear)
        self.combo_box_result_plot_fit.addItem("Linear (Gaussian GLM)", ResultFitModel.Linear)
        self.combo_box_result_plot_fit.addItem("Smooth (spline GAM, Gamma log link)", ResultFitModel.Spline)
        self.combo_box_result_plot_fit.addItem("None", ResultFitModel.NoFit)
        self.combo_box_result_plot_fit.setToolTip(
            "Model fitted to the rate against the info channel (window means) in the 'Rate vs. ...' panel."
        )
        self.combo_box_result_plot_fit.setWhatsThis(
            "<p>Model fitted to the rate per window against the mean of the info channel in the same window, drawn "
            "into the scatter panel with its equation.</p>"
            "<p>Exponential: rate = exp(a + b x), the usual shape of a rate-temperature relation; the title also "
            "shows Q10 when the info channel is a temperature. Linear: ordinary least squares. Smooth: a penalized "
            "spline whose smoothness is chosen by cross-validation.</p>"
            '<p><a href="help:user_guide/results.html#plot">Open the user guide</a></p>'
        )
        scope_row.addSpacing(12)
        scope_row.addWidget(QtWidgets.QLabel("Fit:"))
        scope_row.addWidget(self.combo_box_result_plot_fit)

        # Basis dimension of the spline GAM. The minimum shows as "Auto" and stands for "derive from the data";
        # `SVApp` maps it to None. Only meaningful while the spline model is selected.
        self.spin_box_result_plot_spline_k = QtWidgets.QSpinBox()
        self.spin_box_result_plot_spline_k.setRange(SPLINE_K_MIN - 1, SPLINE_K_MAX)
        self.spin_box_result_plot_spline_k.setSpecialValueText("Auto")
        self.spin_box_result_plot_spline_k.setValue(self.spin_box_result_plot_spline_k.minimum())
        self.spin_box_result_plot_spline_k.setToolTip(
            "Basis dimension k of the spline GAM: the number of knots of the B-spline basis. "
            "'Auto' uses one knot per ten points (6 to 20). The cross-validated penalty still controls the "
            "smoothness, so k mainly caps how wiggly the fit can get."
        )
        label_spline_k = QtWidgets.QLabel("k:")
        label_spline_k.setToolTip(self.spin_box_result_plot_spline_k.toolTip())
        scope_row.addSpacing(12)
        scope_row.addWidget(label_spline_k)
        scope_row.addWidget(self.spin_box_result_plot_spline_k)
        self._sync_spline_k_enabled()
        self.combo_box_result_plot_fit.currentIndexChanged.connect(self._sync_spline_k_enabled)
        scope_row.addStretch()
        self.ui.verticalLayout.insertLayout(0, scope_row)  # the layout of `tab_result_mpl_widget`

        self.ui.tab_widget_main.setCurrentIndex(0)

    @QtCore.Slot()
    def _sync_spline_k_enabled(self) -> None:
        is_spline = self.combo_box_result_plot_fit.currentData() == ResultFitModel.Spline
        self.spin_box_result_plot_spline_k.setEnabled(is_spline)

    def _setup_docks(self) -> None:
        dwa = QtCore.Qt.DockWidgetArea

        dock_status = StatusMessageDock()
        self.addDockWidget(dwa.BottomDockWidgetArea, dock_status)
        self.dock_status_log = dock_status

        dock_parameters = InputsDock()
        self.addDockWidget(dwa.RightDockWidgetArea, dock_parameters)
        self.dock_parameters = dock_parameters
        self.dock_parameters.setEnabled(False)

    def _add_console_dock(self) -> None:
        """Adds a Jupyter console (View menu) with `sv`, `sv_app` and `sv_gui` in its namespace. `DEV=1` only."""
        try:
            from pyside_widgets import JupyterConsoleWindow

            import signal_viewer as sv
        except ImportError:
            logger.warning("Unable to import the console widget. Console is unavailable.")
            return

        console_window = JupyterConsoleWindow(
            namespace={
                "sv": sv,
                "sv_app": get_app(),
                "sv_gui": self,
            }
        )
        console_window.setVisible(False)

        self.ui.menu_view.addSeparator()
        self.ui.menu_view.addAction(console_window.toggle_view_action)
        self.console_window = console_window

    def _setup_actions(self) -> None:
        self.action_show_section_summary = QtGui.QAction(QtGui.QIcon.fromTheme("Info"), "Show Section Summary", self)
        self.action_show_section_summary.setToolTip(
            "Show size, bounds, peak count and processing history of the active section"
        )

        self.action_toggle_whats_this_mode = QtWidgets.QWhatsThis.createAction(self)
        self.action_toggle_whats_this_mode.setIcon(QtGui.QIcon.fromTheme("Question"))
        self.action_toggle_whats_this_mode.setToolTip(
            "Enter What's This mode (Shift+F1), then click any control to read what it does"
        )

        self.action_export_to_csv = QtGui.QAction(QtGui.QIcon.fromTheme("ArrowExportLtr"), "Results to CSV...", self)
        self.action_export_to_csv.setToolTip("Save the result table currently shown (peaks or rate) as a CSV file")
        self.action_export_to_xlsx = QtGui.QAction(QtGui.QIcon.fromTheme("ArrowExportLtr"), "Results to Excel...", self)
        self.action_export_to_xlsx.setToolTip("Save the results of every section of every channel to Excel")

        projects = '<p><a href="help:user_guide/projects.html">Open the user guide</a></p>'

        def action(name: str, text: str, icon: str | None, tool_tip: str, whats_this: str) -> QtGui.QAction:
            new = QtGui.QAction(text, self)
            new.setObjectName(name)
            if icon is not None:
                new.setIcon(QtGui.QIcon.fromTheme(icon))
            new.setToolTip(tool_tip)
            new.setStatusTip(tool_tip)
            new.setWhatsThis(f"<p>{whats_this}</p>{projects}")
            return new

        self.action_open_project = action(
            "action_open_project",
            "Open Project...",
            "FolderOpen",
            "Open a project file (.svproj) with its channels, sections, peaks and results",
            "Opens a project file. Channels, sections, processed signals, peaks, manual edits and results come back "
            "as they were saved; nothing is computed again. The recording the project was made from is only needed "
            "for channels that were not loaded when it was saved.",
        )
        self.action_save_project = action(
            "action_save_project",
            "Save Project",
            "Save",
            "Save the loaded channels, their sections, peaks and results as one project file",
            "Saves the analysis as one project file (.svproj): the raw data of every loaded channel, every section "
            "with its processed signal, peaks and manual edits, the configuration each section was processed with, "
            "and the results of locked sections. The first save asks for a file name.",
        )
        self.action_save_project.setShortcut(QtGui.QKeySequence.StandardKey.Save)
        self.action_save_project_as = action(
            "action_save_project_as",
            "Save Project As...",
            "SaveEdit",
            "Save the project under a new name and keep working in the new file",
            "Saves the project under a new name. Later saves go to the new file; the old one stays as it is.",
        )
        self.action_save_project_as.setShortcut("Ctrl+Shift+S")
        self.action_export_configuration = action(
            "action_export_configuration",
            "Configuration of Active Section...",
            None,
            "Save the configuration the active section was processed with as a JSON file",
            "Writes the processing configuration of the active section, with the section's current rate settings, "
            "as a configuration file. Import it in the parameter dock to use it on other recordings.",
        )
        self.action_export_session = action(
            "action_export_session",
            "Session State...",
            None,
            "Save sections, lock state, manual peak edits and configurations of every channel as a JSON file",
            "Writes what was done, without any data: every loaded channel with its section bounds, lock state, rate "
            "settings, manual peak edits and the configuration of each section. Meant for reading and for scripts; "
            "it cannot be opened as a project.",
        )
        self.action_export_raw_data = action(
            "action_export_raw_data",
            "Raw Data of Active Channel...",
            None,
            "Save the unprocessed signal (and info column) of the active channel as an Arrow or CSV file",
            "Writes the raw data of the active channel as it was read from the recording: the row index, the signal "
            "and the info column. The file extension chooses the format: .arrow or .csv.",
        )
        self.project_actions = [
            self.action_save_project,
            self.action_save_project_as,
            self.action_export_to_xlsx,
            self.action_export_to_csv,
            self.action_export_configuration,
            self.action_export_session,
            self.action_export_raw_data,
        ]
        self.set_project_actions_enabled(False)

    def set_project_actions_enabled(self, enabled: bool) -> None:
        """Save and the exports need loaded data; `SVApp` switches them with it."""
        for project_action in self.project_actions:
            project_action.setEnabled(enabled)

    def _setup_toolbars(self) -> None:
        # Channel switcher. Filled by `SVApp` once a file is loaded
        self.combo_box_channel = QtWidgets.QComboBox()
        self.combo_box_channel.setObjectName("combo_box_channel")
        self.combo_box_channel.setMinimumWidth(160)
        self.combo_box_channel.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_box_channel.setToolTip(
            "Switch the channel (signal column) being edited. Sections and results of the other channels are kept."
        )
        self.combo_box_channel.setWhatsThis(
            "<p>Every numeric column of the open file is a channel. Switching reads the channel from the file on "
            "first use and shows its own sections; the sections and results of the other channels stay in memory "
            "and are all included in the Excel export.</p>"
            '<p><a href="help:user_guide/sections.html#channels">Open the user guide</a></p>'
        )
        self.combo_box_channel.setEnabled(True)
        self.tb_main = self._setup_toolbar(
            "tb_main",
            actions=[
                self.ui.action_open_file,
                self.action_toggle_whats_this_mode,
                self.ui.action_show_user_guide,
                self.ui.action_show_settings,
            ],
        )
        self.tb_main.addSeparator()
        self.tb_main.addWidget(QtWidgets.QLabel("Channel: "))
        self.tb_main.addWidget(self.combo_box_channel)

        # Section switcher. Shows the `SectionListModel` of the active channel, which `SVApp` hands over through
        # `set_section_model`; in between it shows an empty model, because a combo box cannot be without one.
        self._empty_section_model = QtGui.QStandardItemModel(self)
        self.combo_box_section = QtWidgets.QComboBox()
        self.combo_box_section.setObjectName("combo_box_section")
        self.combo_box_section.setMinimumWidth(200)
        self.combo_box_section.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_box_section.setToolTip(
            "The section being edited. Entries with a closed lock are locked; the first entry is the base section, "
            "the whole channel."
        )
        self.combo_box_section.setWhatsThis(
            "<p>Lists the sections of the active channel and shows the active one. Choose an entry to make that "
            "section active: the plot, the data table, the parameter dock and the Results page then show it.</p>"
            "<p>A closed lock marks a locked section and the base section (Section 000), an open lock an editable "
            "one. Hover an entry in the open list for its size, bounds, peak count and processing history.</p>"
            '<p><a href="help:reference/dock_sections.html#list">Open the user guide</a></p>'
        )
        self.combo_box_section.setModel(self._empty_section_model)
        self.combo_box_section.setEnabled(False)
        self.tb_main.addSeparator()
        self.tb_main.addWidget(QtWidgets.QLabel("Section: "))
        self.tb_main.addWidget(self.combo_box_section)

        # Section commands. Confirm and Cancel are in a panel under "New section", shown only while a new section is
        # being selected on the plot.
        self.tb_sections = self._setup_toolbar(
            "tb_sections",
            actions=[self.ui.action_create_new_section],
            tb_style=QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon,
        )
        self.section_callout = SectionConfirmCallout(
            self,
            self.tb_sections,
            anchor_action=self.ui.action_create_new_section,
            confirm_action=self.ui.action_confirm_section,
            cancel_action=self.ui.action_cancel_section,
        )
        self.tb_sections.addSeparator()
        self.tb_sections.addActions(
            [
                self.ui.action_mark_section_done,
                self.ui.action_unlock_section,
                self.ui.action_remove_section,
                self.action_show_section_summary,
            ]
        )
        self._sections_available = False
        self.tb_sections.setEnabled(False)

    def _setup_toolbar(
        self,
        name: str,
        actions: list[QtGui.QAction] | None = None,
        widgets: list[QtWidgets.QWidget] | None = None,
        movable: bool = False,
        tb_style: QtCore.Qt.ToolButtonStyle = QtCore.Qt.ToolButtonStyle.ToolButtonFollowStyle,
    ) -> QtWidgets.QToolBar:
        """Creates a toolbar named `name` (also its object name, needed for `saveState`) and adds it to the window."""
        tb = QtWidgets.QToolBar(name)
        tb.setIconSize(self.iconSize())
        tb.setToolButtonStyle(tb_style)
        tb.setObjectName(name)
        tb.setMovable(movable)
        if actions is not None:
            tb.addActions(actions)
        if widgets is not None:
            for w in widgets:
                tb.addWidget(w)
        self.addToolBar(tb)
        return tb

    def set_section_model(self, model: QtCore.QAbstractItemModel | None) -> None:
        """Shows the sections of `model` in the section dropdown; `None` empties it (no file open)."""
        self.combo_box_section.setModel(model if model is not None else self._empty_section_model)

    def set_current_section(self, index: QtCore.QModelIndex) -> None:
        """Shows the section at `index` of the section model as the active one. Does not make it active."""
        self.combo_box_section.setCurrentIndex(index.row())

    def set_sections_enabled(self, enabled: bool) -> None:
        """
        Enables the section dropdown and, on the Graph page, the section commands. `SVApp` switches it with the
        loaded data.
        """
        self._sections_available = enabled
        self.combo_box_section.setEnabled(enabled)
        self._sync_section_toolbar()

    def _sync_section_toolbar(self) -> None:
        """The section commands need loaded data and the Graph page. The dropdown works on every page."""
        on_graph_page = self.ui.tab_widget_main.currentWidget() is self.ui.tab_edit
        self.tb_sections.setEnabled(self._sections_available and on_graph_page)

    def _setup_menus(self) -> None:
        self.ui.menu_view.addActions(
            [
                self.dock_status_log.toggleViewAction(),
                self.dock_parameters.toggleViewAction(),
            ]
        )

        self.ui.menu_plot.addAction(self.ui.action_show_section_overview)
        self.ui.menu_plot.insertSeparator(self.ui.action_show_section_overview)

        self.ui.menu_help.addSeparator()
        self.ui.menu_help.addAction(self.dock_status_log.toggleViewAction())
        self.ui.menu_help.addActions([self.action_toggle_whats_this_mode, self.ui.action_show_user_guide])

        # File menu: Open File, Open Project | Save, Save As, Export > | Close File, Edit Metadata | Settings.
        self.menu_export = QtWidgets.QMenu("Export", self.ui.menu_file)
        self.menu_export.setObjectName("menu_export")
        self.menu_export.setIcon(QtGui.QIcon.fromTheme("ArrowExportLtr"))
        self.menu_export.setToolTipsVisible(True)
        self.menu_export.addActions([self.action_export_to_xlsx, self.action_export_to_csv])
        self.menu_export.addSeparator()
        self.menu_export.addActions(
            [self.action_export_configuration, self.action_export_session, self.action_export_raw_data]
        )
        file_menu = self.ui.menu_file
        file_menu.setToolTipsVisible(True)
        file_menu.insertAction(self.ui.action_close_file, self.action_open_project)
        file_menu.insertSeparator(self.ui.action_close_file)
        file_menu.insertActions(self.ui.action_close_file, [self.action_save_project, self.action_save_project_as])
        file_menu.insertMenu(self.ui.action_close_file, self.menu_export)
        file_menu.insertSeparator(self.ui.action_close_file)

    def hide_all_docks(self) -> None:
        """Hides the status log and the parameter dock."""
        self.dock_status_log.hide()
        self.dock_parameters.hide()

    def _finalize_setup(self) -> None:
        self.read_settings()
        self._connect_signals()
        self.show_section_confirm_cancel(False)
        self.hide_all_docks()
        self._on_page_changed(0)

    def _connect_signals(self) -> None:
        self.ui.tab_widget_main.currentChanged.connect(self._on_page_changed)

        self.dock_status_log.log_text_box.sig_log_message.connect(self.maybe_show_error_dialog)

        self.action_export_to_csv.triggered.connect(lambda: self.sig_export_result.emit("csv"))
        self.action_export_to_xlsx.triggered.connect(lambda: self.sig_export_result.emit("xlsx"))
        self.ui.btn_export_to_excel.clicked.connect(lambda: self.sig_export_result.emit("xlsx"))

    @QtCore.Slot(QtCore.QPoint)
    def show_result_view_context_menu(self, pos: QtCore.QPoint) -> None:
        """Context menu of the result tables: copy the table to the clipboard, or export it as CSV / XLSX."""
        current_result_tab = self.ui.tab_widget_result_views.currentIndex()
        if current_result_tab == 0:
            table_view = self.ui.table_view_result_peaks
        elif current_result_tab == 1:
            table_view = self.ui.table_view_result_rate
        else:
            return
        menu = QtWidgets.QMenu(parent=table_view)
        action_copy_table = QtGui.QAction(
            QtGui.QIcon.fromTheme("Copy"),
            "Copy to Clipboard",
            menu,
            toolTip="Copy the whole table as tab-separated text",
        )
        model = table_view.model()
        if isinstance(model, DataFrameModel):
            action_copy_table.triggered.connect(lambda: model.df.write_clipboard())
        else:
            # No model while no file is open (`setModel(None)`).
            action_copy_table.setEnabled(False)
        menu.addAction(action_copy_table)
        menu.addAction(self.action_export_to_csv)
        menu.addAction(self.action_export_to_xlsx)
        menu.exec(QtGui.QCursor.pos())

    def show_section_summary_box(self, summary: SectionSummaryDict) -> None:
        """Opens a modal dialog showing `summary` (see `Section.get_summary`) as a searchable tree."""
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(f"Section Summary: {summary['name']}")
        dlg.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.setModal(True)

        summary_tree = SearchableDataTreeWidget(allow_edit=False)
        summary_tree.set_data(dict(summary), hide_root=True)

        layout = QtWidgets.QVBoxLayout()
        layout.addWidget(summary_tree)

        dlg.setLayout(layout)
        dlg.resize(600, 400)
        dlg.open()

    @QtCore.Slot(int)
    def _on_page_changed(self, index: int) -> None:
        """Shows the parameter dock and enables the section commands on the Graph page (index 1) only."""
        self.show_section_confirm_cancel(False)
        self._sync_section_toolbar()
        if index == 1:
            self.dock_parameters.show()
        else:
            self.dock_parameters.hide()

    def confirm_manual_edit(self, config_name: str) -> tuple[bool, bool]:
        """
        Warns before the first manual peak edit on a section that was processed with the configuration
        `config_name`. Returns `(proceed, do_not_show_again)`.
        """
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        box.setWindowTitle("Edit Peaks Manually?")
        box.setText(f"This section was processed with the configuration '{config_name}'.")
        box.setInformativeText(
            "Manual edits are not part of a configuration: the configuration alone no longer reproduces this "
            "section, and Run discards the edits. The project file records every manual edit."
        )
        btn_edit = box.addButton("Edit Peaks", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(btn_edit)
        check_box = QtWidgets.QCheckBox("Do not show again in this session")
        box.setCheckBox(check_box)
        box.exec()
        return box.clickedButton() is btn_edit, check_box.isChecked()

    def ask_save_changes(self, name: str) -> Literal["save", "discard", "cancel"]:
        """Asks what to do with unsaved work before it is discarded (close, open another file, reload)."""
        buttons = QtWidgets.QMessageBox.StandardButton
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Icon.Question)
        box.setWindowTitle("Unsaved Changes")
        box.setText(f"Save the changes to '{name}' as a project?")
        box.setInformativeText(
            "Sections, peaks, manual edits and results that are not saved in a project file are lost."
        )
        box.setStandardButtons(buttons.Save | buttons.Discard | buttons.Cancel)
        box.setDefaultButton(buttons.Save)
        answer = box.exec()
        if answer == buttons.Save:
            return "save"
        return "discard" if answer == buttons.Discard else "cancel"

    def show_issue_report(self, title: str, text: str, issues: Sequence[Issue]) -> None:
        """Shows the findings of opening a project (or another compatibility check), errors first."""
        box = QtWidgets.QMessageBox(self)
        if has_errors(list(issues)):
            box.setIcon(QtWidgets.QMessageBox.Icon.Critical)
        elif any(issue.severity == "warning" for issue in issues):
            box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        else:
            box.setIcon(QtWidgets.QMessageBox.Icon.Information)
        box.setWindowTitle(title)
        box.setText(text)
        box.setInformativeText(format_issues(list(issues)))
        box.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok)
        box.exec()

    def show_section_confirm_cancel(self, show: bool) -> None:
        """
        Shows or hides the panel with Confirm / Cancel under "New section", used while creating a section. The
        actions are hidden with it, which also turns off the Esc shortcut of Cancel.
        """
        self.ui.action_confirm_section.setVisible(show)
        self.ui.action_cancel_section.setVisible(show)
        self.section_callout.set_shown(show)

    def write_settings(self) -> None:
        """Stores window geometry and dock/toolbar state in `Config.internal` and flushes the settings to disk."""
        Config.internal.window_geometry = self.saveGeometry()
        Config.internal.window_state = self.saveState()

        qconfig.sync()

    def read_settings(self) -> None:
        """Restores window geometry and dock/toolbar state from `Config.internal`."""
        self.restoreGeometry(Config.internal.window_geometry)
        self.restoreState(Config.internal.window_state)

    @QtCore.Slot(QtGui.QCloseEvent)
    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if not self.sv_app.confirm_discard_changes():
            event.ignore()
            return
        self.write_settings()
        self.dock_status_log.log_text_box.remove_sink()
        self.dock_status_log.close()
        self.dock_parameters.close()

        self.sv_app.help.close()

        if hasattr(self, "console_window"):
            self.console_window.close()

        return super().closeEvent(event)

    @QtCore.Slot(str, int, str)
    def maybe_show_error_dialog(
        self,
        message: str,
        msg_log_level: LogLevel,
        record_dict: LogRecordDict,
        threshold: LogLevel = LogLevel.WARNING,
    ) -> None:
        """
        Shows a message box for every log record at or above `threshold` (warnings and errors by default).

        Connected to the status log, so `logger.warning(...)` anywhere in the application is enough to inform the
        user; the traceback, if any, goes into the box's details. With `DEBUG=1` every level pops up.
        """
        if os.environ.get("DEBUG") == "1":
            threshold = LogLevel.DEBUG

        if msg_log_level < threshold:
            return

        parent = self
        if self.dialog_meta.isVisible():
            parent = self.dialog_meta

        # Map log level to dialog icon
        if msg_log_level >= LogLevel.ERROR:
            icon = ResizableMessageBox.Icon.Critical
        elif msg_log_level >= LogLevel.WARNING:
            icon = ResizableMessageBox.Icon.Warning
        else:
            icon = ResizableMessageBox.Icon.Information

        detail_parts = [message]
        if record_dict["exception"] is not None:
            tb = "".join(traceback.format_exception(*record_dict["exception"]))
            detail_parts.append(tb)
        detail_text = "\n\n".join(detail_parts)

        dlg = ResizableMessageBox(
            icon=icon,
            title="Error",
            text=f"{record_dict['level'].name}: {record_dict['message']}",
            buttons=QtWidgets.QDialogButtonBox.StandardButton.Ok,
            default_button=QtWidgets.QDialogButtonBox.StandardButton.Ok,
            parent=parent,
            detail_text=detail_text,
        )
        dlg.exec()

    def set_active_section_label(self, label_text: str) -> None:
        """
        Writes the active section's name onto the Results page and the data table header. The toolbar shows it as
        the current entry of the section dropdown (`set_current_section`).
        """
        self.ui.label_showing_section_result.setText(label_text)
        self.ui.label_showing_data_table.setText(f"Showing: {label_text}")
