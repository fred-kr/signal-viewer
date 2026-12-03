"""
Tests for the peak threshold of the LocalMaxima / LocalMinima detection: candidates whose value (or prominence) is
below a threshold are not counted as peaks, so noise during a heartbeat pause is not detected as beats.

The synthetic recording imitates a mussel heart at 20 Hz: one narrow pulse every 3 s (60 samples) and, between
`PAUSE_START` and `PAUSE_STOP`, no beats but a small noise ripple with the same period, whose local maxima a plain
local-maximum search picks up. A little white noise lies on the whole recording, as on every real one.
"""

import numpy as np
import pytest
from PySide6 import QtWidgets

from signal_viewer.enum_defs import PeakDetectionAlgorithm, PeakThresholdMethod
from signal_viewer.sv_data.peak_detection import find_peaks

FS = 20
N = FS * 600  # 10 minutes
BEAT_EVERY = 60  # samples (3 s, 20 bpm)
PAUSE_START, PAUSE_STOP = 3000, 3300  # 15 s without beats
RADIUS = 25
MAXIMA = PeakDetectionAlgorithm.LocalMaxima
MINIMA = PeakDetectionAlgorithm.LocalMinima


def beat_positions(gain_change_at: int | None = None) -> np.ndarray:
    beats = np.arange(30, N - 30, BEAT_EVERY)
    return beats[(beats < PAUSE_START) | (beats >= PAUSE_STOP)]


def make_signal(amplitude: float = 1.0, baseline: float = 0.0, drift: float = 0.0, fade_to: float = 1.0) -> np.ndarray:
    """
    Pulses of height `amplitude` on `baseline` + linear `drift`. With `fade_to` the pulses weaken linearly to that
    fraction of `amplitude` by the end, like a sensor slowly losing contact.
    """
    t = np.arange(N)
    rng = np.random.default_rng(0)
    sig = np.full(N, baseline, dtype=np.float64) + drift * t / N + 0.01 * amplitude * rng.standard_normal(N)
    for b in beat_positions():
        height = amplitude * (1.0 + (fade_to - 1.0) * b / N)
        sig += height * np.exp(-0.5 * ((t - b) / 3.0) ** 2)
    pause = (t >= PAUSE_START) & (t < PAUSE_STOP)
    sig[pause] += 0.05 * amplitude * np.sin(2 * np.pi * t[pause] / BEAT_EVERY)
    return sig


def params(method: PeakThresholdMethod = PeakThresholdMethod.Off, value: float = 0.0, window: float = 0.0) -> dict:
    return {
        "search_radius": RADIUS,
        "min_distance": RADIUS,
        "threshold_method": method,
        "threshold_value": value,
        "threshold_window": window,
    }


def noise_peaks(peaks: np.ndarray) -> np.ndarray:
    return peaks[(peaks >= PAUSE_START) & (peaks < PAUSE_STOP)]


def distance_to_nearest_beat(peaks: np.ndarray) -> np.ndarray:
    beats = beat_positions()
    return np.min(np.abs(peaks[:, None] - beats[None, :]), axis=1)


def assert_only_beats(peaks: np.ndarray) -> None:
    """Exactly one peak per beat, each within 2 samples of it (the white noise can move a maximum by a sample)."""
    assert noise_peaks(peaks).size == 0, f"noise peaks found: {noise_peaks(peaks)}"
    assert peaks.size == beat_positions().size
    assert np.all(distance_to_nearest_beat(peaks) <= 2), peaks[distance_to_nearest_beat(peaks) > 2]


def test_without_threshold_noise_is_detected() -> None:
    """The problem being solved: the plain local-maximum search counts the noise ripple during the pause."""
    peaks = find_peaks(make_signal(), FS, MAXIMA, params())
    assert noise_peaks(peaks).size >= 4
    assert np.all(np.min(np.abs(beat_positions()[:, None] - peaks[None, :]), axis=1) <= 2)


def test_old_parameter_dicts_without_threshold_still_work() -> None:
    peaks = find_peaks(make_signal(), FS, MAXIMA, {"search_radius": RADIUS, "min_distance": RADIUS})
    assert peaks.tolist() == find_peaks(make_signal(), FS, MAXIMA, params()).tolist()


def test_fixed_value() -> None:
    sig = make_signal(baseline=2.0)
    assert_only_beats(find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.FixedValue, 2.5)))
    # Too high a value drops the beats as well.
    assert find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.FixedValue, 3.5)).size == 0


def test_percent_of_range() -> None:
    sig = make_signal(baseline=2.0)
    assert_only_beats(find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfRange, 30)))


def test_percent_of_range_with_window_follows_drift() -> None:
    """A drift of 5 times the beat height makes a global range useless; a local range (60 s window) still works."""
    sig = make_signal(drift=5.0)
    global_range = find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfRange, 30))
    assert global_range.size < beat_positions().size, "global range loses the beats of the low part"
    assert_only_beats(find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfRange, 30, window=60)))


@pytest.mark.parametrize("amplitude, baseline, drift", [(1.0, 0.0, 0.0), (250.0, -1000.0, 0.0), (0.02, 5.0, 3.0)])
def test_median_prominence_ignores_sensor_gain_baseline_and_drift(amplitude: float, baseline: float, drift: float) -> None:
    """Different mussels, different sensor positions: the same percentage works for every one of them."""
    sig = make_signal(amplitude=amplitude, baseline=baseline, drift=drift * amplitude)
    assert_only_beats(find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfMedianProminence, 30)))


def test_median_prominence_with_window_keeps_weaker_beats() -> None:
    """The beats weaken to 10 %: a global reference drops the weakest ones, a 60 s window keeps every beat."""
    sig = make_signal(fade_to=0.1)
    global_ref = find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfMedianProminence, 30))
    assert global_ref.size < beat_positions().size, "the weakest beats are lost with a global reference"
    assert np.all(distance_to_nearest_beat(global_ref) <= 2), "but nothing else"
    assert_only_beats(find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfMedianProminence, 30, 60)))


def test_median_plus_mad() -> None:
    sig = make_signal(baseline=1.0)
    assert_only_beats(find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.MedianPlusMAD, 10)))


@pytest.mark.parametrize("amplitude", [1.0, 450.0, 0.02])
def test_percent_of_typical_peak_follows_the_sensor_gain(amplitude: float) -> None:
    """X % of the 90th percentile of the candidate heights: one setting for every sensor position."""
    sig = make_signal(amplitude=amplitude)
    assert_only_beats(find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfTypicalPeak, 35)))


def test_percent_of_typical_peak_when_noise_candidates_outnumber_beats() -> None:
    """
    With a radius well below half the beat interval, the white noise between two beats gives several candidates per
    beat, so most candidates are noise. A median would then lie in the noise; the 90th percentile still is a beat.
    """
    small_radius = {**params(PeakThresholdMethod.PercentOfTypicalPeak, 35), "search_radius": 10, "min_distance": 10}
    sig = make_signal()
    unfiltered = find_peaks(sig, FS, MAXIMA, {**small_radius, "threshold_method": PeakThresholdMethod.Off})
    assert unfiltered.size > 2 * beat_positions().size, "precondition: noise candidates outnumber the beats"
    assert_only_beats(find_peaks(sig, FS, MAXIMA, small_radius))


def test_percent_of_typical_peak_ignores_a_few_huge_artefacts() -> None:
    """A handful of spikes 20 times a beat lie above the 90th percentile and do not raise the threshold."""
    sig = make_signal()
    for spike in (600, 4200, 9000):
        sig[spike] += 20.0
    peaks = find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfTypicalPeak, 35))
    assert noise_peaks(peaks).size == 0
    assert peaks.size >= beat_positions().size - 3, "the beats are kept (a spike may replace the beat next to it)"


def test_percent_of_typical_peak_with_window_keeps_weaker_beats() -> None:
    sig = make_signal(fade_to=0.1)
    global_ref = find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfTypicalPeak, 35))
    assert global_ref.size < beat_positions().size, "the weakest beats are lost with a global reference"
    assert_only_beats(find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfTypicalPeak, 35, 60)))


@pytest.mark.parametrize(
    "method, value, baseline",
    [
        (PeakThresholdMethod.PercentOfTypicalPeak, 35, 0.0),  # assumes a filtered signal with its baseline at 0
        (PeakThresholdMethod.FixedValue, -2.5, 2.0),
        (PeakThresholdMethod.PercentOfRange, 30, 2.0),
        (PeakThresholdMethod.PercentOfMedianProminence, 30, 2.0),
        (PeakThresholdMethod.MedianPlusMAD, 10, 2.0),
    ],
)
def test_minima_mirror_maxima(method: PeakThresholdMethod, value: float, baseline: float) -> None:
    """For LocalMinima a valley counts when it is low enough; Fixed value is then an upper limit."""
    sig = -make_signal(baseline=baseline)
    assert_only_beats(find_peaks(sig, FS, MINIMA, params(method, value)))


def test_typical_peak_needs_the_baseline_near_zero() -> None:
    """Documented limit: on an unfiltered signal far from 0, 35 % of a typical peak lies below the baseline."""
    sig = make_signal(baseline=2.0)
    peaks = find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfTypicalPeak, 35))
    assert noise_peaks(peaks).size > 0


def test_threshold_does_not_shift_peaks() -> None:
    """Noise candidates are removed before nearby candidates are merged, so a beat keeps its exact position."""
    sig = make_signal()
    sig[beat_positions()[5] + RADIUS + 3] += 0.02  # a noise bump just outside a beat's radius
    peaks = find_peaks(sig, FS, MAXIMA, params(PeakThresholdMethod.PercentOfMedianProminence, 30))
    assert np.min(np.abs(peaks - beat_positions()[5])) <= 2


# --- Status log: the threshold actually used ------------------------------------------------------------------------


@pytest.fixture
def log_messages():
    from loguru import logger

    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(message.record["message"]), level="INFO")
    yield messages
    logger.remove(sink_id)


def logged_threshold(messages: list[str]) -> str:
    lines = [m for m in messages if "threshold" in m.lower()]
    assert len(lines) == 1, messages
    return lines[0]


def number_after_arrow(line: str) -> float:
    return float(line.split("->")[1].split()[0])


def test_log_states_the_threshold_in_signal_units(log_messages: list[str]) -> None:
    """Sensor 5 of the user: beats around 450, a fixed threshold of 150 worked. 35 % should land close to it."""
    find_peaks(make_signal(amplitude=450.0), FS, MAXIMA, params(PeakThresholdMethod.PercentOfTypicalPeak, 35))
    line = logged_threshold(log_messages)
    assert "PercentOfTypicalPeak" in line and "35" in line
    assert 0.3 * 450 <= number_after_arrow(line) <= 0.4 * 450, line


@pytest.mark.parametrize(
    "method, value, low, high",
    [
        (PeakThresholdMethod.FixedValue, 2.5, 2.5, 2.5),
        (PeakThresholdMethod.PercentOfRange, 50, 1.9, 2.6),
        (PeakThresholdMethod.MedianPlusMAD, 10, 2.05, 2.3),
    ],
)
def test_log_for_value_thresholds(log_messages: list[str], method, value: float, low: float, high: float) -> None:
    find_peaks(make_signal(baseline=2.0), FS, MAXIMA, params(method, value))
    assert low <= number_after_arrow(logged_threshold(log_messages)) <= high


def test_log_for_minima_is_in_signal_units(log_messages: list[str]) -> None:
    """Minima are found on the mirrored signal, but the logged threshold is a value of the real signal."""
    find_peaks(-make_signal(amplitude=450.0), FS, MINIMA, params(PeakThresholdMethod.PercentOfTypicalPeak, 35))
    assert -0.4 * 450 <= number_after_arrow(logged_threshold(log_messages)) <= -0.3 * 450


def test_log_with_window_states_the_span(log_messages: list[str]) -> None:
    find_peaks(make_signal(fade_to=0.1), FS, MAXIMA, params(PeakThresholdMethod.PercentOfTypicalPeak, 35, 60))
    line = logged_threshold(log_messages)
    assert "60 s" in line and " to " in line, line


def test_log_for_prominence_states_the_minimum_prominence(log_messages: list[str]) -> None:
    find_peaks(make_signal(), FS, MAXIMA, params(PeakThresholdMethod.PercentOfMedianProminence, 30))
    line = logged_threshold(log_messages)
    assert "prominence" in line.lower()
    assert 0.25 <= number_after_arrow(line) <= 0.35, line


def test_nothing_logged_without_threshold(log_messages: list[str]) -> None:
    find_peaks(make_signal(), FS, MAXIMA, params())
    assert not [m for m in log_messages if "threshold" in m.lower()]


# --- Parameter dock ------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def inputs(qapp: QtWidgets.QApplication):
    from signal_viewer.sv_widgets.dock_param_inputs import ParameterInputs

    return ParameterInputs()


@pytest.mark.parametrize(
    "method, value",
    [
        (PeakThresholdMethod.PercentOfRange, 30),
        (PeakThresholdMethod.PercentOfTypicalPeak, 35),
        (PeakThresholdMethod.PercentOfMedianProminence, 30),
        (PeakThresholdMethod.MedianPlusMAD, 5),
    ],
)
def test_fixed_minimum_drops_what_the_relative_threshold_lets_through(method: PeakThresholdMethod, value: float) -> None:
    """Every relative method keeps the beats of height 1; a fixed minimum above them leaves nothing, below them all."""
    sig = make_signal()
    relative = find_peaks(sig, FS, MAXIMA, params(method, value))
    assert len(relative) > 0
    assert len(find_peaks(sig, FS, MAXIMA, {**params(method, value), "threshold_fixed": 5.0})) == 0
    below = find_peaks(sig, FS, MAXIMA, {**params(method, value), "threshold_fixed": 0.01})
    np.testing.assert_array_equal(below, relative)


def test_fixed_minimum_of_a_valley_is_a_signal_value() -> None:
    sig = -make_signal()
    p = params(PeakThresholdMethod.PercentOfTypicalPeak, 35)
    assert len(find_peaks(sig, FS, MINIMA, p)) > 0
    assert len(find_peaks(sig, FS, MINIMA, {**p, "threshold_fixed": -5.0})) == 0, "no valley reaches down to -5"


def test_fixed_minimum_is_not_used_by_off_and_fixed_value() -> None:
    sig = make_signal()
    for p in (params(), params(PeakThresholdMethod.FixedValue, 0.5)):
        np.testing.assert_array_equal(
            find_peaks(sig, FS, MAXIMA, p), find_peaks(sig, FS, MAXIMA, {**p, "threshold_fixed": 5.0})
        )


def test_log_names_the_fixed_minimum(log_messages: list[str]) -> None:
    find_peaks(make_signal(), FS, MAXIMA, {**params(PeakThresholdMethod.PercentOfTypicalPeak, 35), "threshold_fixed": 0.7})
    (line,) = [m for m in log_messages if m.startswith("Peak threshold")]
    assert "fixed minimum 0.7" in line and "-> 0.7" in line, line


@pytest.mark.parametrize("kind, method", [("localmax", MAXIMA), ("localmin", MINIMA)])
def test_dock_sends_the_threshold(inputs, kind: str, method: PeakDetectionAlgorithm) -> None:
    ui = inputs.ui
    combo = getattr(ui, f"peak_{kind}_threshold_method")
    value = getattr(ui, f"peak_{kind}_threshold_value")
    window = getattr(ui, f"peak_{kind}_threshold_window")

    fixed = getattr(ui, f"peak_{kind}_threshold_fixed")
    combo.set_current_enum(PeakThresholdMethod.FixedValue)
    assert value.isEnabled() and not fixed.isEnabled()
    combo.set_current_enum(PeakThresholdMethod.PercentOfTypicalPeak)
    assert fixed.isEnabled()
    fixed.setValue(150)
    assert inputs.get_peak_detection_params(method)["threshold_fixed"] == 150
    fixed.setValue(0)

    combo.set_current_enum(PeakThresholdMethod.Off)
    assert not value.isEnabled() and not window.isEnabled() and not fixed.isEnabled()
    sent = inputs.get_peak_detection_params(method)
    assert sent["threshold_method"] == PeakThresholdMethod.Off
    assert sent["threshold_window"] == 0, "the default reference is the whole section, not a short window"
    assert "whole section" in window.toolTip()

    combo.set_current_enum(PeakThresholdMethod.PercentOfMedianProminence)
    assert value.isEnabled() and window.isEnabled()
    assert value.floatValue() == 30, "a sensible starting value for the chosen method"
    value.setValue(40)
    window.setValue(120)
    sent = inputs.get_peak_detection_params(method)
    assert sent["threshold_method"] == PeakThresholdMethod.PercentOfMedianProminence
    assert sent["threshold_value"] == 40
    assert sent["threshold_window"] == 120

    combo.set_current_enum(PeakThresholdMethod.PercentOfTypicalPeak)
    assert value.isEnabled() and window.isEnabled()
    assert value.floatValue() == 35
    assert value.suffix() == " %"

    combo.set_current_enum(PeakThresholdMethod.MedianPlusMAD)
    assert value.isEnabled() and not window.isEnabled(), "the MAD threshold is always global"

    combo.set_current_enum(PeakThresholdMethod.FixedValue)
    assert value.isEnabled() and not window.isEnabled()
