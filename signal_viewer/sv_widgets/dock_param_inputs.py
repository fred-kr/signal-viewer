"""
The "Parameter Inputs" dock: preprocessing, peak detection, double beat check and rate calculation settings.

`ParameterInputs` owns the widgets compiled from `generated/param_inputs.ui`, sets their ranges and defaults, and
translates button presses into one request object per action (`ProcessingRequest`, `PeakDetectionRequest`,
`DoubleBeatParams`, `RollingRateKwargs`) that it emits for `SVApp` to forward to the `DataController`. It never touches data itself.

Help texts of every input live in `signal_viewer.help_texts` and are applied at the end of `_setup_widgets`.
"""

import decimal

from PySide6 import QtCore, QtGui, QtWidgets
from pyside_widgets import AnimatedToggleSwitch, DecimalSpinBox, EnumComboBox, ToggleSwitch

from signal_viewer.enum_defs import (
    FilterMethod,
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    PeakThresholdMethod,
    PreprocessPipeline,
    RiseThresholdMethod,
    StandardizationMethod,
    WFDBPeakDirection,
)
from signal_viewer.generated.ui_param_inputs import Ui_containerParamInputs
from signal_viewer.help_texts import apply_help_texts, enum_doc
from signal_viewer.type_defs import (
    DoubleBeatParams,
    PeakDetectionAlgorithmParameters,
    PeakDetectionRequest,
    PeaksECGEmrich,
    PeaksECGGamboa,
    PeaksECGNeuroKit,
    PeaksECGPromac,
    PeaksECGXQRS,
    PeaksLocalMaxima,
    PeaksLocalMinima,
    PeaksPPGElgendi,
    PeaksSlopeGated,
    ProcessingRequest,
    RollingRateKwargs,
    SignalFilterKwargs,
    SignalStandardizeKwargs,
)

D = decimal.Decimal
type SupportsDecimal = int | float | D

# Peak threshold of the local-extrema methods: which methods use the reference window, the unit shown after the
# value, and the value put in when a method is chosen (FixedValue keeps the user's value: it depends on the sensor).
_WINDOWED_THRESHOLDS = frozenset(
    [
        PeakThresholdMethod.PercentOfRange,
        PeakThresholdMethod.PercentOfMedianProminence,
        PeakThresholdMethod.PercentOfTypicalPeak,
    ]
)
_THRESHOLD_SUFFIX = {
    PeakThresholdMethod.PercentOfRange: " %",
    PeakThresholdMethod.PercentOfMedianProminence: " %",
    PeakThresholdMethod.PercentOfTypicalPeak: " %",
    PeakThresholdMethod.MedianPlusMAD: " × MAD",
}
_THRESHOLD_START_VALUE = {
    PeakThresholdMethod.PercentOfRange: 30,
    PeakThresholdMethod.PercentOfMedianProminence: 30,
    PeakThresholdMethod.PercentOfTypicalPeak: 35,
    PeakThresholdMethod.MedianPlusMAD: 5,
}
_TYPICAL_RISE_START_VALUE = 40  # percent; put in when PercentOfTypicalRise is chosen, and the default
_SLOPE_GATED_KINDS = ("slopemax", "slopemin")
_PAIR_RATIO_DEFAULT = 0.8  # the pair rule's default; the rule itself is off until a pair distance is set


def _restore_default(w: QtWidgets.QWidget | QtCore.QObject) -> None:
    """Sets the widget back to its `defaultValue` property: an index for combo boxes, a value or checked state else."""
    if isinstance(w, QtWidgets.QComboBox):
        if default_idx := w.property("defaultValue"):
            w.setCurrentIndex(default_idx)
        else:
            w.setCurrentIndex(0)
        return

    # `is not None`, not truthiness: a default of 0 or False is a real default (e.g. "0 = off").
    if (default_value := w.property("defaultValue")) is not None:
        if isinstance(w, (DecimalSpinBox, QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
            w.setValue(default_value)
            return
        elif isinstance(w, (ToggleSwitch, AnimatedToggleSwitch, QtWidgets.QCheckBox)):
            w.setChecked(default_value)
            return


def _setup_spinbox(
    dec_sb: DecimalSpinBox,
    min: SupportsDecimal,
    max: SupportsDecimal,
    step: SupportsDecimal,
    default: SupportsDecimal,
    precision: int,
    correction_mode: DecimalSpinBox.CorrectionMode = DecimalSpinBox.CorrectionMode.CorrectToNearestValue,
    keyboard_tracking: bool = True,
) -> None:
    """
    Configures a spin box in one call and stores `default` as its `defaultValue` property.

    The property is what `_restore_default` and the help texts (`help_texts.default_and_range`) read, so the value
    shown in the tooltip is always the one "Restore Defaults" sets.
    """
    dec_sb.setRange(min, max)
    dec_sb.setSingleStep(step)
    dec_sb.setDecimals(precision)
    dec_sb.setProperty("defaultValue", default)
    dec_sb.setCorrectionMode(correction_mode)
    dec_sb.setKeyboardTracking(keyboard_tracking)
    _restore_default(dec_sb)


def _digit_icon(text: str, palette: QtGui.QPalette) -> QtGui.QIcon:
    """A tab icon showing `text` (one character) in the text colour of `palette`, also for the disabled state."""
    icon = QtGui.QIcon()
    for mode, group in (
        (QtGui.QIcon.Mode.Normal, QtGui.QPalette.ColorGroup.Active),
        (QtGui.QIcon.Mode.Disabled, QtGui.QPalette.ColorGroup.Disabled),
    ):
        pixmap = QtGui.QPixmap(64, 64)
        pixmap.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        font = painter.font()
        font.setPixelSize(58)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(palette.color(group, QtGui.QPalette.ColorRole.WindowText))
        painter.drawText(pixmap.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, text)
        painter.end()
        icon.addPixmap(pixmap, mode)
    return icon


class ParameterInputs(QtWidgets.QWidget):
    """
    The widget inside `InputsDock`: four tabs (Preprocessing, Peak Detection, Double Beats, Rate Calculation) and
    their inputs.

    Reading the inputs happens in the `get_*` methods; each returns the typed dictionary the data layer expects.
    The widget emits one signal per user action with everything the action needs, so `SVApp` never reads widgets.
    """

    # Each user action maps to exactly one signal carrying everything the action needs.
    sig_run_processing = QtCore.Signal(object)  # ProcessingRequest
    sig_reset_data = QtCore.Signal()

    sig_run_peak_detection = QtCore.Signal(object)  # PeakDetectionRequest
    sig_clear_peaks = QtCore.Signal()

    sig_check_double_beats = QtCore.Signal(object)  # DoubleBeatParams
    sig_clear_double_beats = QtCore.Signal()

    sig_rate_params_changed = QtCore.Signal(dict)  # RollingRateKwargs, emitted whenever a rate input changes

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.ui = Ui_containerParamInputs()
        self.ui.setupUi(self)

        self._setup_actions()
        self._setup_widgets()
        self._on_peak_method_changed(0)

    @property
    def sf_widgets(self) -> list[QtWidgets.QWidget]:
        """The custom filter parameter inputs, in the order they appear."""
        return [
            self.ui.sf_lower_cutoff,
            self.ui.sf_upper_cutoff,
            self.ui.sf_order,
            self.ui.sf_window_size,
            self.ui.sf_powerline,
        ]

    @property
    def std_widgets(self) -> list[QtWidgets.QWidget]:
        """The standardization parameter inputs."""
        return [
            self.ui.std_rolling_window,
            self.ui.std_window_size,
        ]

    def _setup_actions(self) -> None:
        # The tooltips of these actions come from `help_texts.HELP_TEXTS`, keyed by attribute name.
        self.action_sf_run = QtGui.QAction(QtGui.QIcon("://icons/Play.svg"), "Apply to Signal", self)
        self.action_sf_run.triggered.connect(self.run_processing)

        self.action_sf_reset_inputs = QtGui.QAction(QtGui.QIcon("://icons/ArrowReset.svg"), "Restore Defaults", self)
        self.action_sf_reset_inputs.triggered.connect(self.reset_inputs)
        self.action_sf_reset_data = QtGui.QAction(QtGui.QIcon("://icons/Broom.svg"), "Reset Signal", self)
        self.action_sf_reset_data.triggered.connect(self.reset_data)

        self.action_peak_run = QtGui.QAction(QtGui.QIcon("://icons/Play.svg"), "Run detection", self)
        self.action_peak_run.triggered.connect(self.run_peak_detection)
        self.action_peak_reset_inputs = QtGui.QAction(QtGui.QIcon("://icons/ArrowReset.svg"), "Restore Defaults", self)
        self.action_peak_reset_inputs.triggered.connect(self.reset_inputs)
        self.action_peak_reset_data = QtGui.QAction(QtGui.QIcon("://icons/Broom.svg"), "Reset Peaks", self)
        self.action_peak_reset_data.triggered.connect(self.clear_peaks)

        self.action_db_run = QtGui.QAction(QtGui.QIcon("://icons/Play.svg"), "Check", self)
        self.action_db_run.triggered.connect(self.run_double_beat_check)
        self.action_db_reset_inputs = QtGui.QAction(QtGui.QIcon("://icons/ArrowReset.svg"), "Restore Defaults", self)
        self.action_db_reset_inputs.triggered.connect(self.reset_inputs)
        self.action_db_clear = QtGui.QAction(QtGui.QIcon("://icons/Broom.svg"), "Remove Marks", self)
        self.action_db_clear.triggered.connect(self.sig_clear_double_beats)

    def _setup_widgets(self) -> None:
        # Signal Filter
        self.ui.sf_pipeline.setAllowNone(True)
        self.ui.sf_pipeline.set_enum_class(PreprocessPipeline, doc_data=enum_doc)
        self.ui.sf_pipeline.currentIndexChanged.connect(self._on_pipeline_changed)
        self.ui.sf_pipeline.setProperty("defaultValue", 1)
        self.ui.sf_pipeline.set_current_enum(PreprocessPipeline.PPG_Elgendi)

        self.ui.sf_method.setAllowNone(True)
        self.ui.sf_method.set_enum_class(FilterMethod, doc_data=enum_doc)
        self.ui.sf_method.currentIndexChanged.connect(self._on_filter_method_changed)

        _setup_spinbox(self.ui.sf_lower_cutoff, 0, 100_000, 0.1, 0.5, 1)
        _setup_spinbox(self.ui.sf_upper_cutoff, 0, 100_000, 0.1, 8.0, 1)
        _setup_spinbox(self.ui.sf_order, 1, 10, 1, 3, 0)
        _setup_spinbox(self.ui.sf_window_size, 5, 1_000_000, 10, 100, 0)
        _setup_spinbox(self.ui.sf_powerline, 0, 100_000, 0.1, 50.0, 1)

        sf_tb = QtWidgets.QToolBar("sf_command_bar")
        sf_tb.setIconSize(QtCore.QSize(16, 16))
        sf_tb.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        sf_tb.addActions([self.action_sf_run, self.action_sf_reset_inputs, self.action_sf_reset_data])

        sf_tb_l = QtWidgets.QVBoxLayout()
        sf_tb_l.setContentsMargins(0, 0, 0, 0)
        sf_tb_l.setSpacing(0)
        sf_tb_l.addWidget(sf_tb)
        self.ui.sf_command_bar.setLayout(sf_tb_l)

        # Standardization
        self.ui.std_method.setAllowNone(True)
        self.ui.std_method.set_enum_class(StandardizationMethod, doc_data=enum_doc)
        self.ui.std_method.currentIndexChanged.connect(self._on_std_method_changed)

        self.ui.std_rolling_window.setChecked(False)
        self.ui.std_rolling_window.setProperty("defaultValue", False)
        self.ui.std_rolling_window.toggled.connect(self._on_rolling_window_toggled)
        _setup_spinbox(self.ui.std_window_size, 5, 999_999, 2, 100, 0)

        # Peak Detection
        self.ui.peak_method.set_enum_class(PeakDetectionAlgorithm, doc_data=enum_doc)
        self.ui.peak_method.currentIndexChanged.connect(self._on_peak_method_changed)

        self.ui.peak_xqrs_direction.set_enum_class(WFDBPeakDirection, doc_data=enum_doc)
        _setup_spinbox(self.ui.peak_xqrs_radius, 5, 99_999, 1, 90, 0)
        _setup_spinbox(self.ui.peak_xqrs_min_dist, 0, 100_000, 1, 10, 0)

        _setup_spinbox(self.ui.peak_ppg_elgendi_peakwindow, 0.05, 5.0, 0.001, 0.111, 3)
        _setup_spinbox(self.ui.peak_ppg_elgendi_beatwindow, 0.1, 5.0, 0.001, 0.667, 3)
        _setup_spinbox(self.ui.peak_ppg_elgendi_beatoffset, 0.0, 1.0, 0.01, 0.02, 2)
        _setup_spinbox(self.ui.peak_ppg_elgendi_mindelay, 0.0, 10.0, 0.01, 0.3, 2)

        # The radius defaults are replaced with half the sampling rate once a file is loaded (`SVApp.read_data`).
        _setup_spinbox(self.ui.peak_localmax_radius, 1, 10_000, 10, 111, 0)
        _setup_spinbox(self.ui.peak_localmin_radius, 1, 10_000, 10, 111, 0)
        self._add_threshold_inputs("localmax", self.ui.page_peak_localmax, self.ui.formLayout_5)
        self._add_threshold_inputs("localmin", self.ui.page_peak_localmin, self.ui.formLayout_6)
        for kind in _SLOPE_GATED_KINDS:
            self._add_slope_gated_page(kind)

        _setup_spinbox(self.ui.peak_ecg_nk_smoothwindow, 0.01, 10.0, 0.01, 0.01, 2)
        _setup_spinbox(self.ui.peak_ecg_nk_avgwindow, 0.01, 10.0, 0.01, 0.75, 2)
        _setup_spinbox(self.ui.peak_ecg_nk_gradthreshweight, 0.1, 10.0, 0.1, 1.5, 1)
        _setup_spinbox(self.ui.peak_ecg_nk_minlenweight, 0.01, 10.0, 0.01, 0.3, 2)
        _setup_spinbox(self.ui.peak_ecg_nk_mindelay, 0.01, 10.0, 0.01, 0.3, 2)

        _setup_spinbox(self.ui.peak_ecg_gamboa_tol, 0.001, 0.01, 0.001, 0.002, 3)

        _setup_spinbox(self.ui.peak_ecg_emrich_window_seconds, 1.0, 100.0, 0.1, 2.0, 1)
        _setup_spinbox(self.ui.peak_ecg_emrich_window_overlap, 0.01, 1.0, 0.01, 0.5, 2)
        self.ui.peak_ecg_emrich_accelerated.setChecked(True)
        self.ui.peak_ecg_emrich_accelerated.setProperty("defaultValue", True)

        _setup_spinbox(self.ui.peak_ecg_promac_threshold, 0.0, 1.0, 0.01, 0.33, 2)
        _setup_spinbox(self.ui.peak_ecg_promac_gaussian_sd, 0.0, 100_000, 1, 100, 0)

        peak_tb = QtWidgets.QToolBar("peak_command_bar")
        peak_tb.setIconSize(QtCore.QSize(16, 16))
        peak_tb.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        peak_tb.addActions(
            [
                self.action_peak_run,
                self.action_peak_reset_inputs,
                self.action_peak_reset_data,
            ]
        )

        peak_tb_l = QtWidgets.QVBoxLayout()
        peak_tb_l.setContentsMargins(0, 0, 0, 0)
        peak_tb_l.setSpacing(0)
        peak_tb_l.addWidget(peak_tb)
        self.ui.peak_command_bar.setLayout(peak_tb_l)

        self._add_double_beat_tab()

        # Rate Calculation
        self.ui.rate_handle_incomplete.set_enum_class(IncompleteWindowMethod, doc_data=enum_doc)
        _setup_spinbox(self.ui.rate_period, 1, 10_000, 1, 60, 0)
        _setup_spinbox(self.ui.rate_every, 1, 600, 1, 10, 0)
        self.ui.rate_period.valueChanged.connect(self._emit_rate_params)
        self.ui.rate_every.valueChanged.connect(self._emit_rate_params)
        self.ui.rate_handle_incomplete.sig_current_enum_changed.connect(self._emit_rate_params)

        # Last: the help texts read the ranges and defaults set above.
        self.refresh_help_texts()

    def refresh_help_texts(self) -> None:
        """Re-applies tooltips and What's This texts. Call after a `defaultValue` property was changed."""
        apply_help_texts(self)

    @QtCore.Slot()
    @QtCore.Slot(object)
    def _emit_rate_params(self, _value: object = None) -> None:
        self.sig_rate_params_changed.emit(self.get_rate_params())

    @QtCore.Slot()
    def reset_data(self) -> None:
        """Asks for the raw signal back ("Reset Signal")."""
        self.sig_reset_data.emit()

    @QtCore.Slot()
    def clear_peaks(self) -> None:
        """Asks for all peaks to be removed ("Reset Peaks")."""
        self.sig_clear_peaks.emit()

    @QtCore.Slot()
    def reset_inputs(self) -> None:
        """
        Restores the defaults of the tab whose "Restore Defaults" action sent the signal.

        For the peak tab only the inputs of the currently shown method page are reset.
        """
        sender = self.sender()
        if sender is self.action_peak_reset_inputs:
            current_page = self.ui.stacked_widget_peak.currentWidget()
            if current_page is not None:
                for c in current_page.children():
                    _restore_default(c)
        elif sender is self.action_db_reset_inputs:
            for c in self.db_widgets:
                _restore_default(c)
        elif sender is self.action_sf_reset_inputs:
            for c in self.sf_widgets + self.std_widgets + [self.ui.sf_pipeline, self.ui.sf_method, self.ui.std_method]:
                _restore_default(c)

    def _add_double_beat_tab(self) -> None:
        """
        Builds the Double Beats tab and inserts it after Peak Detection. Created in code like the threshold inputs;
        the widgets are stored on `self.ui` as `db_*`, so `help_texts` and the tests find them.
        """
        tab = QtWidgets.QWidget()
        tab.setObjectName("tab_double_beats")
        layout = QtWidgets.QVBoxLayout(tab)

        toolbar = QtWidgets.QToolBar("db_command_bar")
        toolbar.setIconSize(QtCore.QSize(16, 16))
        toolbar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        toolbar.addActions([self.action_db_run, self.action_db_reset_inputs, self.action_db_clear])
        layout.addWidget(toolbar)

        form = QtWidgets.QFormLayout()
        for label, name, spin_args in [
            ("Window Length", "db_window_length", (5, 3600, 5, 60, 0)),
            ("Height Difference", "db_height_difference", (0, 500, 1, 15, 1)),
            ("Spacing Difference", "db_spacing_difference", (0, 500, 1, 10, 1)),
            ("Irregularity", "db_irregularity", (0, 1000, 5, 20, 1)),
            ("Rate Factor", "db_rate_factor", (0, 10, 0.05, 1.25, 2)),
            ("Neighbourhood", "db_neighbourhood", (1, 1440, 5, 30, 0)),
        ]:
            spin = DecimalSpinBox(tab)
            spin.setObjectName(name)
            _setup_spinbox(spin, *spin_args)
            setattr(self.ui, name, spin)
            form.addRow(QtWidgets.QLabel(label, tab), spin)
        layout.addLayout(form)

        # Legend: which strip colour stands for which mark, in the order the strips are stacked in the plot.
        from signal_viewer.sv_plots.plot_controller import DOUBLE_BEAT_STRIPS

        legend = QtWidgets.QWidget(tab)
        legend.setObjectName("db_legend")
        legend_layout = QtWidgets.QGridLayout(legend)
        legend_layout.setContentsMargins(0, 4, 0, 4)
        legend_layout.setColumnStretch(1, 1)
        legend_layout.addWidget(QtWidgets.QLabel("Strips in the plot, from the top:", legend), 0, 0, 1, 2)
        for row, (color, label) in enumerate(reversed(DOUBLE_BEAT_STRIPS.values()), start=1):
            swatch = QtWidgets.QFrame(legend)
            swatch.setFixedSize(22, 10)
            swatch.setStyleSheet(f"background-color: {color.qcolor().name()}; border: 1px solid #555;")
            legend_layout.addWidget(swatch, row, 0)
            legend_layout.addWidget(QtWidgets.QLabel(label.capitalize(), legend), row, 1)
        setattr(self.ui, "db_legend", legend)
        layout.addWidget(legend)

        result = QtWidgets.QLabel(tab)
        result.setObjectName("db_result")
        result.setWordWrap(True)
        result.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        setattr(self.ui, "db_result", result)
        layout.addWidget(result)
        layout.addStretch(1)
        self.set_double_beat_result(None)

        setattr(self.ui, "tab_double_beats", tab)
        index = self.ui.tab_widget_params.indexOf(self.ui.tab_peak) + 1
        self.ui.tab_widget_params.insertTab(index, tab, _digit_icon("2", self.palette()), "Double Beats")

    @property
    def db_widgets(self) -> list[QtWidgets.QWidget]:
        """The double beat check inputs, in the order they appear."""
        ui = self.ui
        return [
            getattr(ui, name)
            for name in (
                "db_window_length",
                "db_height_difference",
                "db_spacing_difference",
                "db_irregularity",
                "db_rate_factor",
                "db_neighbourhood",
            )
        ]

    def get_double_beat_params(self) -> DoubleBeatParams:
        """The Double Beats tab inputs as keyword arguments for `double_beats.check_double_beats`."""
        window, height, spacing, irregularity, factor, neighbourhood = self.db_widgets
        return DoubleBeatParams(
            window_length=window.floatValue(),
            height_difference=height.floatValue() / 100,  # the three thresholds are shown in percent
            spacing_difference=spacing.floatValue() / 100,
            irregularity=irregularity.floatValue() / 100,
            rate_factor=factor.floatValue(),
            neighbourhood=neighbourhood.floatValue() * 60,  # shown in minutes
        )

    @QtCore.Slot()
    def run_double_beat_check(self) -> None:
        """Emits the inputs of the Double Beats tab ("Check")."""
        self.sig_check_double_beats.emit(self.get_double_beat_params())

    def set_double_beat_result(self, text: str | None) -> None:
        """Shows the outcome of the last check below the inputs; `None` for "no check yet"."""
        getattr(self.ui, "db_result").setText(
            text
            or "No check was run on these peaks yet. The check only marks stretches; it never changes a peak."
        )

    def _add_threshold_inputs(self, kind: str, page: QtWidgets.QWidget, form: QtWidgets.QFormLayout) -> None:
        """
        Adds the peak threshold inputs (method, value, reference window) below the radius of the local-extrema page
        `kind` ("localmax" / "localmin"). They are created in code rather than in `param_inputs.ui`, and stored on
        `self.ui` under `peak_<kind>_threshold_*` like the designer widgets, so `help_texts` and the tests find them.
        """
        combo: EnumComboBox[PeakThresholdMethod] = EnumComboBox(page)
        combo.set_enum_class(PeakThresholdMethod, doc_data=enum_doc)
        combo.set_current_enum(PeakThresholdMethod.Off)
        value = DecimalSpinBox(page)
        _setup_spinbox(value, -1_000_000, 1_000_000, 1, 0, 3)
        fixed = DecimalSpinBox(page)
        _setup_spinbox(fixed, -1_000_000, 1_000_000, 1, 0, 3)
        window = DecimalSpinBox(page)
        _setup_spinbox(window, 0, 86_400, 10, 0, 0)

        for row, (label, widget, suffix) in enumerate(
            [
                ("Threshold", combo, "method"),
                ("Threshold Value", value, "value"),
                ("Fixed Minimum", fixed, "fixed"),
                ("Reference Window", window, "window"),
            ],
            start=1,
        ):
            name = f"peak_{kind}_threshold_{suffix}"
            widget.setObjectName(name)
            setattr(self.ui, name, widget)
            form.insertRow(row, QtWidgets.QLabel(label, page), widget)

        combo.currentIndexChanged.connect(lambda _index: self._on_threshold_method_changed(kind))
        self._on_threshold_method_changed(kind)

    def _add_slope_gated_page(self, kind: str) -> None:
        """
        Builds the parameter page of a slope-gated method (`kind` "slopemax" / "slopemin") and adds it to the peak
        method pages. Created in code like the threshold inputs; page and widgets are stored on `self.ui` as
        `page_peak_<kind>` and `peak_<kind>_*`, so `help_texts` and the tests find them.
        """
        page = QtWidgets.QWidget()
        page.setObjectName(f"page_peak_{kind}")
        form = QtWidgets.QFormLayout(page)

        radius = DecimalSpinBox(page)
        # Replaced with half the sampling rate once a file is loaded, like the local-extrema radius.
        _setup_spinbox(radius, 1, 10_000, 10, 111, 0)
        rise_time = DecimalSpinBox(page)
        _setup_spinbox(rise_time, 0.05, 600, 0.1, 2.0, 2)
        combo: EnumComboBox[RiseThresholdMethod] = EnumComboBox(page)
        combo.set_enum_class(RiseThresholdMethod, doc_data=enum_doc)
        combo.set_current_enum(RiseThresholdMethod.PercentOfTypicalRise)
        combo.setProperty("defaultValue", combo.currentIndex())
        value = DecimalSpinBox(page)
        _setup_spinbox(value, 0, 1_000_000, 1, _TYPICAL_RISE_START_VALUE, 3)
        rise_fixed = DecimalSpinBox(page)
        _setup_spinbox(rise_fixed, 0, 1_000_000, 1, 0, 3)
        window = DecimalSpinBox(page)
        _setup_spinbox(window, 0, 86_400, 10, 0, 0)
        min_slope = DecimalSpinBox(page)
        _setup_spinbox(min_slope, 0, 1_000_000_000, 1, 0, 3)
        pair_distance = DecimalSpinBox(page)
        _setup_spinbox(pair_distance, 0, 600, 0.1, 0, 2)
        pair_ratio = DecimalSpinBox(page)
        _setup_spinbox(pair_ratio, 0, 1, 0.05, _PAIR_RATIO_DEFAULT, 2)

        for label, widget, suffix in [
            ("Radius", radius, "radius"),
            ("Max. Rise Time", rise_time, "rise_time"),
            ("Minimum Rise", combo, "rise_method"),
            ("Rise Value", value, "rise_value"),
            ("Fixed Minimum", rise_fixed, "rise_fixed"),
            ("Reference Window", window, "rise_window"),
            ("Minimum Slope", min_slope, "min_slope"),
            ("Pair Distance", pair_distance, "pair_distance"),
            ("Pair Ratio", pair_ratio, "pair_ratio"),
        ]:
            name = f"peak_{kind}_{suffix}"
            widget.setObjectName(name)
            setattr(self.ui, name, widget)
            form.addRow(QtWidgets.QLabel(label, page), widget)

        setattr(self.ui, f"page_peak_{kind}", page)
        self.ui.stacked_widget_peak.addWidget(page)
        combo.currentIndexChanged.connect(lambda _index: self._on_rise_method_changed(kind))
        self._on_rise_method_changed(kind)
        pair_distance.valueChanged.connect(lambda _value: self._on_pair_distance_changed(kind))
        self._on_pair_distance_changed(kind)

    def _on_pair_distance_changed(self, kind: str) -> None:
        """The pair ratio only matters while the pair rule is on (pair distance > 0)."""
        on = getattr(self.ui, f"peak_{kind}_pair_distance").floatValue() > 0
        getattr(self.ui, f"peak_{kind}_pair_ratio").setEnabled(on)

    def _on_rise_method_changed(self, kind: str) -> None:
        """Enables the inputs the chosen rise method uses and puts the starting percentage in for the typical rise."""
        method = getattr(self.ui, f"peak_{kind}_rise_method").current_enum() or RiseThresholdMethod.Off
        value: DecimalSpinBox = getattr(self.ui, f"peak_{kind}_rise_value")
        typical = method == RiseThresholdMethod.PercentOfTypicalRise
        value.setEnabled(method != RiseThresholdMethod.Off)
        getattr(self.ui, f"peak_{kind}_rise_window").setEnabled(typical)
        getattr(self.ui, f"peak_{kind}_rise_fixed").setEnabled(typical)
        value.setSuffix(" %" if typical else "")
        if typical:
            value.setValue(_TYPICAL_RISE_START_VALUE)

    def _slope_gated_params(self, kind: str) -> PeaksSlopeGated:
        ui = self.ui
        return PeaksSlopeGated(
            search_radius=getattr(ui, f"peak_{kind}_radius").intValue(),
            max_rise_time=getattr(ui, f"peak_{kind}_rise_time").floatValue(),
            rise_method=getattr(ui, f"peak_{kind}_rise_method").current_enum() or RiseThresholdMethod.Off,
            rise_value=getattr(ui, f"peak_{kind}_rise_value").floatValue(),
            rise_window=getattr(ui, f"peak_{kind}_rise_window").floatValue(),
            min_slope=getattr(ui, f"peak_{kind}_min_slope").floatValue(),
            pair_distance=getattr(ui, f"peak_{kind}_pair_distance").floatValue(),
            pair_ratio=getattr(ui, f"peak_{kind}_pair_ratio").floatValue(),
            rise_fixed=getattr(ui, f"peak_{kind}_rise_fixed").floatValue(),
        )

    def _threshold_inputs(self, kind: str) -> tuple[EnumComboBox, DecimalSpinBox, DecimalSpinBox]:
        return (
            getattr(self.ui, f"peak_{kind}_threshold_method"),
            getattr(self.ui, f"peak_{kind}_threshold_value"),
            getattr(self.ui, f"peak_{kind}_threshold_window"),
        )

    def _on_threshold_method_changed(self, kind: str) -> None:
        """Enables the inputs the chosen threshold method uses and puts a sensible starting value in."""
        combo, value, window = self._threshold_inputs(kind)
        method = combo.current_enum() or PeakThresholdMethod.Off
        value.setEnabled(method != PeakThresholdMethod.Off)
        getattr(self.ui, f"peak_{kind}_threshold_fixed").setEnabled(
            method not in (PeakThresholdMethod.Off, PeakThresholdMethod.FixedValue)
        )
        window.setEnabled(method in _WINDOWED_THRESHOLDS)
        value.setSuffix(_THRESHOLD_SUFFIX.get(method, ""))
        if method in _THRESHOLD_START_VALUE:
            value.setValue(_THRESHOLD_START_VALUE[method])

    def _threshold_params(self, kind: str) -> dict[str, str | float]:
        combo, value, window = self._threshold_inputs(kind)
        return {
            "threshold_method": combo.current_enum() or PeakThresholdMethod.Off,
            "threshold_value": value.floatValue(),
            "threshold_window": window.floatValue(),
            "threshold_fixed": getattr(self.ui, f"peak_{kind}_threshold_fixed").floatValue(),
        }

    @QtCore.Slot(bool)
    def _on_rolling_window_toggled(self, checked: bool) -> None:
        self.ui.std_window_size.setEnabled(checked)

    @QtCore.Slot(int)
    def _on_pipeline_changed(self, index: int) -> None:
        # A pipeline replaces the custom steps (see `ProcessingRequest`), so their inputs are disabled meanwhile.
        pipeline: PreprocessPipeline | None = self.ui.sf_pipeline.current_enum()
        if pipeline is None:
            self.ui.sf_method.setEnabled(True)
            self.ui.std_method.setEnabled(True)
        else:
            self.ui.sf_method.setCurrentIndex(0)
            self.ui.std_method.setCurrentIndex(0)
            self.ui.sf_method.setEnabled(False)
            self.ui.std_method.setEnabled(False)

    @QtCore.Slot(int)
    def _on_filter_method_changed(self, index: int) -> None:
        """
        Enables the filter parameters the selected method uses, mirroring `neurokit2.signal_filter`.

        The `FilterMethod` member descriptions and the user guide state the same mapping; change all three together.
        """
        filter_method: FilterMethod | None = self.ui.sf_method.current_enum()
        if filter_method is None:
            for widget in self.sf_widgets:
                widget.setEnabled(False)
                _restore_default(widget)
            return

        uses_cutoffs = filter_method in {
            FilterMethod.Butterworth,
            FilterMethod.ButterworthLegacy,
            FilterMethod.ButterworthZI,
            FilterMethod.Bessel,
            FilterMethod.FIR,
        }
        uses_order = filter_method in {
            FilterMethod.Butterworth,
            FilterMethod.ButterworthLegacy,
            FilterMethod.ButterworthZI,
            FilterMethod.Bessel,
            FilterMethod.SavGol,
        }
        uses_window = filter_method in {FilterMethod.SavGol, FilterMethod.FIR}
        uses_powerline = filter_method == FilterMethod.Powerline

        self.ui.sf_lower_cutoff.setEnabled(uses_cutoffs)
        self.ui.sf_upper_cutoff.setEnabled(uses_cutoffs)
        self.ui.sf_order.setEnabled(uses_order)
        self.ui.sf_window_size.setEnabled(uses_window)
        self.ui.sf_powerline.setEnabled(uses_powerline)

    @QtCore.Slot(int)
    def _on_std_method_changed(self, index: int) -> None:
        std_method: StandardizationMethod | None = self.ui.std_method.current_enum()
        if std_method is None:
            for widget in self.std_widgets:
                widget.setEnabled(False)
                _restore_default(widget)
        elif std_method == StandardizationMethod.ZScore:
            self.ui.std_rolling_window.setEnabled(True)
        else:
            # Windowed MAD scaling is not supported (`signal_processing.standardize_signal`).
            self.ui.std_rolling_window.setChecked(False)
            self.ui.std_rolling_window.setEnabled(False)

    @QtCore.Slot()
    def run_processing(self) -> None:
        """Collects the selected processing steps into one `ProcessingRequest` and emits it."""
        pipeline: PreprocessPipeline | None = self.ui.sf_pipeline.current_enum()
        if pipeline is not None:
            self.sig_run_processing.emit(ProcessingRequest(pipeline=pipeline))
            return

        sf_method: FilterMethod | None = self.ui.sf_method.current_enum()
        std_method: StandardizationMethod | None = self.ui.std_method.current_enum()
        self.sig_run_processing.emit(
            ProcessingRequest(
                filter=self.get_filter_params(sf_method) if sf_method is not None else None,
                standardize=self.get_std_params(std_method) if std_method is not None else None,
            )
        )

    def get_filter_params(self, sf_method: FilterMethod) -> SignalFilterKwargs:
        """
        The custom filter inputs as keyword arguments for `signal_processing.filter_signal`.

        A window size at the spin box minimum is sent as `"default"`, which lets neurokit2 pick its own window.
        Cutoffs of 0 are sent as given; `filter_signal` turns them into `None` (no cutoff on that side).
        """
        window = self.ui.sf_window_size
        if window.value() == window.minimum():
            window_size = "default"
        else:
            window_size = window.intValue()
        return {
            "lowcut": self.ui.sf_lower_cutoff.floatValue(),
            "highcut": self.ui.sf_upper_cutoff.floatValue(),
            "method": sf_method,
            "order": self.ui.sf_order.intValue(),
            "window_size": window_size,
            "powerline": self.ui.sf_powerline.floatValue(),
        }

    def get_std_params(self, std_method: StandardizationMethod) -> SignalStandardizeKwargs:
        """The standardization inputs as keyword arguments for `Section.standardize_signal`."""
        return {
            "method": std_method,
            "robust": std_method == StandardizationMethod.ZScoreRobust,
            "window_size": self.ui.std_window_size.intValue() if self.ui.std_rolling_window.isChecked() else None,
        }

    @QtCore.Slot()
    def run_peak_detection(self) -> None:
        """Emits a `PeakDetectionRequest` for the selected method; nothing happens when no method is selected."""
        request = self.get_peak_detection_request()
        if request is not None:
            self.sig_run_peak_detection.emit(request)

    def get_peak_detection_request(self) -> PeakDetectionRequest | None:
        """The currently selected peak detection method and its parameters, or `None` if no method is selected."""
        peak_method: PeakDetectionAlgorithm | None = self.ui.peak_method.current_enum()
        if peak_method is None:
            return None
        return PeakDetectionRequest(method=peak_method, params=self.get_peak_detection_params(peak_method))

    @QtCore.Slot(int)
    def _on_peak_method_changed(self, index: int) -> None:
        """Shows the parameter page of the selected method; methods without parameters share a placeholder page."""
        peak_method: PeakDetectionAlgorithm | None = self.ui.peak_method.current_enum()
        if peak_method == PeakDetectionAlgorithm.PPG_Elgendi:
            self.ui.stacked_widget_peak.setCurrentWidget(self.ui.page_peak_ppg_elgendi)
        elif peak_method == PeakDetectionAlgorithm.ECG_NeuroKit:
            self.ui.stacked_widget_peak.setCurrentWidget(self.ui.page_peak_ecg_nk)
        elif peak_method == PeakDetectionAlgorithm.ECG_Promac:
            self.ui.stacked_widget_peak.setCurrentWidget(self.ui.page_peak_ecg_promac)
        elif peak_method == PeakDetectionAlgorithm.ECG_Emrich_2023:
            self.ui.stacked_widget_peak.setCurrentWidget(self.ui.page_peak_ecg_emrich)
        elif peak_method == PeakDetectionAlgorithm.ECG_Gamboa_2008:
            self.ui.stacked_widget_peak.setCurrentWidget(self.ui.page_peak_ecg_gamboa)
        elif peak_method == PeakDetectionAlgorithm.LocalMaxima:
            self.ui.stacked_widget_peak.setCurrentWidget(self.ui.page_peak_localmax)
        elif peak_method == PeakDetectionAlgorithm.LocalMinima:
            self.ui.stacked_widget_peak.setCurrentWidget(self.ui.page_peak_localmin)
        elif peak_method == PeakDetectionAlgorithm.SlopeGatedMaxima:
            self.ui.stacked_widget_peak.setCurrentWidget(getattr(self.ui, "page_peak_slopemax"))
        elif peak_method == PeakDetectionAlgorithm.SlopeGatedMinima:
            self.ui.stacked_widget_peak.setCurrentWidget(getattr(self.ui, "page_peak_slopemin"))
        elif peak_method == PeakDetectionAlgorithm.ECG_XQRS:
            self.ui.stacked_widget_peak.setCurrentWidget(self.ui.page_peak_xqrs)
        else:
            self.ui.stacked_widget_peak.setCurrentWidget(self.ui.page_peak_no_params)

    def get_peak_detection_params(self, method: PeakDetectionAlgorithm) -> PeakDetectionAlgorithmParameters | None:
        """
        The parameter inputs of `method` as the typed dictionary `peak_detection.find_peaks` expects.

        `None` for methods without adjustable parameters. The local-extrema methods use the radius both as search
        radius and as minimum peak distance.
        """
        peak_params = None
        if method == PeakDetectionAlgorithm.PPG_Elgendi:
            peak_params = PeaksPPGElgendi(
                peakwindow=self.ui.peak_ppg_elgendi_peakwindow.floatValue(),
                beatwindow=self.ui.peak_ppg_elgendi_beatwindow.floatValue(),
                beatoffset=self.ui.peak_ppg_elgendi_beatoffset.floatValue(),
                mindelay=self.ui.peak_ppg_elgendi_mindelay.floatValue(),
            )
        elif method == PeakDetectionAlgorithm.ECG_NeuroKit:
            peak_params = PeaksECGNeuroKit(
                smoothwindow=self.ui.peak_ecg_nk_smoothwindow.floatValue(),
                avgwindow=self.ui.peak_ecg_nk_avgwindow.floatValue(),
                gradthreshweight=self.ui.peak_ecg_nk_gradthreshweight.floatValue(),
                minlenweight=self.ui.peak_ecg_nk_minlenweight.floatValue(),
                mindelay=self.ui.peak_ecg_nk_mindelay.floatValue(),
            )
        elif method == PeakDetectionAlgorithm.ECG_Promac:
            peak_params = PeaksECGPromac(
                threshold=self.ui.peak_ecg_promac_threshold.floatValue(),
                gaussian_sd=self.ui.peak_ecg_promac_gaussian_sd.intValue(),
            )
        elif method == PeakDetectionAlgorithm.ECG_Gamboa_2008:
            peak_params = PeaksECGGamboa(tol=self.ui.peak_ecg_gamboa_tol.floatValue())
        elif method == PeakDetectionAlgorithm.ECG_Emrich_2023:
            peak_params = PeaksECGEmrich(
                window_seconds=self.ui.peak_ecg_emrich_window_seconds.floatValue(),
                window_overlap=self.ui.peak_ecg_emrich_window_overlap.floatValue(),
                accelerated=self.ui.peak_ecg_emrich_accelerated.isChecked(),
            )
        elif method == PeakDetectionAlgorithm.LocalMaxima:
            radius = min_distance = self.ui.peak_localmax_radius.intValue()
            peak_params = PeaksLocalMaxima(
                search_radius=radius,
                min_distance=min_distance,
                **self._threshold_params("localmax"),  # pyright: ignore[reportArgumentType]
            )

        elif method == PeakDetectionAlgorithm.LocalMinima:
            radius = min_distance = self.ui.peak_localmin_radius.intValue()
            peak_params = PeaksLocalMinima(
                search_radius=radius,
                min_distance=min_distance,
                **self._threshold_params("localmin"),  # pyright: ignore[reportArgumentType]
            )

        elif method == PeakDetectionAlgorithm.SlopeGatedMaxima:
            peak_params = self._slope_gated_params("slopemax")
        elif method == PeakDetectionAlgorithm.SlopeGatedMinima:
            peak_params = self._slope_gated_params("slopemin")

        elif method == PeakDetectionAlgorithm.ECG_XQRS:
            peak_dir: WFDBPeakDirection | None = self.ui.peak_xqrs_direction.current_enum()
            if peak_dir is None:
                peak_dir = WFDBPeakDirection.Up
            peak_params = PeaksECGXQRS(
                search_radius=self.ui.peak_xqrs_radius.intValue(),
                peak_dir=peak_dir,
                min_peak_distance=self.ui.peak_xqrs_min_dist.intValue(),
            )

        return peak_params

    def get_rate_params(self) -> RollingRateKwargs:
        """The rate tab inputs as keyword arguments for `section.compute_rate_rolling`."""
        return RollingRateKwargs(
            sec_new_window_every=self.ui.rate_every.intValue(),
            sec_window_length=self.ui.rate_period.intValue(),
            incomplete_window_method=IncompleteWindowMethod(self.ui.rate_handle_incomplete.currentData()),
        )


class InputsDock(QtWidgets.QDockWidget):
    """
    Dock window holding `ParameterInputs`. Shown on the Graph page only; disabled while the active section is
    locked or is the base section (`SVApp._update_lock_dependent_states`).
    """

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__("Parameter Inputs", parent=parent)
        self.setObjectName("DockWidgetParameterInputs")
        self.setAllowedAreas(QtCore.Qt.DockWidgetArea.AllDockWidgetAreas)
        self.setWindowIcon(QtGui.QIcon("://icons/Options.svg"))
        self.toggleViewAction().setIcon(QtGui.QIcon("://icons/Options.svg"))
        self.toggleViewAction().setToolTip("Show or hide the Parameter Inputs dock")

        self.ui = ParameterInputs()
        self.setWidget(self.ui)
