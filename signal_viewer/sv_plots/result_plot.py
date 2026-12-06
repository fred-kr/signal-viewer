"""
The matplotlib figure of the Results page and the models fitted into it.

`fit_glm` and `fit_spline_gam` are plain functions over numpy arrays; `ResultPlotController` decides what to draw
(active section or every locked section) and only draws while the figure is visible.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

import attrs
import matplotlib.dates as mdates
import numpy as np
import numpy.typing as npt
import polars as pl
from loguru import logger
from matplotlib import ticker
from PySide6 import QtCore

from signal_viewer.constants import SECTION_INDEX_COL, TIMESTAMP_COL
from signal_viewer.enum_defs import SVGColors, TimeAxisMode
from signal_viewer.sv_plots.graphic_items import TICK_SPACINGS, format_elapsed, format_time_of_day

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from pyqtgraph.widgets.MatplotlibWidget import MatplotlibWidget
    from sklearn.preprocessing import SplineTransformer

    from signal_viewer.sv_data.section import Section

_COLOR_RATE = SVGColors.IndianRed
_COLOR_AMPLITUDE = SVGColors.DodgerBlue
_COLOR_MARKER = SVGColors.Crimson
_COLOR_INFO = SVGColors.GoldenRod
_COLOR_SCATTER = SVGColors.SlateGray
_COLOR_FIT = SVGColors.DarkSlateGray
_COLOR_SECTION_BAND = "#000000"
_GRID_KWARGS = {"color": "#d0d0d0", "linewidth": 0.5}
_NO_RESULT_TEXT = "No results for the active section.\nMark a section as done to create its result."
_NO_LOCKED_SECTIONS_TEXT = "No locked sections yet.\nMark at least one section as done to create a result."
MARKER_GID = "marker"
"""`gid` of the red bands drawn for marked ranges (Ctrl+M); lets tests find them among the other patches."""
_SPACING_AXIS_QUANTILE = 0.99
_SPACING_AXIS_MARGIN = 1.25
"""The peak spacing axis ends at this margin above this quantile: a single pause between beats can be thousands of
times longer than a beat and would flatten every other point. The points above stay in the figure and are counted
in the panel title."""


class ResultPlotScope(enum.StrEnum):
    """Which sections the result figure covers."""

    ActiveSection = "active"
    AllLockedSections = "all"


class ResultLowerPanel(enum.StrEnum):
    """What the lowest time panel of the result figure shows."""

    PeakAmplitude = "amplitude"
    """Processed signal value at each peak."""
    PeakSpacing = "spacing"
    """Seconds since the previous peak, drawn at the later peak of each pair."""


class ResultFitModel(enum.StrEnum):
    """Model fitted to the window-level rate against the info-column mean."""

    NoFit = "none"
    Linear = "linear"
    """Gaussian GLM with identity link: rate = a + b * x (ordinary least squares)."""
    LogLinear = "log_linear"
    """Gamma GLM with log link: rate = exp(a + b * x). The usual shape of a rate-temperature relationship."""
    Spline = "spline"
    """Spline GAM: Gamma GLM with log link on a cubic B-spline basis of x, ridge penalty chosen by cross-validation."""


@attrs.frozen
class GLMFit:
    """A fitted single-predictor GLM (`fit_glm`): `rate = intercept + slope * x`, exponentiated for the Gamma/log-link model."""

    model: ResultFitModel
    intercept: float
    slope: float
    n_points: int

    def predict(self, x: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        """Fitted rate at `x`."""
        eta = self.intercept + self.slope * x
        return np.exp(eta) if self.model == ResultFitModel.LogLinear else eta

    def describe(self, x_name: str) -> list[str]:
        """Short human-readable lines; `x` stands for the info column named by `x_name`."""
        if self.model == ResultFitModel.LogLinear:
            lines = [f"Gamma GLM (log link): rate = exp({self.intercept:.3g} + {self.slope:.3g}\u00b7x)"]
            if "temp" in x_name.lower():
                # Q10: factor by which the rate changes per 10 degree increase; exp(10 * slope) under a log link.
                lines.append(f"Q10 = {np.exp(10 * self.slope):.2f}  (n = {self.n_points})")
            else:
                lines.append(f"n = {self.n_points}")
            return lines
        return [f"Linear (Gaussian GLM): rate = {self.intercept:.3g} + {self.slope:.3g}\u00b7x", f"n = {self.n_points}"]


def fit_glm(x: npt.NDArray[np.float64], y: npt.NDArray[np.float64], model: ResultFitModel) -> GLMFit | None:
    """
    Fits a single-predictor GLM of `y` on `x`. Returns None when the fit is not possible (too few points, no
    spread in `x`, or non-positive responses for the Gamma family).

    Unpenalized, with an intercept. The Gamma fit uses the module's own IRLS (`_fit_pspline_gamma` with a
    zero penalty) rather than scikit-learn's `GammaRegressor`: the latter sizes a thread pool through
    `joblib.cpu_count()`, which on Windows spawns a subprocess and stalls the GUI for over a second on first use.
    """
    mask = np.isfinite(x) & np.isfinite(y)
    if model == ResultFitModel.LogLinear:
        mask &= y > 0
    x, y = x[mask], y[mask]
    if x.size < 3 or np.ptp(x) == 0:
        return None

    if model == ResultFitModel.Linear:
        slope, intercept = np.polyfit(x, y, deg=1)
        return GLMFit(model, float(intercept), float(slope), x.size)

    design = np.column_stack([np.ones_like(x), x])
    intercept, slope = _fit_pspline_gamma(design, y, np.zeros((2, 2)))
    return GLMFit(model, float(intercept), float(slope), x.size)


@attrs.frozen
class SplineGAMFit:
    """A fitted P-spline GAM (`fit_spline_gam`): B-spline basis, penalized coefficients and the fit diagnostics shown in the title."""

    basis: SplineTransformer
    coef: npt.NDArray[np.float64]
    n_knots: int
    k_auto: bool
    """Whether `n_knots` was derived from the sample size rather than given by the caller."""
    lam: float
    edf: float
    n_points: int

    def predict(self, x: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        """Fitted rate at `x` (linear extrapolation outside the fitted range)."""
        return np.exp(self.basis.transform(x.reshape(-1, 1)) @ self.coef)

    def describe(self, x_name: str) -> list[str]:
        """Short human-readable lines for the panel title: knots, effective degrees of freedom, penalty, n."""
        k_source = "auto" if self.k_auto else "user"
        return [
            f"P-spline GAM (Gamma, log link), k = {self.n_knots} knots ({k_source}), EDF = {self.edf:.1f}",
            f"2nd-order difference penalty, λ = {self.lam:.3g} by 5-fold CV  (n = {self.n_points})",
        ]


_SPLINE_LAMBDAS = np.logspace(-3, 5, 17)
_SPLINE_MIN_POINTS = 20
SPLINE_K_MIN = 4
"""Smallest knot count that leaves the cubic P-spline a non-trivial penalized part (n_knots + 2 coefficients)."""
SPLINE_K_MAX = 50
"""Upper bound for a user-chosen knot count; beyond this the basis is far richer than any window-mean data set."""


def _gamma_deviance(y: npt.NDArray[np.float64], mu: npt.NDArray[np.float64]) -> float:
    return float(2.0 * np.sum((y - mu) / mu - np.log(y / mu)))


def _fit_pspline_gamma(
    basis: npt.NDArray[np.float64],
    y: npt.NDArray[np.float64],
    penalty: npt.NDArray[np.float64],
    max_iter: int = 100,
    tol: float = 1e-8,
) -> npt.NDArray[np.float64]:
    """
    Penalized IRLS for a Gamma GLM with log link: minimizes deviance + coef' @ penalty @ coef.

    With the log link the Gamma working weights are constant, so every step is a penalized least-squares fit
    to the working response z = eta + (y - mu) / mu.
    """
    lhs_penalty = basis.T @ basis + penalty
    eta = basis @ np.linalg.lstsq(basis, np.log(y), rcond=None)[0]
    coef = np.zeros(basis.shape[1])
    for _ in range(max_iter):
        mu = np.exp(eta)
        z = eta + (y - mu) / mu
        coef = np.linalg.solve(lhs_penalty, basis.T @ z)
        eta_new = basis @ coef
        converged = np.max(np.abs(eta_new - eta)) < tol
        eta = eta_new
        if converged:
            break
    return coef


def fit_spline_gam(x: npt.NDArray[np.float64], y: npt.NDArray[np.float64], k: int | None = None) -> SplineGAMFit | None:
    """
    Fits a one-smooth GAM as a P-spline (Eilers & Marx): a Gamma GLM with log link on a rich cubic B-spline
    basis of `x`, with a second-order difference penalty on the coefficients. The penalty weight is chosen from
    `_SPLINE_LAMBDAS` by 5-fold cross-validated Gamma deviance, so the smoothness adapts to the data; as the
    weight grows the fit tends to the log-linear GLM.

    `k` is the basis dimension (mgcv's `k`): the number of knots of the B-spline basis, giving `k + 2`
    coefficients. With `k=None` it is derived from the sample size (one knot per ten points, 6 to 20). An
    explicit `k` is clamped to `[SPLINE_K_MIN, SPLINE_K_MAX]`. Because the penalty controls the effective
    smoothness, `k` mostly sets an upper bound on the wiggliness the fit can reach.

    Returns None with fewer than `_SPLINE_MIN_POINTS` usable points or no spread in `x`.
    """
    mask = np.isfinite(x) & np.isfinite(y) & (y > 0)
    x, y = x[mask], y[mask]
    if x.size < _SPLINE_MIN_POINTS or np.ptp(x) == 0:
        return None

    from sklearn.model_selection import KFold
    from sklearn.preprocessing import SplineTransformer

    # A deliberately rich basis; the penalty, not the knot count, controls smoothness.
    if k is None:
        n_knots = int(np.clip(x.size // 10, 6, 20))
    else:
        n_knots = int(np.clip(k, SPLINE_K_MIN, SPLINE_K_MAX))
    transformer = SplineTransformer(
        n_knots=n_knots, degree=3, knots="uniform", include_bias=True, extrapolation="linear"
    )
    x_col = x.reshape(-1, 1)
    basis = transformer.fit_transform(x_col)
    n_coef = basis.shape[1]
    diff2 = np.diff(np.eye(n_coef), n=2, axis=0)
    roughness = diff2.T @ diff2

    folds = list(KFold(n_splits=5, shuffle=True, random_state=0).split(x_col))
    cv_deviance: list[float] = []
    for lam in _SPLINE_LAMBDAS:
        total = 0.0
        for train, test in folds:
            coef = _fit_pspline_gamma(basis[train], y[train], lam * roughness)
            total += _gamma_deviance(y[test], np.exp(basis[test] @ coef))
        cv_deviance.append(total)
    lam = float(_SPLINE_LAMBDAS[int(np.argmin(cv_deviance))])

    coef = _fit_pspline_gamma(basis, y, lam * roughness)
    gram = basis.T @ basis
    edf = float(np.trace(np.linalg.solve(gram + lam * roughness, gram)))
    return SplineGAMFit(
        basis=transformer, coef=coef, n_knots=n_knots, k_auto=k is None, lam=lam, edf=edf, n_points=x.size
    )


RateFit = GLMFit | SplineGAMFit


def fit_rate_model(
    x: npt.NDArray[np.float64],
    y: npt.NDArray[np.float64],
    model: ResultFitModel,
    spline_k: int | None = None,
) -> RateFit | None:
    """
    Dispatches to the fit for `model`; None for `NoFit` and whenever the chosen fit is not possible.

    `spline_k` is the knot count for the spline GAM (None = derived from the sample size); other models ignore it.
    """
    if model == ResultFitModel.NoFit:
        return None
    if model == ResultFitModel.Spline:
        return fit_spline_gam(x, y, k=spline_k)
    return fit_glm(x, y, model)


_SECONDS_PER_DAY = 86400.0
_MAX_TIME_TICKS = 8


class _TimeLocator(ticker.Locator):
    """
    Ticks on whole multiples of the coarsest-but-dense-enough spacing of the Graph page axis (`TICK_SPACINGS`), so
    both pages tick on the same full hours and minutes. `unit` is the length of one axis unit in seconds: one day
    for matplotlib date numbers (time of day), one second for the elapsed time.
    """

    def __init__(self, unit: float) -> None:
        self.unit = unit
        self.spacing = TICK_SPACINGS[-1]

    def __call__(self) -> list[float]:
        assert self.axis is not None, "a locator ticks the axis it was set on"
        vmin, vmax = sorted(self.axis.get_view_interval())
        t_min, t_max = vmin * self.unit, vmax * self.unit
        span = max(t_max - t_min, 1e-9)
        self.spacing = next((s for s in TICK_SPACINGS if span / s <= _MAX_TIME_TICKS), TICK_SPACINGS[-1])
        first = np.ceil(t_min / self.spacing - 1e-9) * self.spacing
        return list(np.arange(first, t_max + self.spacing * 1e-9, self.spacing) / self.unit)


class _TimeFormatter(ticker.Formatter):
    """Labels in the Graph page style: `HH` / `HH:MM` / `HH:MM:SS.mmm`, or `30 h` / `30:15` / `30:15:02.250`."""

    def __init__(self, locator: _TimeLocator, time_of_day: bool) -> None:
        self.locator = locator
        self.time_of_day = time_of_day

    def __call__(self, x: float, pos: int | None = None) -> str:
        seconds = x * self.locator.unit
        if self.time_of_day:
            return format_time_of_day(seconds, self.locator.spacing)
        return format_elapsed(seconds, self.locator.spacing)


def _format_hms(seconds: float, _pos: int | None = None) -> str:
    """Tick label of `TimeAxisMode.Original`: `m:ss` or `h:mm:ss`."""
    total = round(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _date_range_label(t_min: float, t_max: float) -> str:
    """`Time of day, 05.08.2026` or `Time of day, 05.08.2026 to 07.08.2026` for matplotlib date numbers."""
    first, last = (mdates.num2date(t).replace(tzinfo=None) for t in (t_min, t_max))
    dates = f"{first:%d.%m.%Y}" if first.date() == last.date() else f"{first:%d.%m.%Y} to {last:%d.%m.%Y}"
    return f"Time of day, {dates}"


@attrs.define
class _Segment:
    """
    The plottable part of one locked section, with time already converted to the figure's axis: matplotlib date
    numbers for the time of day, seconds since the file start for the elapsed time.
    """

    label: str
    rate_t: npt.NDArray[np.float64]
    rate: npt.NDArray[np.float64]
    peak_t: npt.NDArray[np.float64]
    peak_amplitude: npt.NDArray[np.float64]
    """Processed signal value at each peak: the height of the peak dots on the Graph page."""
    peak_spacing: npt.NDArray[np.float64]
    """Seconds between neighbouring peaks of this section, one value fewer than peaks; belongs to `peak_t[1:]`."""
    info_mean: npt.NDArray[np.float64] | None
    markers: list[tuple[float, float]] = attrs.field(factory=list)
    """Marked ranges as `(start, end)` in seconds on the figure's axis."""

    @property
    def t_start(self) -> float:
        starts = [arr[0] for arr in (self.rate_t, self.peak_t) if arr.size]
        return float(min(starts)) if starts else 0.0

    @property
    def t_end(self) -> float:
        ends = [arr[-1] for arr in (self.rate_t, self.peak_t) if arr.size]
        return float(max(ends)) if ends else 0.0


def _has_result(section: Section) -> bool:
    return not section.peak_data.is_empty() and not section.rate_data.is_empty()


def _has_clock(section: Section) -> bool:
    return TIMESTAMP_COL in section.data.columns and section.data.height > 0


def _make_segment(section: Section, time_of_day: bool, from_section_start: bool = False) -> _Segment:
    """
    `time_of_day` places the section by the file's own timestamp of every sample (needs `_has_clock`); otherwise by
    its seconds since the file start (`index / sampling rate`), or since its own start with `from_section_start`
    (`TimeAxisMode.Original` for the active section).
    """
    fs = section.sampling_rate
    rate_df = section.rate_data
    peak_df = section.peak_data
    info_mean_col = f"{section.info_name}_mean" if section.info_name is not None else None

    rate_idx = rate_df.get_column(SECTION_INDEX_COL).to_numpy().astype(np.int64)
    peak_idx = peak_df.get_column(SECTION_INDEX_COL).to_numpy().astype(np.int64)

    if time_of_day:
        stamps = section.data.get_column(TIMESTAMP_COL)
        last = stamps.len() - 1
        step = (stamps[last] - stamps[0]).total_seconds() / max(last, 1) / _SECONDS_PER_DAY

        def to_axis(idx: npt.NDArray[np.int64]) -> npt.NDArray[np.float64]:
            return np.asarray(mdates.date2num(stamps.gather(np.clip(idx, 0, last)).to_numpy()), dtype=np.float64)

        def marker_end(stop: int) -> float:
            # One sample past the last marked one, so a single marked sample still gets a band.
            return (
                float(to_axis(np.array([stop + 1]))[0]) if stop < last else float(to_axis(np.array([stop]))[0]) + step
            )
    else:
        start = 0 if from_section_start else section.global_bounds[0]

        def to_axis(idx: npt.NDArray[np.int64]) -> npt.NDArray[np.float64]:
            return (idx + start) / fs

        def marker_end(stop: int) -> float:
            return (stop + 1 + start) / fs

    info_mean = None
    if info_mean_col is not None and info_mean_col in rate_df.columns:
        info_mean = rate_df.get_column(info_mean_col).to_numpy().astype(np.float64)

    return _Segment(
        label=str(section.section_id.as_num()),
        rate_t=to_axis(rate_idx),
        rate=rate_df.get_column("rate_bpm").to_numpy().astype(np.float64),
        peak_t=to_axis(peak_idx),
        peak_amplitude=peak_df.get_column(section.processed_signal_name).to_numpy().astype(np.float64),
        peak_spacing=np.diff(peak_idx) / fs,
        info_mean=info_mean,
        markers=[(float(to_axis(np.array([first]))[0]), marker_end(stop)) for first, stop in section.marker_ranges()],
    )


def spacing_axis_top(spacing: npt.NDArray[np.float64]) -> tuple[float, int]:
    """Where a peak spacing axis ends (see `_SPACING_AXIS_QUANTILE`) and how many of the non-empty `spacing` lie above."""
    top = min(float(np.quantile(spacing, _SPACING_AXIS_QUANTILE)) * _SPACING_AXIS_MARGIN, float(spacing.max()) * 1.05)
    return top, int(np.count_nonzero(spacing > top))


def _label_spacing_panel(ax: Axes, spacing: npt.NDArray[np.float64]) -> None:
    """Labels the peak spacing panel and ends its axis above the bulk of `spacing`."""
    ax.set_ylabel("Peak spacing [s]")
    title = f"Peak spacing (n = {spacing.size})"
    if spacing.size:
        top, n_above = spacing_axis_top(spacing)
        ax.set_ylim(0.0, top)
        if n_above:
            title += f", {n_above} longer than {top:.3g} s not shown"
    ax.set_title(title, fontsize=9, loc="left")


def _mean_rate_per_info_step(segments: Sequence[_Segment]) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Pools all segments and averages the rate per 0.1 step of the info-column mean."""
    frames = [
        pl.DataFrame({"info": seg.info_mean, "rate_bpm": seg.rate}) for seg in segments if seg.info_mean is not None
    ]
    pooled = (
        pl.concat(frames)
        .drop_nulls()
        .group_by(pl.col("info").round(1))
        .agg(pl.mean("rate_bpm").alias("rate_mean"))
        .sort("info")
    )
    return pooled.get_column("info").to_numpy(), pooled.get_column("rate_mean").to_numpy()


class ResultPlotController(QtCore.QObject):
    """
    Draws section results (rate over time, peak amplitudes or peak spacing, rate against the info column) into the
    Matplotlib widget on the results page.

    Two scopes exist: the active section on its own time axis, or every locked section placed on the file's
    time axis with the sections marked. Drawing is deferred until the widget is actually visible, so changes
    while the tab is hidden cost nothing.
    """

    def __init__(
        self,
        widget: MatplotlibWidget,
        locked_sections_provider: Callable[[], Sequence[Section]],
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._widget = widget
        self._locked_sections_provider = locked_sections_provider
        self._section: Section | None = None
        self._scope = ResultPlotScope.ActiveSection
        self._fit_model = ResultFitModel.LogLinear
        self._spline_k: int | None = None
        self._time_mode = TimeAxisMode.TimeOfDay
        self._lower_panel = ResultLowerPanel.PeakAmplitude
        self._dirty = False
        self._draw_placeholder(_NO_RESULT_TEXT)

    @property
    def figure(self):
        """The matplotlib `Figure` of the widget."""
        return self._widget.getFigure()

    # @property
    # def scope(self) -> ResultPlotScope:
    #     """Whether the active section or every locked section is drawn."""
    #     return self._scope

    def set_section(self, section: Section | None) -> None:
        """Set the active section and redraw if the widget is visible."""
        self._section = section
        self.invalidate()

    @QtCore.Slot(object)
    def set_scope(self, scope: ResultPlotScope | str) -> None:
        """Changes the scope and redraws if visible."""
        scope = ResultPlotScope(scope)
        if scope == self._scope:
            return
        self._scope = scope
        self.invalidate()

    @property
    def lower_panel(self) -> ResultLowerPanel:
        """What the lowest time panel shows."""
        return self._lower_panel

    @QtCore.Slot(object)
    def set_lower_panel(self, panel: ResultLowerPanel | str) -> None:
        """Switches the lowest time panel between peak amplitude and peak spacing, and redraws if visible."""
        panel = ResultLowerPanel(panel)
        if panel == self._lower_panel:
            return
        self._lower_panel = panel
        self.invalidate()

    # @property
    # def fit_model(self) -> ResultFitModel:
    #     """The model fitted into the rate-vs-info panel."""
    #     return self._fit_model

    @QtCore.Slot(object)
    def set_fit_model(self, model: ResultFitModel | str) -> None:
        """Changes the fitted model and redraws if visible."""
        model = ResultFitModel(model)
        if model == self._fit_model:
            return
        self._fit_model = model
        self.invalidate()

    # @property
    # def spline_k(self) -> int | None:
    #     """Knot count of the spline GAM; None lets the fit derive it from the sample size."""
    #     return self._spline_k

    @QtCore.Slot(object)
    def set_spline_k(self, k: int | None) -> None:
        """Sets the knot count of the spline GAM (`None` = automatic); redraws only while the spline model is selected."""
        k = None if k is None else int(k)
        if k == self._spline_k:
            return
        self._spline_k = k
        if self._fit_model == ResultFitModel.Spline:
            self.invalidate()

    @property
    def time_mode(self) -> TimeAxisMode:
        """What the time axis shows; follows the Graph page (`PlotController.sig_time_axis_mode_changed`)."""
        return self._time_mode

    @QtCore.Slot(object)
    def set_time_mode(self, mode: TimeAxisMode | str) -> None:
        """Switches between the time of day and the elapsed time since the file start, and redraws if visible."""
        mode = TimeAxisMode(mode)
        if mode == self._time_mode:
            return
        self._time_mode = mode
        self.invalidate()

    def invalidate(self) -> None:
        """Mark the figure stale (e.g. after a section was locked, unlocked or deleted) and redraw if visible."""
        self._dirty = True
        self.refresh()

    def clear(self) -> None:
        """Forgets the section and shows the placeholder text (file closed)."""
        self._section = None
        self._dirty = False
        self._draw_placeholder(_NO_RESULT_TEXT)

    @QtCore.Slot()
    def refresh(self) -> None:
        """Redraw the figure if its content is stale and the widget is currently shown."""
        if not self._dirty or not self._widget.isVisible():
            return
        self._dirty = False
        try:
            if self._scope == ResultPlotScope.AllLockedSections:
                self._draw_all_locked()
            else:
                self._draw_active()
        except Exception:  # noqa: BLE001 - any drawing failure must leave the UI usable
            logger.exception("Unable to draw result plot")
            self._draw_placeholder("Unable to draw the result plot. See the log for details.")

    def _draw_active(self) -> None:
        section = self._section
        if section is None or not _has_result(section):
            self._draw_placeholder(_NO_RESULT_TEXT)
            return
        time_of_day = self._time_mode == TimeAxisMode.TimeOfDay and _has_clock(section)
        original = self._time_mode == TimeAxisMode.Original
        self._draw(
            segments=[_make_segment(section, time_of_day, from_section_start=original)],
            title=f"{section.section_id.pretty_name()}  |  {section.signal_name}",
            info_name=section.info_name,
            time_of_day=time_of_day,
            mark_sections=False,
            original_label="Time since section start [h:mm:ss]" if original else None,
        )

    def _draw_all_locked(self) -> None:
        sections = [s for s in self._locked_sections_provider() if s.is_locked and _has_result(s)]
        if not sections:
            self._draw_placeholder(_NO_LOCKED_SECTIONS_TEXT)
            return
        sections.sort(key=lambda s: s.global_bounds[0])
        first = sections[0]
        time_of_day = self._time_mode == TimeAxisMode.TimeOfDay and all(_has_clock(s) for s in sections)
        self._draw(
            segments=[_make_segment(s, time_of_day) for s in sections],
            title=f"All locked sections (n = {len(sections)})  |  {first.signal_name}",
            info_name=first.info_name,
            time_of_day=time_of_day,
            mark_sections=True,
            original_label="Time since start of file [h:mm:ss]" if self._time_mode == TimeAxisMode.Original else None,
        )

    def _draw_placeholder(self, text: str) -> None:
        fig = self.figure
        fig.clear()
        fig.set_layout_engine("constrained")
        fig.text(0.5, 0.5, text, ha="center", va="center", color="#707070")
        self._widget.draw()

    def _draw(
        self,
        segments: Sequence[_Segment],
        title: str,
        info_name: str | None,
        time_of_day: bool,
        mark_sections: bool,
        original_label: str | None = None,
    ) -> None:
        """`original_label` draws the time axis of `TimeAxisMode.Original` (`m:ss` / `h:mm:ss` ticks) with that label."""
        has_info = info_name is not None and all(seg.info_mean is not None for seg in segments)
        n_peaks = sum(seg.peak_amplitude.size for seg in segments)
        show_spacing = self._lower_panel == ResultLowerPanel.PeakSpacing

        fig = self.figure
        fig.clear()
        fig.set_layout_engine("constrained")
        fig.suptitle(title, fontsize=10)

        if has_info:
            grid = fig.add_gridspec(3, 2, width_ratios=[3, 2])
            ax_rate = fig.add_subplot(grid[0, 0])
            ax_info = fig.add_subplot(grid[1, 0], sharex=ax_rate)
            ax_peaks = fig.add_subplot(grid[2, 0], sharex=ax_rate)
            ax_scatter = fig.add_subplot(grid[:, 1])
        else:
            grid = fig.add_gridspec(2, 1)
            ax_rate = fig.add_subplot(grid[0, 0])
            ax_info = None
            ax_peaks = fig.add_subplot(grid[1, 0], sharex=ax_rate)
            ax_scatter = None

        time_axes: list[Axes] = [ax_rate, ax_peaks]
        if ax_info is not None:
            time_axes.insert(1, ax_info)

        # One series per panel; segments are drawn separately so no line bridges the gap between sections.
        for seg in segments:
            ax_rate.plot(seg.rate_t, seg.rate, color=_COLOR_RATE, linewidth=1.2)
            if ax_info is not None and seg.info_mean is not None:
                ax_info.plot(seg.rate_t, seg.info_mean, color=_COLOR_INFO, linewidth=1.2)
            if show_spacing:
                peak_x, peak_y = seg.peak_t[1:], seg.peak_spacing
            else:
                peak_x, peak_y = seg.peak_t, seg.peak_amplitude
            ax_peaks.plot(peak_x, peak_y, color=_COLOR_AMPLITUDE, linestyle="none", marker=".", markersize=3)
            for t0, t1 in seg.markers:
                for ax in time_axes:
                    ax.axvspan(t0, t1, color=_COLOR_MARKER, alpha=0.18, linewidth=0, gid=MARKER_GID)

        ax_rate.set_ylabel("Rate [bpm]")
        ax_rate.set_title("Rate over time", fontsize=9, loc="left")
        if ax_info is not None:
            ax_info.set_ylabel(f"{info_name} (window mean)")
            ax_info.set_title(f"{info_name} over time", fontsize=9, loc="left")
        if show_spacing:
            _label_spacing_panel(ax_peaks, np.concatenate([seg.peak_spacing for seg in segments]))
        else:
            ax_peaks.set_ylabel("Amplitude (processed signal)")
            ax_peaks.set_title(f"Peak amplitude (n = {n_peaks})", fontsize=9, loc="left")
        t_min = min(seg.t_start for seg in segments)
        t_max = max(seg.t_end for seg in segments)
        if original_label is not None:
            ax_peaks.set_xlabel(original_label)
        elif time_of_day:
            ax_peaks.set_xlabel(_date_range_label(t_min, t_max))
        else:
            ax_peaks.set_xlabel("Elapsed time since file start")

        if mark_sections:
            # Alternate a faint band behind every other section and label each one on the top panel.
            for i, seg in enumerate(segments):
                if i % 2 == 1:
                    for ax in time_axes:
                        ax.axvspan(seg.t_start, seg.t_end, color=_COLOR_SECTION_BAND, alpha=0.05, linewidth=0)
                ax_rate.annotate(
                    seg.label,
                    xy=((seg.t_start + seg.t_end) / 2, 1.0),
                    xycoords=("data", "axes fraction"),
                    xytext=(0, -3),
                    textcoords="offset points",
                    ha="center",
                    va="top",
                    fontsize=7,
                    color="#505050",
                )

        unit = _SECONDS_PER_DAY if time_of_day else 1.0
        for ax in time_axes:
            ax.grid(True, **_GRID_KWARGS)
            if original_label is not None:
                ax.xaxis.set_major_formatter(ticker.FuncFormatter(_format_hms))
            else:
                locator = _TimeLocator(unit)
                ax.xaxis.set_major_locator(locator)
                ax.xaxis.set_major_formatter(_TimeFormatter(locator, time_of_day))
            ax.spines[["top", "right"]].set_visible(False)
        for ax in time_axes[:-1]:
            ax.tick_params(labelbottom=False)
        ax_rate.set_xlim(t_min, t_max)

        if ax_scatter is not None:
            info_all = np.concatenate([seg.info_mean for seg in segments if seg.info_mean is not None])
            rate_all = np.concatenate([seg.rate for seg in segments])
            ax_scatter.scatter(info_all, rate_all, s=10, color=_COLOR_SCATTER, alpha=0.6, linewidths=0)
            info_steps, rate_means = _mean_rate_per_info_step(segments)
            if info_steps.size > 1:
                ax_scatter.plot(
                    info_steps, rate_means, color=_COLOR_RATE, linewidth=1.2, label="Mean rate per 0.1 step"
                )
            scatter_title = f"Rate vs. {info_name}"
            if self._fit_model != ResultFitModel.NoFit:
                fit = fit_rate_model(info_all, rate_all, self._fit_model, spline_k=self._spline_k)
                if fit is None:
                    logger.warning(f"Not enough usable points to fit a {self._fit_model.name} model.")
                else:
                    x_fit = np.linspace(float(np.nanmin(info_all)), float(np.nanmax(info_all)), 200)
                    ax_scatter.plot(x_fit, fit.predict(x_fit), color=_COLOR_FIT, linewidth=1.8, label="Fitted model")
                    # The equation goes into the title: a legend entry that long would cover the data.
                    scatter_title = "\n".join([scatter_title, *fit.describe(str(info_name))])
            if ax_scatter.get_legend_handles_labels()[0]:
                ax_scatter.legend(loc="best", fontsize=8, frameon=False)
            ax_scatter.set_xlabel(f"{info_name} (window mean)")
            ax_scatter.set_ylabel("Rate [bpm]")
            ax_scatter.set_title(scatter_title, fontsize=9, loc="left")
            ax_scatter.grid(True, **_GRID_KWARGS)
            ax_scatter.spines[["top", "right"]].set_visible(False)

        self._widget.draw()
