"""
Tests for running detection steps (`sv_data.peak_detection.run_peak_steps`): one detector, then refinements in the
order of the list, each working on the peaks the step before it left.

The parameters of the single refinements are covered in `test_amplitude_threshold.py` and `test_slope_gate.py`; this
module covers what the list adds: the order of steps, the rules a list has to follow, and refinements after a detector
other than the local-extrema ones.
"""

from collections.abc import Iterator
from typing import Any, cast

import numpy as np
import numpy.typing as npt
import pytest
from loguru import logger

from signal_viewer.enum_defs import (
    PeakDetectionAlgorithm,
    PeakDirection,
    PeakRefinementMethod,
    PeakThresholdMethod,
    RiseThresholdMethod,
)
from signal_viewer.sv_data.peak_detection import (
    check_peak_steps,
    find_peaks,
    merge_close_peaks,
    refine_peaks,
    run_peak_steps,
)
from signal_viewer.sv_data.processing_config import default_peak_step
from signal_viewer.type_defs import PeakStep

FS = 100
BEAT_EVERY = 100  # samples: one beat per second


def beats(amplitudes: list[float], *, clip: float | None = None) -> npt.NDArray[np.float64]:
    """One smooth pulse per second with the given heights. `clip` cuts the pulses off to flat tops at that value."""
    t = np.arange(BEAT_EVERY) / BEAT_EVERY
    pulse = np.sin(np.pi * t) ** 8  # maximum at sample 50 of each beat
    sig = np.concatenate([amplitude * pulse for amplitude in amplitudes])
    return np.minimum(sig, clip) if clip is not None else sig


def maxima(radius: int = 30) -> PeakStep:
    return PeakStep(PeakDetectionAlgorithm.LocalMaxima, {"search_radius": radius})


def merge(min_distance: int = 30) -> PeakStep:
    return PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": min_distance})


def fixed_threshold(value: float, direction: PeakDirection = PeakDirection.Up) -> PeakStep:
    step = default_peak_step(PeakRefinementMethod.AmplitudeThreshold, direction)
    return PeakStep(step.method, {**(step.params or {}), "method": PeakThresholdMethod.FixedValue, "value": value})


@pytest.fixture
def log() -> Iterator[list[str]]:
    """The messages written to the status log during the test."""
    messages: list[str] = []
    sink = logger.add(lambda message: messages.append(message.record["message"]), level="INFO")
    yield messages
    logger.remove(sink)


# --- The rules of a step list ----------------------------------------------------------------------------------------


def test_a_list_of_one_detector_and_refinements_is_valid() -> None:
    assert check_peak_steps([maxima()]) is None
    assert check_peak_steps([maxima(), fixed_threshold(0.5), merge()]) is None
    assert check_peak_steps([maxima(), merge(), merge()]) is None, "a refinement may appear more than once"


@pytest.mark.parametrize(
    ("steps", "problem"),
    [
        ([], "no detection steps"),
        ([merge()], "first detection step has to be a peak detector"),
        ([merge(), maxima()], "first detection step has to be a peak detector"),
        ([maxima(), maxima()], "Detection step 2 is the peak detector 'LocalMaxima'"),
        ([maxima(), merge(), default_peak_step(PeakDetectionAlgorithm.PPG_Elgendi)], "Detection step 3"),
    ],
)
def test_an_invalid_list_is_named_and_not_run(steps: list[PeakStep], problem: str) -> None:
    message = check_peak_steps(steps)

    assert message is not None and problem in message
    with pytest.raises(ValueError, match=problem):
        run_peak_steps(beats([1.0] * 5), FS, steps)


def test_an_unknown_sub_method_or_a_missing_parameter_raises() -> None:
    sig = beats([1.0] * 5)
    threshold = fixed_threshold(0.5)

    with pytest.raises(ValueError, match="percentile"):
        run_peak_steps(
            sig, FS, [maxima(), PeakStep(threshold.method, {**(threshold.params or {}), "method": "percentile"})]
        )
    with pytest.raises(KeyError, match="min_distance"):
        run_peak_steps(sig, FS, [maxima(), PeakStep(PeakRefinementMethod.MergeClosePeaks, {})])
    with pytest.raises(ValueError, match="Unknown peak refinement method"):
        refine_peaks(sig, FS, np.array([50]), cast(Any, PeakDetectionAlgorithm.LocalMaxima), {})


# --- Running ---------------------------------------------------------------------------------------------------------


def test_a_single_detector_step_gives_the_result_of_the_detector() -> None:
    sig = beats([1.0, 0.8, 1.2, 0.9, 1.1])

    peaks = run_peak_steps(sig, FS, [maxima()])

    assert peaks.tolist() == [50, 150, 250, 350, 450]
    np.testing.assert_array_equal(peaks, find_peaks(sig, FS, PeakDetectionAlgorithm.LocalMaxima, {"search_radius": 30}))


def test_the_local_extrema_detectors_return_every_sample_of_a_flat_top() -> None:
    sig = beats([1.0] * 4, clip=0.9)
    flat = np.flatnonzero(sig == 0.9)
    assert len(flat) > 4, "the clipped pulses have flat tops"

    assert run_peak_steps(sig, FS, [maxima()]).tolist() == flat.tolist()
    assert len(run_peak_steps(sig, FS, [maxima(), merge()])) == 4

    valleys = run_peak_steps(-sig, FS, [PeakStep(PeakDetectionAlgorithm.LocalMinima, {"search_radius": 30})])
    assert valleys.tolist() == flat.tolist()


def test_merge_close_peaks() -> None:
    peaks = np.array([10, 12, 14, 100, 101, 300], dtype=np.intp)

    assert merge_close_peaks(peaks, 5).tolist() == [11, 100, 300]
    assert merge_close_peaks(peaks, 1).tolist() == peaks.tolist(), "nothing is closer than 1 sample"
    assert merge_close_peaks(peaks, 500).tolist() == [11]
    assert peaks.tolist() == [10, 12, 14, 100, 101, 300], "the input is left as it was"
    assert merge_close_peaks(np.array([], dtype=np.intp), 5).tolist() == []


def test_each_step_works_on_the_peaks_the_step_before_left() -> None:
    """
    A small flat bump follows each pulse 35 samples later. Threshold first removes the bumps, and the merge has
    nothing left to join. Merging first joins each pulse with its bump into a position between the two, where the
    signal is low, and the threshold then removes that as well.
    """
    sig = beats([1.0] * 5)
    for beat in range(5):
        sig[beat * BEAT_EVERY + 85 : beat * BEAT_EVERY + 90] = 0.3
    detector = maxima(radius=8)
    threshold = fixed_threshold(0.5)

    candidates = run_peak_steps(sig, FS, [detector])
    assert len(candidates) == 5 + 5 * 5, "every sample of a bump is a candidate too"

    assert run_peak_steps(sig, FS, [detector, threshold, merge(45)]).tolist() == [50, 150, 250, 350, 450]
    assert run_peak_steps(sig, FS, [detector, merge(45), threshold]).tolist() == [], "the order changes the result"


def test_a_refinement_can_follow_any_detector() -> None:
    """Every second beat is small. Elgendi finds all of them; a threshold step keeps the large ones."""
    sig = beats([1.0, 0.3] * 10)
    elgendi = default_peak_step(PeakDetectionAlgorithm.PPG_Elgendi)

    every_beat = run_peak_steps(sig, FS, [elgendi])
    large = run_peak_steps(sig, FS, [elgendi, fixed_threshold(0.6)])

    assert len(every_beat) == 20
    assert len(large) == 10
    assert set(large.tolist()) <= set(every_beat.tolist()), "a refinement only removes peaks here"
    assert all(sig[peak] > 0.6 for peak in large)


def test_a_slope_gate_and_a_threshold_combine() -> None:
    """Valleys of two depths: the gate keeps those after a steep fall, the threshold those that are deep enough."""
    sig = -beats([1.0, 1.0, 0.2, 1.0, 1.0, 0.2, 1.0, 1.0])
    minima = PeakStep(PeakDetectionAlgorithm.LocalMinima, {"search_radius": 30})
    gate = default_peak_step(PeakRefinementMethod.SlopeGate, PeakDirection.Down)
    gate = PeakStep(
        gate.method,
        {**(gate.params or {}), "max_rise_time": 0.6, "rise_method": RiseThresholdMethod.FixedValue, "rise_value": 0.5},
    )

    expected = [50, 150, 350, 450, 650, 750]
    assert run_peak_steps(sig, FS, [minima, merge()]).tolist() == [50, 150, 250, 350, 450, 550, 650, 750]
    assert run_peak_steps(sig, FS, [minima, gate, merge()]).tolist() == expected
    assert run_peak_steps(sig, FS, [minima, fixed_threshold(-0.5, PeakDirection.Down), merge()]).tolist() == expected
    assert (
        run_peak_steps(sig, FS, [minima, gate, fixed_threshold(-0.5, PeakDirection.Down), merge()]).tolist() == expected
    )


def test_the_log_names_the_step_a_threshold_belongs_to(log: list[str]) -> None:
    sig = beats([1.0, 0.3] * 5)
    relative = default_peak_step(PeakRefinementMethod.AmplitudeThreshold)

    run_peak_steps(sig, FS, [maxima(), merge(), relative])

    thresholds = [message for message in log if "Peak threshold" in message]
    assert len(thresholds) == 1
    assert thresholds[0].startswith("Step 3: Peak threshold PercentOfTypicalPeak 35")
