"""
Double beat check: marks stretches where the peaks may not be one per heart beat. Nothing is removed.

Some animals (mussels in particular, see Seo et al. 2016, Biology Open 5:1752) produce a signal with two humps per
beat, and a peak detector can then count two peaks per beat. The check rates consecutive windows of the signal and
sets up to four independent marks per window, each with its own threshold:

* **Height steps**: the peaks differ in height from the peak before. The measure is the typical (median) change in
  peak value from one peak to the next, as a fraction of the typical peak height in the window.
* **Spacing pattern**: the time between peaks is not uniform but repeats in a pattern of two (short, long, short,
  long) or of three. The measure is the typical change in spacing from one interval to the next, as a fraction of
  the typical spacing; the pattern is confirmed when the spacing two (or three) intervals back is much closer than
  the one directly before.
* **Irregular spacing**: the spacing jumps from beat to beat and follows no such pattern. The measure is the spread
  (10th to 90th percentile) of the spacings around their local trend (the running median of five spacings), as a
  fraction of the typical spacing. A rate that rises or falls smoothly within the window, or steps once from one
  steady rate to another, is therefore not irregular.
* **Elevated rate**: the window holds clearly more peaks than the windows around it.

All measures use medians and percentiles, so a single odd peak in a window does not set a mark.

Pure functions on numpy arrays; a `Section` applies them to its peaks when its `double_beat_check` settings are set.
"""

import attrs
import numpy as np
import numpy.typing as npt

MIN_PEAKS = 6
"""A window with fewer peaks is not rated: too few spacings to tell a pattern from chance."""
# A spacing pattern is confirmed when the spacing `period` intervals back differs by at most this fraction of the
# change from one interval to the next.
_PATTERN_REPEAT_LIMIT = 0.4
# ... and when the change from one interval to the next is at least this fraction of the spread of the spacings.
_PATTERN_SPREAD_SHARE = 0.5
# Windows slower than this (peaks per minute) are left out of the neighbourhood median: quiet phases would pull it
# down and make every normal window next to them look elevated.
_MIN_NEIGHBOUR_RATE = 5.0
# Spacings are compared with the running median of this many spacings (the local trend) to rate irregularity.
_TREND_SPAN = 5
_MIN_NEIGHBOURS = 10


@attrs.frozen
class WindowMeasures:
    """The measures of one window, all as fractions (0.1 = 10 %). `spacing_period` is 2, 3 or 0 (no pattern)."""

    height_change: float = float("nan")
    spacing_change: float = float("nan")
    spacing_spread: float = float("nan")  # around the local trend, see `_spread_around_trend`
    spacing_period: int = 0


@attrs.frozen
class DoubleBeatWindow:
    """
    Result of the check for one window. `start` and `stop` are inclusive sample indices. The measures are NaN for a
    window with fewer than `MIN_PEAKS` peaks, which gets none of the first three marks.
    """

    start: int
    stop: int
    n_peaks: int
    measures: WindowMeasures
    height_step: bool
    spacing_pattern: int  # 2 or 3 when marked, else 0
    spacing_irregular: bool
    elevated: bool

    @property
    def rated(self) -> bool:
        """Whether the window had enough peaks for the height and spacing measures."""
        return self.n_peaks >= MIN_PEAKS


def _median_change(values: npt.NDArray[np.floating], lag: int) -> float:
    """Median absolute difference between each value and the one `lag` places before; NaN when too few values."""
    if values.size <= lag:
        return float("nan")
    return float(np.median(np.abs(values[lag:] - values[:-lag])))


def _spread_around_trend(spacing: npt.NDArray[np.floating]) -> float:
    """
    Spread (10th to 90th percentile) of the spacings around their running median of `_TREND_SPAN` spacings, in
    samples. The running median follows a ramp and a single step in the rate, so neither counts as spread.
    """
    half = _TREND_SPAN // 2
    # The span is cut off at both ends of the window: padding with NaN and ignoring it does the same in one call.
    padded = np.pad(spacing, half, constant_values=np.nan)
    trend = np.nanmedian(np.lib.stride_tricks.sliding_window_view(padded, _TREND_SPAN), axis=1)
    low, high = np.quantile(spacing - trend, [0.1, 0.9])
    return float(high - low)


def measure_window(
    peaks: npt.NDArray[np.intp], values: npt.NDArray[np.floating], baseline: float
) -> WindowMeasures:
    """
    The measures of one window from its peak positions and peak values. `baseline` is the level peak heights are
    measured from (the window's median signal value). Empty measures for fewer than `MIN_PEAKS` peaks.
    """
    if peaks.size < MIN_PEAKS:
        return WindowMeasures()

    typical_height = float(np.median(np.abs(values - baseline)))
    height_change = _median_change(values, 1) / typical_height if typical_height > 0 else float("nan")

    spacing = np.diff(peaks).astype(np.float64)
    typical_spacing = float(np.median(spacing))
    spacing_change = _median_change(spacing, 1) / typical_spacing
    low, high = np.quantile(spacing, [0.1, 0.9])
    overall_spread = float(high - low) / typical_spacing
    spacing_spread = _spread_around_trend(spacing) / typical_spacing

    # A pattern of period p repeats itself p intervals later. The best period is the one that repeats most closely.
    period, best = 0, float("inf")
    for candidate in (2, 3):
        if (
            spacing.size < 3 * candidate
            or spacing_change <= 0
            or spacing_change < _PATTERN_SPREAD_SHARE * overall_spread
        ):
            continue  # too few repeats, uniform spacing, or a step that is small against the scatter
        repeat = _median_change(spacing, candidate) / typical_spacing
        if repeat <= _PATTERN_REPEAT_LIMIT * spacing_change and repeat < best:
            period, best = candidate, repeat
    return WindowMeasures(height_change, spacing_change, spacing_spread, period)


def elevated_windows(
    counts: npt.NDArray[np.integer],
    window_length: float,
    *,
    rate_factor: float,
    neighbourhood: float,
) -> npt.NDArray[np.bool_]:
    """
    Which windows hold more than `rate_factor` times the median peak count of the windows within `neighbourhood`
    seconds on either side. Windows slower than 5 peaks per minute do not enter the median; a window with fewer
    than 10 such neighbours is never marked. `rate_factor` 0 switches the mark off.
    """
    per_window = np.asarray(counts, dtype=np.float64)
    elevated = np.zeros(per_window.size, dtype=np.bool_)
    if rate_factor <= 0 or per_window.size == 0:
        return elevated
    reach = max(1, round(neighbourhood / window_length))
    min_count = _MIN_NEIGHBOUR_RATE * window_length / 60.0
    for i in range(per_window.size):
        around = per_window[max(0, i - reach) : i + reach + 1]
        around = around[around > min_count]
        if around.size >= _MIN_NEIGHBOURS:
            elevated[i] = per_window[i] > rate_factor * np.median(around)
    return elevated


def check_double_beats(
    signal: npt.NDArray[np.floating],
    peaks: npt.NDArray[np.intp],
    sampling_rate: int,
    *,
    window_length: float = 60.0,
    height_difference: float = 0.15,
    spacing_difference: float = 0.1,
    irregularity: float = 0.2,
    rate_factor: float = 1.25,
    neighbourhood: float = 1800.0,
) -> list[DoubleBeatWindow]:
    """
    Checks consecutive, non-overlapping windows of `window_length` seconds.

    Parameters
    ----------
    signal
        The signal the peaks were found in.
    peaks
        Sorted sample indices of the peaks.
    height_difference
        Height steps: marked when the typical change in peak value from one peak to the next is at least this
        fraction of the typical peak height. 0 switches the mark off.
    spacing_difference
        Spacing pattern: marked when the typical change in spacing from one interval to the next is at least this
        fraction of the typical spacing and the spacing repeats in a pattern of two or three. 0 switches it off.
    irregularity
        Irregular spacing: marked when the spread of the spacings around their local trend is at least this
        fraction of the typical spacing and the window has no spacing pattern (marked or not). 0 switches it off.
    rate_factor, neighbourhood
        See `elevated_windows`; `neighbourhood` in seconds.

    Returns
    -------
    One `DoubleBeatWindow` per window, in order. A shorter last window is checked like the others, but is never
    marked as elevated.
    """
    n_samples = int(signal.shape[0])
    window = max(1, round(window_length * sampling_rate))
    peaks = np.asarray(peaks, dtype=np.intp)
    peaks = peaks[(peaks >= 0) & (peaks < n_samples)]
    # Position of the first peak of every window: peaks are sorted, so one search does all windows.
    starts = np.arange(0, n_samples, window, dtype=np.intp)
    first = np.searchsorted(peaks, starts, side="left")
    last = np.append(first[1:], peaks.size)

    elevated = elevated_windows(
        last - first, window / sampling_rate, rate_factor=rate_factor, neighbourhood=neighbourhood
    )
    if starts.size and n_samples - starts[-1] < window:
        elevated[-1] = False

    results: list[DoubleBeatWindow] = []
    for i, (start, lo, hi) in enumerate(zip(starts.tolist(), first.tolist(), last.tolist(), strict=True)):
        stop = min(start + window, n_samples) - 1
        window_peaks = peaks[lo:hi]
        m = WindowMeasures()
        if window_peaks.size >= MIN_PEAKS:
            m = measure_window(
                window_peaks,
                signal[window_peaks].astype(np.float64),
                float(np.nanmedian(signal[start : stop + 1])),
            )
        pattern = m.spacing_period if spacing_difference > 0 and m.spacing_change >= spacing_difference else 0
        results.append(
            DoubleBeatWindow(
                start=start,
                stop=stop,
                n_peaks=int(window_peaks.size),
                measures=m,
                height_step=bool(height_difference > 0 and m.height_change >= height_difference),
                spacing_pattern=pattern,
                spacing_irregular=bool(irregularity > 0 and m.spacing_period == 0 and m.spacing_spread >= irregularity),
                elevated=bool(elevated[i]),
            )
        )
    return results
