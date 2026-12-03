"""
Typed dictionaries and request objects passed between the GUI, `DataController` and the data layer.

The `Peaks*` dictionaries are the parameters of one detection step each: a detector (`PeakDetectionAlgorithm`) or a
refinement (`PeakRefinementMethod`). A processing configuration holds them in its `PeakStep`s
(`sv_data.processing_config`), and `peak_detection.find_peaks` / `refine_peaks` read them. Units are stated in each
class docstring because a `TypedDict` body may hold annotations only.
"""

import datetime
import enum
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal, TypedDict

import attrs
import numpy as np
import numpy.typing as npt

from signal_viewer.enum_defs import (
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    PeakDirection,
    PeakRefinementMethod,
    PeakThresholdMethod,
    PointSymbols,
    RateComputationMethod,
    RiseThresholdMethod,
    StandardizationMethod,
    SVGColors,
    WFDBPeakDirection,
)

if TYPE_CHECKING:
    from loguru import RecordException, RecordFile, RecordLevel, RecordProcess, RecordThread
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen

    from signal_viewer.sv_data.section import SectionID

type PGColor = str | int | float | tuple[int, int, int] | tuple[int, int, int, int] | QColor | SVGColors
"""Anything `pyqtgraph.mkColor` accepts."""
type PGPen = PGColor | QPen | PGPenKwargs | None
"""Anything `pyqtgraph.mkPen` accepts."""
type PGBrush = PGColor | QBrush | PGBrushKwargs | None
"""Anything `pyqtgraph.mkBrush` accepts."""

type PGPointSymbols = PointSymbols | QPainterPath | str
"""Scatter symbol: a `PointSymbols` name, a custom path, or a pyqtgraph symbol string."""

type UpdatePeaksAction = Literal["add", "remove"]
"""What a manual peak edit does at the given indices (`Section.update_peaks`)."""


class PGPenKwargs(TypedDict, total=False):
    """Keyword arguments of `pyqtgraph.mkPen`."""

    color: PGColor
    width: float
    cosmetic: bool
    dash: Sequence[float] | None
    style: Qt.PenStyle | None
    hsv: tuple[float, float, float, float]


class PGBrushKwargs(TypedDict, total=False):
    """Keyword arguments of `pyqtgraph.mkBrush`."""

    color: PGColor


class MetadataDict(TypedDict):
    """`FileMetadata.to_dict()`: the file path, sampling rate (Hz) and the chosen signal / info column names."""

    file_path: str
    sampling_rate: int
    signal_column: str
    info_column: str | None
    column_names: list[str]


class SignalFilterKwargs(TypedDict, total=False):
    """
    Keyword arguments of `signal_processing.filter_signal` (a typed `neurokit2.signal_filter`).

    `lowcut` / `highcut` in Hz (`None` or 0 = no cutoff on that side); `order` is the filter order or the
    Savitzky-Golay polynomial degree; `window_size` in samples, `"default"` lets neurokit2 choose; `powerline` in Hz.
    """

    lowcut: float | None
    highcut: float | None
    method: str
    order: int
    window_size: int | Literal["default"]
    powerline: int | float


class SignalStandardizeKwargs(TypedDict, total=False):
    """
    Keyword arguments of `Section.standardize_signal`. `window_size` in samples (`None` = whole section); `robust`
    selects the median/MAD variant, which cannot be combined with a window.
    """

    method: StandardizationMethod | None
    robust: bool
    window_size: int | None


class PeaksPPGElgendi(TypedDict):
    """`PeakDetectionAlgorithm.PPG_Elgendi`: windows and delay in seconds, `beatoffset` a fraction."""

    peakwindow: float
    beatwindow: float
    beatoffset: float
    mindelay: float


class PeaksLocalMaxima(TypedDict):
    """`PeakDetectionAlgorithm.LocalMaxima`: radius in samples. Every sample of a flat top is a peak."""

    search_radius: int


class PeaksLocalMinima(TypedDict):
    """`PeakDetectionAlgorithm.LocalMinima`: radius in samples. Every sample of a flat bottom is a peak."""

    search_radius: int


class PeaksECGXQRS(TypedDict):
    """`PeakDetectionAlgorithm.ECG_XQRS`: radius and distance in samples, `peak_dir` the correction direction."""

    search_radius: int
    peak_dir: WFDBPeakDirection
    min_peak_distance: int


class PeaksECGNeuroKit(TypedDict):
    """`PeakDetectionAlgorithm.ECG_NeuroKit`: windows and delay in seconds, the two weights are factors."""

    smoothwindow: float
    avgwindow: float
    gradthreshweight: float
    minlenweight: float
    mindelay: float


class PeaksECGGamboa(TypedDict):
    """`PeakDetectionAlgorithm.ECG_Gamboa_2008`: `tol` is a fraction of the amplitude range."""

    tol: float


class PeaksECGEmrich(TypedDict):
    """`PeakDetectionAlgorithm.ECG_Emrich_2023`: `window_seconds` in seconds, `window_overlap` a fraction 0-1."""

    window_seconds: float
    window_overlap: float
    accelerated: bool


class PeaksECGPromac(TypedDict):
    """`PeakDetectionAlgorithm.ECG_Promac`: `threshold` a fraction 0-1, `gaussian_sd` in milliseconds."""

    threshold: float
    gaussian_sd: int


type PeakDetectionAlgorithmParameters = (
    PeaksPPGElgendi
    | PeaksECGNeuroKit
    | PeaksECGPromac
    | PeaksECGGamboa
    | PeaksECGEmrich
    | PeaksLocalMinima
    | PeaksLocalMaxima
    | PeaksECGXQRS
)
"""Parameters of whichever detector a `PeakStep` names; `None` for methods without parameters."""


class PeaksAmplitudeThreshold(TypedDict):
    """
    `PeakRefinementMethod.AmplitudeThreshold`. `value` is in signal units, percent or a MAD factor, depending on
    `method`; `reference_window` in seconds (0 = the whole signal) makes the relative methods local;
    `fixed_minimum` (0 = off) is a second threshold in signal units (a prominence for `PercentOfMedianProminence`)
    that a peak has to pass as well; `prominence_window` in seconds is how far on either side of a peak its
    prominence is measured.
    """

    direction: PeakDirection
    method: PeakThresholdMethod
    value: float
    reference_window: float
    fixed_minimum: float
    prominence_window: float


class PeaksSlopeGate(TypedDict):
    """
    `PeakRefinementMethod.SlopeGate`. `max_rise_time` and `rise_window` (0 = the whole signal) in seconds;
    `rise_value` in signal units or percent, depending on `rise_method`; `rise_fixed` (0 = off) a floor in signal
    units under the percentage of `PercentOfTypicalRise`; `min_slope` in signal units per second (0 = off). The
    pair rule: `pair_distance` in seconds (0 = off) and `pair_ratio` (0 to 1).
    """

    direction: PeakDirection
    max_rise_time: float
    rise_method: RiseThresholdMethod
    rise_value: float
    rise_window: float
    rise_fixed: float
    min_slope: float
    pair_distance: float
    pair_ratio: float


class PeaksMergeClosePeaks(TypedDict):
    """`PeakRefinementMethod.MergeClosePeaks`: `min_distance` in samples."""

    min_distance: int


type PeakRefinementParameters = PeaksAmplitudeThreshold | PeaksSlopeGate | PeaksMergeClosePeaks
"""Parameters of whichever refinement a `PeakStep` names."""

type PeakStepMethod = PeakDetectionAlgorithm | PeakRefinementMethod
"""The method of a detection step: a detector for the first step, a refinement for every later one."""


class PeakStepDict(TypedDict):
    """`PeakStep.to_dict()`: the method value and its parameters with enum members as their values."""

    method: str
    parameters: dict[str, Any]


class RateParametersDict(TypedDict):
    """`RateSettings` as a plain dictionary; durations in seconds."""

    method: str
    window_length: int
    step: int
    incomplete_windows: str


class DoubleBeatParametersDict(TypedDict):
    """`DoubleBeatSettings` as a plain dictionary; durations in seconds, thresholds in percent."""

    window_length: float
    height_difference: float
    spacing_difference: float
    irregularity: float
    rate_factor: float
    neighbourhood: float


class DoubleBeatCheckKwargs(TypedDict):
    """Keyword arguments of `double_beats.check_double_beats`; durations in seconds, thresholds as fractions."""

    window_length: float
    height_difference: float
    spacing_difference: float
    irregularity: float
    rate_factor: float
    neighbourhood: float


class ProcessingParametersDict(TypedDict):
    """`ProcessingParameters.to_dict()`: everything that was done to the signal of a section, for the summary."""

    sampling_rate: int
    configuration: str | None
    configuration_id: str | None
    filter_parameters: list[SignalFilterKwargs]
    standardization_parameters: SignalStandardizeKwargs | None
    peak_detection_steps: list[PeakStepDict]
    rate_computation_method: str
    rate_parameters: RateParametersDict
    double_beat_check: DoubleBeatParametersDict | None


class ManualPeakEditsDict(TypedDict):
    """Section indices of peaks the user added and removed by hand (`ManualPeakEdits.to_dict()`)."""

    added: list[int]
    removed: list[int]


class SectionMetadataDict(TypedDict):
    """`SectionMetadata.to_dict()`. `global_bounds` are the first and last file row of the section."""

    signal_name: str
    section_id: SectionID
    global_bounds: tuple[int, int]
    sampling_rate: int
    processing_parameters: ProcessingParametersDict
    rate_computation_method: str


class SectionSummaryDict(TypedDict):
    """What the "Show Section Summary" dialog displays (`Section.get_summary()`)."""

    name: str
    size: int
    sampling_rate: int
    start_index: int
    end_index: int
    peak_count: int
    processing_parameters: ProcessingParametersDict


class SectionResultDict(TypedDict):
    """`SectionResult.to_dict()`: the peak and rate frames as structured numpy arrays."""

    peak_data: npt.NDArray[np.void]
    rate_data: npt.NDArray[np.void]


class DetailedSectionResultDict(TypedDict):
    """`DetailedSectionResult.to_dict()`: metadata, the full section frame, manual edits and the result frames."""

    metadata: SectionMetadataDict
    section_dataframe: npt.NDArray[np.void]
    manual_peak_edits: ManualPeakEditsDict
    section_result: SectionResultDict
    rate_per_temperature: npt.NDArray[np.void]


class LogRecordDict(TypedDict):
    """The `record` dictionary loguru attaches to every message (see `LoggingWindow.append_html`)."""

    elapsed: datetime.timedelta
    exception: RecordException | None
    extra: dict[str, Any]
    file: RecordFile
    function: str
    level: RecordLevel
    line: int | None
    message: str
    module: str
    name: str | None
    process: RecordProcess
    thread: RecordThread
    time: datetime.datetime


@attrs.frozen
class RateSettings:
    """
    How the rate of a section is derived from its peaks. Part of a processing configuration and owned by each section.

    `window_length` and `step` are in seconds and used by the rolling-window method only: a window of `window_length`
    starts every `step` seconds. `incomplete_windows` says what happens to the shorter windows at the end.
    """

    method: RateComputationMethod = RateComputationMethod.RollingWindow
    window_length: int = 60
    step: int = 10
    incomplete_windows: IncompleteWindowMethod = IncompleteWindowMethod.Drop

    def to_dict(self) -> RateParametersDict:
        """Plain-dictionary form; enums become their string values."""
        return {
            "method": self.method.value,
            "window_length": self.window_length,
            "step": self.step,
            "incomplete_windows": self.incomplete_windows.value,
        }


@attrs.frozen
class DoubleBeatSettings:
    """
    The thresholds of the double beat check (`sv_data.double_beats`). Like `RateSettings` an optional part of a
    processing configuration and owned by each section; a section without them is not checked.

    `window_length` and `neighbourhood` are in seconds. `height_difference`, `spacing_difference` and `irregularity`
    are in percent, and 0 switches the mark off. `rate_factor` is a factor, and 0 switches the elevated-rate mark off.
    """

    window_length: float = 60.0
    height_difference: float = 15.0
    spacing_difference: float = 10.0
    irregularity: float = 20.0
    rate_factor: float = 1.25
    neighbourhood: float = 1800.0

    def to_dict(self) -> DoubleBeatParametersDict:
        """Plain-dictionary form, as a configuration file holds it."""
        return {
            "window_length": self.window_length,
            "height_difference": self.height_difference,
            "spacing_difference": self.spacing_difference,
            "irregularity": self.irregularity,
            "rate_factor": self.rate_factor,
            "neighbourhood": self.neighbourhood,
        }

    def to_kwargs(self) -> DoubleBeatCheckKwargs:
        """The settings as `double_beats.check_double_beats` takes them: the percentages as fractions."""
        return {
            "window_length": self.window_length,
            "height_difference": self.height_difference / 100,
            "spacing_difference": self.spacing_difference / 100,
            "irregularity": self.irregularity / 100,
            "rate_factor": self.rate_factor,
            "neighbourhood": self.neighbourhood,
        }


@attrs.frozen
class ProcessingRequest:
    """
    The processing part of a configuration: the filter steps in the order they are applied, then the standardization.

    Empty (no steps, no standardization) means "reset the signal to the raw one".
    """

    filters: tuple[SignalFilterKwargs, ...] = ()
    standardize: SignalStandardizeKwargs | None = None


@attrs.frozen
class PeakStep:
    """
    One detection step: a detector (`PeakDetectionAlgorithm`) or a refinement (`PeakRefinementMethod`) with its
    parameters, one of the `Peaks*` dictionaries. `params` is `None` for a detector without adjustable parameters.
    """

    method: PeakStepMethod
    params: Mapping[str, Any] | None = None

    @property
    def is_detector(self) -> bool:
        """Whether the step finds peaks in the signal (as opposed to reducing the peaks of the step before)."""
        return isinstance(self.method, PeakDetectionAlgorithm)

    def to_dict(self) -> PeakStepDict:
        """Plain-dictionary form; enum members become their string values."""
        parameters = {
            key: value.value if isinstance(value, enum.Enum) else value for key, value in (self.params or {}).items()
        }
        return {"method": self.method.value, "parameters": parameters}


@attrs.frozen
class PeakDetectionRequest:
    """
    The detection part of a configuration; also what "Find Peaks in Selection" runs on a stretch of the signal.

    `steps` run in order: the first is a detector, every later one a refinement of the peaks found so far
    (`peak_detection.run_peak_steps` checks that).
    """

    steps: tuple[PeakStep, ...]

    @classmethod
    def of(cls, *steps: PeakStep) -> PeakDetectionRequest:
        """The request running `steps` in the given order."""
        return cls(steps=tuple(steps))

    @property
    def detector(self) -> PeakStep:
        """The first step, which finds the candidate peaks."""
        return self.steps[0]

    @property
    def refinements(self) -> tuple[PeakStep, ...]:
        """The steps after the detector."""
        return self.steps[1:]
