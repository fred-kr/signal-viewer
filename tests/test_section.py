"""
Behavioral tests for `Section`: the data-frame layout it builds, peak bookkeeping, and rate computation.

These run without a Qt event loop.
"""

import attrs
import numpy as np
import polars as pl
import pytest

from signal_viewer.constants import INDEX_COL, IS_MANUAL_COL, IS_MARKER_COL, IS_PEAK_COL, SECTION_INDEX_COL
from signal_viewer.enum_defs import (
    FilterMethod,
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    PeakRefinementMethod,
    RateComputationMethod,
    StandardizationMethod,
)
from signal_viewer.sv_data.processing_config import TEMPLATE_ECG_NEUROKIT, TEMPLATE_PPG_ELGENDI
from signal_viewer.sv_data.section import (
    Section,
    compute_peak_data,
    compute_rate_data,
    compute_rate_instant,
)
from signal_viewer.sv_data.workers import PeakDetectionWorker, SectionResultWorker
from signal_viewer.type_defs import PeakDetectionRequest, PeaksLocalMaxima, PeakStep, ProcessingRequest, RateSettings

FS = 100  # Hz
SECONDS = 120
N = FS * SECONDS


def make_df(with_info: bool = True) -> pl.DataFrame:
    """A 1 Hz sine sampled at 100 Hz for 120 s, so one peak per second (60 bpm) at sample 25 + 100k."""
    t = np.arange(N) / FS
    cols: dict[str, np.ndarray] = {
        INDEX_COL: np.arange(N, dtype=np.uint32),
        "sig": np.sin(2 * np.pi * t),
    }
    if with_info:
        cols["temp"] = np.linspace(20.0, 30.0, N)
    return pl.DataFrame(cols)


def sine_peaks() -> np.ndarray:
    return np.arange(25, N, FS)


def detect(s: Section, *steps: PeakStep) -> None:
    """Detects peaks the way the app does: `PeakDetectionWorker` computes, `set_detected_peaks` stores."""
    request = PeakDetectionRequest.of(*steps)
    s.set_detected_peaks(PeakDetectionWorker(s, request).compute().peaks, request.steps)


def lock(s: Section) -> None:
    """Locks the way the app does: `SectionResultWorker` computes, `apply_lock_result` stores."""
    result = SectionResultWorker(s).compute()
    s.apply_lock_result(result.peak_data, result.rate_data)


def test_section_adds_bookkeeping_columns() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")

    assert s.data.columns == [
        INDEX_COL,
        SECTION_INDEX_COL,
        "sig",
        "temp",
        "sig_processed",
        IS_PEAK_COL,
        IS_MANUAL_COL,
        IS_MARKER_COL,
    ]
    assert s.data.schema[INDEX_COL] == pl.Int32
    assert s.data.schema[SECTION_INDEX_COL] == pl.Int32
    assert s.sampling_rate == FS
    assert s.global_bounds == (0, N - 1)
    assert s.processed_signal.equals(s.raw_signal)
    assert s.peaks_local.is_empty()


def test_section_without_info_column() -> None:
    s = Section(make_df(with_info=False), "sig", FS)

    assert s.info_name is None

    s.set_peaks(sine_peaks())

    simple = s.get_simple_result(step_size=10)
    assert simple.columns == [INDEX_COL, "rate_bpm", "group_var", "contains_marker"]


def test_unknown_columns_raise() -> None:
    with pytest.raises(ValueError, match="Info column"):
        Section(make_df(), "sig", FS, info_column="<No Selection>")
    with pytest.raises(ValueError, match="Signal column"):
        Section(make_df(), "missing", FS)


def test_set_peaks_marks_rows() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")
    s.set_peaks(np.array([100, 200, 300]), update_rate=False)

    assert s.peaks_local.to_list() == [100, 200, 300]
    assert s.data.get_column(IS_PEAK_COL).sum() == 3

    pos = s.get_peak_pos()
    assert pos.columns == [SECTION_INDEX_COL, "sig_processed"]
    assert pos.height == 3


def test_update_peaks_tracks_manual_edits() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")
    s.set_peaks(np.array([100, 200, 300]), update_rate=False)

    s.update_peaks("add", np.array([400]), update_rate=False)
    assert s.peaks_local.to_list() == [100, 200, 300, 400]
    assert s.manual_peak_edits.added == [400]
    assert s.manual_peak_edits.removed == []

    s.update_peaks("remove", np.array([100]), update_rate=False)
    assert s.peaks_local.to_list() == [200, 300, 400]
    assert s.manual_peak_edits.removed == [100]

    # Removing a manually added peak cancels the addition instead of recording a removal.
    s.update_peaks("remove", np.array([400]), update_rate=False)
    assert s.peaks_local.to_list() == [200, 300]
    assert s.manual_peak_edits.added == []
    assert s.manual_peak_edits.removed == [100]

    # Adding an index that is already a peak changes nothing.
    s.update_peaks("add", np.array([200]), update_rate=False)
    assert s.manual_peak_edits.added == []


def test_reset_peaks_clears_peaks_and_edits() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")
    s.set_peaks(np.array([100, 200, 300]), update_rate=False)
    s.update_peaks("add", np.array([400]), update_rate=False)

    s.reset_peaks()

    assert s.peaks_local.is_empty()
    assert s.manual_peak_edits.added == []
    assert s.manual_peak_edits.removed == []
    assert s.data.get_column(IS_MANUAL_COL).sum() == 0


def test_rolling_rate_with_and_without_info() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")
    s.set_peaks(sine_peaks(), update_rate=False)

    # 120 s of data, 60 s windows every 10 s, incomplete windows dropped: 7 windows of exactly 60 peaks each.
    s.update_rate_data()
    rate = s.rate_data
    assert rate.columns == [SECTION_INDEX_COL, "rate_bpm", "contains_marker"]
    assert rate.height == 7
    assert rate.get_column("rate_bpm").to_list() == pytest.approx([60.0] * 7)

    s.update_rate_data(full_info=True, force=True)
    full = s.rate_data
    assert full.height == 7
    assert {"temp_mean", "temp_std", "temp_min", "temp_max"} <= set(full.columns)


def test_apply_processing_resets_then_applies_steps() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")
    s.set_peaks(sine_peaks(), update_rate=False)

    s.apply_processing(
        ProcessingRequest(
            filters=({"lowcut": 0.5, "highcut": 8.0, "method": FilterMethod.Butterworth, "order": 3},),
            standardize={"method": StandardizationMethod.ZScore, "robust": False, "window_size": None},
        )
    )
    assert s.is_filtered
    assert s.is_standardized
    assert len(s.processing_parameters.filter_parameters) == 1
    assert s.peaks_local.is_empty(), "processing starts from a clean signal, so peaks are dropped"
    mean = s.processed_signal.mean()
    assert isinstance(mean, float)
    assert abs(mean) < 1e-6

    s.apply_processing(ProcessingRequest())
    assert not (s.is_filtered or s.is_standardized) and s.applied_config is None
    assert not s.processing_parameters.filter_parameters
    assert s.processed_signal.equals(s.raw_signal)


def test_filter_steps_are_applied_in_order() -> None:
    """Each step filters the outcome of the previous one, and every step is recorded in the summary."""
    highpass = {"lowcut": 0.5, "highcut": None, "method": FilterMethod.Butterworth, "order": 5}
    powerline = {"method": FilterMethod.Powerline, "powerline": 50}
    both = Section(make_df(), "sig", FS)
    both.apply_processing(ProcessingRequest(filters=(highpass, powerline)))

    by_hand = Section(make_df(), "sig", FS)
    by_hand.filter_signal(**highpass)
    after_first = by_hand.processed_signal
    by_hand.filter_signal(**powerline)

    assert len(both.processing_parameters.filter_parameters) == 2
    assert both.processed_signal.equals(by_hand.processed_signal)
    assert not both.processed_signal.equals(after_first), "the second step changed the signal again"
    recorded = both.get_summary()["processing_parameters"]["filter_parameters"]
    assert [step["method"] for step in recorded] == [FilterMethod.Butterworth, FilterMethod.Powerline]


def test_apply_config_records_the_configuration_and_takes_its_rate() -> None:
    config = attrs.evolve(TEMPLATE_PPG_ELGENDI, rate=RateSettings(window_length=30, step=5))
    s = Section(make_df(), "sig", FS, info_column="temp")
    assert s.applied_config is None

    s.apply_config(config)

    assert s.applied_config is config
    assert s.is_filtered
    assert s.rate == config.rate
    assert not s.peaks_detected, "detection is a separate step"
    summary = s.get_summary()["processing_parameters"]
    assert summary["configuration"] == "PPG Elgendi"
    assert summary["configuration_id"] == "template.ppg_elgendi"
    assert summary["rate_parameters"] == {
        "method": "rolling_window",
        "window_length": 30,
        "step": 5,
        "incomplete_windows": "drop",
    }

    s.set_detected_peaks(sine_peaks(), config.detection.steps)
    assert s.peaks_detected
    s.reset_peaks()
    assert not s.peaks_detected
    assert s.applied_config is config, "clearing the peaks keeps the processed signal and its configuration"

    s.reset_signal()
    assert s.applied_config is None
    assert s.rate == config.rate, "the rate settings are state of the section, not processing history"
    assert s.get_summary()["processing_parameters"]["configuration"] is None


def test_a_failing_step_leaves_the_section_reset() -> None:
    # A 60 Hz notch is impossible at 100 Hz sampling (Nyquist 50 Hz), so the second step raises.
    config = attrs.evolve(
        TEMPLATE_ECG_NEUROKIT,
        filters=(
            TEMPLATE_ECG_NEUROKIT.filters[0],
            {"method": FilterMethod.Butterworth, "lowcut": 60.0, "highcut": None, "order": 2},
        ),
    )
    s = Section(make_df(), "sig", FS)
    s.set_peaks(sine_peaks(), update_rate=False)

    with pytest.raises(Exception):  # noqa: B017 - whatever scipy raises for the cutoff
        s.apply_config(config)

    assert s.applied_config is None
    assert not s.processing_parameters.filter_parameters and not s.is_filtered
    assert s.processed_signal.equals(s.raw_signal)
    assert s.peaks_local.is_empty()


def test_detect_peaks_in_range_adds_to_existing_peaks() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")
    s.set_peaks(np.array([25, 125]), update_rate=False)

    s.detect_peaks_in_range(
        1000,
        2000,
        (PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=40)),),
    )

    peaks = s.peaks_local.to_list()
    assert peaks[:2] == [25, 125]
    # Sine maxima inside [1010, 1990) after trimming the 10-sample edge buffer.
    assert peaks[2:] == list(range(1025, 2000, 100))
    assert s.manual_peak_edits.added == peaks[2:]


def test_detection_steps_run_in_order_and_are_recorded() -> None:
    """A clipped sine: the detector alone returns every sample of each flat top, the merge step one per second."""
    df = make_df().with_columns(pl.col("sig").clip(upper_bound=0.9))
    s = Section(df, "sig", FS, info_column="temp")
    detector = PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=40))
    merge = PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 40})

    detect(s, detector)
    assert len(s.peaks_local) > SECONDS
    assert s.get_summary()["processing_parameters"]["peak_detection_steps"] == [
        {"method": "local_maxima", "parameters": {"search_radius": 40}}
    ]

    detect(s, detector, merge)
    assert len(s.peaks_local) == SECONDS
    assert s.peaks_detected
    assert s.get_summary()["processing_parameters"]["peak_detection_steps"] == [
        {"method": "local_maxima", "parameters": {"search_radius": 40}},
        {"method": "merge_close_peaks", "parameters": {"min_distance": 40}},
    ]

    s.reset_peaks()
    assert s.get_summary()["processing_parameters"]["peak_detection_steps"] == []


def test_detection_steps_that_cannot_run_leave_the_section_as_it_was() -> None:
    """The worker raises on a list without a detector (the app reports it), so nothing reaches the section."""
    s = Section(make_df(), "sig", FS, info_column="temp")
    merge = PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 40})

    with pytest.raises(ValueError, match="has to be a peak detector"):
        detect(s, merge)

    assert s.peaks_local.is_empty() and not s.peaks_detected
    assert s.get_summary()["processing_parameters"]["peak_detection_steps"] == []


def test_rate_settings_live_on_the_section() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")
    assert s.rate == RateSettings()
    s.set_peaks(sine_peaks())
    assert s.rate_data.height == 7

    new_rate = RateSettings(window_length=30, step=5, incomplete_windows=IncompleteWindowMethod.Drop)
    s.set_rate_settings(new_rate)
    assert s.rate == new_rate
    assert not s._rate_is_synced, "changing the settings invalidates the computed rate"
    assert s.peaks_local.to_list() == sine_peaks().tolist(), "the peaks are not touched"

    s.update_rate_data()
    # 30 s windows every 5 s over 120 s: starts 0, 5, ..., 90 are complete.
    assert s.rate_data.height == 19
    assert s.rate_data.get_column("rate_bpm").to_list() == pytest.approx([60.0] * 19)

    # Without the full-info rate there is no info mean to attach; with it there is.
    simple = s.get_simple_result()
    assert simple.columns == [INDEX_COL, "rate_bpm", "group_var", "contains_marker"]
    assert simple.get_column(INDEX_COL).to_list()[:3] == [0, 500, 1000], "step defaults to the section's settings"

    s.update_rate_data(full_info=True, force=True)
    simple = s.get_simple_result(group_var="A")
    assert simple.columns == [INDEX_COL, "temp_mean", "rate_bpm", "group_var", "contains_marker"]
    assert simple.get_column("group_var").to_list() == ["A"] * 19

    s.set_rate_settings(RateSettings(method=RateComputationMethod.Instantaneous))
    s.update_rate_data()
    assert s.rate_data.height == N, "the instantaneous rate has one value per sample"
    assert s.get_metadata().rate_computation_method == RateComputationMethod.Instantaneous


def test_rate_settings_follow_into_the_applied_configuration() -> None:
    """A project file stores `applied_config`, so it must carry the settings the rate was computed with."""
    s = Section(make_df(), "sig", FS)
    s.apply_config(TEMPLATE_PPG_ELGENDI)
    new_rate = RateSettings(window_length=30, step=5)

    s.set_rate_settings(new_rate)

    assert s.applied_config is not None
    assert s.applied_config.rate == new_rate
    assert s.applied_config.same_recipe(attrs.evolve(TEMPLATE_PPG_ELGENDI, rate=new_rate))
    assert s.is_filtered, "the processed signal is untouched"


def test_a_locked_section_keeps_its_rate_settings() -> None:
    s = Section(make_df(), "sig", FS)
    s.set_peaks(sine_peaks())
    lock(s)

    s.set_rate_settings(RateSettings(window_length=30, step=5))

    assert s.rate == RateSettings()
    assert s.rate_data.height == 7


def test_locked_section_rejects_result_updates() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")
    s.set_peaks(sine_peaks())
    before = s.rate_data

    s.set_locked(True)
    s.rate_data = pl.DataFrame()

    assert s.is_locked
    assert s.rate_data.equals(before)


def test_reset_peaks_empties_result_frames() -> None:
    """Views redraw from `rate_data`, so discarding the peaks must also discard the rate computed from them."""
    s = Section(make_df(), "sig", FS, info_column="temp")
    s.set_peaks(sine_peaks())
    assert not s.rate_data.is_empty()

    s.reset_peaks()
    assert s.rate_data.is_empty()
    assert s.peak_data.is_empty()

    s.set_peaks(sine_peaks())
    s.reset_signal()
    assert s.rate_data.is_empty()


def test_compute_helpers_are_pure() -> None:
    """The threaded result worker uses these on a frame snapshot; they must not touch the section."""
    s = Section(make_df(), "sig", FS, info_column="temp")
    s.set_peaks(sine_peaks(), update_rate=False)
    snapshot = s.data

    with pytest.raises(RuntimeError, match="at least 3"):
        compute_peak_data(make_df().pipe(lambda df: Section(df, "sig", FS).data), "sig_processed", FS, None)

    peak_df = compute_peak_data(snapshot, "sig_processed", FS, "temp", include_global=True, include_info=True)
    assert peak_df.columns == [SECTION_INDEX_COL, "sig_processed", "global_index", "temp"]
    assert peak_df.height == len(sine_peaks())

    rate_df = compute_rate_data(snapshot, FS, "temp", s.rate, full_info=True)
    assert rate_df.height == 7
    assert "temp_mean" in rate_df.columns

    inst = compute_rate_data(snapshot, FS, "temp", RateSettings(method=RateComputationMethod.Instantaneous))
    assert inst.height == N
    assert compute_rate_instant(Section(make_df(), "sig", FS).data, FS).is_empty(), "no peaks, no rate"

    assert s.peak_data.is_empty() and s.rate_data.is_empty(), "nothing was assigned to the section"
    assert s.data is snapshot

    s.apply_lock_result(peak_df, rate_df)
    assert s.is_locked
    assert s.peak_data.equals(peak_df) and s.rate_data.equals(rate_df)


def test_peaks_local_is_cached_and_invalidated() -> None:
    s = Section(make_df(), "sig", FS, info_column="temp")
    assert s.peaks_local.is_empty()
    assert s.peaks_local is s.peaks_local, "repeated reads reuse the cached series"

    s.set_peaks(sine_peaks(), update_rate=False)
    assert s.peaks_local.to_list() == sine_peaks().tolist()

    s.update_peaks("remove", np.array([25]), update_rate=False)
    assert s.peaks_local.to_list() == sine_peaks().tolist()[1:]

    s.update_peaks("add", np.array([25]), update_rate=False)
    assert s.peaks_local.to_list() == sine_peaks().tolist()

    s.reset_peaks()
    assert s.peaks_local.is_empty()

    s.set_peaks(sine_peaks(), update_rate=False)
    s.reset_signal()
    assert s.peaks_local.is_empty()
