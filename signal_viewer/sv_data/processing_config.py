"""
Processing configurations: the recipe that turns a raw signal into peaks and a rate, as one object.

A `ProcessingConfig` holds the filter steps, the standardization, the detection steps (a peak detector followed by
any number of refinements, each with its parameters), the rate settings and, optionally, the settings of the double
beat check. `TEMPLATES` are the three read-only configurations shipped with the application; user configurations are
kept by `sv_data.config_store.ConfigStore`.

This module is also the single source for every parameter's default and range (`PEAK_PARAMS`, `REFINEMENT_PARAMS`,
`FILTER_PARAMS`, ...): `ParameterDialog` sets up its spin boxes from them, and `config_from_dict` validates a file
against them. Reading a file never raises for bad content; it returns the configuration (or `None`) together with a
list of `Issue`s, which is the compatibility check the GUI shows on import.

No Qt in here, so everything can be tested and used without an application.
"""

import datetime
import enum
import json
import os
import platform
import re
import uuid
from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Literal, cast

import attrs

from signal_viewer.enum_defs import (
    FilterMethod,
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    PeakDirection,
    PeakRefinementMethod,
    PeakThresholdMethod,
    RateComputationMethod,
    RiseThresholdMethod,
    StandardizationMethod,
    WFDBPeakDirection,
)
from signal_viewer.type_defs import (
    DoubleBeatSettings,
    PeakDetectionAlgorithmParameters,
    PeakDetectionRequest,
    PeakStep,
    PeakStepMethod,
    RateSettings,
    SignalFilterKwargs,
    SignalStandardizeKwargs,
)

CONFIG_FORMAT = "signal-viewer/processing-configuration"
"""Value of the `format` field of a configuration file."""

CONFIG_FORMAT_VERSION = 2
"""
Version written to `format_version`. A file with a higher number was written by a newer application.

Version 1 held one detection method (`peak_detection.method` and `.parameters`); version 2 holds the detection steps
(`peak_detection.steps`). Version 1 files are still read, see `_read_legacy_detection`.
"""

TEMPLATE_PREFIX = "template."
"""Ids starting with this belong to the built-in templates and cannot be saved over or deleted."""

_ENVIRONMENT_PACKAGES = ("signal-viewer", "neurokit2", "numpy", "scipy", "polars", "wfdb")

type Severity = Literal["error", "warning", "info"]
type ParamKind = Literal["float", "int", "bool", "enum"]


@attrs.frozen
class Issue:
    """
    One finding of a compatibility check.

    `error` means the object cannot be used, `warning` that it was adjusted while reading (the message says how),
    `info` that something differs without changing what was read. `path` names the field, e.g.
    `processing.filters[1].powerline`.
    """

    severity: Severity
    path: str
    message: str

    def __str__(self) -> str:
        where = f"{self.path}: " if self.path else ""
        return f"{self.severity.capitalize()}: {where}{self.message}"


def has_errors(issues: tuple[Issue, ...] | list[Issue]) -> bool:
    """Whether any of `issues` is an error."""
    return any(issue.severity == "error" for issue in issues)


@attrs.frozen
class ParamSpec:
    """
    Name, type, default and range of one parameter.

    `step` and `decimals` are what the spin box of the parameters dialog uses. `enum_class` is set for `kind="enum"`.
    """

    name: str
    kind: ParamKind
    default: Any
    minimum: float | None = None
    maximum: float | None = None
    step: float = 1
    decimals: int = 0
    enum_class: type[enum.StrEnum] | None = None


def _float(name: str, minimum: float, maximum: float, step: float, default: float, decimals: int) -> ParamSpec:
    return ParamSpec(name, "float", default, minimum, maximum, step, decimals)


def _int(name: str, minimum: int, maximum: int, step: int, default: int) -> ParamSpec:
    return ParamSpec(name, "int", default, minimum, maximum, step, 0)


_PEAK_PARAMS_WITH_INPUTS: dict[PeakDetectionAlgorithm, tuple[ParamSpec, ...]] = {
    PeakDetectionAlgorithm.PPG_Elgendi: (
        _float("peakwindow", 0.05, 5.0, 0.001, 0.111, 3),
        _float("beatwindow", 0.1, 5.0, 0.001, 0.667, 3),
        _float("beatoffset", 0.0, 1.0, 0.01, 0.02, 2),
        _float("mindelay", 0.0, 10.0, 0.01, 0.3, 2),
    ),
    # The dialog replaces the radius default with half the sampling rate once a file is loaded.
    PeakDetectionAlgorithm.LocalMaxima: (_int("search_radius", 1, 10_000, 10, 111),),
    PeakDetectionAlgorithm.LocalMinima: (_int("search_radius", 1, 10_000, 10, 111),),
    PeakDetectionAlgorithm.ECG_XQRS: (
        _int("search_radius", 5, 99_999, 1, 90),
        ParamSpec("peak_dir", "enum", WFDBPeakDirection.Up, enum_class=WFDBPeakDirection),
        _int("min_peak_distance", 0, 100_000, 1, 10),
    ),
    PeakDetectionAlgorithm.ECG_NeuroKit: (
        _float("smoothwindow", 0.01, 10.0, 0.01, 0.01, 2),
        _float("avgwindow", 0.01, 10.0, 0.01, 0.75, 2),
        _float("gradthreshweight", 0.1, 10.0, 0.1, 1.5, 1),
        _float("minlenweight", 0.01, 10.0, 0.01, 0.3, 2),
        _float("mindelay", 0.01, 10.0, 0.01, 0.3, 2),
    ),
    PeakDetectionAlgorithm.ECG_Gamboa_2008: (_float("tol", 0.001, 0.01, 0.001, 0.002, 3),),
    PeakDetectionAlgorithm.ECG_Emrich_2023: (
        _float("window_seconds", 1.0, 100.0, 0.1, 2.0, 1),
        _float("window_overlap", 0.01, 1.0, 0.01, 0.5, 2),
        ParamSpec("accelerated", "bool", True),
    ),
    PeakDetectionAlgorithm.ECG_Promac: (
        _float("threshold", 0.0, 1.0, 0.01, 0.33, 2),
        _int("gaussian_sd", 0, 100_000, 1, 100),
    ),
}

PEAK_PARAMS: dict[PeakDetectionAlgorithm, tuple[ParamSpec, ...]] = {
    method: _PEAK_PARAMS_WITH_INPUTS.get(method, ()) for method in PeakDetectionAlgorithm
}
"""The adjustable parameters of every peak detector, in dialog order. Empty for methods without parameters."""

_DIRECTION = ParamSpec("direction", "enum", PeakDirection.Up, enum_class=PeakDirection)

REFINEMENT_PARAMS: dict[PeakRefinementMethod, tuple[ParamSpec, ...]] = {
    PeakRefinementMethod.AmplitudeThreshold: (
        _DIRECTION,
        ParamSpec("method", "enum", PeakThresholdMethod.PercentOfTypicalPeak, enum_class=PeakThresholdMethod),
        _float("value", -1_000_000, 1_000_000, 1, 35.0, 3),
        _float("fixed_minimum", -1_000_000, 1_000_000, 1, 0.0, 3),
        _float("reference_window", 0, 86_400, 10, 0.0, 0),
        _float("prominence_window", 0.05, 600, 0.1, 2.0, 2),
    ),
    PeakRefinementMethod.SlopeGate: (
        _DIRECTION,
        _float("max_rise_time", 0.05, 600, 0.1, 2.0, 2),
        ParamSpec("rise_method", "enum", RiseThresholdMethod.PercentOfTypicalRise, enum_class=RiseThresholdMethod),
        _float("rise_value", 0, 1_000_000, 1, 40.0, 3),
        _float("rise_fixed", 0, 1_000_000, 1, 0.0, 3),
        _float("rise_window", 0, 86_400, 10, 0.0, 0),
        _float("min_slope", 0, 1_000_000_000, 1, 0.0, 3),
        _float("pair_distance", 0, 600, 0.1, 0.0, 2),
        _float("pair_ratio", 0, 1, 0.05, 0.8, 2),
    ),
    # The dialog replaces the distance default with half the sampling rate once a file is loaded, like the radius.
    PeakRefinementMethod.MergeClosePeaks: (_int("min_distance", 1, 10_000, 10, 111),),
}
"""
The parameters of every refinement step, in dialog order. A configuration always holds all of them; which ones the
chosen sub-method reads is in `THRESHOLD_METHOD_USES` and `RISE_METHOD_USES`.
"""

THRESHOLD_METHOD_USES: dict[PeakThresholdMethod, frozenset[str]] = {
    PeakThresholdMethod.FixedValue: frozenset({"value"}),
    PeakThresholdMethod.PercentOfRange: frozenset({"value", "fixed_minimum", "reference_window"}),
    PeakThresholdMethod.PercentOfTypicalPeak: frozenset({"value", "fixed_minimum", "reference_window"}),
    PeakThresholdMethod.PercentOfMedianProminence: frozenset(
        {"value", "fixed_minimum", "reference_window", "prominence_window"}
    ),
    PeakThresholdMethod.MedianPlusMAD: frozenset({"value", "fixed_minimum"}),
}
"""Which amplitude threshold parameters each threshold method reads, mirroring `peak_detection.threshold_peaks`."""

THRESHOLD_START_VALUES: dict[PeakThresholdMethod, float] = {
    PeakThresholdMethod.PercentOfRange: 30,
    PeakThresholdMethod.PercentOfTypicalPeak: 35,
    PeakThresholdMethod.PercentOfMedianProminence: 30,
    PeakThresholdMethod.MedianPlusMAD: 5,
}
"""
A sensible `value` for each relative threshold method. The dialog puts it in when the method is chosen, because the
value means something else for every method (a percentage, a factor). A fixed value has no general starting point.
"""

RISE_METHOD_USES: dict[RiseThresholdMethod, frozenset[str]] = {
    RiseThresholdMethod.Off: frozenset(),
    RiseThresholdMethod.FixedValue: frozenset({"rise_value"}),
    RiseThresholdMethod.PercentOfTypicalRise: frozenset({"rise_value", "rise_fixed", "rise_window"}),
}
"""Which of the three rise parameters each rise method reads, mirroring `peak_detection.slope_gate_peaks`."""

RISE_START_VALUES: dict[RiseThresholdMethod, float] = {RiseThresholdMethod.PercentOfTypicalRise: 40}
"""A sensible `rise_value` per rise method, like `THRESHOLD_START_VALUES`."""

LOCAL_EXTREMA_DETECTORS = frozenset({PeakDetectionAlgorithm.LocalMaxima, PeakDetectionAlgorithm.LocalMinima})
"""The detectors that return every sample of a flat top, and therefore go together with a merge step."""

FILTER_PARAMS: dict[str, ParamSpec] = {
    "lowcut": _float("lowcut", 0, 100_000, 0.1, 0.5, 1),
    "highcut": _float("highcut", 0, 100_000, 0.1, 8.0, 1),
    "order": _int("order", 1, 10, 1, 3),
    "window_size": _int("window_size", 5, 1_000_000, 10, 100),
    "powerline": _float("powerline", 0, 100_000, 0.1, 50.0, 1),
}
"""
The parameters of a filter step. In a configuration a cutoff may also be `None` (no cutoff on that side; 0 in the
dialog) and `window_size` may be `"default"` (neurokit2 chooses; the spin box minimum in the dialog).
"""

_CUTOFFS_AND_ORDER = frozenset({"lowcut", "highcut", "order"})

FILTER_METHOD_USES: dict[FilterMethod, frozenset[str]] = {
    FilterMethod.Butterworth: _CUTOFFS_AND_ORDER,
    FilterMethod.ButterworthLegacy: _CUTOFFS_AND_ORDER,
    FilterMethod.ButterworthZI: _CUTOFFS_AND_ORDER,
    FilterMethod.Bessel: _CUTOFFS_AND_ORDER,
    FilterMethod.FIR: frozenset({"lowcut", "highcut", "window_size"}),
    FilterMethod.SavGol: frozenset({"order", "window_size"}),
    FilterMethod.Powerline: frozenset({"powerline"}),
}
"""Which of `FILTER_PARAMS` each filter method reads, mirroring `neurokit2.signal_filter`."""

STANDARDIZATION_WINDOW = _int("window_size", 5, 999_999, 2, 100)
"""The rolling-window length of the z-score, in samples. `None` in a configuration means the whole section."""

RATE_WINDOW_LENGTH = _int("window_length", 1, 10_000, 1, 60)
RATE_STEP = _int("step", 1, 600, 1, 10)

DOUBLE_BEAT_PARAMS: tuple[ParamSpec, ...] = (
    _float("window_length", 5, 3600, 5, 60.0, 0),
    _float("height_difference", 0, 500, 1, 15.0, 1),
    _float("spacing_difference", 0, 500, 1, 10.0, 1),
    _float("irregularity", 0, 1000, 5, 20.0, 1),
    _float("rate_factor", 0, 10, 0.05, 1.25, 2),
    _float("neighbourhood", 60, 86_400, 60, 1800.0, 0),
)
"""
The parameters of the double beat check (`DoubleBeatSettings`), in dialog order: the two durations in seconds, the
three thresholds in percent. A threshold or a rate factor of 0 switches its mark off.
"""


def default_filter_step(method: FilterMethod) -> SignalFilterKwargs:
    """A filter step for `method` with the default of every parameter the method uses."""
    step: dict[str, Any] = {"method": method}
    for name, spec in FILTER_PARAMS.items():
        if name in FILTER_METHOD_USES[method]:
            step[name] = spec.default
    return cast(SignalFilterKwargs, step)


def default_peak_params(method: PeakDetectionAlgorithm) -> PeakDetectionAlgorithmParameters | None:
    """The default parameters of the detector `method`, or `None` for a method without parameters."""
    specs = PEAK_PARAMS[method]
    if not specs:
        return None
    return cast(PeakDetectionAlgorithmParameters, {spec.name: spec.default for spec in specs})


def peak_step_specs(method: PeakStepMethod) -> tuple[ParamSpec, ...]:
    """The parameters of a detection step with `method`, detector or refinement, in dialog order."""
    if isinstance(method, PeakRefinementMethod):
        return REFINEMENT_PARAMS[method]
    return PEAK_PARAMS[method]


def default_peak_step(method: PeakStepMethod, direction: PeakDirection | None = None) -> PeakStep:
    """
    A detection step for `method` with the default of every parameter. `direction` replaces the default of a
    refinement's direction parameter (see `direction_of`); steps without one ignore it.
    """
    specs = peak_step_specs(method)
    if not specs:
        return PeakStep(method, None)
    params = {spec.name: spec.default for spec in specs}
    if direction is not None and "direction" in params:
        params["direction"] = direction
    return PeakStep(method, params)


def peak_step_uses(step: PeakStep) -> frozenset[str]:
    """
    The names of the parameters that take effect in `step`. All of them, except for an amplitude threshold and a
    slope gate, whose sub-method (`method`, `rise_method`) leaves some of them unused. The pair ratio counts as
    unused while the pair rule is off (`pair_distance` 0).
    """
    names = {spec.name for spec in peak_step_specs(step.method)}
    params = step.params or {}
    if step.method == PeakRefinementMethod.AmplitudeThreshold:
        unused = {"value", "fixed_minimum", "reference_window", "prominence_window"}
        try:
            unused -= THRESHOLD_METHOD_USES[PeakThresholdMethod(params.get("method"))]
        except ValueError:
            unused = set()
        names -= unused
    elif step.method == PeakRefinementMethod.SlopeGate:
        unused = {"rise_value", "rise_fixed", "rise_window"}
        try:
            unused -= RISE_METHOD_USES[RiseThresholdMethod(params.get("rise_method"))]
        except ValueError:
            unused = set()
        names -= unused
        if not params.get("pair_distance"):
            names.discard("pair_ratio")
    return frozenset(names)


def direction_of(detector: PeakStepMethod) -> PeakDirection:
    """The direction of the peaks `detector` finds: `Down` for the local minima, `Up` for everything else."""
    return PeakDirection.Down if detector == PeakDetectionAlgorithm.LocalMinima else PeakDirection.Up


def merge_step_for(detector: PeakStep) -> PeakStep | None:
    """
    The merge step that turns the flat tops a local-extrema `detector` returns into single peaks: peaks closer than
    its search radius are merged. `None` for every other detector. Before detection steps existed the merge was
    part of these two detectors, so the pair reproduces their former result.
    """
    if detector.method not in LOCAL_EXTREMA_DETECTORS:
        return None
    default = PEAK_PARAMS[PeakDetectionAlgorithm.LocalMaxima][0].default
    radius = (detector.params or {}).get("search_radius", default)
    return PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": radius})


def default_detection(method: PeakDetectionAlgorithm) -> PeakDetectionRequest:
    """
    The detection steps a new configuration starts with for the detector `method`: the detector with its default
    parameters and, for the local-extrema detectors, the merge step that goes with it (`merge_step_for`).
    """
    detector = default_peak_step(method)
    merge = merge_step_for(detector)
    return PeakDetectionRequest.of(detector) if merge is None else PeakDetectionRequest.of(detector, merge)


def utc_now() -> str:
    """The current time as an ISO 8601 string in UTC, to the second."""
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def new_config_id() -> str:
    """A fresh id for a user configuration."""
    return uuid.uuid4().hex


def current_environment() -> dict[str, str]:
    """Versions of Python and of the packages that compute results, as recorded in saved files."""
    environment = {"python": platform.python_version()}
    for package in _ENVIRONMENT_PACKAGES:
        try:
            environment[package.replace("-", "_")] = version(package)
        except PackageNotFoundError:
            continue
    return environment


@attrs.frozen
class ProcessingConfig:
    """
    Everything between the raw signal of a section and its result.

    `filters` are applied in order to the raw signal, then `standardization`, then the steps of `detection` run on
    the outcome (a detector, then its refinements) and `rate` turns the peaks into a rate. With `double_beat_check`
    the peaks are also rated by the double beat check, which marks stretches and changes no peak. `based_on` names
    the template a user configuration was derived from.
    `environment` holds the package versions at the last save (`current_environment`).
    """

    id: str
    name: str
    detection: PeakDetectionRequest
    filters: tuple[SignalFilterKwargs, ...] = ()
    standardization: SignalStandardizeKwargs | None = None
    rate: RateSettings = attrs.field(factory=RateSettings)
    double_beat_check: DoubleBeatSettings | None = None
    description: str = ""
    based_on: str | None = None
    created: str = attrs.field(factory=utc_now)
    modified: str = attrs.field(factory=utc_now)
    environment: Mapping[str, str] = attrs.field(factory=dict)

    @property
    def is_template(self) -> bool:
        """Whether this is one of the built-in, read-only templates."""
        return self.id.startswith(TEMPLATE_PREFIX)

    def same_recipe(self, other: ProcessingConfig) -> bool:
        """
        Whether both produce the same result: equal steps, detection, rate and double beat check, whatever their
        names and dates.
        """
        return (
            self.filters == other.filters
            and self.standardization == other.standardization
            and self.detection == other.detection
            and self.rate == other.rate
            and self.double_beat_check == other.double_beat_check
        )

    def derive(self, name: str) -> ProcessingConfig:
        """A new user configuration with this recipe, a fresh id and `name`. Remembers the template it came from."""
        now = utc_now()
        return attrs.evolve(
            self,
            id=new_config_id(),
            name=name,
            based_on=self.id if self.is_template else self.based_on,
            created=now,
            modified=now,
            environment=current_environment(),
        )


_TEMPLATE_DATE = "2026-12-02T00:00:00+00:00"


def _template(
    key: str,
    name: str,
    description: str,
    filters: tuple[SignalFilterKwargs, ...],
    method: PeakDetectionAlgorithm,
) -> ProcessingConfig:
    return ProcessingConfig(
        id=f"{TEMPLATE_PREFIX}{key}",
        name=name,
        description=description,
        filters=filters,
        detection=default_detection(method),
        created=_TEMPLATE_DATE,
        modified=_TEMPLATE_DATE,
    )


TEMPLATE_PPG_ELGENDI = _template(
    "ppg_elgendi",
    "PPG Elgendi",
    "Photoplethysmogram: band-pass 0.5 to 8 Hz, systolic peak detector of Elgendi et al. (2013).",
    ({"method": FilterMethod.Butterworth, "lowcut": 0.5, "highcut": 8.0, "order": 3},),
    PeakDetectionAlgorithm.PPG_Elgendi,
)
TEMPLATE_ECG_NEUROKIT = _template(
    "ecg_neurokit",
    "ECG NeuroKit",
    "ECG: high-pass 0.5 Hz and 50 Hz powerline filter, neurokit2's gradient-based R-peak detector.",
    (
        {"method": FilterMethod.Butterworth, "lowcut": 0.5, "highcut": None, "order": 5},
        {"method": FilterMethod.Powerline, "powerline": 50.0},
    ),
    PeakDetectionAlgorithm.ECG_NeuroKit,
)
TEMPLATE_ECG_EMRICH = _template(
    "ecg_emrich",
    "ECG Emrich",
    "ECG: high-pass 4 Hz, visibility-graph R-peak detector of Emrich et al. (2023).",
    ({"method": FilterMethod.Butterworth, "lowcut": 4.0, "highcut": None, "order": 2},),
    PeakDetectionAlgorithm.ECG_Emrich_2023,
)

TEMPLATES: tuple[ProcessingConfig, ...] = (TEMPLATE_PPG_ELGENDI, TEMPLATE_ECG_NEUROKIT, TEMPLATE_ECG_EMRICH)
"""The configurations shipped with the application. Their numbers are those of the former built-in pipelines."""

DEFAULT_CONFIG_ID = TEMPLATE_PPG_ELGENDI.id


# --- Describing ------------------------------------------------------------------------------------------------------


def _number(value: float) -> str:
    return f"{value:g}"


def describe_filter_step(step: SignalFilterKwargs) -> str:
    """One line naming what a filter step does, e.g. "Butterworth band-pass 0.5 to 8 Hz, order 3"."""
    method = FilterMethod(step.get("method", FilterMethod.Butterworth))
    uses = FILTER_METHOD_USES[method]
    parts: list[str] = []

    if method == FilterMethod.Powerline:
        return f"{method.name} {_number(step.get('powerline', FILTER_PARAMS['powerline'].default))} Hz"

    head = method.name
    if "lowcut" in uses:
        low = step.get("lowcut") or None
        high = step.get("highcut") or None
        if low is not None and high is not None:
            kind = "band-pass" if low < high else "band-stop"
            head += f" {kind} {_number(min(low, high))} to {_number(max(low, high))} Hz"
        elif low is not None:
            head += f" high-pass {_number(low)} Hz"
        elif high is not None:
            head += f" low-pass {_number(high)} Hz"
        else:
            head += " without cutoff"
    parts.append(head)
    if "order" in uses:
        parts.append(f"order {step.get('order', FILTER_PARAMS['order'].default)}")
    if "window_size" in uses:
        window = step.get("window_size", "default")
        parts.append("default window" if window == "default" else f"window {window} samples")
    return ", ".join(parts)


_THRESHOLD_PHRASES: dict[PeakThresholdMethod, str] = {
    PeakThresholdMethod.FixedValue: "fixed value {value}",
    PeakThresholdMethod.PercentOfRange: "{value} % of range",
    PeakThresholdMethod.PercentOfTypicalPeak: "{value} % of typical peak",
    PeakThresholdMethod.PercentOfMedianProminence: "{value} % of median prominence",
    PeakThresholdMethod.MedianPlusMAD: "median + {value} MAD",
}


def describe_peak_step(step: PeakStep) -> str:
    """
    One line naming what a detection step does, e.g. "LocalMaxima, radius 50 samples" or "Amplitude threshold: 35 %
    of typical peak". Parameters the step's sub-method does not use are left out.
    """
    params = step.params or {}
    uses = peak_step_uses(step)

    def value_of(name: str) -> Any:
        specs = {spec.name: spec for spec in peak_step_specs(step.method)}
        return params.get(name, specs[name].default)

    if step.method in LOCAL_EXTREMA_DETECTORS:
        return f"{step.method.name}, radius {value_of('search_radius')} samples"
    if step.is_detector:
        return step.method.name

    if step.method == PeakRefinementMethod.MergeClosePeaks:
        return f"Merge peaks closer than {value_of('min_distance')} samples"

    parts: list[str] = []
    if step.method == PeakRefinementMethod.AmplitudeThreshold:
        try:
            phrase = _THRESHOLD_PHRASES[PeakThresholdMethod(value_of("method"))]
        except ValueError:
            phrase = "{value}"
        parts.append("Amplitude threshold: " + phrase.format(value=_number(value_of("value"))))
        if "fixed_minimum" in uses and value_of("fixed_minimum"):
            parts.append(f"at least {_number(value_of('fixed_minimum'))}")
        if "reference_window" in uses and value_of("reference_window"):
            parts.append(f"{_number(value_of('reference_window'))} s window")
    else:
        rise_time = _number(value_of("max_rise_time"))
        if "rise_value" not in uses:
            head = f"Slope gate: any rise within {rise_time} s"
        elif "rise_window" in uses:
            head = f"Slope gate: rise of {_number(value_of('rise_value'))} % of typical within {rise_time} s"
        else:
            head = f"Slope gate: rise of {_number(value_of('rise_value'))} within {rise_time} s"
        parts.append(head)
        if "rise_fixed" in uses and value_of("rise_fixed"):
            parts.append(f"at least {_number(value_of('rise_fixed'))}")
        if "rise_window" in uses and value_of("rise_window"):
            parts.append(f"{_number(value_of('rise_window'))} s window")
        if value_of("min_slope"):
            parts.append(f"slope {_number(value_of('min_slope'))}/s")
        if value_of("pair_distance"):
            parts.append(f"pairs within {_number(value_of('pair_distance'))} s")
    if PeakDirection(value_of("direction")) == PeakDirection.Down:
        parts.append("valleys")
    return ", ".join(parts)


def describe_config(config: ProcessingConfig) -> str:
    """A few short sentences naming the steps, the detection and the rate settings of `config`."""
    steps = "; ".join(describe_filter_step(step) for step in config.filters) or "no filter"
    lines = [f"Filter: {steps}."]
    if config.standardization is not None:
        method = StandardizationMethod(config.standardization.get("method") or StandardizationMethod.ZScore)
        window = config.standardization.get("window_size")
        lines.append(f"Standardization: {method.name}" + (f", rolling window {window} samples." if window else "."))
    lines.append("Detection: " + "; ".join(describe_peak_step(step) for step in config.detection.steps) + ".")
    if config.rate.method == RateComputationMethod.RollingWindow:
        lines.append(f"Rate: {config.rate.window_length} s window every {config.rate.step} s.")
    else:
        lines.append("Rate: instantaneous.")
    if config.double_beat_check is not None:
        lines.append(f"Double beat check: {_number(config.double_beat_check.window_length)} s windows.")
    return " ".join(lines)


def slugify(name: str) -> str:
    """`name` reduced to letters, digits, `-` and `_`, for use in a file name."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_")
    return slug or "configuration"


# --- Writing ---------------------------------------------------------------------------------------------------------


def _plain(value: object) -> object:
    """Enum members as their values, so the dictionary holds JSON types only."""
    return value.value if isinstance(value, enum.Enum) else value


def config_to_dict(config: ProcessingConfig) -> dict[str, Any]:
    """`config` as the dictionary a configuration file holds. See `doc/reference/configuration_file.html`."""
    standardization: dict[str, Any] | None = None
    if config.standardization is not None:
        method = config.standardization.get("method")
        if method is None:
            method = (
                StandardizationMethod.ZScoreRobust
                if config.standardization.get("robust")
                else StandardizationMethod.ZScore
            )
        standardization = {"method": _plain(method), "window_size": config.standardization.get("window_size")}

    return {
        "format": CONFIG_FORMAT,
        "format_version": CONFIG_FORMAT_VERSION,
        "id": config.id,
        "name": config.name,
        "description": config.description,
        "based_on": config.based_on,
        "created": config.created,
        "modified": config.modified,
        "environment": dict(config.environment),
        "processing": {
            "filters": [{key: _plain(value) for key, value in step.items()} for step in config.filters],
            "standardization": standardization,
        },
        "peak_detection": {"steps": [dict(step.to_dict()) for step in config.detection.steps]},
        "rate": {
            "method": config.rate.method.value,
            "window_length": config.rate.window_length,
            "step": config.rate.step,
            "incomplete_windows": config.rate.incomplete_windows.value,
        },
        "double_beat_check": None if config.double_beat_check is None else dict(config.double_beat_check.to_dict()),
    }


def write_json_atomic(data: Mapping[str, Any], path: Path | str) -> None:
    """Writes `data` as JSON next to `path` and moves it into place, so a failed write leaves the old file intact."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def write_config_file(config: ProcessingConfig, path: Path | str) -> None:
    """Writes `config` to `path` as a configuration file."""
    write_json_atomic(config_to_dict(config), path)


# --- Reading and checking --------------------------------------------------------------------------------------------


@attrs.frozen
class ConfigReadResult:
    """Outcome of reading a configuration: `config` is `None` when `issues` holds an error."""

    config: ProcessingConfig | None
    issues: tuple[Issue, ...] = ()

    @property
    def ok(self) -> bool:
        """Whether a configuration was read without any error."""
        return self.config is not None


class _Reader:
    """Collects the issues of one read and offers the checked accessors the `_read_*` functions share."""

    def __init__(self) -> None:
        self.issues: list[Issue] = []

    def error(self, path: str, message: str) -> None:
        self.issues.append(Issue("error", path, message))

    def warning(self, path: str, message: str) -> None:
        self.issues.append(Issue("warning", path, message))

    def info(self, path: str, message: str) -> None:
        self.issues.append(Issue("info", path, message))

    def unknown_keys(self, data: Mapping[str, Any], known: frozenset[str] | set[str], path: str) -> None:
        for key in data:
            if key not in known:
                where = f"{path}.{key}" if path else str(key)
                self.warning(where, "This field does not exist in this version and is ignored.")

    def mapping(self, value: object, path: str) -> dict[str, Any] | None:
        if isinstance(value, dict):
            return cast(dict[str, Any], value)
        self.error(path, f"Expected an object, found {type(value).__name__}.")
        return None

    def text(self, data: Mapping[str, Any], key: str, path: str, default: str) -> str:
        value = data.get(key, default)
        if isinstance(value, str):
            return value
        self.warning(f"{path}{key}", f"Expected text, found {type(value).__name__}. Replaced by '{default}'.")
        return default

    def member[E: enum.StrEnum](self, enum_class: type[E], value: object, path: str, what: str) -> E | None:
        if isinstance(value, str):
            try:
                return enum_class(value)
            except ValueError:
                pass
        self.error(path, f"The {what} {value!r} does not exist in this version.")
        return None

    def number(self, spec: ParamSpec, value: object, path: str) -> Any | None:
        """`value` checked against `spec`: converted, clamped (with a warning) or `None` after an error."""
        if spec.kind == "bool":
            if isinstance(value, bool):
                return value
            self.error(path, f"Expected true or false, found {value!r}.")
            return None
        if spec.kind == "enum":
            assert spec.enum_class is not None
            return self.member(spec.enum_class, value, path, "value")

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            self.error(path, f"Expected a number, found {value!r}.")
            return None
        number: float = value
        if spec.kind == "int":
            if isinstance(number, float) and not number.is_integer():
                self.error(path, f"Expected a whole number, found {value!r}.")
                return None
            number = int(number)
        else:
            number = float(number)

        if spec.minimum is not None and number < spec.minimum:
            self.warning(path, f"{_number(number)} is below the minimum and was changed to {_number(spec.minimum)}.")
            number = type(number)(spec.minimum)
        elif spec.maximum is not None and number > spec.maximum:
            self.warning(path, f"{_number(number)} is above the maximum and was changed to {_number(spec.maximum)}.")
            number = type(number)(spec.maximum)
        return number


_MISSING = object()


def _read_filter_step(reader: _Reader, raw: object, path: str) -> SignalFilterKwargs | None:
    data = reader.mapping(raw, path)
    if data is None:
        return None
    method = reader.member(FilterMethod, data.get("method"), f"{path}.method", "filter method")
    if method is None:
        return None

    uses = FILTER_METHOD_USES[method]
    step: dict[str, Any] = {"method": method}
    failed = False
    for name, spec in FILTER_PARAMS.items():
        if name not in uses:
            continue
        where = f"{path}.{name}"
        value = data.get(name, _MISSING)
        if value is _MISSING:
            reader.warning(where, f"Missing; the default {spec.default!r} is used.")
            step[name] = spec.default
        elif name in ("lowcut", "highcut") and (value is None or value == 0):
            step[name] = None
        elif name == "window_size" and value == "default":
            step[name] = "default"
        else:
            checked = reader.number(spec, value, where)
            failed = failed or checked is None
            step[name] = checked

    for key in data:
        if key == "method" or key in uses:
            continue
        if key in FILTER_PARAMS:
            reader.warning(f"{path}.{key}", f"The {method.name} filter does not use this parameter; it is ignored.")
        else:
            reader.warning(f"{path}.{key}", "This field does not exist in this version and is ignored.")
    return None if failed else cast(SignalFilterKwargs, step)


def _read_standardization(reader: _Reader, raw: object, path: str) -> tuple[SignalStandardizeKwargs | None, bool]:
    """The standardization and whether reading it failed (`None` alone also means "no standardization")."""
    if raw is None:
        return None, False
    data = reader.mapping(raw, path)
    if data is None:
        return None, True
    reader.unknown_keys(data, {"method", "window_size"}, path)
    method = reader.member(StandardizationMethod, data.get("method"), f"{path}.method", "standardization method")
    if method is None:
        return None, True

    window = data.get("window_size")
    if window is not None:
        window = reader.number(STANDARDIZATION_WINDOW, window, f"{path}.window_size")
        if window is None:
            return None, True
    robust = method == StandardizationMethod.ZScoreRobust
    if robust and window is not None:
        reader.warning(f"{path}.window_size", "The robust z-score has no rolling window; the window is ignored.")
        window = None
    return {"method": method, "robust": robust, "window_size": window}, False


def _read_step_params(
    reader: _Reader, specs: tuple[ParamSpec, ...], raw: object, path: str
) -> tuple[dict[str, Any] | None, bool]:
    """
    The parameters of one detection step checked against `specs`, and whether reading them failed. The parameters
    are `None` (without a failure) for a method that has none.
    """
    params_data = reader.mapping(raw or {}, path)
    if params_data is None:
        return None, True
    reader.unknown_keys(params_data, {spec.name for spec in specs}, path)
    if not specs:
        return None, False

    params: dict[str, Any] = {}
    failed = False
    for spec in specs:
        where = f"{path}.{spec.name}"
        if spec.name not in params_data:
            reader.warning(where, f"Missing; the default {_plain(spec.default)!r} is used.")
            params[spec.name] = spec.default
            continue
        checked = reader.number(spec, params_data[spec.name], where)
        failed = failed or checked is None
        params[spec.name] = checked
    return (None, True) if failed else (params, False)


def _read_legacy_detection(reader: _Reader, data: dict[str, Any], path: str) -> PeakDetectionRequest | None:
    """
    The `peak_detection` block of a version 1 file: one detector as `method` and `parameters`.

    The two local-extrema detectors merged peaks closer than their radius in version 1. That merge is a step of its
    own now and is appended here, so the configuration finds the same peaks as before.
    """
    reader.unknown_keys(data, {"method", "parameters"}, path)
    if "method" not in data:
        reader.error(f"{path}.method", "Missing. A configuration needs a peak detection method.")
        return None
    method = reader.member(PeakDetectionAlgorithm, data["method"], f"{path}.method", "peak detection method")
    if method is None:
        return None
    params, failed = _read_step_params(reader, PEAK_PARAMS[method], data.get("parameters"), f"{path}.parameters")
    if failed:
        return None

    detector = PeakStep(method, params)
    merge = merge_step_for(detector)
    if merge is None:
        return PeakDetectionRequest.of(detector)
    reader.info(
        path,
        f"Version 1 configuration: the merging of close peaks that was part of {method.name} is now the separate "
        "step MergeClosePeaks, which was added. The peaks found are the same.",
    )
    return PeakDetectionRequest.of(detector, merge)


def _read_peak_step(reader: _Reader, raw: object, path: str, *, first: bool) -> PeakStep | None:
    data = reader.mapping(raw, path)
    if data is None:
        return None
    reader.unknown_keys(data, {"method", "parameters"}, path)
    value = data.get("method")
    method: PeakStepMethod | None = None
    if isinstance(value, str):
        for enum_class in (PeakDetectionAlgorithm, PeakRefinementMethod):
            try:
                method = enum_class(value)
            except ValueError:
                continue
            break
    if method is None:
        reader.error(f"{path}.method", f"The detection step method {value!r} does not exist in this version.")
        return None
    if first and isinstance(method, PeakRefinementMethod):
        reader.error(
            f"{path}.method",
            f"The first detection step has to be a peak detector; {method.name} refines the peaks of a detector.",
        )
        return None
    if not first and isinstance(method, PeakDetectionAlgorithm):
        reader.error(
            f"{path}.method",
            f"{method.name} is a peak detector. Only the first detection step can be one; later steps refine its "
            "peaks.",
        )
        return None

    params, failed = _read_step_params(reader, peak_step_specs(method), data.get("parameters"), f"{path}.parameters")
    return None if failed else PeakStep(method, params)


def _read_detection(reader: _Reader, raw: object, path: str, file_version: int) -> PeakDetectionRequest | None:
    data = reader.mapping(raw, path)
    if data is None:
        return None
    if file_version < 2:
        return _read_legacy_detection(reader, data, path)

    reader.unknown_keys(data, {"steps"}, path)
    raw_steps = data.get("steps", _MISSING)
    if raw_steps is _MISSING:
        reader.error(f"{path}.steps", "Missing. A configuration needs at least a peak detector as its first step.")
        return None
    if not isinstance(raw_steps, list):
        reader.error(f"{path}.steps", f"Expected a list, found {type(raw_steps).__name__}.")
        return None
    if not raw_steps:
        reader.error(f"{path}.steps", "Empty. A configuration needs at least a peak detector as its first step.")
        return None

    steps: list[PeakStep] = []
    failed = False
    for index, raw_step in enumerate(cast(list[object], raw_steps)):
        step = _read_peak_step(reader, raw_step, f"{path}.steps[{index}]", first=index == 0)
        if step is None:
            failed = True
        else:
            steps.append(step)
    return None if failed else PeakDetectionRequest(tuple(steps))


def _read_rate(reader: _Reader, raw: object, path: str) -> RateSettings | None:
    defaults = RateSettings()
    if raw is _MISSING:
        reader.warning(path, "Missing; the default rate settings are used.")
        return defaults
    data = reader.mapping(raw, path)
    if data is None:
        return None
    reader.unknown_keys(data, {"method", "window_length", "step", "incomplete_windows"}, path)

    failed = False
    values: dict[str, Any] = {}
    for key, enum_class, what in (
        ("method", RateComputationMethod, "rate method"),
        ("incomplete_windows", IncompleteWindowMethod, "way of handling incomplete windows"),
    ):
        if key not in data:
            reader.warning(f"{path}.{key}", f"Missing; the default {getattr(defaults, key).value!r} is used.")
            continue
        member = reader.member(enum_class, data[key], f"{path}.{key}", what)
        failed = failed or member is None
        values[key] = member
    for spec in (RATE_WINDOW_LENGTH, RATE_STEP):
        if spec.name not in data:
            reader.warning(f"{path}.{spec.name}", f"Missing; the default {spec.default!r} is used.")
            continue
        checked = reader.number(spec, data[spec.name], f"{path}.{spec.name}")
        failed = failed or checked is None
        values[spec.name] = checked
    return None if failed else attrs.evolve(defaults, **values)


def rate_from_dict(data: object, path: str = "rate") -> tuple[RateSettings | None, tuple[Issue, ...]]:
    """
    Reads rate settings from their dictionary form (`RateSettings.to_dict`), checked like the `rate` block of a
    configuration file. `None` with at least one error when a value cannot be used.
    """
    reader = _Reader()
    return _read_rate(reader, data, path), tuple(reader.issues)


def _read_double_beat_check(reader: _Reader, raw: object, path: str) -> tuple[DoubleBeatSettings | None, bool]:
    """
    The optional double beat check block and whether reading it failed. Missing or `null` means "no check", which is
    not a finding: the block was added after version 2 files were first written.
    """
    if raw is _MISSING or raw is None:
        return None, False
    if reader.mapping(raw, path) is None:
        return None, True
    params, failed = _read_step_params(reader, DOUBLE_BEAT_PARAMS, raw, path)
    if failed or params is None:
        return None, True
    return DoubleBeatSettings(**params), False


def double_beat_check_from_dict(
    data: object, path: str = "double_beat_check"
) -> tuple[DoubleBeatSettings | None, tuple[Issue, ...]]:
    """
    Reads the settings of the double beat check from their dictionary form (`DoubleBeatSettings.to_dict`), checked
    like the `double_beat_check` block of a configuration file. `None` without an error for `None` (no check), and
    `None` with at least one error when a value cannot be used.
    """
    reader = _Reader()
    return _read_double_beat_check(reader, data, path)[0], tuple(reader.issues)


def environment_issue(environment: Mapping[str, str]) -> Issue | None:
    """An `info` issue naming the packages whose version differs from the running one, or `None`."""
    current = current_environment()
    differing = [
        f"{name} {written} (here: {current[name]})"
        for name, written in environment.items()
        if name in current and current[name] != written
    ]
    if not differing:
        return None
    return Issue(
        "info", "environment", "Written with other versions: " + ", ".join(differing) + ". Results can differ slightly."
    )


def _read_environment(reader: _Reader, raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    environment = {str(key): str(value) for key, value in raw.items()}
    issue = environment_issue(environment)
    if issue is not None:
        reader.issues.append(issue)
    return environment


_TOP_LEVEL_KEYS = frozenset(
    {
        "format",
        "format_version",
        "id",
        "name",
        "description",
        "based_on",
        "created",
        "modified",
        "environment",
        "processing",
        "peak_detection",
        "rate",
        "double_beat_check",
    }
)


def config_from_dict(data: object) -> ConfigReadResult:
    """
    Reads a configuration from the dictionary form of a configuration file and checks it against this version.

    Never raises for bad content. Errors (wrong format, a method that no longer exists, a value of the wrong type)
    give `config=None`. Warnings name what was adjusted: an unknown field ignored, a missing parameter filled with
    its default, a value moved into the allowed range.
    """
    reader = _Reader()
    if not isinstance(data, dict):
        reader.error("", "Not a configuration: the file does not hold a JSON object.")
        return ConfigReadResult(None, tuple(reader.issues))
    raw = cast(dict[str, Any], data)

    if raw.get("format") != CONFIG_FORMAT:
        reader.error("format", f"Not a configuration file: expected {CONFIG_FORMAT!r}, found {raw.get('format')!r}.")
        return ConfigReadResult(None, tuple(reader.issues))
    file_version = raw.get("format_version")
    if isinstance(file_version, bool) or not isinstance(file_version, int) or file_version < 1:
        reader.error("format_version", f"Expected a version number, found {file_version!r}.")
        return ConfigReadResult(None, tuple(reader.issues))
    if file_version > CONFIG_FORMAT_VERSION:
        reader.error(
            "format_version",
            f"Version {file_version} was written by a newer application; this one reads up to "
            f"version {CONFIG_FORMAT_VERSION}.",
        )
        return ConfigReadResult(None, tuple(reader.issues))

    reader.unknown_keys(raw, _TOP_LEVEL_KEYS, "")

    filters: list[SignalFilterKwargs] = []
    standardization: SignalStandardizeKwargs | None = None
    failed = False
    processing = reader.mapping(raw.get("processing", {}), "processing")
    if processing is None:
        failed = True
    else:
        reader.unknown_keys(processing, {"filters", "standardization"}, "processing")
        raw_filters = processing.get("filters", [])
        if not isinstance(raw_filters, list):
            reader.error("processing.filters", f"Expected a list, found {type(raw_filters).__name__}.")
            failed = True
        else:
            for index, raw_step in enumerate(cast(list[object], raw_filters)):
                step = _read_filter_step(reader, raw_step, f"processing.filters[{index}]")
                if step is None:
                    failed = True
                else:
                    filters.append(step)
        standardization, std_failed = _read_standardization(
            reader, processing.get("standardization"), "processing.standardization"
        )
        failed = failed or std_failed

    if "peak_detection" not in raw:
        reader.error("peak_detection", "Missing. A configuration needs at least a peak detector.")
        detection = None
    else:
        detection = _read_detection(reader, raw["peak_detection"], "peak_detection", file_version)
    rate = _read_rate(reader, raw.get("rate", _MISSING), "rate")
    double_beat_check, check_failed = _read_double_beat_check(
        reader, raw.get("double_beat_check", _MISSING), "double_beat_check"
    )
    failed = failed or check_failed
    environment = _read_environment(reader, raw.get("environment"))

    if failed or detection is None or rate is None:
        return ConfigReadResult(None, tuple(reader.issues))

    config_id = raw.get("id")
    if not isinstance(config_id, str) or not config_id:
        config_id = new_config_id()
        reader.warning("id", "Missing; a new id was assigned.")
    based_on = raw.get("based_on")
    now = utc_now()
    config = ProcessingConfig(
        id=config_id,
        name=reader.text(raw, "name", "", "Unnamed configuration") or "Unnamed configuration",
        description=reader.text(raw, "description", "", ""),
        based_on=based_on if isinstance(based_on, str) else None,
        filters=tuple(filters),
        standardization=standardization,
        detection=detection,
        rate=rate,
        double_beat_check=double_beat_check,
        created=reader.text(raw, "created", "", now),
        modified=reader.text(raw, "modified", "", now),
        environment=environment,
    )
    return ConfigReadResult(config, tuple(reader.issues))


def read_json_file(path: Path | str) -> tuple[object, Issue | None]:
    """The parsed content of a JSON file, or `None` and an error issue when it cannot be read or parsed."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except OSError as e:
        return None, Issue("error", "", f"The file cannot be read: {e}")
    except ValueError as e:
        return None, Issue("error", "", f"The file is not valid JSON: {e}")


def read_config_file(path: Path | str) -> ConfigReadResult:
    """Reads and checks the configuration file at `path`. Unreadable files and invalid JSON are reported as errors."""
    data, issue = read_json_file(path)
    if issue is not None:
        return ConfigReadResult(None, (issue,))
    return config_from_dict(data)
