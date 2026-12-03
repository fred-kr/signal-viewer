"""
The "Parameter Inputs" dock: a command bar, the configuration dropdown and the way into the configuration editor.

`ParameterInputs` owns the widgets compiled from `generated/param_inputs_new.ui`, the user's configuration library
(`ConfigStore`) and one `ParameterDialog`, the editor. It is the only object that changes the library: it saves what
the editor returns, duplicates, deletes, imports and exports, and reloads the dropdown after each change. Button
presses become one signal per action carrying everything the action needs (`sig_run` the selected
`ProcessingConfig`, `sig_update_rate` its `RateSettings`, `sig_update_double_beats` its `DoubleBeatSettings`), which
`SVApp` forwards to the `DataController`. The widget never touches data itself.

Help texts of every input live in `signal_viewer.help_texts` and are applied at the end of `_setup_widgets`.
"""

from pathlib import Path

import attrs
from loguru import logger
from PySide6 import QtCore, QtGui, QtWidgets

from signal_viewer.generated.ui_param_inputs_new import Ui_processingInputs
from signal_viewer.help_texts import apply_help_texts
from signal_viewer.sv_config import Config
from signal_viewer.sv_data.config_store import ConfigStore
from signal_viewer.sv_data.processing_config import (
    DEFAULT_CONFIG_ID,
    ConfigReadResult,
    Issue,
    ProcessingConfig,
    describe_config,
    has_errors,
    slugify,
)
from signal_viewer.sv_data.project_file import PROJECT_SUFFIX, read_project_configurations
from signal_viewer.sv_widgets.dlg_param_inputs import ParameterDialog
from signal_viewer.type_defs import PeakDetectionRequest

IMPORT_FILE_FILTER = f"Configurations and projects (*.json *{PROJECT_SUFFIX});;All files (*)"
EXPORT_FILE_FILTER = "Configuration (*.json)"
CUSTOM_NAME_SUFFIX = " (custom)"
"""Appended to a template's name to propose a name for the configuration a changed template is saved as."""


def format_issues(issues: tuple[Issue, ...] | list[Issue]) -> str:
    """The findings of a compatibility check as one line each, errors first, for a message box."""
    order = {"error": 0, "warning": 1, "info": 2}
    return "\n".join(str(issue) for issue in sorted(issues, key=lambda issue: order[issue.severity]))


class ParameterInputs(QtWidgets.QWidget):
    """
    The widget inside `InputsDock`: Run, Update Rate, Clear Peaks, Reset Signal and Check Double Beats above the
    configuration dropdown.

    The dropdown lists the built-in templates (lock icon) and below them the user's configurations. Run applies the
    selected one as a whole. The edit button opens it in the editor; the button next to it holds the library actions
    (duplicate, delete, import, export).

    Saving from the editor follows three rules (`_save_dialog_config`): a user configuration is overwritten, an
    unchanged template is left alone, and a changed template is saved as a new configuration under a name the user is
    asked for.

    `store` is the configuration library; the default is the one in the application data directory.
    """

    # Each user action maps to exactly one signal carrying everything the action needs.
    sig_run = QtCore.Signal(object)  # ProcessingConfig
    sig_update_rate = QtCore.Signal(object)  # RateSettings
    sig_update_double_beats = QtCore.Signal(object)  # DoubleBeatSettings, or None for "no check"
    sig_reset_data = QtCore.Signal()
    sig_clear_peaks = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget | None = None, store: ConfigStore | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_processingInputs()
        self.ui.setupUi(self)

        self.store = store if store is not None else ConfigStore()
        self.store.log_load_issues()

        # A child, so it is disabled together with the dock and found by `findChildren` (help text tests).
        self.dialog = ParameterDialog(self)
        self.dialog.sig_commit_requested.connect(self._on_commit_requested)

        self._configuration_tooltip = ""
        self._setup_actions()
        self._setup_widgets()

    def _setup_actions(self) -> None:
        # The tooltips of these actions come from `help_texts.HELP_TEXTS`, keyed by attribute name.
        icon = QtGui.QIcon.fromTheme
        self.action_run = QtGui.QAction(icon("Play"), "Run", self)
        self.action_run.triggered.connect(self.run)

        self.action_update_rate = QtGui.QAction(icon("ArrowSync"), "Update Rate", self)
        self.action_update_rate.triggered.connect(self.update_rate)

        self.action_update_double_beats = QtGui.QAction(icon("HeartPulse"), "Check Double Beats", self)
        self.action_update_double_beats.triggered.connect(self.update_double_beats)

        self.action_clear_peaks = QtGui.QAction(icon("Eraser"), "Clear Peaks", self)
        self.action_clear_peaks.triggered.connect(self.clear_peaks)

        self.action_reset_data = QtGui.QAction(icon("Broom"), "Reset Signal", self)
        self.action_reset_data.triggered.connect(self.reset_data)

        self.ui.cb_processing.addActions(
            [
                self.action_run,
                self.action_update_rate,
                self.action_clear_peaks,
                self.action_reset_data,
                # Last, so the bar looks as before for everyone who does not use the check.
                self.action_update_double_beats,
            ]
        )

        self.action_duplicate_configuration = QtGui.QAction(icon("Copy"), "Duplicate", self)
        self.action_duplicate_configuration.triggered.connect(self.duplicate_configuration)

        self.action_delete_configuration = QtGui.QAction(icon("Delete"), "Delete...", self)
        self.action_delete_configuration.triggered.connect(self.delete_configuration)

        self.action_import_configuration = QtGui.QAction(icon("ArrowImport"), "Import...", self)
        self.action_import_configuration.triggered.connect(lambda: self.import_configuration())

        self.action_export_configuration = QtGui.QAction(icon("ArrowExportUp"), "Export...", self)
        self.action_export_configuration.triggered.connect(lambda: self.export_configuration())

        menu = QtWidgets.QMenu(self.ui.btn_manage_configurations)
        menu.setToolTipsVisible(True)
        menu.addActions([self.action_duplicate_configuration, self.action_delete_configuration])
        menu.addSeparator()
        menu.addActions([self.action_import_configuration, self.action_export_configuration])
        self.ui.btn_manage_configurations.setMenu(menu)

    def _setup_widgets(self) -> None:
        self.ui.btn_edit_configuration.clicked.connect(self.edit_configuration)
        self.ui.combo_configuration.currentIndexChanged.connect(self._on_configuration_changed)

        # Before the dropdown is filled: the help texts read the ranges and defaults the dialog set, and filling the
        # dropdown appends the summary of the selected configuration to the tooltip set here.
        self.refresh_help_texts()
        self._reload_configurations(select=Config.internal.last_configuration_id)

    def refresh_help_texts(self) -> None:
        """Re-applies tooltips and What's This texts. Call after a `defaultValue` property was changed."""
        apply_help_texts(self)
        self._configuration_tooltip = self.ui.combo_configuration.toolTip()
        self._refresh_configuration_tooltip()

    def set_default_search_radius(self, samples: int) -> None:
        """
        Makes `samples` the default of the local-extrema radius inputs and the merge distance and updates their
        tooltips.
        """
        self.dialog.set_default_search_radius(samples)
        self.refresh_help_texts()  # the tooltips quote the default

    # --- The dropdown ------------------------------------------------------------------------------------------------

    def _reload_configurations(self, select: str | None = None) -> None:
        """
        Fills the dropdown from the store: templates, a separator, the user's configurations.

        Selects the configuration with id `select`, else keeps the current selection, else falls back to the first
        template.
        """
        combo = self.ui.combo_configuration
        wanted = select or combo.currentData()
        tooltip_role = QtCore.Qt.ItemDataRole.ToolTipRole

        combo.blockSignals(True)
        combo.clear()
        lock = QtGui.QIcon.fromTheme("LockClosed")
        for template in self.store.templates:
            combo.addItem(lock, template.name, template.id)
            combo.setItemData(combo.count() - 1, self._describe(template), tooltip_role)
        user_configs = self.store.user_configs
        if user_configs:
            combo.insertSeparator(combo.count())
        for config in user_configs:
            combo.addItem(config.name, config.id)
            combo.setItemData(combo.count() - 1, self._describe(config), tooltip_role)

        index = combo.findData(wanted) if wanted else -1
        if index < 0:
            index = max(combo.findData(DEFAULT_CONFIG_ID), 0)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)
        self._on_configuration_changed(index)

    @staticmethod
    def _describe(config: ProcessingConfig) -> str:
        kind = "Built-in template." if config.is_template else ""
        return " ".join(part for part in (kind, config.description, describe_config(config)) if part)

    @QtCore.Slot(int)
    def _on_configuration_changed(self, index: int) -> None:
        config = self.current_config()
        if Config.internal.last_configuration_id != config.id:
            Config.internal.last_configuration_id = config.id
        self.action_delete_configuration.setEnabled(not config.is_template)
        self._refresh_configuration_tooltip()

    def _refresh_configuration_tooltip(self) -> None:
        summary = f"<p><b>Selected:</b> {self._describe(self.current_config())}</p>"
        self.ui.combo_configuration.setToolTip(self._configuration_tooltip + summary)

    def current_config(self) -> ProcessingConfig:
        """The configuration selected in the dropdown."""
        config_id = self.ui.combo_configuration.currentData()
        config = self.store.get(config_id) if isinstance(config_id, str) else None
        return config if config is not None else self.store.templates[0]

    def select_configuration(self, config_id: str) -> bool:
        """Selects the configuration with `config_id` in the dropdown. Returns whether the library holds it."""
        index = self.ui.combo_configuration.findData(config_id)
        if index < 0:
            return False
        self.ui.combo_configuration.setCurrentIndex(index)
        return True

    # --- Commands ----------------------------------------------------------------------------------------------------

    @QtCore.Slot()
    def reset_data(self) -> None:
        """Asks for the raw signal back ("Reset Signal")."""
        self.sig_reset_data.emit()

    @QtCore.Slot()
    def clear_peaks(self) -> None:
        """Asks for all peaks to be removed ("Clear Peaks")."""
        self.sig_clear_peaks.emit()

    @QtCore.Slot()
    def run(self) -> None:
        """ "Run": emits the selected configuration."""
        self.sig_run.emit(self.current_config())

    @QtCore.Slot()
    def update_rate(self) -> None:
        """ "Update Rate": emits the rate settings of the selected configuration."""
        self.sig_update_rate.emit(self.current_config().rate)

    @QtCore.Slot()
    def update_double_beats(self) -> None:
        """ "Check Double Beats": emits the double beat check of the selected configuration, `None` when it has none."""
        self.sig_update_double_beats.emit(self.current_config().double_beat_check)

    def get_peak_detection_request(self) -> PeakDetectionRequest:
        """The detection steps of the selected configuration (used by Find Peaks in Selection)."""
        return self.current_config().detection

    # --- Editing -----------------------------------------------------------------------------------------------------

    @QtCore.Slot()
    def edit_configuration(self) -> None:
        """The edit button: opens the selected configuration in the editor."""
        self.dialog.open_config(self.current_config())

    @QtCore.Slot(bool)
    def _on_commit_requested(self, run: bool) -> None:
        """OK (`run=False`) or Run (`run=True`) in the editor: save, then close the editor or run and keep it open."""
        saved = self._save_dialog_config()
        if saved is None:
            return  # nothing was saved and the editor stays open with the user's edits
        self._reload_configurations(select=saved.id)
        if run:
            # The saved state is the new baseline of the editor, so Cancel only takes back what is edited after it.
            self.dialog.set_config(saved)
            self.sig_run.emit(saved)
        else:
            self.dialog.close_committed()

    def _save_dialog_config(self) -> ProcessingConfig | None:
        """
        Stores what the editor shows and returns the stored configuration, or `None` when nothing could be stored.

        - Nothing was changed: nothing is written and the configuration the editor was opened with is returned.
        - A user configuration: overwritten under its id.
        - A template: the user is asked for a name and a new configuration with that name is created; the template
          itself never changes. Cancelling the prompt returns `None`.

        An empty or taken name is reported in a message box and returns `None`.
        """
        base = self.dialog.base_config
        if not self.dialog.is_modified():
            return base
        edited = self.dialog.get_config()
        if base.is_template:
            name = self._ask_new_name(self.store.unique_name(f"{base.name}{CUSTOM_NAME_SUFFIX}"))
            if name is None:
                return None
            # The template's description says what the template does, which no longer holds for the changed copy.
            edited = attrs.evolve(
                base.derive(name),
                description="",
                filters=edited.filters,
                standardization=edited.standardization,
                detection=edited.detection,
                rate=edited.rate,
                double_beat_check=edited.double_beat_check,
            )
        try:
            return self.store.save(edited)
        except (ValueError, OSError) as e:
            self._show_message("Save Configuration", f"The configuration was not saved.\n\n{e}")
            return None

    # --- Library actions ---------------------------------------------------------------------------------------------

    @QtCore.Slot()
    def duplicate_configuration(self) -> None:
        """Stores a copy of the selected configuration (template or not) and selects it."""
        try:
            copy = self.store.duplicate(self.current_config().id)
        except OSError as e:
            self._show_message("Duplicate Configuration", f"The copy was not saved.\n\n{e}")
            return
        self._reload_configurations(select=copy.id)

    @QtCore.Slot()
    def delete_configuration(self) -> None:
        """Deletes the selected user configuration after a confirmation. Templates cannot be deleted."""
        config = self.current_config()
        if config.is_template:
            return
        if not self._confirm(
            "Delete Configuration",
            f"Delete the configuration '{config.name}'?\n\n"
            "Sections that were processed with it keep their signal, peaks and their own record of it.",
        ):
            return
        self.store.delete(config.id)
        self._reload_configurations(select=config.based_on or DEFAULT_CONFIG_ID)

    def import_configuration(self, path: Path | str | None = None) -> list[ProcessingConfig]:
        """
        Adds the configuration in the file at `path` (asked for when `None`) to the library and selects it. From a
        project file (`.svproj`) every distinct configuration of its sections is taken.

        Each configuration goes through the compatibility check first. Errors are shown and nothing is imported. Warnings are
        shown with the question whether to import the adjusted configuration. An import never replaces an existing
        configuration: a taken name gets a counter. Returns what was imported.
        """
        if path is None:
            path = self._ask_import_path()
            if path is None:
                return []
        path = Path(path)

        imported: list[ProcessingConfig] = []
        for label, result in self._read_import_file(path):
            config = result.config
            if config is None or has_errors(result.issues):
                self._show_report(
                    "Import Configuration",
                    f"'{label}' cannot be used by this version of Signal Viewer and was not imported.",
                    result.issues,
                    ask=False,
                )
                continue
            notable = [issue for issue in result.issues if issue.severity != "info"]
            if notable and not self._show_report(
                "Import Configuration",
                f"'{label}' does not match this version of Signal Viewer exactly and was adjusted as listed below. "
                "Import the adjusted configuration?",
                result.issues,
                ask=True,
            ):
                continue
            imported.append(self.store.add_imported(config))

        if imported:
            self._reload_configurations(select=imported[-1].id)
            logger.info("Imported configuration(s): " + ", ".join(f"'{config.name}'" for config in imported))
        return imported

    def _read_import_file(self, path: Path) -> list[tuple[str, ConfigReadResult]]:
        """The configurations a file holds, each with the name to report it under."""
        if path.suffix.lower() == PROJECT_SUFFIX:
            return read_project_configurations(path)
        return [(path.name, self.store.read_file(path))]

    def export_configuration(self, path: Path | str | None = None) -> Path | None:
        """Writes the selected configuration to `path` (asked for when `None`). Returns the path written."""
        config = self.current_config()
        if path is None:
            path = self._ask_export_path(f"{slugify(config.name)}.json")
            if path is None:
                return None
        path = Path(path)
        try:
            self.store.export(config.id, path)
        except OSError as e:
            self._show_message("Export Configuration", f"The configuration was not written.\n\n{e}")
            return None
        logger.info(f"Exported configuration '{config.name}' to {path}")
        return path

    # --- Prompts -----------------------------------------------------------------------------------------------------
    # One method per kind of prompt, so the tests can answer them without a modal dialog.

    def _ask_new_name(self, proposal: str) -> str | None:
        name, accepted = QtWidgets.QInputDialog.getText(
            self.dialog,
            "Save as New Configuration",
            "Templates cannot be changed. Name of the new configuration:",
            text=proposal,
        )
        name = name.strip()
        return name if accepted and name else None

    def _ask_import_path(self) -> Path | None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Import Configuration", Config.internal.last_input_dir, IMPORT_FILE_FILTER
        )
        return Path(path) if path else None

    def _ask_export_path(self, file_name: str) -> Path | None:
        start = str(Path(Config.internal.last_output_dir) / file_name)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Configuration", start, EXPORT_FILE_FILTER)
        return Path(path) if path else None

    def _confirm(self, title: str, text: str) -> bool:
        buttons = QtWidgets.QMessageBox.StandardButton
        answer = QtWidgets.QMessageBox.question(self, title, text, buttons.Yes | buttons.Cancel, buttons.Cancel)
        return answer == buttons.Yes

    def _show_message(self, title: str, text: str) -> None:
        parent = self.dialog if self.dialog.isVisible() else self
        QtWidgets.QMessageBox.warning(parent, title, text)

    def _show_report(self, title: str, text: str, issues: tuple[Issue, ...], *, ask: bool) -> bool:
        """Shows the findings of a compatibility check. With `ask`, returns whether the user chose to go on."""
        buttons = QtWidgets.QMessageBox.StandardButton
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QtWidgets.QMessageBox.Icon.Question if ask else QtWidgets.QMessageBox.Icon.Critical)
        box.setText(text)
        box.setInformativeText(format_issues(issues))
        if ask:
            box.setStandardButtons(buttons.Yes | buttons.Cancel)
            box.setDefaultButton(buttons.Cancel)
        else:
            box.setStandardButtons(buttons.Ok)
        return box.exec() == buttons.Yes


class InputsDock(QtWidgets.QDockWidget):
    """
    Dock window holding `ParameterInputs`. Shown on the Graph page only; disabled while the active section is
    locked or is the base section (`SVApp._update_lock_dependent_states`).
    """

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__("Parameter Inputs", parent=parent)
        self.setObjectName("DockWidgetParameterInputs")
        self.setAllowedAreas(QtCore.Qt.DockWidgetArea.AllDockWidgetAreas)
        self.setWindowIcon(QtGui.QIcon.fromTheme("Options"))
        self.toggleViewAction().setIcon(QtGui.QIcon.fromTheme("Options"))
        self.toggleViewAction().setToolTip("Show or hide the Parameter Inputs dock")

        self.ui = ParameterInputs()
        self.setWidget(self.ui)
