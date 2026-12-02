"""
The configuration editor: name, filter steps, standardization, peak detection and rate settings of one configuration.

`ParameterDialog` owns the widgets compiled from `generated/dialog_param_inputs.ui`. It shows one `ProcessingConfig`
(`set_config`) and returns the edited one (`get_config`); it never stores a configuration and never touches data.
`ParameterInputs` (the dock) creates exactly one instance, opens it for the configuration selected in the dropdown and
decides what OK and Run do with the edits (`sig_commit_requested`).

Ranges and defaults of every input come from the parameter specs in `sv_data.processing_config`, which the
compatibility check of imported files uses as well. Help texts live in `signal_viewer.help_texts`;
`ParameterInputs.refresh_help_texts` applies them.
"""

import decimal
from typing import Any, cast

import attrs
from PySide6 import QtCore, QtGui, QtWidgets
from pyside_widgets import AnimatedToggleSwitch, DecimalSpinBox, EnumComboBox, ToggleSwitch

from signal_viewer.enum_defs import (
    FilterMethod,
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    RateComputationMethod,
    StandardizationMethod,
)
from signal_viewer.generated.ui_dialog_param_inputs import Ui_paramDialog
from signal_viewer.help_texts import enum_doc
from signal_viewer.sv_data.processing_config import (
    FILTER_METHOD_USES,
    FILTER_PARAMS,
    PEAK_PARAMS,
    RATE_STEP,
    RATE_WINDOW_LENGTH,
    STANDARDIZATION_WINDOW,
    TEMPLATE_PPG_ELGENDI,
    ParamSpec,
    ProcessingConfig,
    default_filter_step,
    describe_filter_step,
)
from signal_viewer.type_defs import (
    PeakDetectionAlgorithmParameters,
    PeakDetectionRequest,
    RateSettings,
    SignalFilterKwargs,
    SignalStandardizeKwargs,
)

_CHECK_TYPES = (ToggleSwitch, AnimatedToggleSwitch, QtWidgets.QCheckBox)
_SPIN_TYPES = (DecimalSpinBox, QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)

NEW_STEP_METHOD = FilterMethod.Butterworth
"""Method of a filter step created with the Add button."""


def _restore_default(w: QtWidgets.QWidget | QtCore.QObject) -> None:
    """Sets the widget back to its `defaultValue` property: an enum member, a value or a checked state."""
    default = w.property("defaultValue")
    if isinstance(w, EnumComboBox):
        if default is not None or w.get_allow_none():
            w.set_current_enum(default)
    elif default is None:
        return
    elif isinstance(w, _SPIN_TYPES):
        w.setValue(default)
    elif isinstance(w, _CHECK_TYPES):
        w.setChecked(default)


def _setup_input(widget: QtWidgets.QWidget, spec: ParamSpec) -> None:
    """
    Configures the input of one parameter from its spec and stores the default as the `defaultValue` property.

    The property is what `_restore_default` and the help texts (`help_texts.default_and_range`) read, so the value
    shown in the tooltip is always the one "Restore Defaults" sets.
    """
    if isinstance(widget, DecimalSpinBox):
        widget.setRange(cast(float, spec.minimum), cast(float, spec.maximum))
        widget.setSingleStep(spec.step)
        widget.setDecimals(spec.decimals)
        widget.setCorrectionMode(DecimalSpinBox.CorrectionMode.CorrectToNearestValue)
    elif isinstance(widget, EnumComboBox):
        widget.set_enum_class(spec.enum_class, doc_data=enum_doc)
    elif not isinstance(widget, _CHECK_TYPES):
        raise TypeError(f"No input type for parameter '{spec.name}': {type(widget).__name__}")
    widget.setProperty("defaultValue", spec.default)
    _restore_default(widget)


def _read_input(widget: QtWidgets.QWidget, spec: ParamSpec) -> Any:
    """The value of a parameter input in the type the spec names."""
    if isinstance(widget, DecimalSpinBox):
        return widget.intValue() if spec.kind == "int" else widget.floatValue()
    if isinstance(widget, EnumComboBox):
        member = widget.get_current_enum()
        return member if member is not None else spec.default
    return cast(QtWidgets.QCheckBox, widget).isChecked()


def _write_input(widget: QtWidgets.QWidget, value: Any) -> None:
    """Shows `value` in a parameter input. Spin boxes clamp and round it to their range and precision."""
    if isinstance(widget, DecimalSpinBox):
        widget.setValue(value)
    elif isinstance(widget, EnumComboBox):
        widget.set_current_enum(value)
    else:
        cast(QtWidgets.QCheckBox, widget).setChecked(bool(value))


class ParameterDialog(QtWidgets.QDialog):
    """
    The editor of one processing configuration: name and description above three tabs (Preprocessing, Peak
    detection, Rate calculation) and four buttons.

    - **Run** and **OK** emit `sig_commit_requested(True)` / `(False)`. The dialog does not close itself: the owner
      saves the configuration and then calls `set_config` (Run: stay open on the saved state) or `close_committed`
      (OK). That keeps the dialog open when saving fails or the user cancels the name prompt.
    - **Cancel** (and closing the window) discards the edits made since the last `set_config`.
    - **Restore Defaults** resets the inputs of the visible tab: the selected filter step and the standardization,
      the shown detection method, or the rate settings.

    A template is shown with a read-only name and description; its other inputs can be changed, and the owner saves
    the result as a new configuration.
    """

    sig_commit_requested = QtCore.Signal(bool)  # True: run after saving and stay open; False: save and close

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_paramDialog()
        self.ui.setupUi(self)

        ui = self.ui
        self._filter_inputs: dict[str, DecimalSpinBox] = {
            "lowcut": ui.sf_lower_cutoff,
            "highcut": ui.sf_upper_cutoff,
            "order": ui.sf_order,
            "window_size": ui.sf_window_size,
            "powerline": ui.sf_powerline,
        }
        algo = PeakDetectionAlgorithm
        self._peak_inputs: dict[tuple[PeakDetectionAlgorithm, str], QtWidgets.QWidget] = {
            (algo.PPG_Elgendi, "peakwindow"): ui.peak_ppg_elgendi_peakwindow,
            (algo.PPG_Elgendi, "beatwindow"): ui.peak_ppg_elgendi_beatwindow,
            (algo.PPG_Elgendi, "beatoffset"): ui.peak_ppg_elgendi_beatoffset,
            (algo.PPG_Elgendi, "mindelay"): ui.peak_ppg_elgendi_mindelay,
            (algo.LocalMaxima, "search_radius"): ui.peak_localmax_radius,
            (algo.LocalMinima, "search_radius"): ui.peak_localmin_radius,
            (algo.ECG_XQRS, "search_radius"): ui.peak_xqrs_radius,
            (algo.ECG_XQRS, "peak_dir"): ui.peak_xqrs_direction,
            (algo.ECG_XQRS, "min_peak_distance"): ui.peak_xqrs_min_dist,
            (algo.ECG_NeuroKit, "smoothwindow"): ui.peak_ecg_nk_smoothwindow,
            (algo.ECG_NeuroKit, "avgwindow"): ui.peak_ecg_nk_avgwindow,
            (algo.ECG_NeuroKit, "gradthreshweight"): ui.peak_ecg_nk_gradthreshweight,
            (algo.ECG_NeuroKit, "minlenweight"): ui.peak_ecg_nk_minlenweight,
            (algo.ECG_NeuroKit, "mindelay"): ui.peak_ecg_nk_mindelay,
            (algo.ECG_Gamboa_2008, "tol"): ui.peak_ecg_gamboa_tol,
            (algo.ECG_Emrich_2023, "window_seconds"): ui.peak_ecg_emrich_window_seconds,
            (algo.ECG_Emrich_2023, "window_overlap"): ui.peak_ecg_emrich_window_overlap,
            (algo.ECG_Emrich_2023, "accelerated"): ui.peak_ecg_emrich_accelerated,
            (algo.ECG_Promac, "threshold"): ui.peak_ecg_promac_threshold,
            (algo.ECG_Promac, "gaussian_sd"): ui.peak_ecg_promac_gaussian_sd,
        }
        self._peak_pages: dict[PeakDetectionAlgorithm, QtWidgets.QWidget] = {
            algo.PPG_Elgendi: ui.page_peak_ppg_elgendi,
            algo.LocalMaxima: ui.page_peak_localmax,
            algo.LocalMinima: ui.page_peak_localmin,
            algo.ECG_XQRS: ui.page_peak_xqrs,
            algo.ECG_NeuroKit: ui.page_peak_ecg_nk,
            algo.ECG_Gamboa_2008: ui.page_peak_ecg_gamboa,
            algo.ECG_Emrich_2023: ui.page_peak_ecg_emrich,
            algo.ECG_Promac: ui.page_peak_ecg_promac,
        }

        self._base: ProcessingConfig = TEMPLATE_PPG_ELGENDI
        self._opened: ProcessingConfig = TEMPLATE_PPG_ELGENDI
        self._steps: list[SignalFilterKwargs] = []
        # True while the code fills the step inputs, so that filling them is not taken for an edit of the step.
        self._loading_step = False

        self._setup_buttons()
        self._setup_widgets()
        self.set_config(TEMPLATE_PPG_ELGENDI)

    @property
    def rate_widgets(self) -> list[QtWidgets.QWidget]:
        """The rate calculation inputs."""
        return [self.ui.rate_method, self.ui.rate_handle_incomplete, self.ui.rate_every, self.ui.rate_period]

    def _setup_buttons(self) -> None:
        # The tooltips of these buttons come from `help_texts.HELP_TEXTS`, keyed by attribute name.
        button_box = self.ui.buttonBox
        # Created here because a button box in Designer holds standard buttons only, and none of them is "Run".
        self.btn_run = button_box.addButton("Run", QtWidgets.QDialogButtonBox.ButtonRole.ApplyRole)
        self.btn_run.setIcon(QtGui.QIcon.fromTheme("Play"))
        self.btn_run.setDefault(True)
        self.btn_run.clicked.connect(self._on_run_clicked)

        self.btn_restore_defaults = button_box.button(QtWidgets.QDialogButtonBox.StandardButton.RestoreDefaults)
        self.btn_restore_defaults.clicked.connect(self.restore_defaults)

    def _setup_widgets(self) -> None:
        ui = self.ui

        # Filter steps
        ui.sf_method.set_enum_class(FilterMethod, doc_data=enum_doc)
        ui.sf_method.setProperty("defaultValue", NEW_STEP_METHOD)
        for name, widget in self._filter_inputs.items():
            _setup_input(widget, FILTER_PARAMS[name])
            widget.valueChanged.connect(self._on_step_edited)
        ui.sf_method.currentIndexChanged.connect(self._on_step_edited)
        ui.sf_steps.currentRowChanged.connect(self._on_step_selected)
        ui.sf_add_step.clicked.connect(self.add_step)
        ui.sf_remove_step.clicked.connect(self.remove_step)
        ui.sf_move_up.clicked.connect(lambda: self.move_step(-1))
        ui.sf_move_down.clicked.connect(lambda: self.move_step(1))

        # Standardization
        ui.std_method.setAllowNone(True)
        ui.std_method.set_enum_class(StandardizationMethod, doc_data=enum_doc)
        ui.std_method.currentIndexChanged.connect(self._on_std_method_changed)
        ui.std_rolling_window.setChecked(False)
        ui.std_rolling_window.setProperty("defaultValue", False)
        ui.std_rolling_window.toggled.connect(self._on_rolling_window_toggled)
        _setup_input(ui.std_window_size, STANDARDIZATION_WINDOW)

        # Peak detection. The radius defaults of the local-extrema methods are replaced with half the sampling rate
        # once a file is loaded (`set_default_search_radius`).
        ui.peak_method.set_enum_class(PeakDetectionAlgorithm, doc_data=enum_doc)
        ui.peak_method.currentIndexChanged.connect(self._on_peak_method_changed)
        for method, specs in PEAK_PARAMS.items():
            for spec in specs:
                _setup_input(self._peak_inputs[method, spec.name], spec)

        # Rate calculation
        ui.rate_method.set_enum_class(RateComputationMethod, doc_data=enum_doc)
        ui.rate_method.setProperty("defaultValue", RateSettings().method)
        ui.rate_method.currentIndexChanged.connect(self._on_rate_method_changed)
        ui.rate_handle_incomplete.set_enum_class(IncompleteWindowMethod, doc_data=enum_doc)
        ui.rate_handle_incomplete.setProperty("defaultValue", RateSettings().incomplete_windows)
        _setup_input(ui.rate_period, RATE_WINDOW_LENGTH)
        _setup_input(ui.rate_every, RATE_STEP)

    # --- Showing and reading a configuration -------------------------------------------------------------------------

    def open_config(self, config: ProcessingConfig, tab: QtWidgets.QWidget | None = None) -> None:
        """Shows `config` and opens the dialog (window-modal), optionally on `tab` (one of the `ui.tab_*` pages)."""
        self.set_config(config)
        if tab is not None:
            self.ui.tab_widget_params.setCurrentWidget(tab)
        self.open()

    def set_config(self, config: ProcessingConfig) -> None:
        """
        Fills every input from `config` and makes it the state that `is_modified` compares against.

        Inputs of detection methods other than the one `config` uses go back to their defaults. Values outside an
        input's range or precision are clamped and rounded by the spin box.
        """
        ui = self.ui
        self._base = config
        self.setWindowTitle(f"Configuration: {config.name}")

        template = config.is_template
        ui.config_name.setText(config.name)
        ui.config_name.setReadOnly(template)
        ui.config_description.setText(config.description)
        ui.config_description.setReadOnly(template)
        ui.config_template_note.setVisible(template)

        previous_row = ui.sf_steps.currentRow()
        self._steps = [cast(SignalFilterKwargs, dict(step)) for step in config.filters]
        self._refresh_step_list(previous_row if 0 <= previous_row < len(self._steps) else 0)

        self._write_standardization(config.standardization)

        for widget in self._peak_inputs.values():
            _restore_default(widget)
        method = config.detection.method
        ui.peak_method.set_current_enum(method)
        params = cast(dict[str, Any], config.detection.params or {})
        for spec in PEAK_PARAMS[method]:
            if spec.name in params:
                _write_input(self._peak_inputs[method, spec.name], params[spec.name])
        self._on_peak_method_changed(ui.peak_method.currentIndex())

        ui.rate_method.set_current_enum(config.rate.method)
        ui.rate_handle_incomplete.set_current_enum(config.rate.incomplete_windows)
        ui.rate_period.setValue(config.rate.window_length)
        ui.rate_every.setValue(config.rate.step)
        self._on_rate_method_changed(ui.rate_method.currentIndex())

        # What the inputs show, which differs from `config` where a spin box clamped or rounded a value.
        self._opened = self.get_config()

    def get_config(self) -> ProcessingConfig:
        """The configuration given to `set_config` with every field replaced by what the inputs show."""
        return attrs.evolve(
            self._base,
            name=self.ui.config_name.text().strip(),
            description=self.ui.config_description.text().strip(),
            filters=tuple(self._steps),
            standardization=self.get_standardization(),
            detection=self.get_peak_detection_request(),
            rate=self.get_rate_settings(),
        )

    @property
    def base_config(self) -> ProcessingConfig:
        """The configuration the dialog was last filled from."""
        return self._base

    def is_modified(self) -> bool:
        """Whether an input was changed since the last `set_config`."""
        return self.get_config() != self._opened

    # --- Committing and reverting ------------------------------------------------------------------------------------

    @QtCore.Slot()
    def _on_run_clicked(self) -> None:
        self.sig_commit_requested.emit(True)

    @QtCore.Slot()
    def accept(self) -> None:
        """OK: asks the owner to save. The owner closes the dialog with `close_committed` when that worked."""
        self.sig_commit_requested.emit(False)

    def close_committed(self) -> None:
        """Closes the dialog after the owner handled OK."""
        super().accept()

    @QtCore.Slot()
    def restore_defaults(self) -> None:
        """
        "Restore Defaults": resets the inputs of the visible tab. Does not touch the signal or the peaks.

        Preprocessing: the selected filter step gets the defaults of its method and the standardization is switched
        off; the list of steps stays. Peak detection: the inputs of the shown method. Rate calculation: all inputs.
        """
        current = self.ui.tab_widget_params.currentWidget()
        if current is self.ui.tab_processing:
            row = self.ui.sf_steps.currentRow()
            if 0 <= row < len(self._steps):
                method = FilterMethod(self._steps[row].get("method", NEW_STEP_METHOD))
                self._steps[row] = default_filter_step(method)
                self._refresh_step_list(row)
            self._write_standardization(None)
        elif current is self.ui.tab_peak:
            peak_method = self.ui.peak_method.get_current_enum()
            if peak_method is not None:
                for spec in PEAK_PARAMS[peak_method]:
                    _restore_default(self._peak_inputs[peak_method, spec.name])
        else:
            for widget in self.rate_widgets:
                _restore_default(widget)

    def set_default_search_radius(self, samples: int) -> None:
        """
        Makes `samples` the value and the default of both local-extrema radius inputs.

        The tooltips quote the default, so the caller re-applies the help texts afterwards
        (`ParameterInputs.set_default_search_radius` does).
        """
        for spin in (self.ui.peak_localmax_radius, self.ui.peak_localmin_radius):
            spin.setProperty("defaultValue", samples)
            spin.setValue(samples)

    # --- Filter steps ------------------------------------------------------------------------------------------------

    def _refresh_step_list(self, select_row: int) -> None:
        """Rebuilds the list from `_steps` and selects `select_row` (clamped; nothing when there are no steps)."""
        steps = self.ui.sf_steps
        steps.blockSignals(True)
        steps.clear()
        for number, step in enumerate(self._steps, start=1):
            steps.addItem(f"{number}. {describe_filter_step(step)}")
        row = min(max(select_row, 0), len(self._steps) - 1)
        steps.setCurrentRow(row)
        steps.blockSignals(False)
        self._on_step_selected(row)

    @QtCore.Slot(int)
    def _on_step_selected(self, row: int) -> None:
        selected = 0 <= row < len(self._steps)
        ui = self.ui
        ui.sf_groupBox.setEnabled(selected)
        ui.sf_remove_step.setEnabled(selected)
        ui.sf_move_up.setEnabled(selected and row > 0)
        ui.sf_move_down.setEnabled(selected and row < len(self._steps) - 1)
        if selected:
            self._show_step(self._steps[row])

    def _show_step(self, step: SignalFilterKwargs) -> None:
        """
        Fills the step inputs from `step` and enables the ones its method uses, mirroring `neurokit2.signal_filter`.

        A missing cutoff (`None`) is shown as 0 and the `"default"` window as the spin box minimum; `_read_step`
        translates both back.
        """
        method = FilterMethod(step.get("method", NEW_STEP_METHOD))
        uses = FILTER_METHOD_USES[method]
        values = cast(dict[str, Any], step)
        self._loading_step = True
        try:
            self.ui.sf_method.set_current_enum(method)
            for name, widget in self._filter_inputs.items():
                widget.setEnabled(name in uses)
                value = values.get(name, FILTER_PARAMS[name].default) if name in uses else FILTER_PARAMS[name].default
                if value is None:
                    value = 0
                elif value == "default":
                    value = widget.minimum()
                widget.setValue(value)
        finally:
            self._loading_step = False

    def _read_step(self) -> SignalFilterKwargs:
        """The step inputs as a filter step holding only the parameters the selected method uses."""
        method = self.ui.sf_method.get_current_enum() or NEW_STEP_METHOD
        step: dict[str, Any] = {"method": method}
        for name, widget in self._filter_inputs.items():
            if name not in FILTER_METHOD_USES[method]:
                continue
            if name in ("lowcut", "highcut"):
                cutoff = widget.floatValue()
                step[name] = cutoff if cutoff > 0 else None
            elif name == "window_size":
                step[name] = "default" if widget.value() == widget.minimum() else widget.intValue()
            else:
                step[name] = _read_input(widget, FILTER_PARAMS[name])
        return cast(SignalFilterKwargs, step)

    @QtCore.Slot()
    @QtCore.Slot(int)
    @QtCore.Slot(decimal.Decimal)
    def _on_step_edited(self, _value: object = None) -> None:
        """An input of the selected step changed: store the step and update its line in the list."""
        if self._loading_step:
            return
        row = self.ui.sf_steps.currentRow()
        if not 0 <= row < len(self._steps):
            return
        step = self._read_step()
        self._steps[row] = step
        uses = FILTER_METHOD_USES[FilterMethod(step["method"])]
        for name, widget in self._filter_inputs.items():
            widget.setEnabled(name in uses)
        item = self.ui.sf_steps.item(row)
        if item is not None:
            item.setText(f"{row + 1}. {describe_filter_step(step)}")

    @QtCore.Slot()
    def add_step(self) -> None:
        """Appends a Butterworth step with default parameters after the selected step and selects it."""
        row = self.ui.sf_steps.currentRow()
        insert_at = row + 1 if 0 <= row < len(self._steps) else len(self._steps)
        self._steps.insert(insert_at, default_filter_step(NEW_STEP_METHOD))
        self._refresh_step_list(insert_at)

    @QtCore.Slot()
    def remove_step(self) -> None:
        """Removes the selected step."""
        row = self.ui.sf_steps.currentRow()
        if not 0 <= row < len(self._steps):
            return
        del self._steps[row]
        self._refresh_step_list(row)

    def move_step(self, offset: int) -> None:
        """Moves the selected step up (`offset=-1`) or down (`offset=1`). Steps are applied from top to bottom."""
        row = self.ui.sf_steps.currentRow()
        target = row + offset
        if not (0 <= row < len(self._steps) and 0 <= target < len(self._steps)):
            return
        self._steps[row], self._steps[target] = self._steps[target], self._steps[row]
        self._refresh_step_list(target)

    def get_filter_steps(self) -> tuple[SignalFilterKwargs, ...]:
        """The filter steps in the order they are applied."""
        return tuple(self._steps)

    # --- Standardization ---------------------------------------------------------------------------------------------

    def _write_standardization(self, standardization: SignalStandardizeKwargs | None) -> None:
        ui = self.ui
        if standardization is None:
            ui.std_method.set_current_enum(None)
            self._on_std_method_changed(ui.std_method.currentIndex())
            return
        method = standardization.get("method") or (
            StandardizationMethod.ZScoreRobust if standardization.get("robust") else StandardizationMethod.ZScore
        )
        window = standardization.get("window_size")
        ui.std_method.set_current_enum(StandardizationMethod(method))
        self._on_std_method_changed(ui.std_method.currentIndex())
        ui.std_rolling_window.setChecked(window is not None and method == StandardizationMethod.ZScore)
        if window is not None and method == StandardizationMethod.ZScore:
            ui.std_window_size.setValue(window)
        else:
            _restore_default(ui.std_window_size)

    def get_standardization(self) -> SignalStandardizeKwargs | None:
        """The standardization inputs as keyword arguments for `Section.standardize_signal`, `None` when off."""
        method = self.ui.std_method.get_current_enum()
        if method is None:
            return None
        rolling = self.ui.std_rolling_window.isChecked() and method == StandardizationMethod.ZScore
        return {
            "method": method,
            "robust": method == StandardizationMethod.ZScoreRobust,
            "window_size": self.ui.std_window_size.intValue() if rolling else None,
        }

    @QtCore.Slot(bool)
    def _on_rolling_window_toggled(self, checked: bool) -> None:
        self.ui.std_window_size.setEnabled(checked)

    @QtCore.Slot(int)
    def _on_std_method_changed(self, index: int) -> None:
        ui = self.ui
        std_method = ui.std_method.get_current_enum()
        if std_method is None:
            for widget in (ui.std_rolling_window, ui.std_window_size):
                widget.setEnabled(False)
                _restore_default(widget)
        elif std_method == StandardizationMethod.ZScore:
            ui.std_rolling_window.setEnabled(True)
            ui.std_window_size.setEnabled(ui.std_rolling_window.isChecked())
        else:
            # Windowed MAD scaling is not supported (`signal_processing.standardize_signal`).
            ui.std_rolling_window.setChecked(False)
            ui.std_rolling_window.setEnabled(False)
            ui.std_window_size.setEnabled(False)

    # --- Peak detection ----------------------------------------------------------------------------------------------

    @QtCore.Slot(int)
    def _on_peak_method_changed(self, index: int) -> None:
        """Shows the parameter page of the selected method; methods without parameters share a placeholder page."""
        method = self.ui.peak_method.get_current_enum()
        page = self._peak_pages.get(method, self.ui.page_peak_no_params) if method is not None else None
        self.ui.stacked_widget_peak.setCurrentWidget(page or self.ui.page_peak_no_params)

    def get_peak_detection_request(self) -> PeakDetectionRequest:
        """The selected detection method with the values of its parameter inputs."""
        method = self.ui.peak_method.get_current_enum() or self._base.detection.method
        return PeakDetectionRequest(method=method, params=self.get_peak_detection_params(method))

    def get_peak_detection_params(self, method: PeakDetectionAlgorithm) -> PeakDetectionAlgorithmParameters | None:
        """
        The parameter inputs of `method` as the typed dictionary `peak_detection.find_peaks` expects.

        `None` for methods without adjustable parameters.
        """
        specs = PEAK_PARAMS[method]
        if not specs:
            return None
        params = {spec.name: _read_input(self._peak_inputs[method, spec.name], spec) for spec in specs}
        return cast(PeakDetectionAlgorithmParameters, params)

    # --- Rate --------------------------------------------------------------------------------------------------------

    @QtCore.Slot(int)
    def _on_rate_method_changed(self, index: int) -> None:
        """The window inputs apply to the rolling-window method only."""
        rolling = self.ui.rate_method.get_current_enum() != RateComputationMethod.Instantaneous
        for widget in (self.ui.rate_handle_incomplete, self.ui.rate_every, self.ui.rate_period):
            widget.setEnabled(rolling)

    def get_rate_settings(self) -> RateSettings:
        """The rate tab inputs."""
        defaults = RateSettings()
        return RateSettings(
            method=self.ui.rate_method.get_current_enum() or defaults.method,
            window_length=self.ui.rate_period.intValue(),
            step=self.ui.rate_every.intValue(),
            incomplete_windows=self.ui.rate_handle_incomplete.get_current_enum() or defaults.incomplete_windows,
        )

