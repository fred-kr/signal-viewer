"""
Tests for the SlopeGatedMaxima / SlopeGatedMinima detection: a local maximum only counts as a peak when the signal
rose to it from a trough shortly before (within the maximum rise time) by enough, and, optionally, steeply enough.
Noise, slow drifts and the second hump of a double-peaked beat fail this gate; real beats pass it.

The synthetic recording imitates a mussel heart at 20 Hz: a beat every 3 s (60 samples) with a fast upstroke of
0.5 s (10 samples) and a slower decay, on a little white noise. Between `PAUSE_START` and `PAUSE_STOP` the heart
pauses and only a small ripple remains, whose local maxima a plain local-maximum search would count.
"""

import time

import numpy as np
import polars as pl
import pytest
from PySide6 import QtWidgets

from signal_viewer.constants import INDEX_COL, RISE_HEIGHT_COL, RISE_TIME_COL
from signal_viewer.enum_defs import PeakDetectionAlgorithm, RiseThresholdMethod
from signal_viewer.sv_data.peak_detection import find_peaks, rise_before_peaks
from signal_viewer.sv_data.section import Section, compute_peak_data, rise_settings

FS = 20
N = FS * 600  # 10 minutes
BEAT_EVERY = 60  # samples (3 s, 20 bpm)
UPSTROKE = 10  # samples (0.5 s)
PAUSE_START, PAUSE_STOP = 3000, 3300  # 15 s without beats
RADIUS = 25
MAXIMA = PeakDetectionAlgorithm.SlopeGatedMaxima
MINIMA = PeakDetectionAlgorithm.SlopeGatedMinima


def beat_positions(every: int = BEAT_EVERY) -> np.ndarray:
    beats = np.arange(40, N - 40, every)
    return beats[(beats < PAUSE_START) | (beats >= PAUSE_STOP)]


def add_beat(sig: np.ndarray, at: int, height: float, upstroke: int = UPSTROKE, decay: float = 12.0) -> None:
    """A beat whose maximum lies exactly at `at`: a cosine upstroke of `upstroke` samples, then an exponential decay."""
    t = np.arange(sig.size)
    rise = (t >= at - upstroke) & (t <= at)
    sig[rise] += height * (1 - np.cos(np.pi * (t[rise] - at + upstroke) / upstroke)) / 2
    fall = t > at
    sig[fall] += height * np.exp(-(t[fall] - at) / decay)


def make_signal(amplitude: float = 1.0, baseline: float = 0.0, drift: float = 0.0) -> np.ndarray:
    """Beats of height `amplitude` on `baseline` plus a linear `drift` over the recording, with noise and a pause."""
    t = np.arange(N)
    rng = np.random.default_rng(0)
    sig = baseline + drift * t / N + 0.01 * amplitude * rng.standard_normal(N)
    for b in beat_positions():
        add_beat(sig, b, amplitude)
    pause = (t >= PAUSE_START) & (t < PAUSE_STOP)
    sig[pause] += 0.05 * amplitude * np.sin(2 * np.pi * t[pause] / 20)
    return sig


def params(
    rise_method: RiseThresholdMethod = RiseThresholdMethod.PercentOfTypicalRise,
    rise_value: float = 40.0,
    max_rise_time: float = 2.0,
    rise_window: float = 0.0,
    min_slope: float = 0.0,
    radius: int = RADIUS,
    pair_distance: float | None = None,
    pair_ratio: float | None = None,
) -> dict:
    p = {
        "search_radius": radius,
        "max_rise_time": max_rise_time,
        "rise_method": rise_method,
        "rise_value": rise_value,
        "rise_window": rise_window,
        "min_slope": min_slope,
    }
    # Left out unless given, like settings saved before the pair rule existed.
    if pair_distance is not None:
        p["pair_distance"] = pair_distance
    if pair_ratio is not None:
        p["pair_ratio"] = pair_ratio
    return p


def in_pause(peaks: np.ndarray) -> np.ndarray:
    return peaks[(peaks >= PAUSE_START) & (peaks < PAUSE_STOP)]


def assert_finds_beats(peaks: np.ndarray, beats: np.ndarray | None = None, tolerance: int = 1) -> None:
    beats = beat_positions() if beats is None else beats
    assert len(peaks) == len(beats), f"{len(peaks)} peaks for {len(beats)} beats"
    assert np.max(np.abs(np.sort(peaks) - beats)) <= tolerance


# --- Detection -----------------------------------------------------------------------------------------------------


def test_without_rise_gate_noise_in_the_pause_is_detected() -> None:
    peaks = find_peaks(make_signal(), FS, MAXIMA, params(RiseThresholdMethod.Off))
    assert len(in_pause(peaks)) > 0


def test_typical_rise_drops_the_pause_and_keeps_every_beat() -> None:
    peaks = find_peaks(make_signal(), FS, MAXIMA, params())
    assert len(in_pause(peaks)) == 0
    assert_finds_beats(peaks)


def test_fixed_rise_value() -> None:
    sig = make_signal(amplitude=450.0)
    assert_finds_beats(find_peaks(sig, FS, MAXIMA, params(RiseThresholdMethod.FixedValue, 150.0)))
    assert len(find_peaks(sig, FS, MAXIMA, params(RiseThresholdMethod.FixedValue, 500.0))) == 0


@pytest.mark.parametrize("amplitude, baseline, drift", [(1.0, 0.0, 0.0), (450.0, 0.0, 0.0), (1.0, 50.0, 20.0)])
def test_rise_ignores_sensor_gain_baseline_and_drift(amplitude: float, baseline: float, drift: float) -> None:
    """The rise is measured from the trough before each peak, so neither the level nor a slow drift matter."""
    peaks = find_peaks(make_signal(amplitude, baseline, drift), FS, MAXIMA, params())
    assert len(in_pause(peaks)) == 0
    assert_finds_beats(peaks)


def test_slow_bump_is_rejected_by_the_maximum_rise_time() -> None:
    """A big but slow rise (e.g. the animal moving) is no beat: within 2 s the signal gains too little."""
    sig = make_signal()
    slow_at = 6040  # replaces the beat there by a bump rising over 6 s
    sig[slow_at - 20 : slow_at + 40] = 0.0
    add_beat(sig, slow_at, 3.0, upstroke=120, decay=40.0)
    peaks = find_peaks(sig, FS, MAXIMA, params(RiseThresholdMethod.FixedValue, 0.8, max_rise_time=2.0))
    assert not np.any(np.abs(peaks - slow_at) <= 2)
    peaks = find_peaks(sig, FS, MAXIMA, params(RiseThresholdMethod.FixedValue, 0.8, max_rise_time=8.0))
    assert np.any(np.abs(peaks - slow_at) <= 2), "a longer rise time lets the slow bump through"


def double_hump_signal(dip: float, second: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Double-peaked beats every 80 samples, as from a three-chambered heart: from 0 up to 1 within 10 samples, down
    to `dip` 15 samples later, up again to `second` 35 samples after the first hump, and back to 0.
    """
    first = np.arange(40, N - 120, 80)
    offsets = np.array([-10, 0, 15, 35, 70])
    xp = (first[:, None] + offsets).ravel()
    fp = np.tile([0.0, 1.0, dip, second, 0.0], first.size)
    sig = np.interp(np.arange(N), xp, fp) + 0.005 * np.random.default_rng(1).standard_normal(N)
    return sig, first, first + 35


def test_second_hump_of_a_double_beat_is_not_a_peak() -> None:
    sig, first, _second = double_hump_signal(dip=0.8, second=0.9)
    peaks = find_peaks(sig, FS, MAXIMA, params(radius=10))
    assert_finds_beats(peaks, first)


def test_of_two_humps_without_a_trough_between_the_higher_is_kept() -> None:
    """The dip between the humps is shallow, so they are one beat; its peak is the higher, second hump."""
    sig, first, second = double_hump_signal(dip=0.9, second=1.1)
    plain = find_peaks(sig, FS, PeakDetectionAlgorithm.LocalMaxima, {"search_radius": 10, "min_distance": 10})
    assert len(plain) >= 2 * len(first) - 2, "a plain local-maximum search counts both humps"
    peaks = find_peaks(sig, FS, MAXIMA, params(radius=10, max_rise_time=3.0))
    assert_finds_beats(peaks, second)


def test_pair_rule_drops_the_lower_second_hump_with_a_real_dip_between() -> None:
    """
    Both humps rise enough to pass the rise gate (the dip is deep), so without the pair rule both are peaks. With
    the pair rule (humps 35 samples apart, distance 2.5 s) only the higher first hump remains.
    """
    sig, first, second = double_hump_signal(dip=0.2, second=0.7)
    both = find_peaks(sig, FS, MAXIMA, params(radius=10))
    assert_finds_beats(both, np.sort(np.concatenate([first, second])))
    peaks = find_peaks(sig, FS, MAXIMA, params(radius=10, pair_distance=2.5, pair_ratio=0.8))
    assert_finds_beats(peaks, first)


def test_pair_rule_keeps_the_higher_second_hump_instead() -> None:
    sig, _first, second = double_hump_signal(dip=0.2, second=1.5)
    peaks = find_peaks(sig, FS, MAXIMA, params(radius=10, pair_distance=2.5, pair_ratio=0.8))
    assert_finds_beats(peaks, second)


def test_pair_rule_keeps_fast_beats_of_even_height() -> None:
    """Beats 1.75 s apart (34 bpm) are closer than the pair distance but equally high, so none of them is dropped."""
    fast = np.arange(40, N - 40, 35)
    sig = 0.005 * np.random.default_rng(3).standard_normal(N)
    for b in fast:
        add_beat(sig, b, 1.0, decay=8.0)
    peaks = find_peaks(sig, FS, MAXIMA, params(radius=10, pair_distance=2.5, pair_ratio=0.8))
    assert_finds_beats(peaks, fast)
    # A ratio of 1 drops every second one: equal is no longer "within the ratio".
    halved = find_peaks(sig, FS, MAXIMA, params(radius=10, pair_distance=2.5, pair_ratio=1.0))
    assert len(halved) < len(fast)


def test_pair_rule_ignores_the_baseline() -> None:
    sig, first, _second = double_hump_signal(dip=0.2, second=0.7)
    p = params(radius=10, pair_distance=2.5, pair_ratio=0.8)
    np.testing.assert_array_equal(find_peaks(sig, FS, MAXIMA, p), find_peaks(sig + 50.0, FS, MAXIMA, p))
    np.testing.assert_array_equal(find_peaks(sig, FS, MAXIMA, p), find_peaks(-sig - 50.0, FS, MINIMA, p))


def test_pair_rule_is_off_when_the_settings_lack_it() -> None:
    sig, first, second = double_hump_signal(dip=0.2, second=0.7)
    assert_finds_beats(find_peaks(sig, FS, MAXIMA, params(radius=10)), np.sort(np.concatenate([first, second])))
    assert_finds_beats(find_peaks(sig, FS, MAXIMA, params(radius=10, pair_distance=0.0)), np.sort(np.concatenate([first, second])))


def ten_to_ninety(upstroke: int) -> float:
    """10-90 % rise time, in samples, of the cosine upstroke of `add_beat`."""
    return upstroke / np.pi * (np.arccos(-0.8) - np.arccos(0.8))


def test_minimum_slope() -> None:
    """
    Beats rise by 1, 80 % of it in 0.3 s (about 2.7 per s); the ripple of the pause by 0.1 (0.3 per s). With the
    rise gate off, a minimum slope alone drops the ripple, and one steeper than the beats drops everything.
    """
    sig = make_signal()
    peaks = find_peaks(sig, FS, MAXIMA, params(RiseThresholdMethod.Off, min_slope=1.0))
    assert len(in_pause(peaks)) == 0
    assert_finds_beats(peaks)
    assert len(find_peaks(sig, FS, MAXIMA, params(RiseThresholdMethod.Off, min_slope=5.0))) == 0


def test_rise_window_follows_a_weakening_signal() -> None:
    """Beats fade to a tenth: against the whole section they fall below 40 %, against 60 s around them they do not."""
    sig = 0.002 * np.random.default_rng(2).standard_normal(N)
    for b in beat_positions():
        add_beat(sig, b, 1.0 - 0.9 * b / N)
    whole = find_peaks(sig, FS, MAXIMA, params())
    assert len(whole) < len(beat_positions()) - 20
    windowed = find_peaks(sig, FS, MAXIMA, params(rise_window=60.0))
    assert_finds_beats(windowed)


def test_fixed_minimum_is_a_floor_under_a_windowed_percentage() -> None:
    """In a 15 s pause a 10 s window only sees the ripple, so it passes; the fixed minimum holds it back."""
    sig = make_signal()
    windowed = params(rise_window=10.0)
    assert len(in_pause(find_peaks(sig, FS, MAXIMA, windowed))) > 0
    peaks = find_peaks(sig, FS, MAXIMA, {**windowed, "rise_fixed": 0.5})
    assert len(in_pause(peaks)) == 0
    assert_finds_beats(peaks)


def test_fixed_minimum_also_applies_when_it_is_the_stricter_limit() -> None:
    sig = make_signal()
    assert len(find_peaks(sig, FS, MAXIMA, {**params(), "rise_fixed": 5.0})) == 0


def test_fixed_minimum_is_ignored_without_a_percentage() -> None:
    sig = make_signal()
    fixed = params(RiseThresholdMethod.FixedValue, 0.5)
    np.testing.assert_array_equal(
        find_peaks(sig, FS, MAXIMA, fixed), find_peaks(sig, FS, MAXIMA, {**fixed, "rise_fixed": 5.0})
    )
    off = params(RiseThresholdMethod.Off)
    np.testing.assert_array_equal(find_peaks(sig, FS, MAXIMA, off), find_peaks(sig, FS, MAXIMA, {**off, "rise_fixed": 5.0}))


def test_minima_mirror_maxima() -> None:
    sig = make_signal(amplitude=3.0, baseline=10.0)
    up = find_peaks(sig, FS, MAXIMA, params())
    down = find_peaks(-sig, FS, MINIMA, params())
    np.testing.assert_array_equal(up, down)


def test_peaks_sit_on_the_maxima() -> None:
    sig = make_signal()
    for p in find_peaks(sig, FS, MAXIMA, params()):
        assert sig[p] == sig[max(p - RADIUS, 0) : p + RADIUS + 1].max()


def test_five_days_run_in_reasonable_time() -> None:
    days = 5 * 24 * 3600 * FS
    reps = days // N
    sig = np.tile(make_signal(), reps)
    start = time.perf_counter()
    peaks = find_peaks(sig, FS, MAXIMA, params())
    assert time.perf_counter() - start < 60
    assert len(peaks) == reps * len(beat_positions())


# --- Status log ----------------------------------------------------------------------------------------------------


@pytest.fixture
def log_messages():
    from loguru import logger

    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(message.record["message"]), level="INFO")
    yield messages
    logger.remove(sink_id)


def gate_line(messages: list[str]) -> str:
    lines = [m for m in messages if m.startswith("Slope gate")]
    assert len(lines) == 1, messages
    return lines[0]


def test_log_states_the_minimum_rise_in_signal_units(log_messages: list[str]) -> None:
    find_peaks(make_signal(amplitude=450.0), FS, MAXIMA, params(rise_value=40, max_rise_time=2.0))
    line = gate_line(log_messages)
    assert "PercentOfTypicalRise 40 %" in line and "within 2 s" in line, line
    rise = float(line.split("rise >= ")[1].split()[0])
    assert 0.35 * 450 <= rise <= 0.45 * 450, line
    assert "slope" not in line, "no minimum slope was set"


def test_log_names_an_explicit_minimum_slope(log_messages: list[str]) -> None:
    find_peaks(make_signal(), FS, MAXIMA, params(RiseThresholdMethod.Off, min_slope=1.0))
    assert "slope >= 1/s" in gate_line(log_messages)


# --- Rise columns of the export ------------------------------------------------------------------------------------


def test_rise_before_peaks_measures_height_and_time() -> None:
    sig = np.zeros(200)
    add_beat(sig, 50, 2.0, upstroke=10, decay=5.0)
    add_beat(sig, 150, 3.0, upstroke=16, decay=5.0)
    heights, samples = rise_before_peaks(sig, np.array([50, 150]), "up")
    np.testing.assert_allclose(heights, [2.0, 3.0], atol=1e-3)
    assert abs(samples[0] - ten_to_ninety(10)) <= 1 and abs(samples[1] - ten_to_ninety(16)) <= 1
    heights, samples = rise_before_peaks(sig, np.array([150]), "up", max_rise_samples=8)
    assert heights[0] < 3.0 and samples[0] <= 8, "the trough is searched within the maximum rise time only"


def test_rise_time_ignores_a_long_flat_trough() -> None:
    """Noise on a flat stretch puts the lowest sample anywhere in it; the 10-90 % time only sees the ascent."""
    sig = 0.01 * np.random.default_rng(3).standard_normal(200)
    add_beat(sig, 150, 1.0, upstroke=10, decay=5.0)
    _heights, samples = rise_before_peaks(sig, np.array([150]), "up")
    # Noise can move each crossing by a sample; the time since the lowest sample would be tens of samples.
    assert abs(samples[0] - ten_to_ninety(10)) <= 2


def test_rise_of_a_valley_is_its_positive_depth() -> None:
    sig = np.zeros(100)
    add_beat(sig, 60, -2.0, upstroke=10, decay=5.0)
    heights, samples = rise_before_peaks(sig, np.array([60]), "down")
    assert heights[0] == pytest.approx(2.0, abs=1e-3) and abs(samples[0] - ten_to_ninety(10)) <= 1


def section_with_peaks(method: PeakDetectionAlgorithm, sig: np.ndarray, method_params: dict) -> Section:
    s = Section(pl.DataFrame({INDEX_COL: np.arange(sig.size, dtype=np.uint32), "sig": sig}), "sig", FS)
    s.detect_peaks(method, method_params)  # pyright: ignore[reportArgumentType]
    return s


def test_export_has_rise_height_and_time() -> None:
    s = section_with_peaks(MAXIMA, make_signal(amplitude=450.0), params())
    direction, max_samples = rise_settings(s.processing_parameters)
    assert direction == "up" and max_samples == 2 * FS
    peaks = compute_peak_data(
        s.data, s.processed_signal_name, FS, None, include_rise=True, rise_direction=direction, max_rise_samples=max_samples
    )
    assert peaks.columns[:4] == ["section_index", "sig_processed", RISE_HEIGHT_COL, RISE_TIME_COL]
    assert peaks.get_column(RISE_HEIGHT_COL).median() == pytest.approx(450.0, rel=0.05)
    assert peaks.get_column(RISE_TIME_COL).median() == pytest.approx(ten_to_ninety(UPSTROKE) / FS, abs=0.06)


def test_locked_result_has_rise_columns_for_every_method() -> None:
    from signal_viewer.type_defs import PeaksLocalMinima

    s = section_with_peaks(
        PeakDetectionAlgorithm.LocalMinima, -make_signal(), PeaksLocalMinima(search_radius=RADIUS, min_distance=RADIUS)
    )
    assert rise_settings(s.processing_parameters) == ("down", None)
    s.lock_result()
    heights = s.peak_data.get_column(RISE_HEIGHT_COL)
    assert heights.min() >= 0, "the fall into a valley is given as a positive height"
    assert RISE_TIME_COL in s.peak_data.columns


# --- Parameter dock ------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def inputs(qapp: QtWidgets.QApplication):
    from signal_viewer.sv_widgets.dock_param_inputs import ParameterInputs

    return ParameterInputs()


@pytest.mark.parametrize("kind, method", [("slopemax", MAXIMA), ("slopemin", MINIMA)])
def test_dock_has_its_own_page_and_sends_the_settings(inputs, kind: str, method: PeakDetectionAlgorithm) -> None:
    ui = inputs.ui
    ui.peak_method.set_current_enum(method)
    page = getattr(ui, f"page_peak_{kind}")
    assert ui.stacked_widget_peak.currentWidget() is page

    sent = inputs.get_peak_detection_params(method)
    assert sent == {
        "search_radius": 111,
        "max_rise_time": 2.0,
        "rise_method": RiseThresholdMethod.PercentOfTypicalRise,
        "rise_value": 40.0,
        "rise_window": 0.0,
        "min_slope": 0.0,
        "pair_distance": 0.0,
        "pair_ratio": 0.8,
        "rise_fixed": 0.0,
    }

    rise_method = getattr(ui, f"peak_{kind}_rise_method")
    value = getattr(ui, f"peak_{kind}_rise_value")
    window = getattr(ui, f"peak_{kind}_rise_window")
    min_slope = getattr(ui, f"peak_{kind}_min_slope")
    pair_distance = getattr(ui, f"peak_{kind}_pair_distance")
    pair_ratio = getattr(ui, f"peak_{kind}_pair_ratio")
    assert value.suffix() == " %" and window.isEnabled()
    rise_fixed = getattr(ui, f"peak_{kind}_rise_fixed")
    assert rise_fixed.isEnabled()
    rise_fixed.setValue(120)
    assert inputs.get_peak_detection_params(method)["rise_fixed"] == 120
    rise_fixed.setValue(0)
    assert not pair_ratio.isEnabled(), "the ratio is greyed out while the pair rule is off"
    pair_distance.setValue(2.5)
    assert pair_ratio.isEnabled()
    pair_ratio.setValue(0.7)
    sent = inputs.get_peak_detection_params(method)
    assert (sent["pair_distance"], sent["pair_ratio"]) == (2.5, 0.7)

    rise_method.set_current_enum(RiseThresholdMethod.FixedValue)
    assert value.suffix() == "" and not window.isEnabled() and not rise_fixed.isEnabled()
    value.setValue(150)
    min_slope.setValue(30)
    getattr(ui, f"peak_{kind}_rise_time").setValue(1.5)
    getattr(ui, f"peak_{kind}_radius").setValue(30)
    sent = inputs.get_peak_detection_params(method)
    assert sent["rise_method"] == RiseThresholdMethod.FixedValue
    assert (sent["rise_value"], sent["min_slope"], sent["max_rise_time"], sent["search_radius"]) == (150, 30, 1.5, 30)

    rise_method.set_current_enum(RiseThresholdMethod.Off)
    assert not value.isEnabled() and not window.isEnabled()

    inputs.action_peak_reset_inputs.trigger()
    sent = inputs.get_peak_detection_params(method)
    assert sent["rise_method"] == RiseThresholdMethod.PercentOfTypicalRise
    assert (sent["rise_value"], sent["min_slope"], sent["max_rise_time"]) == (40, 0, 2.0)
    assert (sent["pair_distance"], sent["pair_ratio"]) == (0.0, 0.8) and not pair_ratio.isEnabled()


def test_dock_lists_the_new_methods_next_to_the_local_extrema(inputs) -> None:
    names = [inputs.ui.peak_method.itemText(i) for i in range(inputs.ui.peak_method.count())]
    assert names[:4] == ["LocalMaxima", "LocalMinima", "SlopeGatedMaxima", "SlopeGatedMinima"]
