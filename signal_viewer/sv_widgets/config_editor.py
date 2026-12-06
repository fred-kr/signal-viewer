"""
The configuration editor: filter steps, standardization, detection steps, double beat check, rate settings, name and
description of one configuration.

`ConfigEditor` owns the widgets compiled from `generated/config_editor.ui`. It shows one `ProcessingConfig`
(`set_config`) and returns the edited one (`get_config`); it never stores a configuration and never touches data.
`ParameterInputs` (the dock) embeds exactly one instance below its configuration dropdown, shows the selected
configuration in it and decides what happens with the edits: Run applies them, Save stores them. `sig_edited` tells
the dock that an input changed.

Ranges and defaults of every input come from the parameter specs in `sv_data.processing_config`, which the
compatibility check of imported files uses as well. Help texts live in `signal_viewer.help_texts`;
`ParameterInputs.refresh_help_texts` applies them.
"""

import decimal
from collections.abc import Mapping
from typing import Any, cast

import attrs
from PySide6 import QtCore, QtWidgets
from pyside_widgets import AnimatedToggleSwitch, DecimalSpinBox, EnumComboBox, ToggleSwitch

from signal_viewer.enum_defs import (
    FilterMethod,
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    PeakRefinementMethod,
    PeakThresholdMethod,
    RateComputationMethod,
    RiseThresholdMethod,
    StandardizationMethod,
)
from signal_viewer.generated.ui_config_editor import Ui_configEditor
from signal_viewer.help_texts import enum_tooltip
from signal_viewer.sv_data.processing_config import (
    DOUBLE_BEAT_PARAMS,
    FILTER_METHOD_USES,
    FILTER_PARAMS,
    LOCAL_EXTREMA_DETECTORS,
    PEAK_PARAMS,
    RATE_STEP,
    RATE_WINDOW_LENGTH,
    REFINEMENT_PARAMS,
    RISE_START_VALUES,
    STANDARDIZATION_WINDOW,
    TEMPLATE_PPG_ELGENDI,
    THRESHOLD_START_VALUES,
    ParamSpec,
    ProcessingConfig,
    default_filter_step,
    describe_filter_step,
    describe_peak_step,
    direction_of,
    merge_step_for,
    peak_step_specs,
    peak_step_uses,
)
from signal_viewer.type_defs import (
    DoubleBeatSettings,
    PeakDetectionRequest,
    PeakStep,
    PeakStepMethod,
    RateSettings,
    SignalFilterKwargs,
    SignalStandardizeKwargs,
)

_CHECK_TYPES = (ToggleSwitch, AnimatedToggleSwitch, QtWidgets.QCheckBox)
_SPIN_TYPES = (DecimalSpinBox, QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)

NEW_STEP_METHOD = FilterMethod.Butterworth
"""Method of a filter step created with the Add button."""

NEW_PEAK_STEP_METHOD = PeakRefinementMethod.AmplitudeThreshold
"""Method of a detection step created with the Add button. Always a refinement: the detector is the first step."""

_THRESHOLD_VALUE_SUFFIX = {
    PeakThresholdMethod.PercentOfRange: " %",
    PeakThresholdMethod.PercentOfTypicalPeak: " %",
    PeakThresholdMethod.PercentOfMedianProminence: " %",
    PeakThresholdMethod.MedianPlusMAD: " × MAD",
}
_RISE_VALUE_SUFFIX = {RiseThresholdMethod.PercentOfTypicalRise: " %"}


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
    shown in the tooltip is always the one Reset and "Restore defaults" set.
    """
    if isinstance(widget, DecimalSpinBox):
        widget.setRange(cast(float, spec.minimum), cast(float, spec.maximum))
        widget.setSingleStep(spec.step)
        widget.setDecimals(spec.decimals)
        widget.setCorrectionMode(DecimalSpinBox.CorrectionMode.CorrectToNearestValue)
    elif isinstance(widget, EnumComboBox):
        widget.set_enum_class(spec.enum_class, doc_data=enum_tooltip)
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


class ConfigEditor(QtWidgets.QWidget):
    """
    The editor of one processing configuration, as four tabs: Steps, Double beats, Rate and Info.

    The Steps tab shows the filter step list and, further down, the detection step list. Each list runs from top to
    bottom and has its buttons under it. Below the buttons a collapsible group (`pyside_widgets.CollapsibleWidget`)
    holds the inputs of the selected step: "Preprocessing" for the filter steps, "Peak detection" for the detection
    steps. The "Standardization" group is the last part of the Preprocessing group and hides together with it. The
    first detection step is the peak detector and stays in place; the steps below it are refinements, which can be
    added, removed and reordered. Info holds the name and the description.

    Collapsing a group hides its inputs and nothing else: the lists and their buttons stay, the inputs keep their
    values, `get_config` returns the same configuration and `sig_edited` is not emitted. Every group starts
    expanded; the editor does not store which ones were collapsed.

    The editor has no buttons of its own for running or saving. It emits `sig_edited` whenever an input changes;
    the owner reads the edited state with `get_config`, asks `is_modified` whether it differs from the last
    `set_config`, and calls `set_config` again to take the edits back or to make a saved state the new baseline.

    Each step list has a Reset button that gives the selected step the defaults of its method
    (`reset_filter_step`, `reset_peak_step`); the Double beats and Rate tabs each have a Restore defaults button
    (`restore_double_beat_defaults`, `restore_rate_defaults`).

    A template is shown with a read-only name and description; its other inputs can be changed, and the owner saves
    the result as a new configuration.
    """

    sig_edited = QtCore.Signal()  # an input was changed by the user or by one of the editor's own buttons

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_configEditor()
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
        refine = PeakRefinementMethod
        self._peak_inputs: dict[tuple[PeakStepMethod, str], QtWidgets.QWidget] = {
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
            (refine.AmplitudeThreshold, "direction"): ui.peak_threshold_direction,
            (refine.AmplitudeThreshold, "method"): ui.peak_threshold_method,
            (refine.AmplitudeThreshold, "value"): ui.peak_threshold_value,
            (refine.AmplitudeThreshold, "fixed_minimum"): ui.peak_threshold_fixed_minimum,
            (refine.AmplitudeThreshold, "reference_window"): ui.peak_threshold_reference_window,
            (refine.AmplitudeThreshold, "prominence_window"): ui.peak_threshold_prominence_window,
            (refine.SlopeGate, "direction"): ui.peak_slope_direction,
            (refine.SlopeGate, "max_rise_time"): ui.peak_slope_max_rise_time,
            (refine.SlopeGate, "rise_method"): ui.peak_slope_rise_method,
            (refine.SlopeGate, "rise_value"): ui.peak_slope_rise_value,
            (refine.SlopeGate, "rise_fixed"): ui.peak_slope_rise_fixed,
            (refine.SlopeGate, "rise_window"): ui.peak_slope_rise_window,
            (refine.SlopeGate, "min_slope"): ui.peak_slope_min_slope,
            (refine.SlopeGate, "pair_distance"): ui.peak_slope_pair_distance,
            (refine.SlopeGate, "pair_ratio"): ui.peak_slope_pair_ratio,
            (refine.MergeClosePeaks, "min_distance"): ui.peak_merge_min_distance,
        }
        self._peak_pages: dict[PeakStepMethod, QtWidgets.QWidget] = {
            algo.PPG_Elgendi: ui.page_peak_ppg_elgendi,
            algo.LocalMaxima: ui.page_peak_localmax,
            algo.LocalMinima: ui.page_peak_localmin,
            algo.ECG_XQRS: ui.page_peak_xqrs,
            algo.ECG_NeuroKit: ui.page_peak_ecg_nk,
            algo.ECG_Gamboa_2008: ui.page_peak_ecg_gamboa,
            algo.ECG_Emrich_2023: ui.page_peak_ecg_emrich,
            algo.ECG_Promac: ui.page_peak_ecg_promac,
            refine.AmplitudeThreshold: ui.page_peak_threshold,
            refine.SlopeGate: ui.page_peak_slope,
            refine.MergeClosePeaks: ui.page_peak_merge,
        }

        self._double_beat_inputs: dict[str, DecimalSpinBox] = {
            "window_length": ui.db_window_length,
            "height_difference": ui.db_height_difference,
            "spacing_difference": ui.db_spacing_difference,
            "irregularity": ui.db_irregularity,
            "rate_factor": ui.db_rate_factor,
            "neighbourhood": ui.db_neighbourhood,
        }

        self._base: ProcessingConfig = TEMPLATE_PPG_ELGENDI
        self._opened: ProcessingConfig = TEMPLATE_PPG_ELGENDI
        self._steps: list[SignalFilterKwargs] = []
        self._peak_steps: list[PeakStep] = list(TEMPLATE_PPG_ELGENDI.detection.steps)
        # True while the code fills the step inputs, so that filling them is not taken for an edit of the step.
        self._loading_step = False
        self._loading_peak_step = False
        # True while `set_config` fills the inputs, so that showing a configuration is not reported as an edit.
        self._loading_config = False

        self._setup_widgets()
        self.set_config(TEMPLATE_PPG_ELGENDI)

    @property
    def rate_widgets(self) -> list[QtWidgets.QWidget]:
        """The rate calculation inputs."""
        return [self.ui.rate_method, self.ui.rate_handle_incomplete, self.ui.rate_every, self.ui.rate_period]

    def _setup_widgets(self) -> None:
        ui = self.ui

        # Filter steps
        ui.sf_method.set_enum_class(FilterMethod, doc_data=enum_tooltip)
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
        ui.sf_reset_step.clicked.connect(self.reset_filter_step)

        # Standardization
        ui.std_method.setAllowNone(True)
        ui.std_method.set_enum_class(StandardizationMethod, doc_data=enum_tooltip)
        ui.std_method.currentIndexChanged.connect(self._on_std_method_changed)
        ui.std_rolling_window.setChecked(False)
        ui.std_rolling_window.setProperty("defaultValue", False)
        ui.std_rolling_window.toggled.connect(self._on_rolling_window_toggled)
        _setup_input(ui.std_window_size, STANDARDIZATION_WINDOW)
        ui.std_method.currentIndexChanged.connect(self._notify_edited)
        ui.std_rolling_window.toggled.connect(self._notify_edited)
        ui.std_window_size.valueChanged.connect(self._notify_edited)

        # Detection steps. The radius defaults of the local-extrema detectors and the distance default of the merge
        # step are replaced with half the sampling rate once a file is loaded (`set_default_search_radius`).
        ui.peak_method.set_enum_class(PeakDetectionAlgorithm, doc_data=enum_tooltip)
        ui.peak_method.currentIndexChanged.connect(self._on_peak_method_changed)
        for method, specs in (*PEAK_PARAMS.items(), *REFINEMENT_PARAMS.items()):
            for spec in specs:
                widget = self._peak_inputs[method, spec.name]
                _setup_input(widget, spec)
                if isinstance(widget, DecimalSpinBox):
                    widget.valueChanged.connect(self._on_peak_step_edited)
                elif isinstance(widget, EnumComboBox):
                    widget.currentIndexChanged.connect(self._on_peak_step_edited)
                else:
                    cast(QtWidgets.QCheckBox, widget).toggled.connect(self._on_peak_step_edited)
        ui.peak_steps.currentRowChanged.connect(self._on_peak_step_selected)
        ui.peak_add_step.clicked.connect(self.add_peak_step)
        ui.peak_remove_step.clicked.connect(self.remove_peak_step)
        ui.peak_move_up.clicked.connect(lambda: self.move_peak_step(-1))
        ui.peak_move_down.clicked.connect(lambda: self.move_peak_step(1))
        ui.peak_reset_step.clicked.connect(self.reset_peak_step)

        # Double beat check: off unless the configuration has the block.
        ui.db_enabled.setChecked(False)
        ui.db_enabled.setProperty("defaultValue", False)
        ui.db_enabled.toggled.connect(ui.db_group.setEnabled)
        ui.db_group.setEnabled(False)
        for spec in DOUBLE_BEAT_PARAMS:
            _setup_input(self._double_beat_inputs[spec.name], spec)
            self._double_beat_inputs[spec.name].valueChanged.connect(self._notify_edited)
        ui.db_enabled.toggled.connect(self._notify_edited)
        ui.db_restore_defaults.clicked.connect(self.restore_double_beat_defaults)

        # Rate calculation
        ui.rate_method.set_enum_class(RateComputationMethod, doc_data=enum_tooltip)
        ui.rate_method.setProperty("defaultValue", RateSettings().method)
        ui.rate_method.currentIndexChanged.connect(self._on_rate_method_changed)
        ui.rate_handle_incomplete.set_enum_class(IncompleteWindowMethod, doc_data=enum_tooltip)
        ui.rate_handle_incomplete.setProperty("defaultValue", RateSettings().incomplete_windows)
        _setup_input(ui.rate_period, RATE_WINDOW_LENGTH)
        _setup_input(ui.rate_every, RATE_STEP)
        ui.rate_method.currentIndexChanged.connect(self._notify_edited)
        ui.rate_handle_incomplete.currentIndexChanged.connect(self._notify_edited)
        ui.rate_period.valueChanged.connect(self._notify_edited)
        ui.rate_every.valueChanged.connect(self._notify_edited)
        ui.rate_restore_defaults.clicked.connect(self.restore_rate_defaults)

        # Name and description
        ui.config_name.textChanged.connect(self._notify_edited)
        ui.config_description.textChanged.connect(self._notify_edited)

    def _notify_edited(self, *_args: object) -> None:
        """Emits `sig_edited`, unless the inputs are being filled by `set_config`."""
        if not self._loading_config:
            self.sig_edited.emit()

    # --- Showing and reading a configuration -------------------------------------------------------------------------

    def set_config(self, config: ProcessingConfig) -> None:
        """
        Fills every input from `config` and makes it the state that `is_modified` compares against. Does not emit
        `sig_edited`.

        Values outside an input's range or precision are clamped and rounded by the spin box when the step they
        belong to is selected.
        """
        self._loading_config = True
        try:
            self._fill_inputs(config)
        finally:
            self._loading_config = False
        # What the inputs show, which differs from `config` where a spin box clamped or rounded a value.
        self._opened = self.get_config()

    def load_draft(self, base: ProcessingConfig, draft: ProcessingConfig) -> None:
        """
        Shows `draft`, an edited state of `base` that `get_config` returned earlier, and keeps `base` as the state
        `is_modified` compares against. Does not emit `sig_edited`.
        """
        self.set_config(base)
        opened = self._opened
        self.set_config(draft)
        self._base, self._opened = base, opened

    def _fill_inputs(self, config: ProcessingConfig) -> None:
        ui = self.ui
        self._base = config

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

        previous_peak_row = ui.peak_steps.currentRow()
        self._peak_steps = [self._normalized_peak_step(step) for step in config.detection.steps]
        self._refresh_peak_step_list(previous_peak_row if 0 <= previous_peak_row < len(self._peak_steps) else 0)

        # A configuration without the check shows the defaults, which is what switching the check on starts with.
        check = config.double_beat_check
        ui.db_enabled.setChecked(check is not None)
        shown = check or DoubleBeatSettings()
        for spec in DOUBLE_BEAT_PARAMS:
            self._double_beat_inputs[spec.name].setValue(getattr(shown, spec.name))

        ui.rate_method.set_current_enum(config.rate.method)
        ui.rate_handle_incomplete.set_current_enum(config.rate.incomplete_windows)
        ui.rate_period.setValue(config.rate.window_length)
        ui.rate_every.setValue(config.rate.step)
        self._on_rate_method_changed(ui.rate_method.currentIndex())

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
            double_beat_check=self.get_double_beat_settings(),
        )

    @property
    def base_config(self) -> ProcessingConfig:
        """The configuration the editor was last filled from (`set_config`), or the `base` of `load_draft`."""
        return self._base

    def is_modified(self) -> bool:
        """Whether an input was changed since the last `set_config`."""
        return self.get_config() != self._opened

    def is_recipe_modified(self) -> bool:
        """
        Whether a step or a setting was changed since the last `set_config`. A changed name or description does not
        count: it changes what the configuration is called, not what it does.
        """
        return not self.get_config().same_recipe(self._opened)

    # --- Resetting to defaults ---------------------------------------------------------------------------------------
    # None of these touches the signal or the peaks, and nothing is stored until the owner saves.

    @QtCore.Slot()
    def reset_filter_step(self) -> None:
        """The Reset button of the filter steps: the selected step gets the defaults of its method. The list stays."""
        row = self.ui.sf_steps.currentRow()
        if not 0 <= row < len(self._steps):
            return
        method = FilterMethod(self._steps[row].get("method", NEW_STEP_METHOD))
        self._steps[row] = default_filter_step(method)
        self._refresh_step_list(row)
        self._notify_edited()

    @QtCore.Slot()
    def reset_peak_step(self) -> None:
        """
        The Reset button of the detection steps: the selected step gets the defaults of its method. The list stays.
        """
        row = self.ui.peak_steps.currentRow()
        if not 0 <= row < len(self._peak_steps):
            return
        self._peak_steps[row] = self._default_peak_step(self._peak_steps[row].method)
        self._refresh_peak_step_list(row)
        self._notify_edited()

    @QtCore.Slot()
    def restore_double_beat_defaults(self) -> None:
        """
        "Restore defaults" of the Double beats tab: the window lengths and thresholds. Whether the check is on stays.
        """
        for widget in self._double_beat_inputs.values():
            _restore_default(widget)

    @QtCore.Slot()
    def restore_rate_defaults(self) -> None:
        """ "Restore defaults" of the Rate tab: all four inputs."""
        for widget in self.rate_widgets:
            _restore_default(widget)

    def set_default_search_radius(self, samples: int) -> None:
        """
        Makes `samples` the default of both local-extrema radius inputs and of the merge distance: the value a new
        step of these methods starts with and Reset sets. The steps of the shown configuration keep their values.

        The tooltips quote the default, so the caller re-applies the help texts afterwards
        (`ParameterInputs.set_default_search_radius` does).
        """
        for spin in (self.ui.peak_localmax_radius, self.ui.peak_localmin_radius, self.ui.peak_merge_min_distance):
            spin.setProperty("defaultValue", samples)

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

    def _show_filter_inputs(self, uses: frozenset[str]) -> None:
        """
        Enables and shows the filter inputs named in `uses` and disables and hides the others. Hiding keeps the
        form short; the enabled state is what tells an input apart that the method does not read.
        """
        for name, widget in self._filter_inputs.items():
            widget.setEnabled(name in uses)
            self.ui.formLayout_2.setRowVisible(widget, name in uses)

    def _show_step(self, step: SignalFilterKwargs) -> None:
        """
        Fills the step inputs from `step` and shows the ones its method uses, mirroring `neurokit2.signal_filter`.

        A missing cutoff (`None`) is shown as 0 and the `"default"` window as the spin box minimum; `_read_step`
        translates both back.
        """
        method = FilterMethod(step.get("method", NEW_STEP_METHOD))
        uses = FILTER_METHOD_USES[method]
        values = cast(dict[str, Any], step)
        self._loading_step = True
        try:
            self.ui.sf_method.set_current_enum(method)
            self._show_filter_inputs(uses)
            for name, widget in self._filter_inputs.items():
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
        self._show_filter_inputs(FILTER_METHOD_USES[FilterMethod(step["method"])])
        item = self.ui.sf_steps.item(row)
        if item is not None:
            item.setText(f"{row + 1}. {describe_filter_step(step)}")
        self._notify_edited()

    @QtCore.Slot()
    def add_step(self) -> None:
        """Appends a Butterworth step with default parameters after the selected step and selects it."""
        row = self.ui.sf_steps.currentRow()
        insert_at = row + 1 if 0 <= row < len(self._steps) else len(self._steps)
        self._steps.insert(insert_at, default_filter_step(NEW_STEP_METHOD))
        self._refresh_step_list(insert_at)
        self._notify_edited()

    @QtCore.Slot()
    def remove_step(self) -> None:
        """Removes the selected step."""
        row = self.ui.sf_steps.currentRow()
        if not 0 <= row < len(self._steps):
            return
        del self._steps[row]
        self._refresh_step_list(row)
        self._notify_edited()

    def move_step(self, offset: int) -> None:
        """Moves the selected step up (`offset=-1`) or down (`offset=1`). Steps are applied from top to bottom."""
        row = self.ui.sf_steps.currentRow()
        target = row + offset
        if not (0 <= row < len(self._steps) and 0 <= target < len(self._steps)):
            return
        self._steps[row], self._steps[target] = self._steps[target], self._steps[row]
        self._refresh_step_list(target)
        self._notify_edited()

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

    # --- Detection steps ---------------------------------------------------------------------------------------------

    def _refresh_peak_step_list(self, select_row: int) -> None:
        """Rebuilds the list from `_peak_steps` and selects `select_row` (clamped)."""
        steps = self.ui.peak_steps
        steps.blockSignals(True)
        steps.clear()
        for number, step in enumerate(self._peak_steps, start=1):
            steps.addItem(f"{number}. {describe_peak_step(step)}")
        row = min(max(select_row, 0), len(self._peak_steps) - 1)
        steps.setCurrentRow(row)
        steps.blockSignals(False)
        self._on_peak_step_selected(row)

    @QtCore.Slot(int)
    def _on_peak_step_selected(self, row: int) -> None:
        selected = 0 <= row < len(self._peak_steps)
        ui = self.ui
        ui.groupBox_2.setEnabled(selected)
        # The detector is the first step and stays there: it cannot be removed, and nothing moves above it.
        ui.peak_remove_step.setEnabled(selected and row > 0)
        ui.peak_move_up.setEnabled(selected and row > 1)
        ui.peak_move_down.setEnabled(selected and 0 < row < len(self._peak_steps) - 1)
        if selected:
            self._show_peak_step(row)

    def _show_peak_step(self, row: int) -> None:
        """
        Shows the step at `row`: the method dropdown offers the detectors for the first step and the refinements for
        every other one, and the parameter page of the step's method is filled from the step.
        """
        step = self._peak_steps[row]
        ui = self.ui
        self._loading_peak_step = True
        try:
            enum_class = PeakDetectionAlgorithm if row == 0 else PeakRefinementMethod
            if not isinstance(step.method, enum_class):
                raise TypeError(f"Detection step {row + 1} cannot be {step.method!r}")
            ui.peak_method.set_enum_class(enum_class, doc_data=enum_tooltip)
            ui.peak_method.set_current_enum(step.method)
            ui.stacked_widget_peak.setCurrentWidget(self._peak_pages.get(step.method, ui.page_peak_no_params))
            self._fit_peak_stack()
            params = step.params or {}
            for spec in peak_step_specs(step.method):
                widget = self._peak_inputs[step.method, spec.name]
                if spec.name in params:
                    _write_input(widget, params[spec.name])
                else:
                    _restore_default(widget)
            self._update_peak_input_states(step)
        finally:
            self._loading_peak_step = False

    def _fit_peak_stack(self) -> None:
        """
        Gives the parameter stack the height of the page it shows. A stacked widget is as tall as its tallest
        page otherwise, which leaves a gap under a method with few parameters. The width stays that of the widest
        page, so the dock does not change its width with the selected step.
        """
        stack = self.ui.stacked_widget_peak
        policy = QtWidgets.QSizePolicy.Policy
        current = stack.currentWidget()
        for index in range(stack.count()):
            page = stack.widget(index)
            if page is not None:
                page.setSizePolicy(policy.Preferred, policy.Preferred if page is current else policy.Ignored)
        stack.updateGeometry()

    def _update_peak_input_states(self, step: PeakStep) -> None:
        """Enables the inputs the sub-method of `step` reads and shows the unit of its value input."""
        uses = peak_step_uses(step)
        for spec in peak_step_specs(step.method):
            self._peak_inputs[step.method, spec.name].setEnabled(spec.name in uses)
        params = step.params or {}
        if step.method == PeakRefinementMethod.AmplitudeThreshold:
            self.ui.peak_threshold_value.setSuffix(_THRESHOLD_VALUE_SUFFIX.get(params.get("method"), ""))
        elif step.method == PeakRefinementMethod.SlopeGate:
            self.ui.peak_slope_rise_value.setSuffix(_RISE_VALUE_SUFFIX.get(params.get("rise_method"), ""))

    def _read_peak_inputs(self, method: PeakStepMethod) -> PeakStep:
        """The step the inputs of `method`'s parameter page describe."""
        specs = peak_step_specs(method)
        if not specs:
            return PeakStep(method, None)
        return PeakStep(method, {spec.name: _read_input(self._peak_inputs[method, spec.name], spec) for spec in specs})

    def _normalized_peak_step(self, step: PeakStep) -> PeakStep:
        """`step` with exactly the parameters of its method: missing ones get their default, others are dropped."""
        specs = peak_step_specs(step.method)
        if not specs:
            return PeakStep(step.method, None)
        params = step.params or {}
        return PeakStep(step.method, {spec.name: params.get(spec.name, spec.default) for spec in specs})

    def _default_peak_step(self, method: PeakStepMethod) -> PeakStep:
        """
        A step of `method` with the default of every input (for the radius and the merge distance that is half the
        sampling rate once a file is loaded). A refinement gets the direction of the current detector.
        """
        was_loading = self._loading_peak_step
        self._loading_peak_step = True
        try:
            for spec in peak_step_specs(method):
                _restore_default(self._peak_inputs[method, spec.name])
            step = self._read_peak_inputs(method)
        finally:
            self._loading_peak_step = was_loading
        if step.params is not None and "direction" in step.params and self._peak_steps:
            step = PeakStep(method, {**step.params, "direction": direction_of(self._peak_steps[0].method)})
        return step

    @QtCore.Slot(int)
    def _on_peak_method_changed(self, index: int) -> None:
        """
        The method of the selected step was changed: the step starts over with the defaults of the new method.

        A local-extrema detector returns every sample of a flat top. When one is chosen and the list has no other
        step yet, the merge step that turns each flat top into one peak is added below it.
        """
        if self._loading_peak_step:
            return
        row = self.ui.peak_steps.currentRow()
        method = self.ui.peak_method.get_current_enum()
        if method is None or not 0 <= row < len(self._peak_steps) or method == self._peak_steps[row].method:
            return
        self._peak_steps[row] = self._default_peak_step(method)
        if row == 0 and len(self._peak_steps) == 1 and method in LOCAL_EXTREMA_DETECTORS:
            merge = merge_step_for(self._peak_steps[0])
            if merge is not None:
                self._peak_steps.append(merge)
        self._refresh_peak_step_list(row)
        self._notify_edited()

    @QtCore.Slot()
    @QtCore.Slot(int)
    @QtCore.Slot(bool)
    @QtCore.Slot(decimal.Decimal)
    def _on_peak_step_edited(self, _value: object = None) -> None:
        """An input of the selected step changed: store the step and update its line in the list."""
        if self._loading_peak_step:
            return
        row = self.ui.peak_steps.currentRow()
        if not 0 <= row < len(self._peak_steps):
            return
        previous = self._peak_steps[row]
        step = self._read_peak_inputs(previous.method)
        step = self._with_start_value(previous, step)
        self._peak_steps[row] = step
        self._update_peak_input_states(step)
        item = self.ui.peak_steps.item(row)
        if item is not None:
            item.setText(f"{row + 1}. {describe_peak_step(step)}")
        self._notify_edited()

    def _with_start_value(self, previous: PeakStep, step: PeakStep) -> PeakStep:
        """
        `step`, with the value replaced by the starting value of its sub-method when the sub-method was just
        changed: the number means something else for every sub-method (a percentage, a factor, signal units).
        """
        old, new = previous.params or {}, step.params or {}
        start_values: Mapping[Any, float]
        if step.method == PeakRefinementMethod.AmplitudeThreshold:
            key, value_key, start_values = "method", "value", THRESHOLD_START_VALUES
            widget = self.ui.peak_threshold_value
        elif step.method == PeakRefinementMethod.SlopeGate:
            key, value_key, start_values = "rise_method", "rise_value", RISE_START_VALUES
            widget = self.ui.peak_slope_rise_value
        else:
            return step
        if old.get(key) == new.get(key) or new.get(key) not in start_values:
            return step
        start = start_values[new[key]]
        self._loading_peak_step = True
        try:
            widget.setValue(start)
        finally:
            self._loading_peak_step = False
        return PeakStep(step.method, {**new, value_key: start})

    @QtCore.Slot()
    def add_peak_step(self) -> None:
        """Adds an amplitude threshold with default parameters below the selected step and selects it."""
        row = self.ui.peak_steps.currentRow()
        insert_at = row + 1 if 0 <= row < len(self._peak_steps) else len(self._peak_steps)
        self._peak_steps.insert(insert_at, self._default_peak_step(NEW_PEAK_STEP_METHOD))
        self._refresh_peak_step_list(insert_at)
        self._notify_edited()

    @QtCore.Slot()
    def remove_peak_step(self) -> None:
        """Removes the selected refinement step. The detector (the first step) stays."""
        row = self.ui.peak_steps.currentRow()
        if not 0 < row < len(self._peak_steps):
            return
        del self._peak_steps[row]
        self._refresh_peak_step_list(row)
        self._notify_edited()

    def move_peak_step(self, offset: int) -> None:
        """
        Moves the selected refinement step up (`offset=-1`) or down (`offset=1`). Steps run from top to bottom; the
        detector stays first.
        """
        row = self.ui.peak_steps.currentRow()
        target = row + offset
        if not (0 < row < len(self._peak_steps) and 0 < target < len(self._peak_steps)):
            return
        self._peak_steps[row], self._peak_steps[target] = self._peak_steps[target], self._peak_steps[row]
        self._refresh_peak_step_list(target)
        self._notify_edited()

    def get_peak_steps(self) -> tuple[PeakStep, ...]:
        """The detection steps in the order they run."""
        return tuple(self._peak_steps)

    def get_peak_detection_request(self) -> PeakDetectionRequest:
        """The detection steps as the request a Run starts."""
        return PeakDetectionRequest(self.get_peak_steps())

    # --- Double beat check -------------------------------------------------------------------------------------------

    def get_double_beat_settings(self) -> DoubleBeatSettings | None:
        """The Double beats tab inputs; `None` while the check is switched off."""
        if not self.ui.db_enabled.isChecked():
            return None
        return DoubleBeatSettings(
            **{spec.name: self._double_beat_inputs[spec.name].floatValue() for spec in DOUBLE_BEAT_PARAMS}
        )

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
