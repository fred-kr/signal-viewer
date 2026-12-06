"""
Peak detection: detectors that find candidate peaks in a (bio)signal, refinement steps that reduce them, and
`run_peak_steps`, which runs the detection steps of a configuration in order.

Most of the detectors are adapted from the NeuroKit2 package, with improved type annotations and where necessary
modified to fit the needs of this application. The amplitude threshold and the slope gate were contributed by
Coconut-Octopus (developed on multi-day blue mussel heartbeat recordings at about 20 Hz).

Everything in here is a pure function on numpy arrays. A refinement function takes the signal and the sorted peak
indices of the step before it and returns the peaks that remain.
"""

# Python 3.15+ defers these imports to first use (PEP 810); ignored on older versions. neurokit2 alone adds
# ~1.8 s to startup because it loads sklearn, pandas and matplotlib.pyplot. Must precede the imports it names.
__lazy_modules__ = ["neurokit2.ecg", "neurokit2.ppg", "scipy", "wfdb.processing"]

import warnings
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal, cast

import numpy as np
import numpy.typing as npt
import wfdb.processing as wp
from loguru import logger
from neurokit2.ecg import ecg_findpeaks
from neurokit2.ppg import ppg_findpeaks
from scipy import ndimage, signal

from signal_viewer.enum_defs import (
    PeakDetectionAlgorithm,
    PeakDirection,
    PeakRefinementMethod,
    PeakThresholdMethod,
    RiseThresholdMethod,
    WFDBPeakDirection,
)
from signal_viewer.type_defs import (
    PeakDetectionAlgorithmParameters,
    PeaksECGXQRS,
    PeaksLocalMaxima,
    PeaksLocalMinima,
    PeaksPPGElgendi,
    PeakStep,
)

type Direction = Literal["up", "down"]


def _find_peaks_local_max(sig: npt.NDArray[np.float64], search_radius: int) -> npt.NDArray[np.intp]:
    if len(sig) == 0 or np.min(sig) == np.max(sig):
        return np.array([], dtype=np.intp)

    max_vals = ndimage.maximum_filter1d(sig, size=2 * search_radius + 1, mode="constant")
    return np.flatnonzero(sig == max_vals)


def _find_peaks_local_min(sig: npt.NDArray[np.float64], search_radius: int) -> npt.NDArray[np.intp]:
    if len(sig) == 0 or np.min(sig) == np.max(sig):
        return np.array([], dtype=np.intp)

    min_vals = ndimage.minimum_filter1d(sig, size=2 * search_radius + 1, mode="constant")
    return np.flatnonzero(sig == min_vals)


def find_extrema(sig: npt.NDArray[np.float64], search_radius: int, direction: Direction) -> npt.NDArray[np.intp]:
    """
    Local maxima (`direction="up"`) or minima (`"down"`) of `sig`: samples that are the extreme within
    `search_radius` samples on either side. Returns the sample indices, sorted.

    Every sample of a flat top (equal values within the radius) is returned; `merge_close_peaks` reduces them to one.
    """
    if direction == "up":
        return _find_peaks_local_max(sig, search_radius)
    return _find_peaks_local_min(sig, search_radius)


def merge_close_peaks(peaks: npt.NDArray[np.intp], min_distance: int) -> npt.NDArray[np.intp]:
    """
    Merges peaks closer together than `min_distance` samples into their midpoint, repeatedly until none are left.
    `peaks` must be sorted; it is not modified.
    """
    peaks = peaks.copy()
    close_peaks = np.where(np.diff(peaks) < min_distance)[0]
    while len(close_peaks) > 0:
        for i in close_peaks:
            peaks[i] = (peaks[i] + peaks[i + 1]) // 2
        peaks = np.delete(peaks, close_peaks + 1)
        close_peaks = np.where(np.diff(peaks) < min_distance)[0]
    return peaks


# --- Amplitude threshold ---------------------------------------------------------------------------------------------


def _rolling_quantile_at(
    positions: npt.NDArray[np.intp], values: npt.NDArray[np.float64], half_window: int, q: float
) -> npt.NDArray[np.float64]:
    """For every position, the `q` quantile (0 to 1) of `values` at the positions within `half_window` samples of it."""
    left = np.searchsorted(positions, positions - half_window, side="left")
    right = np.searchsorted(positions, positions + half_window, side="right")
    return np.array([np.quantile(values[a:b], q) for a, b in zip(left, right, strict=True)], dtype=np.float64)


_TYPICAL_PEAK_QUANTILE = 0.9
"""`PercentOfTypicalPeak` takes this quantile of the incoming peak values as the height of a typical beat. High
enough to ignore the many small noise peaks, low enough that a few artefact spikes do not count."""

_THRESHOLD_UNIT = {
    PeakThresholdMethod.PercentOfRange: " %",
    PeakThresholdMethod.PercentOfMedianProminence: " %",
    PeakThresholdMethod.PercentOfTypicalPeak: " %",
    PeakThresholdMethod.MedianPlusMAD: " x MAD",
}


def _log_threshold(
    method: PeakThresholdMethod,
    value: float,
    threshold: float | npt.NDArray[np.float64],
    window_samples: int,
    sampling_rate: int | None,
    *,
    is_prominence: bool,
    fixed_minimum: float = 0.0,
    log_prefix: str = "",
) -> None:
    """
    Writes the threshold actually used to the status log, in signal units (or as a prominence), so the methods can
    be compared with each other and with a fixed value read off the plot.
    """
    setting = f"{log_prefix}Peak threshold {method.name} {value:g}{_THRESHOLD_UNIT.get(method, '')}"
    if fixed_minimum != 0:
        setting += f", fixed minimum {fixed_minimum:g}"
    what = "minimum prominence" if is_prominence else "signal value"
    if np.ndim(threshold) == 0:
        logger.info(f"{setting} -> {float(threshold):.4g} ({what})")
        return
    window = f"{window_samples / sampling_rate:g} s" if sampling_rate else f"{window_samples} samples"
    logger.info(f"{setting} -> {np.min(threshold):.4g} to {np.max(threshold):.4g} ({what}, {window} reference window)")


def threshold_peaks(
    sig: npt.NDArray[np.float64],
    candidates: npt.NDArray[np.intp],
    direction: Direction,
    method: PeakThresholdMethod,
    value: float,
    window_samples: int = 0,
    prominence_samples: int = 1,
    sampling_rate: int | None = None,
    fixed_minimum: float = 0.0,
    log_prefix: str = "",
) -> npt.NDArray[np.intp]:
    """
    The `candidates` (sorted peak indices of `sig`) that pass the threshold `method` (see `PeakThresholdMethod`), and
    a status-log line stating the threshold used (`_log_threshold`; `sampling_rate` only labels the window there).

    `fixed_minimum` (not 0) must be passed as well, on top of a relative method: a signal value like
    `PeakThresholdMethod.FixedValue`, or a prominence for `PercentOfMedianProminence`. `FixedValue` itself ignores it.

    The signal is mirrored for `direction="down"`, so a valley passes when it is deep enough; the logged value is
    one of the real signal again. `window_samples` (> 0) makes the range, the median prominence and the typical
    peak local: taken within that many samples centred on each candidate. Prominences are measured within
    `prominence_samples` on either side of a candidate, which should cover the troughs next to a beat; a limit
    avoids scanning the whole recording for every candidate.
    """
    if candidates.size == 0:
        return candidates
    sign = 1.0 if direction == "up" else -1.0
    s = sign * sig
    if method == PeakThresholdMethod.FixedValue:
        fixed_minimum = 0.0
    windowed = window_samples > 0 and method in (
        PeakThresholdMethod.PercentOfRange,
        PeakThresholdMethod.PercentOfMedianProminence,
        PeakThresholdMethod.PercentOfTypicalPeak,
    )

    if method == PeakThresholdMethod.PercentOfMedianProminence:
        with warnings.catch_warnings():
            # Flat stretches give zero-prominence candidates; dropping them is the point, so no warning.
            warnings.filterwarnings("ignore", message="some peaks have a prominence of 0")
            prominence = signal.peak_prominences(s, candidates, wlen=2 * prominence_samples + 1)[0]
        if windowed:
            reference = _rolling_quantile_at(candidates, prominence, window_samples // 2, 0.5)
        else:
            reference = np.median(prominence)
        min_prominence = value / 100 * reference
        if fixed_minimum != 0:
            min_prominence = np.maximum(min_prominence, fixed_minimum)
        _log_threshold(
            method,
            value,
            min_prominence,
            window_samples,
            sampling_rate,
            is_prominence=True,
            fixed_minimum=fixed_minimum,
            log_prefix=log_prefix,
        )
        return candidates[prominence >= min_prominence]

    if method == PeakThresholdMethod.FixedValue:
        threshold = sign * value
    elif method == PeakThresholdMethod.PercentOfRange:
        if windowed:
            lo = ndimage.minimum_filter1d(s, size=window_samples, mode="nearest")[candidates]
            hi = ndimage.maximum_filter1d(s, size=window_samples, mode="nearest")[candidates]
        else:
            lo, hi = np.min(s), np.max(s)
        threshold = lo + value / 100 * (hi - lo)
    elif method == PeakThresholdMethod.PercentOfTypicalPeak:
        heights = s[candidates]
        if windowed:
            typical = _rolling_quantile_at(candidates, heights, window_samples // 2, _TYPICAL_PEAK_QUANTILE)
        else:
            typical = np.quantile(heights, _TYPICAL_PEAK_QUANTILE)
        threshold = value / 100 * typical
    elif method == PeakThresholdMethod.MedianPlusMAD:
        median = np.median(s)
        mad = 1.4826 * np.median(np.abs(s - median))
        threshold = median + value * mad
    else:
        raise ValueError(f"Unknown peak threshold method: {method}")

    if fixed_minimum != 0:
        threshold = np.maximum(threshold, sign * fixed_minimum)
    _log_threshold(
        method,
        value,
        sign * threshold,
        window_samples,
        sampling_rate,
        is_prominence=False,
        fixed_minimum=fixed_minimum,
        log_prefix=log_prefix,
    )
    return candidates[s[candidates] >= threshold]


# --- Slope gate ------------------------------------------------------------------------------------------------------


_TYPICAL_RISE_QUANTILE = 0.9
"""`PercentOfTypicalRise` takes this quantile of the incoming peaks' rises as the rise of a typical beat (as
`_TYPICAL_PEAK_QUANTILE`)."""


def _trough_before(s: npt.NDArray[np.float64], peak: int, start: int) -> int:
    """Index of the lowest sample of `s` in `start` to `peak` (exclusive); `peak` itself when that span is empty."""
    if start >= peak:
        return peak
    return start + int(np.argmin(s[start:peak]))


def _rise_time(s: npt.NDArray[np.float64], trough: int, peak: int) -> int:
    """
    Samples the final ascent from `trough` to `peak` of `s` takes from 10 % to 90 % of its height, the usual rise
    time of a pulse. A flat, noisy trough before the ascent does not lengthen it, unlike the time since the lowest
    sample. At least 1 when the peak is higher than the trough, else 0.
    """
    rise = s[peak] - s[trough]
    if rise <= 0:
        return 0
    segment = s[trough : peak + 1]
    below_90 = np.flatnonzero(segment < s[trough] + 0.9 * rise)
    reach_90 = int(below_90[-1]) + 1
    below_10 = np.flatnonzero(segment[:reach_90] <= s[trough] + 0.1 * rise)
    return max(reach_90 - int(below_10[-1]), 1)


def rise_before_peaks(
    sig: npt.NDArray[np.float64],
    peaks: npt.NDArray[np.intp],
    direction: Direction,
    max_rise_samples: int | None = None,
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.intp]]:
    """
    For each of the sorted `peaks`, the height the signal gained from the trough before it, and the 10-90 % rise
    time of that ascent in samples (`_rise_time`). The trough is the lowest sample after the previous peak and,
    with `max_rise_samples`, within that many samples before the peak. For `direction="down"` the signal is
    mirrored: the depth of the fall into a valley, as a positive height. A peak with nothing before it gets 0 and 0.
    """
    s = sig if direction == "up" else -sig
    heights = np.zeros(peaks.size, dtype=np.float64)
    samples = np.zeros(peaks.size, dtype=np.intp)
    previous = -1
    for i, p in enumerate(peaks.tolist()):
        start = previous + 1 if max_rise_samples is None else max(previous + 1, p - max_rise_samples)
        trough = _trough_before(s, p, max(start, 0))
        heights[i] = s[p] - s[trough]
        samples[i] = _rise_time(s, trough, p)
        previous = p
    return heights, samples


def _log_slope_gate(
    method: RiseThresholdMethod,
    value: float,
    min_rise: npt.NDArray[np.float64],
    max_rise_time: float,
    min_slope: float,
    pair_distance: float = 0.0,
    pair_ratio: float = 0.8,
    log_prefix: str = "",
) -> None:
    """
    Writes the gate actually used to the status log: the minimum rise in signal units, the minimum slope and the
    pair rule when it is on.
    """
    setting = f"{log_prefix}Slope gate {method.name}"
    if method != RiseThresholdMethod.Off:
        setting += f" {value:g}{' %' if method == RiseThresholdMethod.PercentOfTypicalRise else ''}"
    lo, hi = float(np.min(min_rise)), float(np.max(min_rise))
    rise = f"{lo:.4g}" if lo == hi else f"{lo:.4g} to {hi:.4g}"
    slope = f", slope >= {min_slope:g}/s" if min_slope > 0 else ""
    pair = (
        f", of two peaks within {pair_distance:g} s only the higher unless within {pair_ratio:g}"
        if pair_distance > 0
        else ""
    )
    logger.info(f"{setting}: rise >= {rise} within {max_rise_time:g} s{slope}{pair}")


def slope_gate_peaks(
    sig: npt.NDArray[np.float64],
    candidates: npt.NDArray[np.intp],
    direction: Direction,
    max_rise_samples: int,
    rise_method: RiseThresholdMethod,
    rise_value: float,
    sampling_rate: int,
    rise_window: int = 0,
    min_slope: float = 0.0,
    pair_distance: int = 0,
    pair_ratio: float = 0.8,
    rise_fixed: float = 0.0,
    log_prefix: str = "",
) -> npt.NDArray[np.intp]:
    """
    The `candidates` (sorted peak indices of `sig`; `direction="down"`: valleys) that the signal reached steeply
    from a trough shortly before. Returns the sample indices, sorted.

    A candidate passes when the rise from the lowest sample within `max_rise_samples` before it, but after the last
    accepted peak, reaches the minimum rise of `rise_method` (`rise_window` > 0, in samples: the typical rise is
    taken from the candidates within that span; `rise_fixed` > 0, in signal units, is a floor under the percentage
    of `PercentOfTypicalRise`, so a reference window cannot sink to the noise of a pause) and, when `min_slope` > 0,
    the slope of the ascent, 80 % of the rise over its 10-90 % rise time, reaches `min_slope` per second. A
    candidate that fails only because no real trough lies between it and the last peak, but is higher and passes
    when measured from that peak's trough (still within `max_rise_samples`), replaces the last peak: of two humps
    of one beat the higher is kept.

    `pair_distance` > 0 (samples) extends that to humps with a real dip between them: a candidate closer than
    `pair_distance` to the last peak is the second hump of the same beat unless the two are about as high. Both
    heights are measured from the lowest point of the beat, the deepest sample from the last peak's trough to the
    candidate, so the baseline does not matter. Lower than `pair_ratio` times the last peak, the candidate is
    dropped; higher than the last peak divided by `pair_ratio`, it replaces it; in between both stay, so a run of
    fast, evenly high beats is not halved.
    """
    if candidates.size == 0:
        return candidates
    sign = 1.0 if direction == "up" else -1.0
    s = sign * sig

    if rise_method == RiseThresholdMethod.PercentOfTypicalRise:
        # The typical rise is taken from every candidate, bounded by the candidate before it, like the gate itself.
        rises, _ = rise_before_peaks(s, candidates, "up", max_rise_samples)
        if rise_window > 0:
            typical = _rolling_quantile_at(candidates, rises, rise_window // 2, _TYPICAL_RISE_QUANTILE)
        else:
            typical = np.full(candidates.size, np.quantile(rises, _TYPICAL_RISE_QUANTILE))
        min_rise = np.maximum(rise_value / 100 * typical, rise_fixed)
    elif rise_method == RiseThresholdMethod.FixedValue:
        min_rise = np.full(candidates.size, rise_value, dtype=np.float64)
    elif rise_method == RiseThresholdMethod.Off:
        min_rise = np.zeros(candidates.size, dtype=np.float64)
    else:
        raise ValueError(f"Unknown rise threshold method: {rise_method}")
    _log_slope_gate(
        rise_method,
        rise_value,
        min_rise,
        max_rise_samples / sampling_rate,
        min_slope,
        pair_distance / sampling_rate,
        pair_ratio,
        log_prefix,
    )

    def passes(trough: int, peak: int, i: int) -> bool:
        rise = s[peak] - s[trough]
        if rise <= 0 or rise < min_rise[i] or peak - trough > max_rise_samples:
            return False
        return min_slope <= 0 or 0.8 * rise / (_rise_time(s, trough, peak) / sampling_rate) >= min_slope

    peaks: list[int] = []
    troughs: list[int] = []
    for i, p in enumerate(candidates.tolist()):
        last = peaks[-1] if peaks else -1
        trough = _trough_before(s, p, max(last + 1, p - max_rise_samples, 0))
        if passes(trough, p, i):
            if pair_distance > 0 and peaks and p - last < pair_distance:
                lowest = s[troughs[-1] : p + 1].min()
                height_last, height = s[last] - lowest, s[p] - lowest
                if height < pair_ratio * height_last:
                    continue  # the lower hump of the last beat
                if height * pair_ratio > height_last:
                    peaks[-1] = p  # the higher hump; the beat keeps its trough
                    continue
            peaks.append(p)
            troughs.append(trough)
        elif peaks and s[p] > s[last] and passes(troughs[-1], p, i):
            peaks[-1] = p
    return np.array(peaks, dtype=np.intp)


# XQRS related functions
def _shift_peaks(
    sig: npt.NDArray[np.float64], peaks: npt.NDArray[np.intp], radius: int, dir_is_up: bool
) -> npt.NDArray[np.intp]:
    start_indices = np.maximum(peaks - radius, 0)
    end_indices = np.minimum(peaks + radius, sig.size)

    shifted_peaks = np.zeros_like(peaks)

    for i, (start, end) in enumerate(zip(start_indices, end_indices, strict=False)):
        local_sig = sig[start:end]
        if dir_is_up:
            shifted_peaks[i] = np.subtract(np.argmax(local_sig), radius)
        else:
            shifted_peaks[i] = np.subtract(np.argmin(local_sig), radius)

    peaks += shifted_peaks
    return peaks


def _adjust_peak_positions(
    sig: npt.NDArray[np.float64],
    peaks: npt.NDArray[np.intp],
    radius: int,
    direction: WFDBPeakDirection,
) -> npt.NDArray[np.intp]:
    if direction == WFDBPeakDirection.Up:
        return _shift_peaks(sig, peaks, radius, dir_is_up=True)
    elif direction == WFDBPeakDirection.Down:
        return _shift_peaks(sig, peaks, radius, dir_is_up=False)
    elif direction == WFDBPeakDirection.Both:
        return _shift_peaks(np.abs(sig), peaks, radius, dir_is_up=True)
    elif direction == WFDBPeakDirection.Compare:
        shifted_up = _shift_peaks(sig, peaks, radius, dir_is_up=True)
        shifted_down = _shift_peaks(sig, peaks, radius, dir_is_up=False)

        up_dist = np.mean(np.abs(sig[shifted_up]))
        down_dist = np.mean(np.abs(sig[shifted_down]))

        return shifted_up if np.greater_equal(up_dist, down_dist) else shifted_down


def _get_comparison_func(find_peak_func: Callable[..., np.intp]) -> Callable[..., np.bool_]:
    if find_peak_func == np.argmax:
        return np.less_equal
    elif find_peak_func == np.argmin:
        return np.greater_equal
    else:
        raise ValueError("find_peak_func must be np.argmax or np.argmin")


def _remove_outliers(
    sig: npt.NDArray[np.float64],
    qrs_locations: npt.NDArray[np.intp],
    n_std: float,
    find_peak_func: Callable[..., np.intp],
) -> npt.NDArray[np.intp]:
    comparison_ops: dict[Callable[..., np.intp], tuple[Callable[..., np.bool_], int]] = {
        np.argmax: (np.less_equal, -1),
        np.argmin: (np.greater_equal, 1),
    }

    if find_peak_func not in comparison_ops:
        raise ValueError("find_peak_func must be np.argmax or np.argmin")

    comparison_func, direction = comparison_ops[find_peak_func]
    outliers_mask = np.zeros_like(qrs_locations, dtype=np.bool_)

    for i, peak in enumerate(qrs_locations):
        start_ind = max(0, i - 2)
        end_ind = min(len(qrs_locations), i + 3)

        surrounding_peaks = qrs_locations[start_ind:end_ind]
        surrounding_values = sig[surrounding_peaks]
        local_mean = np.mean(surrounding_values)
        local_std = np.std(surrounding_values)
        threshold = local_mean + direction * n_std * local_std

        if comparison_func(sig[peak], threshold):
            outliers_mask[i] = True

    qrs_locations = qrs_locations[~outliers_mask]
    return qrs_locations


def _handle_close_peaks(
    sig: npt.NDArray[np.float64],
    qrs_locations: npt.NDArray[np.intp],
    n_std: float,
    find_peak_func: Callable[..., np.intp],
    min_peak_distance: int,
) -> npt.NDArray[np.intp]:
    qrs_diffs = np.diff(qrs_locations)
    close_indices = np.where(qrs_diffs <= min_peak_distance)[0]

    if not close_indices.size:
        return qrs_locations

    comparison_func = _get_comparison_func(find_peak_func)
    to_remove = [
        i if comparison_func(sig[qrs_locations[i]], sig[qrs_locations[i + 1]]) else i + 1 for i in close_indices
    ]

    qrs_locations = np.delete(qrs_locations, to_remove)
    return _remove_outliers(sig, qrs_locations, n_std, find_peak_func)


def _sanitize_qrs_locations(
    sig: npt.NDArray[np.float64],
    qrs_locations: npt.NDArray[np.intp],
    min_peak_distance: int,
    n_std: float = 4.0,
) -> npt.NDArray[np.intp]:
    find_peak_func = np.argmax if np.mean(sig) < np.mean(sig[qrs_locations]) else np.argmin

    peak_indices = _handle_close_peaks(sig, qrs_locations, n_std, find_peak_func, min_peak_distance)
    sorted_peak_indices = np.argsort(peak_indices)

    return peak_indices[
        sorted_peak_indices[(peak_indices[sorted_peak_indices] > 0) & (peak_indices[sorted_peak_indices] < len(sig))]
    ]


def _find_peaks_xqrs(
    sig: npt.NDArray[np.float64],
    sampling_rate: int,
    radius: int,
    min_peak_distance: int,
    peak_dir: WFDBPeakDirection = WFDBPeakDirection.Up,
) -> npt.NDArray[np.intp]:
    xqrs_out = wp.XQRS(sig, sampling_rate)
    xqrs_out.detect(verbose=False, learn=True)
    peak_indices = _adjust_peak_positions(
        sig, peaks=np.array(xqrs_out.qrs_inds, dtype=np.intp), radius=radius, direction=peak_dir
    )

    return _sanitize_qrs_locations(sig, peak_indices, min_peak_distance)


def find_peaks(
    sig: npt.NDArray[np.float64],
    sampling_rate: int,
    method: PeakDetectionAlgorithm,
    method_parameters: PeakDetectionAlgorithmParameters | None,
) -> npt.NDArray[np.intp]:
    """
    Runs the detector `method` with `method_parameters` on `sig` and returns the peak sample indices.

    The dispatcher behind the first step of every detection. neurokit2 methods receive their parameters as keyword
    arguments; `None` (a method without adjustable parameters) runs the method with the neurokit2 defaults.

    Raises
    ------
    KeyError
        When `method_parameters` lacks a key a local-extrema or XQRS detection needs.
    TypeError
        When `method_parameters` holds a key the neurokit2 method does not accept.
    """
    if method == PeakDetectionAlgorithm.LocalMaxima:
        method_parameters = cast(PeaksLocalMaxima, method_parameters)
        return find_extrema(sig, search_radius=method_parameters["search_radius"], direction="up")
    elif method == PeakDetectionAlgorithm.LocalMinima:
        method_parameters = cast(PeaksLocalMinima, method_parameters)
        return find_extrema(sig, search_radius=method_parameters["search_radius"], direction="down")
    elif method == PeakDetectionAlgorithm.PPG_Elgendi:
        method_parameters = cast(PeaksPPGElgendi, method_parameters)
        peak_dict = ppg_findpeaks(sig, sampling_rate=sampling_rate, method="elgendi", show=False, **method_parameters)
        return np.asarray(peak_dict["PPG_Peaks"], dtype=np.intp)
    elif method == PeakDetectionAlgorithm.ECG_XQRS:
        method_parameters = cast(PeaksECGXQRS, method_parameters)
        return _find_peaks_xqrs(
            sig,
            sampling_rate,
            radius=method_parameters["search_radius"],
            min_peak_distance=method_parameters["min_peak_distance"],
            peak_dir=WFDBPeakDirection(method_parameters["peak_dir"]),
        )
    # Every remaining method is a neurokit2 ECG detector named by the enum value.
    return ecg_findpeaks(
        ecg_cleaned=sig,
        sampling_rate=sampling_rate,
        method=method,
        show=False,
        **(method_parameters or {}),
    )["ECG_R_Peaks"]


def refine_peaks(
    sig: npt.NDArray[np.float64],
    sampling_rate: int,
    peaks: npt.NDArray[np.intp],
    method: PeakRefinementMethod,
    parameters: Mapping[str, Any],
    log_prefix: str = "",
) -> npt.NDArray[np.intp]:
    """
    Runs the refinement `method` with `parameters` on the sorted `peaks` of `sig` and returns the peaks that remain.

    Durations in `parameters` are in seconds and converted to samples here. The threshold and the slope gate write
    the limit they actually used to the status log, starting with `log_prefix`.

    Raises
    ------
    KeyError
        When `parameters` lacks a key the method needs.
    ValueError
        When `method` is not a refinement method or a parameter names an unknown sub-method.
    """
    if method == PeakRefinementMethod.AmplitudeThreshold:
        return threshold_peaks(
            sig,
            peaks,
            direction=_direction(parameters["direction"]),
            method=PeakThresholdMethod(parameters["method"]),
            value=float(parameters["value"]),
            window_samples=round(float(parameters["reference_window"]) * sampling_rate),
            prominence_samples=max(1, round(float(parameters["prominence_window"]) * sampling_rate)),
            sampling_rate=sampling_rate,
            fixed_minimum=float(parameters["fixed_minimum"]),
            log_prefix=log_prefix,
        )
    if method == PeakRefinementMethod.SlopeGate:
        return slope_gate_peaks(
            sig,
            peaks,
            direction=_direction(parameters["direction"]),
            max_rise_samples=max(1, round(float(parameters["max_rise_time"]) * sampling_rate)),
            rise_method=RiseThresholdMethod(parameters["rise_method"]),
            rise_value=float(parameters["rise_value"]),
            sampling_rate=sampling_rate,
            rise_window=round(float(parameters["rise_window"]) * sampling_rate),
            min_slope=float(parameters["min_slope"]),
            pair_distance=round(float(parameters["pair_distance"]) * sampling_rate),
            pair_ratio=float(parameters["pair_ratio"]),
            rise_fixed=float(parameters["rise_fixed"]),
            log_prefix=log_prefix,
        )
    if method == PeakRefinementMethod.MergeClosePeaks:
        return merge_close_peaks(peaks, int(parameters["min_distance"]))
    raise ValueError(f"Unknown peak refinement method: {method!r}")


def _direction(value: str) -> Direction:
    return "down" if PeakDirection(value) == PeakDirection.Down else "up"


def check_peak_steps(steps: Sequence[PeakStep]) -> str | None:
    """
    Why `steps` cannot be run, or `None` when they can: there has to be at least one step, the first has to be a
    detector and every later one a refinement.
    """
    if not steps:
        return "There are no detection steps. The first step has to be a peak detector."
    if not steps[0].is_detector:
        return f"The first detection step has to be a peak detector, not the refinement '{steps[0].method.name}'."
    for number, step in enumerate(steps[1:], start=2):
        if step.is_detector:
            return (
                f"Detection step {number} is the peak detector '{step.method.name}'. Only the first step can be a "
                "detector; later steps refine its peaks."
            )
    return None


def run_peak_steps(sig: npt.NDArray[np.float64], sampling_rate: int, steps: Sequence[PeakStep]) -> npt.NDArray[np.intp]:
    """
    Runs the detection `steps` on `sig` in order and returns the peak sample indices: the detector of the first
    step finds the candidates, every later step is a refinement of the peaks the step before it left.

    The entry point of every detection in the application (a Run, and "Find Peaks in Selection" on a stretch of the
    signal). With a single detector step the result is that of `find_peaks`.

    Raises
    ------
    ValueError
        When `steps` is empty, does not start with a detector or holds a second one (`check_peak_steps`).
    KeyError, TypeError
        When a step's parameters do not fit its method, see `find_peaks` and `refine_peaks`.
    """
    problem = check_peak_steps(steps)
    if problem is not None:
        raise ValueError(problem)

    detector = steps[0]
    peaks = find_peaks(
        sig,
        sampling_rate,
        cast(PeakDetectionAlgorithm, detector.method),
        cast(PeakDetectionAlgorithmParameters | None, detector.params),
    )
    if len(steps) == 1:
        return peaks

    # A refinement relies on sorted, unique sample indices; not every detector guarantees both.
    peaks = np.unique(np.asarray(peaks, dtype=np.intp))
    for number, step in enumerate(steps[1:], start=2):
        peaks = refine_peaks(
            sig,
            sampling_rate,
            peaks,
            cast(PeakRefinementMethod, step.method),
            step.params or {},
            log_prefix=f"Step {number}: ",
        )
    return peaks
