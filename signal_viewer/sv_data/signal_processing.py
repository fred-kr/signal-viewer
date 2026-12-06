"""
Filters and standardization applied to a section's signal.

Thin, typed wrappers around `neurokit2.signal_filter`. Which filters run, in which order and with which parameters is
decided by a processing configuration (`sv_data.processing_config`); nothing in here knows about named pipelines.
"""

# Python 3.15+ defers these imports to first use (PEP 810); ignored on older versions. neurokit2 alone adds
# ~1.8 s to startup because it loads sklearn, pandas and matplotlib.pyplot. Must precede the imports it names.
__lazy_modules__ = ["neurokit2.signal.signal_filter"]

from typing import Literal, Unpack

import numpy as np
import numpy.typing as npt
import polars as pl
from neurokit2.signal.signal_filter import signal_filter as _nk_signal_filter

from signal_viewer.type_defs import SignalFilterKwargs


def signal_filter(
    sig: npt.NDArray[np.float64],
    sampling_rate: int = 1000,
    lowcut: float | None = None,
    highcut: float | None = None,
    method: str = "butterworth",
    order: int = 2,
    window_size: int | Literal["default"] = "default",
    powerline: float = 50,
    show: bool = False,
) -> npt.NDArray[np.float64]:
    """Typed wrapper around `neurokit2.signal.signal_filter` that casts the return value."""
    out = _nk_signal_filter(
        sig,
        sampling_rate=sampling_rate,
        lowcut=lowcut,
        highcut=highcut,
        method=method,
        order=order,
        window_size=window_size,
        powerline=powerline,
        show=show,
    )
    return np.asarray(out, dtype=np.float64)


def rolling_standardize(sig: pl.Series, window_size: int) -> pl.Series:
    """Z-score with mean and standard deviation from a moving window of `window_size` samples (`min_samples=0`)."""
    roll_mean = sig.rolling_mean(window_size, min_samples=0)
    roll_std = sig.rolling_std(window_size, min_samples=0)
    return (sig - roll_mean) / roll_std


def calculate_mad(sig: pl.Series, constant: float = 1.4826) -> np.float64:
    """Median absolute deviation scaled by `constant`, which makes it a consistent estimator of the standard deviation."""
    sig_median = sig.median()
    mad = np.median(np.abs(sig - sig_median))
    return np.float64(constant * mad)


def standardize_signal(sig: pl.Series, robust: bool = False, window_size: int | None = None) -> pl.Series:
    """
    Z-score (`robust=False`) or median/MAD score (`robust=True`) of `sig`, optionally in a rolling window.

    NaN and infinite results (constant stretches) are back-filled from the next valid value.

    Raises
    ------
    ValueError
        If `robust` and `window_size` are combined; windowed MAD scaling is not supported.
    """
    if robust and window_size:
        raise ValueError("Windowed MAD scaling is not supported for robust scaling")
    if window_size:
        result = rolling_standardize(sig, window_size)
    elif robust:
        result = (sig - sig.median()) / calculate_mad(sig)
    else:
        result = (sig - sig.mean()) / sig.std(ddof=1)

    return result.fill_nan(None).fill_null(strategy="backward")


def filter_signal(
    sig: npt.NDArray[np.float64],
    sampling_rate: int,
    **kwargs: Unpack[SignalFilterKwargs],
) -> tuple[npt.NDArray[np.float64], SignalFilterKwargs]:
    """
    Applies one filter step and returns the signal together with the parameters as used.

    A cutoff of 0 means "no cutoff on that side" and is turned into `None` before neurokit2 sees it.
    """
    highcut = kwargs.get("highcut")
    lowcut = kwargs.get("lowcut")
    if highcut == 0:
        kwargs["highcut"] = None
    if lowcut == 0:
        kwargs["lowcut"] = None
    out = signal_filter(sig, sampling_rate=sampling_rate, **kwargs)

    return out, kwargs
