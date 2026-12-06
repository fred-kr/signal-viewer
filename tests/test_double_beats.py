"""
Tests for the double beat check (`sv_data.double_beats`, the `double_beat_check` block of a configuration, the Double
beats tab of the editor): windows are marked for height steps, for a spacing pattern of two or three, for irregular
spacing and for an elevated rate, each with its own threshold; no peak is ever changed; the marks follow the peaks
and reach the rate, the peak result, the Excel export and the project file.

The section signal is zero except at the peaks, where it holds the peak value (-500 unless a test sets heights).
"""

import itertools
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import attrs
import numpy as np
import polars as pl
import pytest
from loguru import logger
from PySide6 import QtCore, QtWidgets

from signal_viewer.constants import (
    DOUBLE_BEAT_COLS,
    DOUBLE_BEAT_RESULT_COLS,
    HEIGHT_STEP_COL,
    INDEX_COL,
    IS_HEIGHT_STEP_COL,
    RATE_ELEVATED_COL,
    RESERVED_COLUMN_NAMES,
    SPACING_IRREGULAR_COL,
    SPACING_PATTERN_COL,
)
from signal_viewer.enum_defs import PeakDetectionAlgorithm, PeakRefinementMethod, PeakThresholdMethod, SectionChange
from signal_viewer.sv_app import SVApp
from signal_viewer.sv_data.config_store import ConfigStore
from signal_viewer.sv_data.data_controller import DataController
from signal_viewer.sv_data.double_beats import MIN_PEAKS, check_double_beats, elevated_windows, measure_window
from signal_viewer.sv_data.file_io import write_xlsx
from signal_viewer.sv_data.processing_config import (
    DOUBLE_BEAT_PARAMS,
    TEMPLATE_PPG_ELGENDI,
    ProcessingConfig,
    config_from_dict,
    config_to_dict,
    default_peak_step,
    describe_config,
)
from signal_viewer.sv_data.project_file import read_project, session_to_dict, write_project
from signal_viewer.sv_data.section import Section, describe_double_beat_windows
from signal_viewer.sv_data.workers import SectionResultWorker
from signal_viewer.sv_gui import SVGUI
from signal_viewer.sv_plots.graphic_items import pixel_runs
from signal_viewer.sv_plots.plot_controller import DOUBLE_BEAT_STRIPS, OVERVIEW_BAND_HEIGHT, OVERVIEW_HEIGHT
from signal_viewer.sv_widgets.dock_param_inputs import ParameterInputs
from signal_viewer.type_defs import DoubleBeatSettings, PeakDetectionRequest, PeaksLocalMaxima, PeakStep, RateSettings

FS = 20
WINDOW = 60 * FS
SETTINGS = DoubleBeatSettings()
"""The defaults: 60 s windows, 15 / 10 / 20 %, factor 1.25, 1800 s to either side."""
PARAMS = SETTINGS.to_kwargs()
RESULT_COLUMNS = list(DOUBLE_BEAT_RESULT_COLS)
MINUTE_RATE = RateSettings(window_length=60, step=60)


def even_peaks(start: int, stop: int, spacing: int) -> np.ndarray:
    return np.arange(start + spacing // 2, stop, spacing, dtype=np.intp)


def pattern_peaks(start: int, stop: int, *steps: int) -> np.ndarray:
    """Peaks whose spacing repeats `steps` over and over."""
    repeated = np.tile(steps, (stop - start) // sum(steps) + 1)
    peaks = start + steps[0] // 2 + np.concatenate(([0], np.cumsum(repeated)))
    return peaks[peaks < stop].astype(np.intp)


def flat(peaks: np.ndarray, value: float = -500.0) -> np.ndarray:
    return np.full(peaks.size, value)


# --- measures of one window ------------------------------------------------------------------------------------------


def test_even_beats_have_no_change_no_spread_and_no_pattern() -> None:
    peaks = even_peaks(0, WINDOW, 80)
    m = measure_window(peaks, flat(peaks), 0.0)
    assert (m.height_change, m.spacing_change, m.spacing_spread, m.spacing_period) == (0.0, 0.0, 0.0, 0)


def test_too_few_peaks_are_not_measured() -> None:
    peaks = even_peaks(0, WINDOW, 300)
    assert peaks.size < MIN_PEAKS
    m = measure_window(peaks, flat(peaks), 0.0)
    assert np.isnan(m.height_change) and np.isnan(m.spacing_change) and m.spacing_period == 0


def test_height_change_is_the_step_between_neighbouring_peaks() -> None:
    peaks = even_peaks(0, WINDOW, 80)
    values = np.where(np.arange(peaks.size) % 2 == 0, -600.0, -480.0)
    m = measure_window(peaks, values, 0.0)
    assert m.height_change == pytest.approx(120 / 600)  # 8 of the 15 peaks are at -600
    assert m.spacing_period == 0


def test_one_odd_peak_does_not_change_the_height_measure() -> None:
    peaks = even_peaks(0, WINDOW, 80)
    values = flat(peaks)
    values[7] = -900.0
    assert measure_window(peaks, values, 0.0).height_change == 0.0


def test_short_long_spacing_is_a_pattern_of_two() -> None:
    peaks = pattern_peaks(0, WINDOW, 72, 90)
    m = measure_window(peaks, flat(peaks), 0.0)
    assert m.spacing_period == 2
    assert m.spacing_change == pytest.approx(18 / 81)


def test_short_short_long_spacing_is_a_pattern_of_three() -> None:
    peaks = pattern_peaks(0, WINDOW, 54, 54, 115)
    m = measure_window(peaks, flat(peaks), 0.0)
    assert m.spacing_period == 3


def test_a_skipped_beat_does_not_break_the_pattern() -> None:
    """One missing peak shifts short and long by one place; the pattern is still found."""
    peaks = np.delete(pattern_peaks(0, WINDOW, 72, 90), 6)
    assert measure_window(peaks, flat(peaks), 0.0).spacing_period == 2


def test_a_changing_rate_is_not_spread() -> None:
    """A smooth ramp and a single step from one steady rate to another are regular beats, not irregular spacing."""
    ramp = np.cumsum([148, 135, 125, 112, 106, 94, 82, 73, 68, 66, 65, 63]).astype(np.intp)
    step = np.cumsum([170] * 4 + [64] * 9).astype(np.intp)
    for peaks in (ramp, step):
        m = measure_window(peaks, flat(peaks), 0.0)
        assert m.spacing_spread < 0.1
        assert m.spacing_period == 0


def test_random_spacing_has_spread_but_no_pattern() -> None:
    rng = np.random.default_rng(3)
    periods = [
        measure_window(p, flat(p), 0.0)
        for p in (np.cumsum(rng.integers(40, 130, size=15)).astype(np.intp) for _ in range(200))
    ]
    assert sum(m.spacing_period != 0 for m in periods) <= 20
    assert float(np.median([m.spacing_spread for m in periods])) > 0.5


# --- elevated rate ---------------------------------------------------------------------------------------------------


def test_window_above_its_neighbourhood_is_elevated() -> None:
    counts = np.full(40, 15)
    counts[20] = 21
    elevated = elevated_windows(counts, 60.0, rate_factor=1.25, neighbourhood=1800.0)
    assert np.flatnonzero(elevated).tolist() == [20]


def test_quiet_neighbours_do_not_make_a_normal_window_elevated() -> None:
    counts = np.array([0] * 20 + [15] * 20)
    assert not elevated_windows(counts, 60.0, rate_factor=1.25, neighbourhood=1800.0).any()


def test_elevated_needs_enough_neighbours_and_can_be_switched_off() -> None:
    counts = np.array([15, 15, 30, 15, 15])
    assert not elevated_windows(counts, 60.0, rate_factor=1.25, neighbourhood=1800.0).any()
    busy = np.full(40, 15)
    busy[20] = 30
    assert not elevated_windows(busy, 60.0, rate_factor=0.0, neighbourhood=1800.0).any()


# --- whole signal ----------------------------------------------------------------------------------------------------

HEIGHTS, PATTERN2, PATTERN3, IRREGULAR, FAST = 3, 5, 8, 10, 12
N_WINDOWS = 30


def make_signal(n_windows: int = N_WINDOWS) -> tuple[np.ndarray, np.ndarray]:
    """
    Even beats (15 per minute, value -500) everywhere, except one window each with heights taking turns, spacing
    in a pattern of two, in a pattern of three, irregular spacing, and 21 even beats.
    """
    rng = np.random.default_rng(1)
    signal = np.zeros(n_windows * WINDOW)
    parts = []
    for w in range(n_windows):
        start, stop = w * WINDOW, (w + 1) * WINDOW
        if w == PATTERN2:
            peaks = pattern_peaks(start, stop, 72, 90)
        elif w == PATTERN3:
            peaks = pattern_peaks(start, stop, 54, 54, 115)
        elif w == IRREGULAR:
            peaks = start + 20 + np.cumsum(rng.integers(40, 130, size=40))
            peaks = peaks[peaks < stop].astype(np.intp)
        elif w == FAST:
            peaks = even_peaks(start, stop, 57)
        else:
            peaks = even_peaks(start, stop, 80)
        signal[peaks] = -500.0
        if w == HEIGHTS:
            signal[peaks[1::2]] = -350.0
        parts.append(peaks)
    return signal, np.concatenate(parts)


def marked(windows, attribute: str) -> list[int]:
    return [i for i, w in enumerate(windows) if getattr(w, attribute)]


def test_each_mark_finds_its_window() -> None:
    signal, peaks = make_signal()
    windows = check_double_beats(signal, peaks, FS, **PARAMS)

    assert len(windows) == N_WINDOWS
    assert [w.start for w in windows[:3]] == [0, WINDOW, 2 * WINDOW]
    assert windows[0].stop == WINDOW - 1
    assert sum(w.n_peaks for w in windows) == peaks.size
    assert marked(windows, "height_step") == [HEIGHTS]
    assert marked(windows, "spacing_pattern") == [PATTERN2, PATTERN3]
    assert windows[PATTERN2].spacing_pattern == 2 and windows[PATTERN3].spacing_pattern == 3
    assert marked(windows, "spacing_irregular") == [IRREGULAR]
    assert marked(windows, "elevated") == [FAST]


def test_thresholds_decide_what_is_marked_and_zero_switches_a_mark_off() -> None:
    signal, peaks = make_signal()

    strict = attrs.evolve(SETTINGS, height_difference=50.0, spacing_difference=50.0, irregularity=500.0)
    windows = check_double_beats(signal, peaks, FS, **strict.to_kwargs())
    assert not marked(windows, "height_step")  # heights differ by 30 %
    assert marked(windows, "spacing_pattern") == [PATTERN3]  # 54 / 115 differ by more than half, 72 / 90 do not
    assert not marked(windows, "spacing_irregular")

    off = attrs.evolve(SETTINGS, height_difference=0.0, spacing_difference=0.0, irregularity=0.0, rate_factor=0.0)
    windows = check_double_beats(signal, peaks, FS, **off.to_kwargs())
    assert not any(w.height_step or w.spacing_pattern or w.spacing_irregular or w.elevated for w in windows)


def test_a_pattern_is_not_irregular_even_below_the_spacing_threshold() -> None:
    """54 / 54 / 115 spreads widely; with the pattern mark off it must still not count as irregular."""
    signal, peaks = make_signal()
    windows = check_double_beats(signal, peaks, FS, **attrs.evolve(SETTINGS, spacing_difference=0.0).to_kwargs())
    assert marked(windows, "spacing_irregular") == [IRREGULAR]


def test_short_last_window_is_rated_but_never_elevated() -> None:
    n = 25 * WINDOW + WINDOW // 2
    peaks = np.concatenate([even_peaks(0, 25 * WINDOW, 80), even_peaks(25 * WINDOW, n, 20)])
    windows = check_double_beats(np.zeros(n), peaks, FS, **PARAMS)
    assert len(windows) == 26
    assert windows[-1].stop == n - 1
    assert windows[-1].n_peaks == 30
    assert not windows[-1].elevated


# --- Section ---------------------------------------------------------------------------------------------------------


def make_section(start: int = 0, **kwargs: Any) -> Section:
    signal, peaks = make_signal()
    df = pl.DataFrame({INDEX_COL: np.arange(start, start + signal.size, dtype=np.uint32), "sig": signal})
    section = Section(df, "sig", FS, **kwargs)
    section.set_peaks(peaks)
    return section


def lock(section: Section) -> None:
    """Locks the way the app does: `SectionResultWorker` computes, `apply_lock_result` stores."""
    result = SectionResultWorker(section).compute()
    section.apply_lock_result(result.peak_data, result.rate_data)


def window_range(*windows: int) -> list[tuple[int, int]]:
    return [(w * WINDOW, (w + 1) * WINDOW - 1) for w in windows]


EXPECTED_RANGES = {
    HEIGHT_STEP_COL: window_range(HEIGHTS),
    SPACING_PATTERN_COL: window_range(PATTERN2, PATTERN3),
    SPACING_IRREGULAR_COL: window_range(IRREGULAR),
    RATE_ELEVATED_COL: window_range(FAST),
}
NO_RANGES: dict[str, list[tuple[int, int]]] = {name: [] for name in RESULT_COLUMNS}


def test_the_settings_are_percentages_and_the_check_takes_fractions() -> None:
    assert PARAMS == {
        "window_length": 60.0,
        "height_difference": 0.15,
        "spacing_difference": 0.1,
        "irregularity": 0.2,
        "rate_factor": 1.25,
        "neighbourhood": 1800.0,
    }
    assert SETTINGS.to_dict() == {spec.name: spec.default for spec in DOUBLE_BEAT_PARAMS}


def test_a_section_without_the_check_has_no_double_beat_columns() -> None:
    section = make_section()
    assert section.double_beat_check is None
    assert not section.has_double_beat_check
    assert not set(DOUBLE_BEAT_COLS) & set(section.data.columns)
    assert section.double_beat_ranges() == NO_RANGES
    assert section.double_beat_windows.is_empty()
    assert set(DOUBLE_BEAT_COLS) <= RESERVED_COLUMN_NAMES
    assert not set(RESULT_COLUMNS) & set(section.rate_data.columns)
    assert section.processing_parameters.to_dict()["double_beat_check"] is None


def test_check_marks_samples_and_changes_no_peak() -> None:
    section = make_section()
    before = section.peaks_local.to_list()

    windows = section.set_double_beat_check(SETTINGS)

    assert len(windows) == N_WINDOWS
    assert section.peaks_local.to_list() == before
    assert not (section.manual_peak_edits.added or section.manual_peak_edits.removed)
    assert section.has_double_beat_check
    assert section.double_beat_check == SETTINGS
    assert section.double_beat_ranges() == EXPECTED_RANGES
    assert section.data.get_column(IS_HEIGHT_STEP_COL).sum() == WINDOW
    assert section.data.item(PATTERN3 * WINDOW, SPACING_PATTERN_COL) == 3
    assert section.processing_parameters.to_dict()["double_beat_check"] == SETTINGS.to_dict()


def test_a_section_created_with_the_check_rates_its_first_peaks() -> None:
    section = make_section(double_beat_check=SETTINGS)
    assert section.double_beat_ranges() == EXPECTED_RANGES


def test_window_table_lists_measures_and_marks() -> None:
    section = make_section(start=1000, double_beat_check=SETTINGS)

    table = section.double_beat_windows
    assert table.height == N_WINDOWS
    assert table.item(2, "section_index") == 2 * WINDOW
    assert table.item(2, INDEX_COL) == 2 * WINDOW + 1000
    assert table.item(0, "window_length_s") == 60.0
    assert table.item(0, "peaks_in_window") == 15
    assert table.item(HEIGHTS, "height_change") == pytest.approx(0.3)
    assert table.item(PATTERN2, "spacing_change") == pytest.approx(18 / 81)
    assert table.get_column(SPACING_PATTERN_COL).to_list().count(2) == 1
    assert table.filter(pl.col(SPACING_IRREGULAR_COL)).get_column("spacing_spread").item() >= 0.2


def test_the_outcome_is_described_in_sentences() -> None:
    section = make_section(double_beat_check=SETTINGS)

    text = describe_double_beat_windows(section.double_beat_windows, section.double_beat_check)

    assert text.startswith(f"{N_WINDOWS} windows of 60 s checked, {N_WINDOWS} with enough peaks to rate.")
    assert "Height steps (orange strip): 1 windows (3.3%)." in text
    assert "Spacing pattern (green strip): 2 windows (6.7%)." in text
    assert "Of two: 1, of three: 1." in text
    assert "Elevated rate (grey strip): 1 windows (3.3%)." in text
    assert text.endswith("No peak was changed.")

    off = attrs.evolve(SETTINGS, height_difference=0.0)
    section.set_double_beat_check(off)
    assert "Height steps (orange strip): off." in describe_double_beat_windows(section.double_beat_windows, off)
    assert describe_double_beat_windows(pl.DataFrame(), SETTINGS) == ""
    assert describe_double_beat_windows(section.double_beat_windows, None) == ""


def test_rate_carries_the_marks_of_its_windows() -> None:
    section = make_section(rate=MINUTE_RATE)
    section.set_double_beat_check(SETTINGS)
    section.update_rate_data()

    rate = section.rate_data
    assert [c for c in rate.columns if c in RESULT_COLUMNS] == RESULT_COLUMNS
    assert np.flatnonzero(rate.get_column(HEIGHT_STEP_COL).to_numpy()).tolist() == [HEIGHTS]
    assert rate.get_column(SPACING_PATTERN_COL).to_list()[PATTERN2 : PATTERN3 + 1] == [2, 0, 0, 3]
    assert np.flatnonzero(rate.get_column(SPACING_IRREGULAR_COL).to_numpy()).tolist() == [IRREGULAR]
    assert np.flatnonzero(rate.get_column(RATE_ELEVATED_COL).to_numpy()).tolist() == [FAST]


def test_the_marks_follow_new_peaks_and_the_settings_survive_a_reset() -> None:
    section = make_section(double_beat_check=SETTINGS)

    section.set_peaks(even_peaks(0, section.data.height, 80))
    assert section.has_double_beat_check, "even beats are rated too"
    # Evenly spaced, so no spacing mark is left; the heights of the signal still take turns in one window.
    assert section.double_beat_ranges() == {**NO_RANGES, HEIGHT_STEP_COL: window_range(HEIGHTS)}
    assert section.double_beat_windows.height == N_WINDOWS

    section.reset_peaks()
    assert not section.has_double_beat_check, "no peaks, nothing to rate"
    assert section.double_beat_windows.is_empty()
    assert section.double_beat_check == SETTINGS

    _, peaks = make_signal()
    section.set_peaks(peaks)
    assert section.double_beat_ranges()[SPACING_PATTERN_COL] == window_range(PATTERN2, PATTERN3)

    section.reset_signal()
    assert not section.has_double_beat_check
    assert section.double_beat_check == SETTINGS, "state of the section like the rate settings, not history"


def test_a_manual_edit_rates_the_peaks_again() -> None:
    section = make_section(double_beat_check=SETTINGS)
    start, stop = HEIGHTS * WINDOW, (HEIGHTS + 1) * WINDOW
    lower_peaks = [p for p in section.peaks_local.to_list() if start <= p < stop][1::2]

    section.update_peaks("remove", np.array(lower_peaks, dtype=np.intp))

    assert section.double_beat_ranges()[HEIGHT_STEP_COL] == [], "the peaks that differed in height are gone"
    assert section.double_beat_ranges()[SPACING_PATTERN_COL] == window_range(PATTERN2, PATTERN3)


def test_switching_the_check_off_removes_the_marks() -> None:
    section = make_section(rate=MINUTE_RATE, double_beat_check=SETTINGS)

    assert section.set_double_beat_check(None) == []
    section.update_rate_data()

    assert not section.has_double_beat_check
    assert section.double_beat_check is None
    assert section.double_beat_windows.is_empty()
    assert not set(RESULT_COLUMNS) & set(section.rate_data.columns)


def test_locked_section_keeps_its_check() -> None:
    section = make_section()
    lock(section)
    assert section.set_double_beat_check(SETTINGS) == []
    assert section.double_beat_check is None
    assert not section.has_double_beat_check


def test_export_sheets_carry_the_marks(tmp_path: Path) -> None:
    checked = make_section(rate=MINUTE_RATE, double_beat_check=SETTINGS)
    lock(checked)
    unchecked = make_section(start=N_WINDOWS * WINDOW)
    lock(unchecked)
    out = tmp_path / "result.xlsx"

    write_xlsx({"Sig": [checked, unchecked]}, out)

    sheets = pl.read_excel(out, sheet_id=0)
    for name in ("r_data", "Detected Peaks", "Rate Data"):
        df = sheets[name]
        assert set(RESULT_COLUMNS) <= set(df.columns), f"sheet '{name}' lacks the double beat columns"
        assert df.schema[HEIGHT_STEP_COL] == pl.Boolean
        assert df.schema[SPACING_IRREGULAR_COL] == pl.Boolean

    peaks = sheets["Detected Peaks"].filter(pl.col("section_id") == 1)
    in_pattern = peaks.filter(pl.col(SPACING_PATTERN_COL) == 2).get_column("section_index").to_numpy()
    assert in_pattern.min() >= PATTERN2 * WINDOW and in_pattern.max() < (PATTERN2 + 1) * WINDOW
    assert peaks.filter(pl.col(RATE_ELEVATED_COL)).height == 21
    rate = sheets["Rate Data"].filter(pl.col("section_id") == 1)
    assert np.flatnonzero(rate.get_column(SPACING_IRREGULAR_COL).to_numpy()).tolist() == [IRREGULAR]
    # The section without a check has no marks; in the shared sheets its rows are empty there.
    assert not sheets["Rate Data"].filter(pl.col("section_id") == 2).get_column(HEIGHT_STEP_COL).any()

    check = sheets["Double Beat Check"]
    assert check.height == N_WINDOWS
    assert check.get_column("section_id").unique().to_list() == [1]
    assert {"channel", "peaks_in_window", "height_change", "spacing_change", "spacing_spread"} <= set(check.columns)


def test_export_without_a_check_has_no_check_sheet(tmp_path: Path) -> None:
    section = make_section()
    lock(section)
    out = tmp_path / "result.xlsx"
    write_xlsx({"Sig": [section]}, out)
    assert "Double Beat Check" not in pl.read_excel(out, sheet_id=0)


# --- configuration ---------------------------------------------------------------------------------------------------


def spike_config(name: str = "Spikes", **changes: Any) -> ProcessingConfig:
    """No filter, and a detection that finds exactly the -500 / -350 spikes of `make_signal`."""
    threshold = default_peak_step(PeakRefinementMethod.AmplitudeThreshold)
    keep_spikes = PeakStep(
        threshold.method, {**(threshold.params or {}), "method": PeakThresholdMethod.FixedValue, "value": 100.0}
    )
    changes.setdefault("rate", MINUTE_RATE)
    changes.setdefault("double_beat_check", SETTINGS)
    return attrs.evolve(
        TEMPLATE_PPG_ELGENDI.derive(name),
        filters=(),
        detection=PeakDetectionRequest.of(
            PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=10)), keep_spikes
        ),
        **changes,
    )


def test_templates_have_no_check_and_the_block_round_trips() -> None:
    assert TEMPLATE_PPG_ELGENDI.double_beat_check is None
    assert config_to_dict(TEMPLATE_PPG_ELGENDI)["double_beat_check"] is None
    assert "Double beat check" not in describe_config(TEMPLATE_PPG_ELGENDI)

    config = spike_config(double_beat_check=attrs.evolve(SETTINGS, window_length=120.0, irregularity=0.0))
    written = config_to_dict(config)
    assert written["double_beat_check"]["window_length"] == 120.0

    result = config_from_dict(written)
    assert result.config == config
    assert not [issue for issue in result.issues if issue.severity != "info"]
    assert "Double beat check: 120 s windows." in describe_config(config)
    assert not config.same_recipe(attrs.evolve(config, double_beat_check=None))


def test_a_configuration_without_the_block_has_no_check_and_no_finding() -> None:
    written = config_to_dict(spike_config())
    del written["double_beat_check"]

    result = config_from_dict(written)

    assert result.config is not None and result.config.double_beat_check is None
    assert not [issue for issue in result.issues if issue.severity != "info"]


def test_the_block_is_checked_like_every_other() -> None:
    written = config_to_dict(spike_config())
    written["double_beat_check"] = {"window_length": 1, "height_difference": 15, "surprise": 1}
    result = config_from_dict(written)
    assert result.config is not None
    assert result.config.double_beat_check == attrs.evolve(SETTINGS, window_length=5.0), "clamped, the rest default"
    paths = {issue.path: issue.severity for issue in result.issues}
    assert paths["double_beat_check.window_length"] == "warning"
    assert paths["double_beat_check.surprise"] == "warning"
    assert paths["double_beat_check.irregularity"] == "warning"

    for bad in ({"window_length": "long"}, "on", [1, 2]):
        written["double_beat_check"] = bad
        result = config_from_dict(written)
        assert result.config is None
        assert any(i.severity == "error" and i.path.startswith("double_beat_check") for i in result.issues)


# --- DataController and project file ---------------------------------------------------------------------------------


class SyncRunner:
    """Stands in for `QThreadPool`: runs each worker immediately on the calling thread."""

    def start(self, runnable: QtCore.QRunnable, /) -> None:
        runnable.run()


@pytest.fixture
def controller(tmp_path: Path) -> DataController:
    """The signal of `make_signal`, mirrored so that the spikes point up, with one section over all of it active."""
    signal, _ = make_signal()
    path = tmp_path / "mussel.csv"
    pl.DataFrame({"time": np.arange(signal.size) / FS, "sig": -signal}).write_csv(path)
    dc = DataController(thread_pool=SyncRunner())  # type: ignore[arg-type]
    dc.open_file(path)
    dc.update_metadata(signal_col="sig")
    dc.load_data()
    dc.create_section(0, signal.size - 1)
    dc.set_active_section(dc.sections.index(1))
    return dc


def record(dc: DataController) -> tuple[list[SectionChange], list[Section]]:
    changes: list[SectionChange] = []
    checked: list[Section] = []
    dc.sig_section_changed.connect(lambda section, flags: changes.append(flags))
    dc.sig_double_beats_checked.connect(checked.append)
    return changes, checked


def test_run_rates_the_detected_peaks(controller: DataController) -> None:
    changes, checked = record(controller)
    section = controller.active_section

    controller.run_config(spike_config())

    assert section.peaks_local.len() == make_signal()[1].size
    assert section.double_beat_ranges() == EXPECTED_RANGES
    assert section.applied_config is not None and section.applied_config.double_beat_check == SETTINGS
    assert RESULT_COLUMNS == [c for c in section.rate_data.columns if c in RESULT_COLUMNS]
    assert checked == [section]
    assert changes[-1] == SectionChange.PEAKS | SectionChange.RATE

    controller.run_config(spike_config("Plain", double_beat_check=None))
    assert not section.has_double_beat_check
    assert checked == [section], "nothing is reported for a configuration without the check"


def test_check_double_beats_updates_the_marks_without_detecting(controller: DataController) -> None:
    controller.run_config(spike_config(double_beat_check=None))
    section = controller.active_section
    peaks = section.peaks_local.to_list()
    changes, checked = record(controller)

    controller.update_double_beat_check(SETTINGS)

    assert section.peaks_local.to_list() == peaks
    assert section.double_beat_ranges() == EXPECTED_RANGES
    assert section.applied_config is not None and section.applied_config.double_beat_check == SETTINGS
    assert HEIGHT_STEP_COL in section.rate_data.columns
    assert changes == [SectionChange.DOUBLE_BEATS | SectionChange.RATE]
    assert checked == [section]

    controller.update_double_beat_check(None)
    assert not section.has_double_beat_check
    assert HEIGHT_STEP_COL not in section.rate_data.columns
    assert checked == [section]


def test_the_check_is_stored_before_there_are_peaks_and_refused_while_locked(controller: DataController) -> None:
    changes, checked = record(controller)
    section = controller.active_section

    controller.update_double_beat_check(SETTINGS)
    assert section.double_beat_check == SETTINGS and not section.has_double_beat_check
    assert changes == [SectionChange.DOUBLE_BEATS] and checked == []

    controller.update_peaks("add", make_signal()[1])
    assert section.double_beat_ranges() == EXPECTED_RANGES, "rated as soon as there are peaks"

    controller.lock_active()
    warnings: list[str] = []
    sink = logger.add(lambda message: warnings.append(str(message)), level="WARNING")
    try:
        controller.update_double_beat_check(None)
    finally:
        logger.remove(sink)
    assert section.double_beat_check == SETTINGS
    assert any("locked" in message for message in warnings)


@pytest.mark.parametrize("locked", [False, True])
def test_the_check_and_its_marks_come_back_from_a_project(
    controller: DataController, tmp_path: Path, locked: bool
) -> None:
    controller.run_config(spike_config())
    controller.update_peaks("remove", np.array([controller.active_section.peaks_local[0]], dtype=np.intp))
    if locked:
        controller.lock_active()
    section = controller.active_section
    project = tmp_path / "checked.svproj"

    write_project(project, controller.snapshot_project(project))
    result = read_project(project)

    assert result.contents is not None and not result.issues
    stored = result.contents.session.channels[0].sections[0]
    assert stored.double_beat_check == SETTINGS
    assert stored.frame is not None and set(DOUBLE_BEAT_COLS) <= set(stored.frame.columns)
    assert stored.double_beat_windows is not None and stored.double_beat_windows.height == N_WINDOWS
    assert session_to_dict(result.contents.session)["channels"][0]["sections"][0]["double_beat_check"] == (
        SETTINGS.to_dict()
    )

    reopened = DataController(thread_pool=SyncRunner())  # type: ignore[arg-type]
    reopened.load_project(result.contents)
    restored = reopened.sections.editable_sections[0]
    assert restored.is_locked == locked
    assert restored.double_beat_check == SETTINGS
    assert restored.double_beat_ranges() == section.double_beat_ranges() == EXPECTED_RANGES
    assert restored.double_beat_windows.equals(section.double_beat_windows)
    assert restored.rate_data.equals(section.rate_data)
    assert restored.applied_config is not None and restored.applied_config.double_beat_check == SETTINGS


def test_a_project_without_the_marks_is_checked_again_on_open(controller: DataController, tmp_path: Path) -> None:
    """The settings alone are enough: an unlocked section whose marks are not stored gets them rated again."""
    controller.run_config(spike_config())
    contents = controller.snapshot_project(tmp_path / "p.svproj")
    stored = contents.session.channels[0].sections[0]
    assert stored.frame is not None
    stored.frame = stored.frame.drop(DOUBLE_BEAT_COLS)
    stored.double_beat_windows = None
    project = tmp_path / "p.svproj"

    write_project(project, contents)
    result = read_project(project)
    assert result.contents is not None and not result.issues
    reopened = DataController(thread_pool=SyncRunner())  # type: ignore[arg-type]
    reopened.load_project(result.contents)

    assert reopened.sections.editable_sections[0].double_beat_ranges() == EXPECTED_RANGES


def test_a_section_without_a_check_stores_nothing_of_it(controller: DataController, tmp_path: Path) -> None:
    controller.run_config(spike_config(double_beat_check=None))
    project = tmp_path / "plain.svproj"

    write_project(project, controller.snapshot_project(project))
    result = read_project(project)

    assert result.contents is not None and not result.issues
    stored = result.contents.session.channels[0].sections[0]
    assert stored.double_beat_check is None and stored.double_beat_windows is None
    assert stored.frame is not None and not set(DOUBLE_BEAT_COLS) & set(stored.frame.columns)


# --- editor and dock -------------------------------------------------------------------------------------------------


@pytest.fixture
def inputs(qapp: QtWidgets.QApplication, tmp_path: Path) -> Iterator[ParameterInputs]:
    widget = ParameterInputs(store=ConfigStore(tmp_path / "configurations"))
    yield widget
    widget.deleteLater()


def test_the_tab_sits_after_the_steps_and_is_off_for_a_template(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    tabs = editor.ui.tab_widget_params
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["Steps", "Double beats", "Rate", "Info"]

    editor.set_config(TEMPLATE_PPG_ELGENDI)
    assert not editor.ui.db_enabled.isChecked()
    assert not editor.ui.db_group.isEnabled()
    assert editor.get_config().double_beat_check is None
    assert not editor.is_modified()

    editor.ui.db_enabled.setChecked(True)
    assert editor.ui.db_group.isEnabled()
    assert editor.get_config().double_beat_check == SETTINGS, "switching the check on starts with the defaults"
    assert editor.is_modified()


def test_the_editor_shows_and_returns_the_check_of_a_configuration(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    check = DoubleBeatSettings(
        window_length=120.0,
        height_difference=25.0,
        spacing_difference=0.0,
        irregularity=75.5,
        rate_factor=1.5,
        neighbourhood=600.0,
    )
    config = spike_config(double_beat_check=check)

    editor.set_config(config)

    assert editor.ui.db_enabled.isChecked()
    assert editor.ui.db_irregularity.floatValue() == 75.5
    assert editor.get_config() == config
    assert not editor.is_modified()

    editor.ui.db_restore_defaults.click()
    assert editor.ui.db_enabled.isChecked(), "Restore defaults leaves the check on"
    assert editor.get_config().double_beat_check == SETTINGS

    editor.ui.db_enabled.setChecked(False)
    assert editor.get_config().double_beat_check is None


def test_the_tab_points_to_the_double_beat_track(inputs: ParameterInputs) -> None:
    assert "double beat track" in inputs.editor.ui.db_legend.text()


def test_check_double_beats_emits_the_check_of_the_selected_configuration(inputs: ParameterInputs) -> None:
    received: list[DoubleBeatSettings | None] = []
    inputs.sig_update_double_beats.connect(received.append)
    assert inputs.select_configuration(TEMPLATE_PPG_ELGENDI.id)

    inputs.action_update_double_beats.trigger()
    assert received == [None], "a template has no check: the marks are removed"

    saved = inputs.store.save(spike_config())
    inputs._reload_configurations(select=saved.id)
    inputs.action_update_double_beats.trigger()
    assert received == [None, SETTINGS]


def test_a_changed_template_keeps_the_check_when_saved_as_a_copy(
    inputs: ParameterInputs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inputs, "_ask_new_name", lambda proposal: "With check")
    assert inputs.select_configuration(TEMPLATE_PPG_ELGENDI.id)
    inputs.editor.ui.db_enabled.setChecked(True)

    saved = inputs.save_configuration()

    assert saved is not None and saved.name == "With check"
    assert saved.double_beat_check == SETTINGS
    assert inputs.store.get(saved.id) == saved
    assert inputs.current_config() == saved, "the new configuration is selected"


# --- application -----------------------------------------------------------------------------------------------------


@pytest.fixture
def sv_app(qapp: QtWidgets.QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SVApp]:
    """The application with the recording of `make_signal` loaded, one section over all of it and its peaks set."""
    # Warnings open a modal box (`exec`), which nobody closes off-screen and would hang the run.
    monkeypatch.setattr(SVGUI, "maybe_show_error_dialog", lambda self, *args, **kwargs: None)
    signal, peaks = make_signal()
    path = tmp_path / "mussel.csv"
    pl.DataFrame({"time": np.arange(signal.size) / FS, "sig": signal}).write_csv(path)

    app = SVApp()
    monkeypatch.setattr(app.gui, "ask_save_changes", lambda name: "discard")
    monkeypatch.setattr(app, "_show_saved", lambda paths: None)
    monkeypatch.setattr(app, "_confirm_manual_edit", lambda section: True)
    app._on_file_opened(str(path))
    app.data.update_metadata(signal_col="sig")
    app.read_data()
    app.data.create_section(0, signal.size - 1)
    app.data.set_active_section(app.data.sections.index(1))
    app.data.update_peaks("add", peaks)
    yield app
    app.close_file()
    app.gui.close()
    app.gui.deleteLater()


def strip_ranges(sv_app: SVApp) -> dict[str, int]:
    """How many stretches each row of the double beat track shows."""
    return {name: strip.n_ranges for name, strip in sv_app.plot.double_beat_strips.items()}


def track_shown(sv_app: SVApp) -> bool:
    return sv_app.plot.pw_track.isVisibleTo(sv_app.gui)


def test_the_track_labels_its_rows_from_the_top(sv_app: SVApp) -> None:
    (ticks,) = sv_app.plot.pw_track.getPlotItem().getAxis("left")._tickLevels
    from_the_top = [label for _, label in sorted(ticks, reverse=True)]
    assert from_the_top == [short for _, _, short in DOUBLE_BEAT_STRIPS.values()]


def test_each_strip_covers_only_its_own_row(sv_app: SVApp) -> None:
    sv_app.data.update_double_beat_check(SETTINGS)
    sv_app.plot.set_double_beat_ranges({name: [(0, 100)] for name in DOUBLE_BEAT_STRIPS})
    rects = [strip.boundingRect() for strip in sv_app.plot.double_beat_strips.values()]
    assert all(rect.height() > 0 for rect in rects)
    tops_down = [(rect.top() + rect.height(), rect.top()) for rect in rects]  # (upper, lower) edge, y grows upwards
    for (_, lower), (next_upper, _) in itertools.pairwise(tops_down):
        assert next_upper <= lower, "rows overlap"


def overview_ranges(sv_app: SVApp) -> dict[str, int]:
    """How many stretches each row along the bottom edge of the overview shows."""
    return {name: strip.n_ranges for name, strip in sv_app.plot.overview_strips.items()}


def test_the_overview_repeats_the_marks_and_grows_by_their_band(sv_app: SVApp) -> None:
    plot = sv_app.plot
    assert plot.pw_overview.maximumHeight() == OVERVIEW_HEIGHT

    sv_app.data.update_double_beat_check(SETTINGS)
    assert overview_ranges(sv_app) == strip_ranges(sv_app)
    assert any(overview_ranges(sv_app).values())
    assert plot.pw_overview.maximumHeight() == OVERVIEW_HEIGHT + OVERVIEW_BAND_HEIGHT

    sv_app.data.set_active_section(sv_app.data.base_section_index)
    assert not any(overview_ranges(sv_app).values())
    assert plot.pw_overview.maximumHeight() == OVERVIEW_HEIGHT


def test_the_overview_rows_stay_below_the_signal(sv_app: SVApp) -> None:
    sv_app.data.update_double_beat_check(SETTINGS)
    plot = sv_app.plot
    lowest = float(np.nanmin(plot.overview_curve.yData))
    rects = [strip.boundingRect() for strip in plot.overview_strips.values()]
    assert all(rect.height() > 0 for rect in rects)
    assert all(rect.top() + rect.height() < lowest for rect in rects)  # the upper edge: y grows upwards
    # Without the rows the signal takes the whole height again.
    (_, _), (bottom_with_rows, _) = plot.pw_overview.getPlotItem().vb.viewRange()
    sv_app.gui.dock_parameters.ui.sig_update_double_beats.emit(None)
    (_, _), (bottom_without, _) = plot.pw_overview.getPlotItem().vb.viewRange()
    assert bottom_with_rows < bottom_without < lowest


def runs(ranges: list[tuple[float, float]], left: float, right: float, n_px: int) -> list[tuple[float, float]]:
    """The pixel runs of `ranges` (start, exclusive stop) as a list of `(left, right)`."""
    starts = np.array([r[0] for r in ranges], dtype=np.float64)
    stops = np.array([r[1] for r in ranges], dtype=np.float64)
    lefts, rights = pixel_runs(starts, stops, left, right, n_px)
    return list(zip(lefts.tolist(), rights.tolist(), strict=True))


def test_a_mark_narrower_than_a_pixel_fills_one_column() -> None:
    # 100 columns of 1000 samples each; the mark is 60 samples wide.
    assert runs([(42_300, 42_360)], 0, 100_000, 100) == [(42_000, 43_000)]


def test_marks_in_neighbouring_columns_merge_into_one_run() -> None:
    assert runs([(1_100, 1_200), (2_500, 2_600), (7_000, 7_001)], 0, 10_000, 10) == [(1_000, 3_000), (7_000, 8_000)]


def test_a_wide_mark_is_drawn_to_the_edges_of_its_columns() -> None:
    assert runs([(250, 760)], 0, 1_000, 10) == [(200, 800)]


def test_marks_outside_the_view_and_marks_touching_a_column_edge_draw_nothing_there() -> None:
    assert runs([(0, 500), (9_000, 9_500)], 1_000, 2_000, 10) == []
    # Ends exactly where column 3 begins, starts exactly where column 5 ends: neither fills a neighbour.
    assert runs([(200, 300), (600, 700)], 0, 1_000, 10) == [(200, 300), (600, 700)]
    assert runs([], 0, 1_000, 10) == []


def test_check_double_beats_draws_the_strips_and_logs_the_outcome(sv_app: SVApp) -> None:
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(str(message)), level="INFO")
    try:
        sv_app.gui.dock_parameters.ui.sig_update_double_beats.emit(SETTINGS)
    finally:
        logger.remove(sink)

    expected = {name: len(ranges) for name, ranges in EXPECTED_RANGES.items()}
    assert strip_ranges(sv_app) == expected
    assert track_shown(sv_app)
    assert set(DOUBLE_BEAT_COLS) <= set(sv_app.data.active_section_model.df.columns), "the table shows the marks"
    assert sv_app.has_unsaved_changes
    outcome = [m for m in messages if "Double beat check of" in m]
    assert len(outcome) == 1 and f"{N_WINDOWS} windows of 60 s checked" in outcome[0]

    # A section without a check hides the track, and coming back draws it again.
    sv_app.data.set_active_section(sv_app.data.base_section_index)
    assert not any(strip_ranges(sv_app).values())
    assert not track_shown(sv_app)
    sv_app.data.set_active_section(sv_app.data.sections.index(1))
    assert strip_ranges(sv_app) == expected
    assert track_shown(sv_app)

    sv_app.gui.dock_parameters.ui.sig_update_double_beats.emit(None)
    assert not any(strip_ranges(sv_app).values())
    assert not track_shown(sv_app)
    assert not set(DOUBLE_BEAT_COLS) & set(sv_app.data.active_section_model.df.columns)


def test_a_peak_edit_moves_the_strips(sv_app: SVApp) -> None:
    sv_app.data.update_double_beat_check(SETTINGS)
    section = sv_app.data.active_section
    start, stop = HEIGHTS * WINDOW, (HEIGHTS + 1) * WINDOW
    lower_peaks = [p for p in section.peaks_local.to_list() if start <= p < stop][1::2]

    sv_app.data.update_peaks("remove", np.array(lower_peaks, dtype=np.intp))

    assert strip_ranges(sv_app)[HEIGHT_STEP_COL] == 0
    assert strip_ranges(sv_app)[SPACING_PATTERN_COL] == 2


def test_the_strips_are_drawn_again_after_opening_a_project(sv_app: SVApp, tmp_path: Path) -> None:
    sv_app.data.update_double_beat_check(SETTINGS)
    project = tmp_path / "checked.svproj"

    assert sv_app.save_project(project)
    sv_app.close_file()
    assert sv_app.open_project(project)
    sv_app.data.set_active_section(sv_app.data.sections.index(1))

    assert strip_ranges(sv_app) == {name: len(ranges) for name, ranges in EXPECTED_RANGES.items()}
    assert sv_app.data.active_section.double_beat_check == SETTINGS
