"""
`Section`: a contiguous stretch of one channel with its processed signal, peaks and rate.

Every channel starts with a base section covering the whole file; the user creates further sections as slices of
it. A section holds one polars frame (`data`) with the raw signal, the processed signal, the `is_peak`,
`is_manual` and `is_marker` flags, a running `section_index` and, when the file has one, the clock time of every
sample (`timestamp`); every mutation replaces the frame. Locking a section computes its
result frames (`peak_data`, `rate_data`) and freezes it. The module-level `compute_*` functions are pure, so the
workers in `sv_data.workers` can run them on a snapshot of the frame.
"""

import pprint

# import re
from collections.abc import Sequence
from typing import Any, Literal, Unpack

import attrs
import numpy as np
import numpy.typing as npt
import polars as pl
import polars.selectors as ps
from loguru import logger

# import neurokit2 as
from neurokit2.signal import signal_rate

from signal_viewer.constants import (
    CONTAINS_MARKER_COL,
    DATE_COL,
    DOUBLE_BEAT_COLS,
    DOUBLE_BEAT_RESULT_COLS,
    HEIGHT_STEP_COL,
    INDEX_COL,
    IS_HEIGHT_STEP_COL,
    IS_MANUAL_COL,
    IS_MARKER_COL,
    IS_PEAK_COL,
    IS_RATE_ELEVATED_COL,
    IS_SPACING_IRREGULAR_COL,
    RATE_ELEVATED_COL,
    RISE_HEIGHT_COL,
    RISE_TIME_COL,
    SECTION_INDEX_COL,
    SPACING_IRREGULAR_COL,
    SPACING_PATTERN_COL,
    TIME_COL,
    TIMESTAMP_COL,
)
from signal_viewer.enum_defs import (
    IncompleteWindowMethod,
    PeakDirection,
    PeakRefinementMethod,
    RateComputationMethod,
)
from signal_viewer.sv_data.double_beats import MIN_PEAKS, DoubleBeatWindow, check_double_beats
from signal_viewer.sv_data.peak_detection import rise_before_peaks, run_peak_steps
from signal_viewer.sv_data.processing_config import ProcessingConfig, direction_of
from signal_viewer.sv_data.signal_processing import filter_signal, standardize_signal
from signal_viewer.type_defs import (
    DetailedSectionResultDict,
    DoubleBeatSettings,
    ManualPeakEditsDict,
    PeakStep,
    ProcessingParametersDict,
    ProcessingRequest,
    RateSettings,
    SectionMetadataDict,
    SectionResultDict,
    SectionSummaryDict,
    SignalFilterKwargs,
    SignalStandardizeKwargs,
    UpdatePeaksAction,
)
from signal_viewer.utils import sequence_repr


def compute_peak_data(
    data: pl.DataFrame,
    processed_signal_name: str,
    sampling_rate: int,
    info_name: str | None,
    *,
    include_global: bool = False,
    include_times: bool = False,
    include_intervals: bool = False,
    include_info: bool = False,
    include_marker: bool = False,
    include_rise: bool = False,
    rise_direction: Literal["up", "down"] = "up",
    max_rise_samples: int | None = None,
) -> pl.DataFrame:
    """
    One row per peak in `data`, with the section index and the processed signal value, plus the requested columns.

    `include_marker` adds `contains_marker`: whether the peak sample lies in a marked range (`is_marker`).
    `include_rise` adds `rise_height` and `rise_time` (seconds) after the value: the rise from the trough before
    each peak (`peak_detection.rise_before_peaks` with `rise_direction` and `max_rise_samples`; see
    `rise_settings`). When the file has a clock time (`timestamp`), `date` and `time` of each peak follow the
    section index.

    Pure: reads `data` only, so it can run on a worker thread with a snapshot of a section's frame.

    Raises
    ------
    RuntimeError
        If `data` holds fewer than 3 peaks.
    """
    peak_rows = (
        data.lazy()
        .filter(pl.col(IS_PEAK_COL) == 1)
        .select(SECTION_INDEX_COL, INDEX_COL, processed_signal_name, *_timestamp_cols(data))
        .collect()
    )
    section_peaks = peak_rows.get_column(SECTION_INDEX_COL)
    if section_peaks.len() < 3:
        raise RuntimeError(f"Need at least 3 detected peaks to create a result, got {section_peaks.len()}")

    peak_df = peak_rows.select(SECTION_INDEX_COL, processed_signal_name)
    if include_rise:
        heights, samples = rise_before_peaks(
            data.get_column(processed_signal_name).to_numpy(),
            section_peaks.to_numpy().astype(np.intp),
            rise_direction,
            max_rise_samples,
        )
        peak_df = peak_df.with_columns(
            pl.Series(RISE_HEIGHT_COL, heights), pl.Series(RISE_TIME_COL, samples / sampling_rate)
        )
    if include_global:
        peak_df = peak_df.with_columns(peak_rows.get_column(INDEX_COL).alias("global_index"))
    if include_times:
        peak_df = peak_df.with_columns((pl.col(SECTION_INDEX_COL) / sampling_rate).alias("seconds_since_section_start"))
    if include_intervals:
        peak_df = peak_df.with_columns(section_peaks.diff().fill_null(0).alias("peak_intervals"))
    if include_info and info_name is not None and info_name in data.columns:
        peak_df = peak_df.with_columns(data.get_column(info_name).gather(section_peaks).alias(info_name))
    if include_marker:
        peak_df = peak_df.with_columns(_marker_flags(data).gather(section_peaks).alias(CONTAINS_MARKER_COL))
        peak_df = peak_df.with_columns(s.gather(section_peaks) for s in _double_beat_flags(data))
    return _with_date_and_time(peak_df, peak_rows)


def rise_settings(params: ProcessingParameters) -> tuple[Literal["up", "down"], int | None]:
    """
    Direction and trough search span (samples, `None` = back to the previous peak) of the `rise_height` /
    `rise_time` columns for peaks found with the recorded detection steps.

    A slope gate among the steps gives both: its direction and its maximum rise time, so the columns state what the
    gate measured. Without one the direction is that of the detector (valleys for the local minima) and the trough is
    searched back to the previous peak. Peaks without recorded steps (added by hand only) count as pointing up.
    """
    steps = params.peak_steps
    if not steps:
        return "up", None
    direction = direction_of(steps[0].method)
    max_rise_samples: int | None = None
    for step in steps[1:]:
        if step.method == PeakRefinementMethod.SlopeGate and step.params is not None:
            direction = PeakDirection(step.params.get("direction", direction))
            if "max_rise_time" in step.params:
                max_rise_samples = max(1, round(float(step.params["max_rise_time"]) * params.sampling_rate))
    return ("down" if direction == PeakDirection.Down else "up"), max_rise_samples


def _timestamp_cols(data: pl.DataFrame) -> list[str]:
    """`["timestamp"]` when `data` carries the file's clock time, else nothing; for `select(*...)`."""
    return [TIMESTAMP_COL] if TIMESTAMP_COL in data.columns else []


def _with_date_and_time(df: pl.DataFrame, source: pl.DataFrame) -> pl.DataFrame:
    """
    `df` with the `date` and `time` of the rows of `source` inserted after its first column, which is the section
    index. Unchanged when `source` has no `timestamp`, or when `df` already has a column of either name. `source` has
    one row per row of `df`.
    """
    if TIMESTAMP_COL not in source.columns or DATE_COL in df.columns or TIME_COL in df.columns:
        return df  # no clock time, or the info column already uses one of the names
    timestamp = source.get_column(TIMESTAMP_COL)
    return df.insert_column(1, timestamp.dt.date().alias(DATE_COL)).insert_column(
        2, timestamp.dt.time().alias(TIME_COL)
    )


def _marker_flags(data: pl.DataFrame) -> pl.Series:
    """`is_marker` of `data` as booleans; all `False` for a frame built without the column."""
    if IS_MARKER_COL not in data.columns:
        return pl.Series(CONTAINS_MARKER_COL, [False] * data.height, pl.Boolean)
    return data.get_column(IS_MARKER_COL) == 1


def _double_beat_flags(data: pl.DataFrame) -> list[pl.Series]:
    """
    The result columns of the double beat check per row of `data` (`constants.DOUBLE_BEAT_RESULT_COLS`): three
    booleans and `spacing_pattern` (0, 2 or 3). Empty when the frame carries no marks (`Section.double_beat_check`).
    """
    if IS_HEIGHT_STEP_COL not in data.columns:
        return []
    return [
        (data.get_column(IS_HEIGHT_STEP_COL) == 1).alias(HEIGHT_STEP_COL),
        data.get_column(SPACING_PATTERN_COL),
        (data.get_column(IS_SPACING_IRREGULAR_COL) == 1).alias(SPACING_IRREGULAR_COL),
        (data.get_column(IS_RATE_ELEVATED_COL) == 1).alias(RATE_ELEVATED_COL),
    ]


def _double_beat_aggs(data: pl.DataFrame) -> list[pl.Expr]:
    """The same columns per rate window: marked when any sample of the window is; the longest pattern period."""
    if IS_HEIGHT_STEP_COL not in data.columns:
        return []
    return [
        (pl.max(IS_HEIGHT_STEP_COL) == 1).alias(HEIGHT_STEP_COL),
        pl.max(SPACING_PATTERN_COL).alias(SPACING_PATTERN_COL),
        (pl.max(IS_SPACING_IRREGULAR_COL) == 1).alias(SPACING_IRREGULAR_COL),
        (pl.max(IS_RATE_ELEVATED_COL) == 1).alias(RATE_ELEVATED_COL),
    ]


def describe_double_beat_windows(windows: pl.DataFrame, settings: DoubleBeatSettings | None) -> str:
    """
    The outcome of a double beat check in a few sentences: how many windows of `Section.double_beat_windows` got
    which mark, and, per measure, its median and 90th percentile over the rated windows, which tell what a
    threshold separates in this recording. Empty for an empty table or without `settings`.
    """
    if settings is None or windows.is_empty():
        return ""
    total = windows.height
    rated = windows.filter(pl.col("peaks_in_window") >= MIN_PEAKS)

    def sentence(label: str, count: int, measure: str | None, threshold: float) -> str:
        state = f"{count} windows ({count / total:.1%})" if threshold > 0 else "off"
        spread = ""
        values = rated.get_column(measure).drop_nulls() if measure is not None else pl.Series([], dtype=pl.Float64)
        if not values.is_empty():
            mid, high = np.quantile(values.to_numpy(), [0.5, 0.9])
            spread = f" Measure: half the windows below {mid:.0%}, nine in ten below {high:.0%}."
        return f"{label}: {state}.{spread}"

    pattern = windows.get_column(SPACING_PATTERN_COL)
    of_two, of_three = int((pattern == 2).sum()), int((pattern == 3).sum())
    return " ".join(
        [
            f"{total} windows of {settings.window_length:g} s checked, {rated.height} with enough peaks to rate.",
            sentence(
                "Height steps (orange strip)",
                int(windows.get_column(HEIGHT_STEP_COL).sum()),
                "height_change",
                settings.height_difference,
            ),
            sentence("Spacing pattern (green strip)", of_two + of_three, "spacing_change", settings.spacing_difference)
            + f" Of two: {of_two}, of three: {of_three}.",
            sentence(
                "Irregular spacing (pink strip)",
                int(windows.get_column(SPACING_IRREGULAR_COL).sum()),
                "spacing_spread",
                settings.irregularity,
            ),
            sentence(
                "Elevated rate (grey strip)",
                int(windows.get_column(RATE_ELEVATED_COL).sum()),
                None,
                settings.rate_factor,
            ),
            "No peak was changed.",
        ]
    )


def _flag_ranges(flags: npt.NDArray[np.bool_]) -> list[tuple[int, int]]:
    """The stretches of `True` in `flags` as inclusive `(start, stop)` indices, in order."""
    edges = np.diff(np.concatenate(([False], flags, [False])).astype(np.int8))
    starts = np.flatnonzero(edges == 1)
    stops = np.flatnonzero(edges == -1) - 1
    return [(int(a), int(b)) for a, b in zip(starts, stops, strict=True)]


def compute_rate_instant(data: pl.DataFrame, sampling_rate: int, desired_length: int | None = None) -> pl.DataFrame:
    """
    Instantaneous rate (per minute) from the peaks in `data`. See `neurokit2.signal_rate`.

    `contains_marker` says per sample whether it is marked. Returns an empty frame when there are fewer than 2 peaks,
    since no rate exists then.
    """
    peaks = data.lazy().filter(pl.col(IS_PEAK_COL) == 1).select(SECTION_INDEX_COL).collect().to_series().to_numpy()
    if peaks.shape[0] < 2:
        logger.warning(
            "The currently selected peak detection method finds less than 2 peaks. "
            "Please change the current methods parameters (if available), or use "
            "a different method."
        )
        return pl.DataFrame()
    if desired_length is None:
        desired_length = data.height
    inst_rate = signal_rate(peaks, sampling_rate=sampling_rate, desired_length=desired_length)
    rate_df = pl.DataFrame(
        {SECTION_INDEX_COL: data.get_column(SECTION_INDEX_COL), "rate_bpm": inst_rate},
        schema_overrides={SECTION_INDEX_COL: pl.Int32, "rate_bpm": pl.Float64},
    )
    rate_df = rate_df.with_columns(_marker_flags(data).alias(CONTAINS_MARKER_COL), *_double_beat_flags(data))
    return _with_date_and_time(rate_df, data)


def compute_rate_rolling(
    data: pl.DataFrame,
    sampling_rate: int,
    info_name: str | None,
    *,
    grp_col: str = SECTION_INDEX_COL,
    sec_new_window_every: int = 10,
    sec_window_length: int = 60,
    sec_start_at: int = 0,
    full_info: bool = False,
    label: Literal["left", "right", "datapoint"] = "datapoint",
    incomplete_window_method: IncompleteWindowMethod = IncompleteWindowMethod.Drop,
) -> pl.DataFrame:
    """
    Rate per rolling window (peaks per minute) and `contains_marker` (the window holds at least one marked sample).
    With `full_info`, also the window's peak and row counts and summary statistics of the info column. When the file
    has a clock time, `date` and `time` of the window start follow the section index.

    `contains_marker` is always present: an unlocked section's rate is recomputed without `full_info` after every
    edit, and that rate is what gets exported when the user exports without locking again. A frame that carries the
    marks of the double beat check also gets the columns of `constants.DOUBLE_BEAT_RESULT_COLS`.
    """
    every = sec_new_window_every * sampling_rate
    period = sec_window_length * sampling_rate
    offset = sec_start_at * sampling_rate

    samples_in_minute = 60 * sampling_rate
    peaks_in_window_to_peaks_per_minute = samples_in_minute / period
    # Sampling rate: 400 Hz, window length: 90 seconds:
    # samples_in_minute = 60 * 400 = 24000
    # period = 90 * 400 = 36000
    # peaks_in_window_to_peaks_per_minute = 24000 / 36000 = 0.666
    # rate_bpm = peaks_in_window * 0.666

    if IS_MARKER_COL not in data.columns:
        data = data.with_columns(pl.lit(0, pl.Int8).alias(IS_MARKER_COL))
    marker_agg = (pl.max(IS_MARKER_COL) == 1).alias(CONTAINS_MARKER_COL)
    # The clock time of a window is that of its first row, the window start (`label="datapoint"`).
    double_beat_aggs = _double_beat_aggs(data)
    window_aggs = [marker_agg, *double_beat_aggs, *(pl.first(c) for c in _timestamp_cols(data))]

    rr_df = (
        data.lazy()
        .sort(grp_col)
        .with_columns(pl.col(grp_col).cast(pl.Int64))
        .group_by_dynamic(
            pl.col(grp_col),
            every=f"{every}i",
            period=f"{period}i",
            offset=f"{offset}i",
            label=label,
        )
    )
    if full_info and info_name is not None and info_name in data.columns:
        rr_df = rr_df.agg(
            pl.sum(IS_PEAK_COL).alias("peaks_in_window"),
            pl.len().alias("rows_in_window"),
            *window_aggs,
            pl.mean(info_name).round(1).name.suffix("_mean"),
            pl.std(info_name).name.suffix("_std"),
            pl.min(info_name).name.suffix("_min"),
            pl.max(info_name).name.suffix("_max"),
            pl.var(info_name).name.suffix("_var"),
        )
    else:
        rr_df = rr_df.agg(
            pl.sum(IS_PEAK_COL).alias("peaks_in_window"),
            pl.len().alias("rows_in_window"),
            *window_aggs,
        )

    if incomplete_window_method == IncompleteWindowMethod.Drop:
        rr_df = rr_df.filter(pl.col("rows_in_window") == period).with_columns(
            (pl.col("peaks_in_window") * peaks_in_window_to_peaks_per_minute).alias("rate_bpm")
        )
    elif incomplete_window_method == IncompleteWindowMethod.Approximate:
        rr_df = rr_df.with_columns(
            (
                (pl.col("peaks_in_window") * period / pl.col("rows_in_window")) * peaks_in_window_to_peaks_per_minute
            ).alias("rate_bpm")
        )
    elif incomplete_window_method == IncompleteWindowMethod.RepeatLast:
        rr_df = rr_df.with_columns(
            (
                pl.when(pl.col("rows_in_window") != period).then(None).otherwise(pl.col("peaks_in_window"))
                * peaks_in_window_to_peaks_per_minute
            ).alias("rate_bpm")
        ).with_columns(pl.col("rate_bpm").forward_fill())

    if not full_info:
        rr_df = rr_df.select(
            pl.col(grp_col).cast(pl.Int32),
            pl.col("rate_bpm").cast(pl.Float64),
            pl.col(CONTAINS_MARKER_COL),
            *(pl.col(name) for name in DOUBLE_BEAT_RESULT_COLS if double_beat_aggs),
            *_timestamp_cols(data),
        )

    rate_df = rr_df.collect()
    return _with_date_and_time(rate_df.drop(_timestamp_cols(data)), rate_df).shrink_to_fit()


def compute_rate_data(
    data: pl.DataFrame,
    sampling_rate: int,
    info_name: str | None,
    rate: RateSettings,
    *,
    full_info: bool = False,
) -> pl.DataFrame:
    """Dispatches to the rolling or instantaneous rate according to `rate.method`."""
    if rate.method == RateComputationMethod.RollingWindow:
        return compute_rate_rolling(
            data,
            sampling_rate,
            info_name,
            full_info=full_info,
            sec_new_window_every=rate.step,
            sec_window_length=rate.window_length,
            incomplete_window_method=rate.incomplete_windows,
        )
    return compute_rate_instant(data, sampling_rate)


@attrs.define
class ProcessingParameters:
    """
    Everything that was done to a section's signal and peaks, kept for the section summary and the export metadata.

    `configuration` names the processing configuration of the last Run. `filter_parameters` holds one entry per
    filter step, with the parameters as they were passed to the filter. `peak_steps` are the detection steps of the
    last detection, empty while the peaks come from manual edits only. `rate` are the section's rate settings and
    `double_beat_check` the settings of its double beat check, `None` while the section is not checked.
    """

    sampling_rate: int = attrs.field()
    configuration: str | None = attrs.field(default=None)
    configuration_id: str | None = attrs.field(default=None)
    filter_parameters: list[SignalFilterKwargs] = attrs.field(factory=list)
    standardization_parameters: SignalStandardizeKwargs | None = attrs.field(default=None)
    peak_steps: tuple[PeakStep, ...] = attrs.field(default=())
    rate: RateSettings = attrs.field(factory=RateSettings)
    double_beat_check: DoubleBeatSettings | None = attrs.field(default=None)

    def to_dict(self) -> ProcessingParametersDict:
        """Plain-dictionary form for the summary tree and the result metadata; enums become their string values."""
        return {
            "sampling_rate": self.sampling_rate,
            "configuration": self.configuration,
            "configuration_id": self.configuration_id,
            "filter_parameters": self.filter_parameters,
            "standardization_parameters": self.standardization_parameters,
            "peak_detection_steps": [step.to_dict() for step in self.peak_steps],
            "rate_computation_method": str(self.rate.method),
            "rate_parameters": self.rate.to_dict(),
            "double_beat_check": None if self.double_beat_check is None else self.double_beat_check.to_dict(),
        }

    def reset(self, peaks_only: bool = False) -> None:
        """
        Forgets the recorded history: only the peak detection part with `peaks_only`, everything otherwise.

        The rate settings and the settings of the double beat check are not history but state of the section, so
        they stay.
        """
        if peaks_only:
            self.peak_steps = ()
            return
        self.configuration = None
        self.configuration_id = None
        self.filter_parameters = []
        self.standardization_parameters = None
        self.peak_steps = ()

    def __repr__(self) -> str:
        return pprint.pformat(self.to_dict(), indent=2, width=120, underscore_numbers=True)


@attrs.define
class ManualPeakEdits:
    """
    Section indices of peaks the user added or removed by hand, so manual edits can be told apart from detected
    peaks in the export (`is_manual` column).

    Adding a peak that was removed before (or vice versa) cancels the earlier edit instead of recording both.
    """

    added: list[int] = attrs.field(factory=list)
    removed: list[int] = attrs.field(factory=list)

    def __repr__(self) -> str:
        return f"Added Peaks [{len(self.added)}]: {sequence_repr(self.added)}\nRemoved Peaks [{len(self.removed)}]: {sequence_repr(self.removed)}"

    def clear(self) -> None:
        """Forgets all edits."""
        self.added.clear()
        self.removed.clear()

    def new_added(self, value: int | Sequence[int] | pl.Series) -> None:
        """Records added peaks; an index found in `removed` is taken out of there instead."""
        if isinstance(value, int):
            if value in self.removed:
                self.removed.remove(value)
            else:
                self.added.append(value)
        else:
            for v in value:
                if v in self.removed:
                    self.removed.remove(v)
                else:
                    self.added.append(v)

    def new_removed(self, value: int | Sequence[int] | pl.Series) -> None:
        """Records removed peaks; an index found in `added` is taken out of there instead."""
        if isinstance(value, int):
            if value in self.added:
                self.added.remove(value)
            else:
                self.removed.append(value)
        else:
            for v in value:
                if v in self.added:
                    self.added.remove(v)
                else:
                    self.removed.append(v)

    def sort_and_deduplicate(self) -> None:
        """Normalizes both lists in place: sorted, no duplicates."""
        self.added = sorted(set(self.added))
        self.removed = sorted(set(self.removed))

    def get_joined(self) -> list[int]:
        """Every edited index, added and removed together, sorted."""
        return sorted(set(self.added) | set(self.removed))

    def to_dict(self) -> ManualPeakEditsDict:
        """Normalized lists as a dictionary."""
        self.sort_and_deduplicate()
        return ManualPeakEditsDict(
            added=self.added,
            removed=self.removed,
        )


class SectionID(str):
    """
    Identifier of a section: `Section_<signal_name>_<row:03>`.

    The number is the row of the section in its channel's `SectionListModel`, so ids are renumbered when a section
    is deleted (`SectionListModel.refresh_section_ids`). Row 0 is always the base section.
    """

    # def __init__(self, value: str) -> None:
    #     if not re.match(r"^Section_[a-zA-Z0-9]+_[0-9]{3}$", value):
    #         raise ValueError(f"SectionID must be of the form 'Section_<signal_name>_000', got '{value}'")
    #     super().__init__()

    @staticmethod
    def default() -> SectionID:
        """The id a section carries until it is added to a model."""
        return SectionID("Section_DEFAULT_000")

    _PREFIX = "Section_"

    @property
    def signal_name(self) -> str:
        """The signal name part of `Section_<signal_name>_000`; the name itself may contain underscores."""
        return self[len(self._PREFIX) : -4]

    def pretty_name(self) -> str:
        """UI friendly name for the section"""
        return f"Section {self[-3:]} ({self.signal_name.upper()})"

    def as_num(self) -> int:
        """Get the section number as an int"""
        return int(self[-3:])


@attrs.define
class SectionMetadata:
    """Describes a section without its data: name, bounds, sampling rate and processing history."""

    signal_name: str = attrs.field()
    section_id: SectionID = attrs.field()
    global_bounds: tuple[int, int] = attrs.field()
    sampling_rate: int = attrs.field()
    processing_parameters: ProcessingParameters = attrs.field()
    rate_computation_method: RateComputationMethod = attrs.field()

    def to_dict(self) -> SectionMetadataDict:
        """Plain-dictionary form (see `SectionMetadataDict`)."""
        return SectionMetadataDict(
            signal_name=self.signal_name,
            section_id=self.section_id,
            global_bounds=self.global_bounds,
            sampling_rate=self.sampling_rate,
            processing_parameters=self.processing_parameters.to_dict(),
            rate_computation_method=str(self.rate_computation_method),
        )

    # def __repr__(self) -> str:
    #     return pprint.pformat(self.to_dict(), indent=2, width=120, underscore_numbers=True)


@attrs.define(repr=True)
class SectionResult:
    """
    Stores the detected peaks along with the computed rate data for a single section. Created for each new section.
    """

    peak_data: pl.DataFrame = attrs.field(factory=pl.DataFrame)
    rate_data: pl.DataFrame = attrs.field(factory=pl.DataFrame)
    is_locked: bool = attrs.field(default=False)

    def has_peak_data(self) -> bool:
        """Whether a peak result frame exists (the section was locked at least once)."""
        return not self.peak_data.is_empty()

    def has_rate_data(self) -> bool:
        """Whether a rate frame exists."""
        return not self.rate_data.is_empty()

    def to_dict(self) -> SectionResultDict:
        """Both frames as structured numpy arrays."""
        return SectionResultDict(
            peak_data=self.peak_data.to_numpy(structured=True),
            rate_data=self.rate_data.to_numpy(structured=True),
        )


@attrs.define(frozen=True, repr=True)
class DetailedSectionResult:
    """
    Class containing detailed information about a section. Created when a complete result is requested by the user.
    """

    metadata: SectionMetadata = attrs.field()
    section_dataframe: pl.DataFrame = attrs.field()
    manual_peak_edits: ManualPeakEdits = attrs.field()
    section_result: SectionResult = attrs.field()
    rate_per_temperature: pl.DataFrame = attrs.field()

    def to_dict(self) -> DetailedSectionResultDict:
        """Everything as plain dictionaries and structured arrays."""
        return DetailedSectionResultDict(
            metadata=self.metadata.to_dict(),
            section_dataframe=self.section_dataframe.to_numpy(structured=True),
            manual_peak_edits=self.manual_peak_edits.to_dict(),
            section_result=self.section_result.to_dict(),
            rate_per_temperature=self.rate_per_temperature.to_numpy(structured=True),
        )


class Section:
    """
    A contiguous stretch of one channel: raw and processed signal, peaks, manual edits and the resulting rate.

    `data` holds one row per sample with `index` (row in the file), `section_index` (row in the section), the raw
    signal column `signal_name`, the processed copy `processed_signal_name`, `is_peak`, `is_manual`, `is_marker`
    (samples marked with Ctrl+M) and, when present, the info column and the clock time (`timestamp`). Processing and peak edits replace `data` with a new frame (polars frames are immutable),
    which is why views are handed the frame again after every change.

    `applied_config` is the processing configuration of the last Run, with the section's current rate settings and
    double beat check; it is `None` for a section that was never processed or was reset. A section with a double beat
    check (`double_beat_check`) and peaks also carries the marks of the check in `data` (`constants.DOUBLE_BEAT_COLS`). `peaks_detected` says whether the peaks came from
    that configuration's detector (as opposed to manual edits only). Together with `manual_peak_edits` they describe
    how the section got into its state, which is what a project file records.

    Only `DataController` calls the mutating methods. A locked section refuses changes to its result frames
    (`rate_data` / `peak_data` setters log a warning and do nothing).
    """

    __slots__ = (
        "_applied_config",
        "_double_beat_windows",
        "_is_filtered",
        "_is_standardized",
        "_manual_peak_edits",
        "_peaks_local",
        "_processing_parameters",
        "_rate_is_synced",
        "_result_data",
        "data",
        "global_bounds",
        "info_name",
        "peaks_detected",
        "processed_signal_name",
        "sampling_rate",
        "section_id",
        "signal_name",
        "unreadable_config",
    )

    def __init__(
        self,
        data: pl.DataFrame,
        signal_name: str,
        sampling_rate: int,
        info_column: str | None = None,
        rate: RateSettings | None = None,
        double_beat_check: DoubleBeatSettings | None = None,
    ) -> None:
        if signal_name not in data.columns:
            raise ValueError(f"Signal column '{signal_name}' not found in data. Available: {data.columns}")
        if info_column is not None and info_column not in data.columns:
            raise ValueError(
                f"Info column '{info_column}' not found in data. Pass `None` when there is no info column. "
                f"Available: {data.columns}"
            )
        self.signal_name = signal_name
        self.processed_signal_name = f"{self.signal_name}_processed"
        self.info_name = info_column
        self.section_id = SectionID.default()
        self._is_filtered: bool = False
        self._is_standardized: bool = False
        self._applied_config: ProcessingConfig | None = None
        # A configuration stored in a project file that this version cannot read. Kept so that saving the project
        # again does not lose it; dropped as soon as the section is processed or reset.
        self.unreadable_config: dict[str, Any] | None = None
        self.peaks_detected: bool = False

        if SECTION_INDEX_COL in data.columns:
            data.drop_in_place(SECTION_INDEX_COL)

        self.data = (
            data.with_row_index(SECTION_INDEX_COL)
            .lazy()
            .select(ps.by_name(INDEX_COL, SECTION_INDEX_COL).cast(pl.Int32), ~ps.by_name(INDEX_COL, SECTION_INDEX_COL))
            .set_sorted(INDEX_COL)
            .set_sorted(SECTION_INDEX_COL)
            .with_columns(
                pl.col(signal_name).alias(self.processed_signal_name),
                pl.lit(0, pl.Int8).alias(IS_PEAK_COL),
                pl.lit(0, pl.Int8).alias(IS_MANUAL_COL),
                pl.lit(0, pl.Int8).alias(IS_MARKER_COL),
            )
            .collect()
        )

        self.sampling_rate = sampling_rate
        self.global_bounds: tuple[int, int] = (
            self.data.item(0, INDEX_COL),
            self.data.item(-1, INDEX_COL),
        )

        self._rate_is_synced = False
        self._peaks_local: pl.Series | None = None  # cache, see `peaks_local`

        self._result_data = SectionResult()
        self._double_beat_windows = pl.DataFrame()  # see `double_beat_windows`

        # The rate settings live in here (see `rate`), so rate computation never has to ask the GUI or the settings.
        self._processing_parameters = ProcessingParameters(
            self.sampling_rate, rate=rate or RateSettings(), double_beat_check=double_beat_check
        )
        self._manual_peak_edits = ManualPeakEdits()

    @property
    def rate(self) -> RateSettings:
        """How this section's rate is computed. Set by Run from the configuration, or by `set_rate_settings`."""
        return self._processing_parameters.rate

    @property
    def double_beat_check(self) -> DoubleBeatSettings | None:
        """
        The settings of the section's double beat check, `None` when its peaks are not checked. Set by Run from the
        configuration, or by `set_double_beat_check`.
        """
        return self._processing_parameters.double_beat_check

    @property
    def applied_config(self) -> ProcessingConfig | None:
        """
        The configuration of the last Run, carrying the section's current rate settings and double beat check;
        `None` if never run.
        """
        return self._applied_config

    @property
    def rate_data(self) -> pl.DataFrame:
        """Rate per window (or per sample) of the current peaks; empty until peaks exist. Frozen while locked."""
        # Polars frames are immutable, so handing out the stored frame is safe without a clone.
        return self._result_data.rate_data

    @rate_data.setter
    def rate_data(self, value: pl.DataFrame) -> None:
        if self._result_data.is_locked:
            logger.warning(
                "Unable to update rate data because the section is locked. Please unlock the section and try again."
            )
            return
        self._result_data.rate_data = value

    def get_simple_result(self, step_size: int | None = None, group_var: Any | None = None) -> pl.DataFrame:
        """
        Rate per window with a global `index` column, for the flat export table.

        `step_size` (seconds between windows) defaults to the section's own rate settings, which is what produced
        `rate_data` in the first place.
        """
        if step_size is None:
            step_size = self.rate.step
        r_data = self._result_data.rate_data
        if "rate_bpm" not in r_data.columns:
            # No rate yet (section not locked): an empty frame with the export schema, so it concatenates cleanly.
            return pl.DataFrame(
                schema={
                    INDEX_COL: pl.Int32,
                    "rate_bpm": pl.Float64,
                    "group_var": pl.String,
                    CONTAINS_MARKER_COL: pl.Boolean,
                }
            )
        temp_df = r_data.select(
            ((pl.int_range(pl.len(), dtype=pl.Int32) * (step_size * self.sampling_rate)) + self.global_bounds[0]).alias(
                "index"
            ),
            pl.col("rate_bpm").alias("rate_bpm"),
            pl.lit(group_var).alias("group_var"),
        )
        # The info mean exists only when the rate was computed with `full_info=True` (as `lock_result` does).
        info_mean_col = f"{self.info_name}_mean"
        if self.info_name is not None and info_mean_col in r_data.columns:
            temp_df = temp_df.insert_column(1, r_data.get_column(info_mean_col))
        if CONTAINS_MARKER_COL in r_data.columns:
            temp_df = temp_df.with_columns(r_data.get_column(CONTAINS_MARKER_COL))
        temp_df = temp_df.with_columns(r_data.get_column(c) for c in DOUBLE_BEAT_RESULT_COLS if c in r_data.columns)
        if DATE_COL in r_data.columns:
            temp_df = temp_df.insert_column(1, r_data.get_column(DATE_COL)).insert_column(
                2, r_data.get_column(TIME_COL)
            )
        return temp_df

    @property
    def peak_data(self) -> pl.DataFrame:
        """One row per peak with the processed value; filled by `update_peak_data` / locking. Frozen while locked."""
        return self._result_data.peak_data

    @peak_data.setter
    def peak_data(self, value: pl.DataFrame) -> None:
        if self._result_data.is_locked:
            logger.warning(
                "Unable to update peak data because the section is locked. Please unlock the section and try again."
            )
            return
        self._result_data.peak_data = value

    @property
    def global_bounds_df(self) -> pl.DataFrame:
        """
        Section number, first / last file row and whether any sample is marked, as a one-row frame, for the
        `Global Bounds` export sheet.
        """
        return pl.DataFrame(
            {
                "section_id": [self.section_id.as_num()],
                "global_start": [self.global_bounds[0]],
                "global_end": [self.global_bounds[1]],
                CONTAINS_MARKER_COL: [self.has_markers],
            },
            schema={
                "section_id": pl.Int32,
                "global_start": pl.Int32,
                "global_end": pl.Int32,
                CONTAINS_MARKER_COL: pl.Boolean,
            },
        )

    @property
    def has_markers(self) -> bool:
        """Whether at least one sample of the section is marked."""
        return bool((self.data.get_column(IS_MARKER_COL) == 1).any())

    def set_marker_range(self, start: int, stop: int, marked: bool) -> None:
        """
        Marks (`marked=True`) or unmarks the section indices `[start, stop]`, clamped to the section.

        Markers are annotations of the recording, so resetting peaks or reprocessing the signal keeps them. A locked
        section refuses the change.
        """
        if self.is_locked:
            logger.warning("The section is locked. Unlock it before changing markers.")
            return
        start, stop = max(int(start), 0), min(int(stop), self.data.height - 1)
        if stop < start:
            return
        self.data = self.data.with_columns(
            pl.when(pl.col(SECTION_INDEX_COL).is_between(start, stop))
            .then(pl.lit(1 if marked else 0))
            .otherwise(pl.col(IS_MARKER_COL))
            .cast(pl.Int8)
            .alias(IS_MARKER_COL)
        )
        self._rate_is_synced = False  # the rate carries `contains_marker`

    def marker_ranges(self) -> list[tuple[int, int]]:
        """The marked stretches as inclusive `(start, stop)` section indices, in order. For drawing and saving."""
        return _flag_ranges(self.data.get_column(IS_MARKER_COL).to_numpy() == 1)

    # --- Double beat check -------------------------------------------------------------------------------------------

    @property
    def has_double_beat_check(self) -> bool:
        """Whether `data` carries the marks of the double beat check: the check is set and the section has peaks."""
        return IS_HEIGHT_STEP_COL in self.data.columns

    @property
    def double_beat_windows(self) -> pl.DataFrame:
        """
        One row per window of the double beat check: where it starts, its peak count, its measures and its marks.
        Empty while the section carries no marks. Exported as the `Double Beat Check` sheet.
        """
        return self._double_beat_windows

    def set_double_beat_check(self, settings: DoubleBeatSettings | None) -> list[DoubleBeatWindow]:
        """
        Stores the settings of the double beat check, also in `applied_config`, and rates the current peaks with
        them. `None` switches the check off and removes its marks. Returns the rated windows (see
        `_refresh_double_beats`), empty without peaks or without a check.

        From then on the marks follow the peaks: every peak change rates them again, as it recomputes the rate. No
        peak is changed. A locked section keeps the marks its result was computed with: the call logs a warning and
        does nothing.
        """
        if self.is_locked:
            logger.warning(
                "Unable to change the double beat check because the section is locked. Please unlock the section "
                "and try again."
            )
            return []
        self._processing_parameters.double_beat_check = settings
        if self._applied_config is not None:
            self._applied_config = attrs.evolve(self._applied_config, double_beat_check=settings)
        windows = self._refresh_double_beats()
        self._rate_is_synced = False  # the rate carries the marks of its windows
        return windows

    def _refresh_double_beats(self) -> list[DoubleBeatWindow]:
        """
        Rates the current peaks with the section's double beat check (`double_beats.check_double_beats`) and stores
        the marks per sample in the `constants.DOUBLE_BEAT_COLS` columns of `data` and per window in
        `double_beat_windows`. Without a check or without peaks the columns and the table are removed instead.
        """
        settings = self.double_beat_check
        if settings is None or self.peaks_local.is_empty():
            self._drop_double_beat_columns()
            return []
        windows = check_double_beats(
            self.processed_signal.to_numpy(allow_copy=True),
            self.peaks_local.to_numpy().astype(np.intp),
            self.sampling_rate,
            **settings.to_kwargs(),
        )
        marks = {name: np.zeros(self.data.height, dtype=np.int8) for name in DOUBLE_BEAT_COLS}
        for w in windows:
            rows = slice(w.start, w.stop + 1)
            marks[IS_HEIGHT_STEP_COL][rows] = w.height_step
            marks[SPACING_PATTERN_COL][rows] = w.spacing_pattern
            marks[IS_SPACING_IRREGULAR_COL][rows] = w.spacing_irregular
            marks[IS_RATE_ELEVATED_COL][rows] = w.elevated
        self.data = self.data.with_columns(pl.Series(name, values) for name, values in marks.items())

        starts = np.array([w.start for w in windows], dtype=np.int64)
        table = pl.DataFrame(
            {
                SECTION_INDEX_COL: pl.Series(starts, dtype=pl.Int32),
                INDEX_COL: pl.Series(starts + self.global_bounds[0], dtype=pl.Int32),
                "window_length_s": [(w.stop - w.start + 1) / self.sampling_rate for w in windows],
                "peaks_in_window": pl.Series([w.n_peaks for w in windows], dtype=pl.Int32),
                "height_change": [w.measures.height_change for w in windows],
                "spacing_change": [w.measures.spacing_change for w in windows],
                "spacing_spread": [w.measures.spacing_spread for w in windows],
                HEIGHT_STEP_COL: [w.height_step for w in windows],
                SPACING_PATTERN_COL: pl.Series([w.spacing_pattern for w in windows], dtype=pl.Int8),
                SPACING_IRREGULAR_COL: [w.spacing_irregular for w in windows],
                RATE_ELEVATED_COL: [w.elevated for w in windows],
            }
        ).with_columns(pl.col("height_change", "spacing_change", "spacing_spread").fill_nan(None))
        self._double_beat_windows = _with_date_and_time(table, self.data[starts].select(_timestamp_cols(self.data)))
        return windows

    def _drop_double_beat_columns(self) -> None:
        if self.has_double_beat_check:
            self.data = self.data.drop(DOUBLE_BEAT_COLS, strict=False)
        self._double_beat_windows = pl.DataFrame()

    def double_beat_ranges(self) -> dict[str, list[tuple[int, int]]]:
        """
        The marked stretches per mark (keys: the names in `constants.DOUBLE_BEAT_RESULT_COLS`), each as inclusive
        `(start, stop)` section indices. All empty while the section carries no marks. For drawing.
        """
        if not self.has_double_beat_check:
            return {name: [] for name in DOUBLE_BEAT_RESULT_COLS}
        return {
            result: _flag_ranges(self.data.get_column(column).to_numpy() > 0)
            for result, column in zip(DOUBLE_BEAT_RESULT_COLS, DOUBLE_BEAT_COLS, strict=True)
        }

    @property
    def is_locked(self) -> bool:
        """Whether the section's result is final. Locked sections ignore processing and peak changes."""
        return self._result_data.is_locked

    def set_locked(self, value: bool) -> None:
        """Locks or unlocks without touching the result frames."""
        self._result_data.is_locked = value

    @property
    def n_filters(self) -> int:
        """Number of filter runs recorded in the processing history."""
        return len(self._processing_parameters.filter_parameters)

    @property
    def raw_signal(self) -> pl.Series:
        """The raw (unprocessed) signal data for the section."""
        return self.data.get_column(self.signal_name)

    @property
    def processed_signal(self) -> pl.Series:
        """The processed (filtered, standardized, etc) signal data for the section."""
        return self.data.get_column(self.processed_signal_name)

    @property
    def is_filtered(self) -> bool:
        """Flag indicating if the section values were processed using a custom filter."""
        return self._is_filtered

    @property
    def is_standardized(self) -> bool:
        """Flag indicating if the section values were standardized."""
        return self._is_standardized

    @property
    def is_processed(self) -> bool:
        """Whether a processing configuration was applied to the section (and not reset since)."""
        return self._applied_config is not None

    @property
    def peaks_local(self) -> pl.Series:
        """
        The section indices of the peaks.

        Cached: every method that changes the `is_peak` column calls `_invalidate_peaks()`, so repeated reads between
        edits do not re-filter the frame.
        """
        if self._peaks_local is None:
            self._peaks_local = (
                self.data.lazy()
                .filter(pl.col(IS_PEAK_COL) == 1)
                .select(SECTION_INDEX_COL)
                .collect()
                .get_column(SECTION_INDEX_COL)
            )
        return self._peaks_local

    def _invalidate_peaks(self) -> None:
        self._peaks_local = None

    @property
    def peaks_global(self) -> pl.Series:
        """Returns the indices of the peaks relative to the entire signal."""
        return self.data.lazy().filter(pl.col(IS_PEAK_COL) == 1).select(INDEX_COL).collect().get_column(INDEX_COL)

    @property
    def manual_peak_edits(self) -> ManualPeakEdits:
        """Object holding information about manually added/removed peaks."""
        self._manual_peak_edits.sort_and_deduplicate()
        return self._manual_peak_edits

    def filter_signal(self, **kwargs: Unpack[SignalFilterKwargs]) -> None:
        """
        Applies one filter step to the processed signal and records its parameters in the processing history.

        Steps stack: each one filters the outcome of the previous one. `apply_processing` resets the signal first, so
        the first step of a configuration sees the raw signal. Without a `method` nothing happens.

        Parameters
        ----------
        lowcut : float | None
            The lower cutoff frequency for the filter, by default None
        highcut : float | None
            The upper cutoff frequency for the filter, by default None
        method : str
            Which filter method to use, see `neurokit2.signal_filter` for more information
        order : int
            The filter order to use
        window_size : int | "default"
            The window size to use for FIR and Savitzky-Golay filters
        powerline : int | float
            The powerline frequency to use, only used with method="powerline"

        Raises
        ------
        Exception
            Whatever `neurokit2.signal_filter` raises for parameters it cannot use (e.g. a cutoff above the Nyquist
            frequency). The signal is unchanged then.
        """
        if kwargs.get("method") is None:
            return
        sig_data = self.processed_signal.to_numpy(allow_copy=True)
        filtered, filter_params = filter_signal(sig_data, self.sampling_rate, **kwargs)
        self._is_filtered = True
        self._processing_parameters.filter_parameters.append(filter_params)
        self.data = self.data.with_columns(pl.Series(self.processed_signal_name, filtered))

    def standardize_signal(self, **kwargs: Unpack[SignalStandardizeKwargs]) -> None:
        """
        Standardize this section's signal using the specified parameters. Based on `neurokit2.standardize`.

        Parameters
        ----------
        robust : bool
            If True, uses median absolute deviation (MAD) instead of standard deviation
        window_size : int
            If using rolling standardization, the window size to use
        """
        if self._is_standardized:
            logger.warning("Signal is already standardized. Skipping standardization.")
            return
        window_size = kwargs.get("window_size", None)
        robust = kwargs.get("robust", False)
        if robust and window_size:
            window_size = None

        standardized = standardize_signal(self.processed_signal, robust=robust, window_size=window_size)

        self.data = self.data.with_columns(
            standardized.replace([float("inf"), float("-inf")], None)
            .fill_nan(None)
            .fill_null(strategy="backward")
            .alias(self.processed_signal_name)
        )
        self._is_standardized = True

        self._processing_parameters.standardization_parameters = kwargs

    def apply_processing(self, request: ProcessingRequest) -> None:
        """
        Resets the signal and peaks, then applies the filter steps in order and the standardization.

        An empty request leaves the section reset. A step that fails raises; the caller decides what to do with the
        partly processed signal (`apply_config` resets it).
        """
        self.reset_signal()
        for step in request.filters:
            self.filter_signal(**step)
        if request.standardize is not None:
            self.standardize_signal(**request.standardize)

    def apply_config(self, config: ProcessingConfig) -> None:
        """
        The processing half of a Run: resets the section, applies the filter steps and standardization of `config`,
        takes over its rate settings and its double beat check and records it as `applied_config`. Peak detection
        is run separately on the result (`DataController.run_config` does that on a worker thread); the peaks it
        sets are rated by the check right away.

        Raises
        ------
        Exception
            When a processing step fails. The section is reset to the raw signal first, so it is never left
            half processed.
        """
        try:
            self.apply_processing(ProcessingRequest(filters=config.filters, standardize=config.standardization))
        except Exception:
            self.reset_signal()
            raise
        self._processing_parameters.rate = config.rate
        self._processing_parameters.double_beat_check = config.double_beat_check
        self._processing_parameters.configuration = config.name
        self._processing_parameters.configuration_id = config.id
        self._applied_config = config

    @logger.catch(message="Peak detection failed. Please check the parameters and try again.")
    def detect_peaks(self, steps: Sequence[PeakStep]) -> None:
        """
        Finds peaks in the processed signal by running the detection `steps` in order (`run_peak_steps`) and
        replaces the existing peaks with the result.
        """
        peaks = run_peak_steps(self.processed_signal.to_numpy(allow_copy=True), self.sampling_rate, steps)
        self.set_detected_peaks(peaks, steps)

    def set_detected_peaks(self, peaks: npt.NDArray[np.intp], steps: Sequence[PeakStep]) -> None:
        """Replaces the peaks with the result of a detection run and records which steps produced them."""
        self._processing_parameters.peak_steps = tuple(steps)
        self.set_peaks(peaks)
        self.peaks_detected = True

    @logger.catch(message="Peak detection in selection failed. Please check the parameters and try again.")
    def detect_peaks_in_range(
        self,
        start: int,
        stop: int,
        steps: Sequence[PeakStep],
        *,
        edge_buffer: int = 10,
    ) -> None:
        """
        Runs the detection `steps` on the section indices `[start, stop]` only and adds the result to the existing
        peaks.

        Every step sees the selected samples only, so a threshold derived from the signal (a percentile, a range) is
        the one of the selection. `edge_buffer` samples are trimmed from both ends of the selection so that boundary
        effects do not produce spurious peaks at the selection borders.
        """
        b_left = max(start + edge_buffer, 0)
        b_right = min(stop - edge_buffer, self.processed_signal.len())
        if b_right <= b_left:
            logger.warning(f"Selection [{start}, {stop}] is too small for peak detection.")
            return

        data = self.processed_signal.slice(b_left, b_right - b_left).to_numpy(allow_copy=True)
        peaks = run_peak_steps(data, self.sampling_rate, steps) + b_left

        self._processing_parameters.peak_steps = tuple(steps)

        self.update_peaks("add", peaks)

    def set_rate_settings(self, rate: RateSettings) -> None:
        """
        Stores new rate settings, also in `applied_config`. The rate is recomputed on the next `update_rate_data`.

        A locked section keeps the settings its result was computed with: the call logs a warning and does nothing.
        """
        if rate == self.rate:
            return
        if self.is_locked:
            logger.warning(
                "Unable to change the rate settings because the section is locked. Please unlock the section and "
                "try again."
            )
            return
        self._processing_parameters.rate = rate
        if self._applied_config is not None:
            self._applied_config = attrs.evolve(self._applied_config, rate=rate)
        self._rate_is_synced = False

    def set_peaks(self, peaks: npt.NDArray[np.intp], update_rate: bool = True) -> None:
        """
        Sets the `is_peak` column in `self.data` to 1 at the indices provided in `peaks`, and to 0
        everywhere else.

        Parameters
        ----------
        peaks : NDArray[np.int32]
            A 1D array of integers representing the indices of the peaks in the processed signal.
        update_rate : bool
            Whether to recalculate the signal rate based on the new peaks. Defaults to True.
        """
        peaks = peaks[peaks >= 0]

        pl_peaks = pl.Series("", peaks, pl.Int32)

        self.data = self.data.with_columns(
            pl.when(pl.col(SECTION_INDEX_COL).is_in(pl_peaks.implode()))
            .then(pl.lit(1))
            .otherwise(pl.lit(0))
            .cast(pl.Int8)
            .alias(IS_PEAK_COL)
        )
        self._invalidate_peaks()
        self._refresh_double_beats()

        self.manual_peak_edits.clear()
        self._rate_is_synced = False
        if update_rate:
            self.update_rate_data()

    def update_peaks(
        self,
        action: UpdatePeaksAction,
        peaks: npt.NDArray[np.intp],
        update_rate: bool = True,
    ) -> None:
        """
        Updates the `is_peak` column in `self.data` at the given indices according to the provided
        action, while keeping the rest of the column values the same.

        Parameters
        ----------
        action : {"add", "remove"}
            How the peaks should be updated:
            - "add" : Set the `is_peak` column to 1 at the indices provided in `peaks`.
            - "remove" : Set the `is_peak` column to 0 at the indices provided in `peaks`.

        peaks : ndarray
            A 1D array of integers representing the indices of the peaks in the processed signal.
        update_rate : bool
            Whether to recalculate the signal rate based on the new peaks. Defaults to True.

        """
        pl_peaks = pl.Series("peaks", peaks, pl.Int32)
        then_value = 1 if action in ["a", "add"] else 0

        updated_data = (
            self.data.lazy()
            .select(
                pl.when(pl.col(SECTION_INDEX_COL).is_in(pl_peaks.implode()))
                .then(pl.lit(then_value))
                .otherwise(pl.col(IS_PEAK_COL))
                .cast(pl.Int8)
                .alias(IS_PEAK_COL)
            )
            .collect()
            .get_column(IS_PEAK_COL)
        )

        changed_indices = pl.arg_where(updated_data != self.data.get_column(IS_PEAK_COL), eager=True)

        self.data = self.data.with_columns(is_peak=updated_data)
        self._invalidate_peaks()
        self._refresh_double_beats()

        if action == "add":
            self.manual_peak_edits.new_added(changed_indices)
        else:
            self.manual_peak_edits.new_removed(changed_indices)

        self._rate_is_synced = False
        if update_rate and self.peaks_local.len() > 3:
            self.update_rate_data()

    def update_rate_data(self, full_info: bool = False, force: bool = False) -> None:
        """
        Recalculates the signal rate based on the current peaks, using the section's rate settings (`rate`).

        Parameters
        ----------
        full_info : bool, default False
            If True, calculates summary statistics in addition to the rate, by default False
        force : bool, default False
            If True, recalculates the rate even if the `_rate_is_synced` flag is True, by default False
        """
        if not force and (self._rate_is_synced or self.is_locked):
            logger.debug("Rate data is already up to date.")
            return

        self.rate_data = compute_rate_data(
            self.data, self.sampling_rate, self.info_name, self.rate, full_info=full_info
        )
        self._rate_is_synced = True

    def get_mean_rate_per_temperature(self) -> pl.DataFrame:
        """
        Mean, median, standard deviation, minimum and maximum of the rate per 0.1 step of the info column's window
        mean. One row of nulls when the section has no info column. Needs a rate computed with `full_info=True`.
        """
        info_col = self.info_name
        if info_col is None:
            return pl.DataFrame(
                {
                    "rate_mean": [np.nan],
                    "rate_median": [np.nan],
                    "rate_std": [np.nan],
                    "rate_min": [np.nan],
                    "rate_max": [np.nan],
                },
                nan_to_null=True,
            )
        return (
            self.rate_data.group_by(pl.col(f"{info_col}_mean").round(1))
            .agg(
                pl.mean("rate_bpm").alias("rate_mean"),
                pl.median("rate_bpm").alias("rate_median"),
                pl.std("rate_bpm").alias("rate_std"),
                pl.min("rate_bpm").alias("rate_min"),
                pl.max("rate_bpm").alias("rate_max"),
            )
            .sort(f"{info_col}_mean")
        )

    def _manual_edits_expr(self) -> pl.Expr:
        """The `is_manual` column of the current manual edits: 1 for an added peak, -1 for a removed one, else 0."""
        pl_added = pl.Series("added", self.manual_peak_edits.added, pl.Int32)
        pl_removed = pl.Series("removed", self.manual_peak_edits.removed, pl.Int32)
        return (
            pl.when(pl.col(SECTION_INDEX_COL).is_in(pl_added.implode()))
            .then(pl.lit(1))
            .when(pl.col(SECTION_INDEX_COL).is_in(pl_removed.implode()))
            .then(pl.lit(-1))
            .otherwise(pl.lit(0))
            .cast(pl.Int8)
            .alias(IS_MANUAL_COL)
        )

    def _add_manual_peak_edits_column(self) -> None:
        self.data = self.data.with_columns(self._manual_edits_expr())

    # --- Project file ------------------------------------------------------------------------------------------------

    @property
    def is_pristine(self) -> bool:
        """Whether nothing was done to the section yet: raw signal, no peaks, no configuration."""
        return (
            self._applied_config is None
            and self.unreadable_config is None
            and not self._is_filtered
            and not self._is_standardized
            and self.peaks_local.is_empty()
        )

    @property
    def processing_parameters(self) -> ProcessingParameters:
        """What was done to the signal and peaks; read-only view for the result workers and the tests."""
        return self._processing_parameters

    def derived_frame(self) -> pl.DataFrame:
        """
        What a project file stores of the section besides the raw data: the processed signal, `is_peak`, an
        up-to-date `is_manual` and, when the section carries them, the marks of the double beat check
        (`constants.DOUBLE_BEAT_COLS`), one row per sample. Reads only; `data` is not replaced.
        """
        return self.data.select(
            pl.col(self.processed_signal_name),
            pl.col(IS_PEAK_COL),
            self._manual_edits_expr(),
            *(pl.col(name) for name in DOUBLE_BEAT_COLS if self.has_double_beat_check),
        )

    def restore_state(
        self,
        *,
        derived: pl.DataFrame,
        applied_config: ProcessingConfig | None = None,
        unreadable_config: dict[str, Any] | None = None,
        peaks_detected: bool = False,
        manual_added: Sequence[int] = (),
        manual_removed: Sequence[int] = (),
        peak_data: pl.DataFrame | None = None,
        rate_data: pl.DataFrame | None = None,
        double_beat_windows: pl.DataFrame | None = None,
    ) -> None:
        """
        Puts a freshly created section into a state that was stored in a project file. The counterpart of
        `derived_frame`, the state attributes and the result frames.

        Nothing is processed or detected again: signal and peaks are taken from `derived`, the processing history
        from `applied_config`. With both `peak_data` and `rate_data` the section is locked on these result frames.
        Without them it stays unlocked, and its rate is computed from the stored peaks with the section's rate
        settings, as after any peak change. The rate settings and the settings of the double beat check are given
        to the constructor. The marks of the check are taken from `derived` and `double_beat_windows`; a section
        with a check whose marks are not stored gets them rated again, unless it is locked.

        Raises
        ------
        ValueError
            When `derived` lacks a column or does not have one row per sample of the section.
        """
        missing = [c for c in (self.processed_signal_name, IS_PEAK_COL, IS_MANUAL_COL) if c not in derived.columns]
        if missing:
            raise ValueError(f"The stored section data lacks the column(s) {', '.join(missing)}.")
        if derived.height != self.data.height:
            raise ValueError(f"The stored section data has {derived.height} rows, the section {self.data.height}.")

        self.data = self.data.with_columns(
            derived.get_column(self.processed_signal_name),
            derived.get_column(IS_PEAK_COL).cast(pl.Int8),
            derived.get_column(IS_MANUAL_COL).cast(pl.Int8),
        )
        self._invalidate_peaks()
        stored_marks = (
            self.double_beat_check is not None
            and double_beat_windows is not None
            and all(name in derived.columns for name in DOUBLE_BEAT_COLS)
        )
        if stored_marks and double_beat_windows is not None:
            self.data = self.data.with_columns(derived.get_column(name).cast(pl.Int8) for name in DOUBLE_BEAT_COLS)
            self._double_beat_windows = double_beat_windows
        elif peak_data is None or rate_data is None:
            self._refresh_double_beats()

        history = self._processing_parameters
        history.reset()
        if applied_config is not None:
            # The section's rate settings and double beat check are the ones that count.
            applied_config = attrs.evolve(applied_config, rate=self.rate, double_beat_check=self.double_beat_check)
            history.configuration = applied_config.name
            history.configuration_id = applied_config.id
            history.filter_parameters = list(applied_config.filters)
            history.standardization_parameters = applied_config.standardization
            if peaks_detected:
                history.peak_steps = applied_config.detection.steps
            self._is_filtered = bool(applied_config.filters)
            self._is_standardized = applied_config.standardization is not None
        else:
            # Without a readable configuration the steps are unknown; whether the signal differs from the raw one
            # is not.
            self._is_filtered = not self.processed_signal.equals(self.raw_signal, check_names=False)
            self._is_standardized = False
        self._applied_config = applied_config
        self.unreadable_config = unreadable_config
        self.peaks_detected = peaks_detected
        self._manual_peak_edits = ManualPeakEdits(added=list(manual_added), removed=list(manual_removed))

        if peak_data is not None and rate_data is not None:
            self._result_data.peak_data = peak_data
            self._result_data.rate_data = rate_data
            self._rate_is_synced = True
            self.set_locked(True)
            return
        self._rate_is_synced = False
        # The instantaneous rate needs two peaks; below that `compute_rate_instant` only logs a warning.
        needed = 1 if self.rate.method == RateComputationMethod.RollingWindow else 2
        if self.peaks_local.len() >= needed:
            self.update_rate_data()

    def get_metadata(self) -> SectionMetadata:
        """The section's metadata snapshot (shares the processing history object)."""
        return SectionMetadata(
            signal_name=self.signal_name,
            section_id=self.section_id,
            sampling_rate=self.sampling_rate,
            global_bounds=self.global_bounds,
            processing_parameters=self._processing_parameters,
            rate_computation_method=self.rate.method,
        )

    def get_peak_pos(self) -> pl.DataFrame:
        """Section index and processed value of every peak, for the plot's scatter."""
        return (
            self.data.lazy()
            .filter(pl.col(IS_PEAK_COL) == 1)
            .select(
                pl.col(SECTION_INDEX_COL),
                pl.col(self.processed_signal_name),
            )
            .collect()
        )

    def lock_result(self) -> None:
        """Computes the final result synchronously and locks the section. `SectionResultWorker` is the threaded form."""
        self.update_peak_data(include_global=True, include_info=True, include_marker=True, include_rise=True)
        self.update_rate_data(full_info=True, force=True)
        self.set_locked(True)

    def apply_lock_result(self, peak_data: pl.DataFrame, rate_data: pl.DataFrame) -> None:
        """Stores frames computed elsewhere (see `SectionResultWorker`) and locks the section."""
        self.peak_data = peak_data
        self.rate_data = rate_data
        self._rate_is_synced = True
        self.set_locked(True)

    def get_result(self) -> DetailedSectionResult:
        """Everything about the section in one object; also writes the `is_manual` column into `data`."""
        metadata = self.get_metadata()
        self._add_manual_peak_edits_column()
        section_df = self.data
        manual_edits = self.manual_peak_edits

        section_result = self._result_data
        rate_per_temperature = self.get_mean_rate_per_temperature()
        return DetailedSectionResult(
            metadata=metadata,
            section_dataframe=section_df,
            manual_peak_edits=manual_edits,
            section_result=section_result,
            rate_per_temperature=rate_per_temperature,
        )

    def update_peak_data(
        self,
        include_global: bool = False,
        include_times: bool = False,
        include_intervals: bool = False,
        include_info: bool = False,
        include_marker: bool = False,
        include_rise: bool = False,
    ) -> None:
        """
        Update the peak data for the section.

        Parameters
        ----------
        include_global : bool, optional
            Whether to add the global index values to the peak dataframe, by default False
        include_times : bool, optional
            Whether to add the time values to the peak dataframe, by default False
        include_intervals : bool, optional
            Whether to add a column for the intervals between peaks, by default False
        include_info : bool, optional
            Whether to add a column with the values in the `info_name` column, by default False
        include_marker : bool, optional
            Whether to add the `contains_marker` column, by default False
        include_rise : bool, optional
            Whether to add the `rise_height` and `rise_time` columns (see `rise_settings`), by default False

        Raises
        ------
        RuntimeError
            If the number of detected peaks is less than 3.
        """
        rise_direction, max_rise_samples = rise_settings(self._processing_parameters)
        self.peak_data = compute_peak_data(
            self.data,
            self.processed_signal_name,
            self.sampling_rate,
            self.info_name,
            include_global=include_global,
            include_times=include_times,
            include_intervals=include_intervals,
            include_info=include_info,
            include_marker=include_marker,
            include_rise=include_rise,
            rise_direction=rise_direction,
            max_rise_samples=max_rise_samples,
        )

    def reset_signal(self) -> None:
        """
        Resets the signal data and processing parameters to their initial state.

        This function clears any manual peak edits, forgets the applied configuration, resets the flags related to
        the signal processing, and restores the raw signal. The rate settings are kept.
        """
        self.data = (
            self.data.lazy()
            .with_columns(
                pl.col(self.signal_name).alias(self.processed_signal_name),
                pl.lit(0, pl.Int8).alias(IS_PEAK_COL),
                pl.lit(0, pl.Int8).alias(IS_MANUAL_COL),
            )
            .collect()
        )
        self._invalidate_peaks()
        self._drop_double_beat_columns()  # they describe the peaks that are gone now; the settings stay
        self._clear_result_frames()
        self.manual_peak_edits.clear()
        self._rate_is_synced = False
        self._is_filtered = False
        self._is_standardized = False
        self._applied_config = None
        self.unreadable_config = None
        self.peaks_detected = False
        self._processing_parameters.reset()

    def reset_peaks(self) -> None:
        """
        Resets the peak indicators in the signal data to their default values.

        This function clears any manual peak edits and updates the signal data to indicate that there are no peaks. It
        also resets the processing parameters specifically related to peak detection.
        """
        self.data = (
            self.data.lazy()
            .with_columns(
                pl.lit(0, pl.Int8).alias(IS_PEAK_COL),
                pl.lit(0, pl.Int8).alias(IS_MANUAL_COL),
            )
            .collect()
        )
        self._invalidate_peaks()
        self._drop_double_beat_columns()  # they describe the peaks that are gone now; the settings stay
        self._clear_result_frames()
        self.manual_peak_edits.clear()
        self._rate_is_synced = False
        self.peaks_detected = False
        self._processing_parameters.reset(peaks_only=True)

    def _clear_result_frames(self) -> None:
        """
        Empties `peak_data` and `rate_data`.

        Called when the peaks are discarded, so that anything redrawing from `rate_data` afterwards shows no rate
        instead of the rate of the peaks that no longer exist.
        """
        if self.is_locked:
            return
        self._result_data.peak_data = pl.DataFrame()
        self._result_data.rate_data = pl.DataFrame()

    def get_summary(self) -> SectionSummaryDict:
        """What the Section Summary dialog shows."""
        return {
            "name": self.section_id.pretty_name(),
            "size": self.data.height,
            "sampling_rate": self.sampling_rate,
            "start_index": self.global_bounds[0],
            "end_index": self.global_bounds[1],
            "peak_count": self.peaks_local.len(),
            "processing_parameters": self._processing_parameters.to_dict(),
        }

    def __repr__(self) -> str:
        # Section stats
        metadata = self.get_metadata()
        size = self.data.height
        processing_history: dict[str, str] = {
            f"Run {i}": repr(hist) for i, hist in enumerate(self._processing_parameters.filter_parameters, start=1)
        }
        stat_dict = {
            "Name": self.section_id.pretty_name(),
            "Size": f"{size} samples",
            "Sampling rate": f"{metadata.sampling_rate} Hz",
            "Start Index": str(metadata.global_bounds[0]),
            "End Index": str(metadata.global_bounds[1]),
            "Peak Count": str(self.peaks_local.len()),
            "Processing History": pprint.pformat(processing_history),
        }

        return pprint.pformat(stat_dict, indent=2, width=120, underscore_numbers=True)
