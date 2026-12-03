"""
Tests for the double beat check (`sv_data.double_beats`, the Double Beats tab): windows are marked for height steps,
for a spacing pattern of two or three, for irregular spacing and for an elevated rate, each with its own threshold;
no peak is ever changed; and the marks reach the rate, the peak result and the Excel export.

The section signal is zero except at the peaks, where it holds the peak value (-500 unless a test sets heights).
"""

from pathlib import Path

import numpy as np
import polars as pl
import pytest
from PySide6 import QtWidgets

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
from signal_viewer.sv_data.double_beats import MIN_PEAKS, check_double_beats, elevated_windows, measure_window
from signal_viewer.sv_data.file_io import write_xlsx
from signal_viewer.sv_data.section import Section
from signal_viewer.sv_widgets.dock_param_inputs import ParameterInputs
from signal_viewer.type_defs import DoubleBeatParams

FS = 20
WINDOW = 60 * FS
PARAMS = DoubleBeatParams(
    window_length=60.0,
    height_difference=0.15,
    spacing_difference=0.1,
    irregularity=0.2,
    rate_factor=1.25,
    neighbourhood=1800.0,
)
RESULT_COLUMNS = list(DOUBLE_BEAT_RESULT_COLS)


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

    strict = dict(PARAMS, height_difference=0.5, spacing_difference=0.5, irregularity=5.0)
    windows = check_double_beats(signal, peaks, FS, **strict)
    assert not marked(windows, "height_step")  # heights differ by 30 %
    assert marked(windows, "spacing_pattern") == [PATTERN3]  # 54 / 115 differ by more than half, 72 / 90 do not
    assert not marked(windows, "spacing_irregular")

    off = dict(PARAMS, height_difference=0.0, spacing_difference=0.0, irregularity=0.0, rate_factor=0.0)
    windows = check_double_beats(signal, peaks, FS, **off)
    assert not any(w.height_step or w.spacing_pattern or w.spacing_irregular or w.elevated for w in windows)


def test_a_pattern_is_not_irregular_even_below_the_spacing_threshold() -> None:
    """54 / 54 / 115 spreads widely; with the pattern mark off it must still not count as irregular."""
    signal, peaks = make_signal()
    windows = check_double_beats(signal, peaks, FS, **dict(PARAMS, spacing_difference=0.0))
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


def make_section(start: int = 0) -> Section:
    signal, peaks = make_signal()
    df = pl.DataFrame({INDEX_COL: np.arange(start, start + signal.size, dtype=np.uint32), "sig": signal})
    section = Section(df, "sig", FS)
    section.set_peaks(peaks)
    return section


def window_range(*windows: int) -> list[tuple[int, int]]:
    return [(w * WINDOW, (w + 1) * WINDOW - 1) for w in windows]


def test_new_section_has_no_double_beat_columns() -> None:
    section = make_section()
    assert not section.has_double_beat_check
    assert not set(DOUBLE_BEAT_COLS) & set(section.data.columns)
    assert section.double_beat_ranges() == {name: [] for name in RESULT_COLUMNS}
    assert section.double_beat_windows.is_empty()
    assert set(DOUBLE_BEAT_COLS) <= RESERVED_COLUMN_NAMES
    assert not set(RESULT_COLUMNS) & set(section.rate_data.columns)


def test_check_marks_samples_and_changes_no_peak() -> None:
    section = make_section()
    before = section.peaks_local.to_list()

    windows = section.check_double_beats(PARAMS)

    assert len(windows) == N_WINDOWS
    assert section.peaks_local.to_list() == before
    assert section.manual_peak_edits.get_joined() == []
    assert section.has_double_beat_check
    assert section.double_beat_ranges() == {
        HEIGHT_STEP_COL: window_range(HEIGHTS),
        SPACING_PATTERN_COL: window_range(PATTERN2, PATTERN3),
        SPACING_IRREGULAR_COL: window_range(IRREGULAR),
        RATE_ELEVATED_COL: window_range(FAST),
    }
    assert section.data.get_column(IS_HEIGHT_STEP_COL).sum() == WINDOW
    assert section.data.item(PATTERN3 * WINDOW, SPACING_PATTERN_COL) == 3
    assert section.processing_parameters.to_dict()["double_beat_check"] == PARAMS


def test_window_table_lists_measures_and_marks() -> None:
    section = make_section(start=1000)
    section.check_double_beats(PARAMS)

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


def test_rate_carries_the_marks_of_its_windows() -> None:
    section = make_section()
    section.set_rate_params({"sec_new_window_every": 60, "sec_window_length": 60})
    section.check_double_beats(PARAMS)

    rate = section.rate_data
    assert rate.columns[-4:] == RESULT_COLUMNS
    assert np.flatnonzero(rate.get_column(HEIGHT_STEP_COL).to_numpy()).tolist() == [HEIGHTS]
    assert rate.get_column(SPACING_PATTERN_COL).to_list()[PATTERN2 : PATTERN3 + 1] == [2, 0, 0, 3]
    assert np.flatnonzero(rate.get_column(SPACING_IRREGULAR_COL).to_numpy()).tolist() == [IRREGULAR]
    assert np.flatnonzero(rate.get_column(RATE_ELEVATED_COL).to_numpy()).tolist() == [FAST]


def test_new_peaks_and_reset_remove_the_marks() -> None:
    section = make_section()
    section.check_double_beats(PARAMS)
    section.set_peaks(even_peaks(0, section.data.height, 80))
    assert not section.has_double_beat_check
    assert section.double_beat_windows.is_empty()
    assert not set(RESULT_COLUMNS) & set(section.rate_data.columns)
    assert "double_beat_check" not in section.processing_parameters.to_dict()

    section.check_double_beats(PARAMS)
    section.reset_peaks()
    assert not section.has_double_beat_check


def test_manual_edit_keeps_the_marks_and_clear_removes_them() -> None:
    section = make_section()
    section.check_double_beats(PARAMS)
    section.update_peaks("remove", np.array([section.peaks_local[0]]))
    assert section.has_double_beat_check

    section.clear_double_beat_check()
    assert not section.has_double_beat_check
    assert not set(RESULT_COLUMNS) & set(section.rate_data.columns)


def test_locked_section_refuses_the_check() -> None:
    section = make_section()
    section.lock_result()
    assert section.check_double_beats(PARAMS) == []
    assert not section.has_double_beat_check


def test_export_sheets_carry_the_marks(tmp_path: Path) -> None:
    checked = make_section()
    checked.set_rate_params({"sec_new_window_every": 60, "sec_window_length": 60})
    checked.check_double_beats(PARAMS)
    checked.lock_result()
    unchecked = make_section(start=N_WINDOWS * WINDOW)
    unchecked.lock_result()
    out = tmp_path / "result.xlsx"

    write_xlsx({"Sig": [checked, unchecked]}, out)

    sheets = pl.read_excel(out, sheet_id=0)
    for name in ("r_data", "Detected Peaks", "Rate Data"):
        df = sheets[name]
        assert set(RESULT_COLUMNS) <= set(df.columns), f"sheet '{name}' lacks the double beat columns"
        assert df.schema[HEIGHT_STEP_COL] == pl.Boolean
        assert df.schema[SPACING_IRREGULAR_COL] == pl.Boolean

    peaks = sheets["Detected Peaks"].filter(pl.col("section_id") == 1)
    in_pattern = peaks.filter(pl.col(SPACING_PATTERN_COL) == 2).get_column("section_index")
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
    section.lock_result()
    out = tmp_path / "result.xlsx"
    write_xlsx({"Sig": [section]}, out)
    assert "Double Beat Check" not in pl.read_excel(out, sheet_id=0)


# --- dock ------------------------------------------------------------------------------------------------------------


def test_tab_sits_after_peak_detection_and_emits_the_inputs(qapp: QtWidgets.QApplication) -> None:
    inputs = ParameterInputs()
    tabs = inputs.ui.tab_widget_params
    assert [tabs.tabText(i) for i in range(tabs.count())][2] == "Double Beats"
    assert tabs.indexOf(inputs.ui.tab_peak) == 1

    received: list[DoubleBeatParams] = []
    inputs.sig_check_double_beats.connect(received.append)
    inputs.action_db_run.trigger()
    assert received == [pytest.approx(PARAMS)]  # percent and minutes are converted

    inputs.ui.db_irregularity.setValue(75)
    assert inputs.get_double_beat_params()["irregularity"] == pytest.approx(0.75)
    inputs.action_db_reset_inputs.trigger()
    assert inputs.ui.db_irregularity.floatValue() == 20

    cleared: list[bool] = []
    legend = [label.text() for label in inputs.ui.db_legend.findChildren(QtWidgets.QLabel)]
    assert legend[1:] == ["Elevated rate", "Irregular spacing", "Spacing pattern", "Height steps"]
    assert not tabs.tabIcon(2).isNull()

    inputs.sig_clear_double_beats.connect(lambda: cleared.append(True))
    inputs.action_db_clear.trigger()
    assert cleared == [True]
