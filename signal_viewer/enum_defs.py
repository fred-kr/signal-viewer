"""
Enumerations shared by the data layer and the GUI.

The user-facing ones derive from `DocumentedStrEnum`, so every member carries a description and a one-line summary.
The summary is the tooltip of the matching combo box entry (`EnumComboBox.set_enum_class(doc_data=...)`); the
description appears in What's This mode and the user guide repeats it in `doc/reference/dock_parameters.html`. Keep
the two in step when a member changes.
"""

import enum
import re
from typing import Self

from PySide6 import QtGui

_NAME_WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|_|$)|[A-Z]?[a-z]+|\d+")


def label_from_name(name: str) -> str:
    """
    Sentence-case words of a member name: `TimeOfDay` -> "Time of day", `ZScore` -> "Z score". All-caps words
    (acronyms such as `ECG`, `FIR`) keep their case.
    """
    words = _NAME_WORDS.findall(name)
    if not words:
        return name
    words = [w if len(w) > 1 and w.isupper() else w.lower() for w in words]
    return " ".join(words)[:1].upper() + " ".join(words)[1:]


class DocumentedStrEnum(enum.StrEnum):
    """
    `StrEnum` whose members carry their own docstring.

    Declare a member as `NAME = ("value", "description")`, or `NAME = ("value", "description", "summary")` when the
    description is longer than a tooltip should be (85 characters). `inspect.getdoc(member)` then returns the
    description instead of the class docstring, which is what `signal_viewer.help_texts.enum_doc` relies on;
    `summary` holds the summary, or the description when none is given, for `help_texts.enum_tooltip`. A member
    declared with a bare string gets an empty docstring; `tests/test_help_texts.py` fails on those and on long
    descriptions without a summary, so every member that reaches the GUI is described.

    A fourth element sets `label`, the sentence-case text a settings combo box shows for the member; without it the
    label is derived from the member name (`label_from_name`).
    """

    summary: str
    _label: str

    def __new__(cls, value: str, docstr: str = "", summary: str = "", label: str = "") -> Self:
        member = str.__new__(cls, value)
        member._value_ = value
        member.__doc__ = " ".join(docstr.split())
        member.summary = " ".join(summary.split()) or member.__doc__
        member._label = label
        return member

    @property
    def label(self) -> str:
        """Display text in sentence case, for combo boxes and menus."""
        return self._label or label_from_name(self.name)


class RateComputationMethod(DocumentedStrEnum):
    """How the rate is derived from the detected peaks. Part of a processing configuration (`RateSettings.method`)."""

    Instantaneous = (
        "instantaneous",
        """
        One rate value per sample, interpolated from the time between consecutive peaks (neurokit2 `signal_rate`).
        Follows every beat; noisy when single peaks are missed.
        """,
        "One value per sample from the time between peaks. Follows every beat.",
    )
    RollingWindow = (
        "rolling_window",
        """
        Peaks are counted inside a window of fixed length that moves along the section, and the count is scaled to
        beats per minute. Window length, step and the handling of the last, shorter windows are the inputs below.
        Smoother than the instantaneous rate; the default.
        """,
        "Peaks counted in a moving window, scaled to bpm. Smoother; the default.",
    )


class TimeAxisMode(DocumentedStrEnum):
    """What the time axes of the plots show. Switched in the plots' right-click menu or in Settings > Plot."""

    SectionElapsed = (
        "section_elapsed",
        "Time since the start of the section: hours (30 h) when zoomed out, H:MM, and H:MM:SS.mmm close up.",
        "Time since the start of the section.",
        "Elapsed time since section start",
    )
    TimeOfDay = (
        "time_of_day",
        """
        The clock time from the file's date-time column: HH:MM:SS.mmm close up, HH:MM, and only the full hour
        (06, 18) when zoomed out; the axis label names the visible dates. Files without a date-time column show
        the elapsed time instead. The default.
        """,
        "Clock time from the file's date-time column. The default.",
    )
    FileElapsed = (
        "elapsed",
        "Time since the start of the file: hours (30 h) when zoomed out, H:MM, and H:MM:SS.mmm close up.",
        "Time since the start of the file.",
        "Elapsed time since file start",
    )

    @classmethod
    def _missing_(cls, value: object) -> TimeAxisMode | None:
        # Settings saved before the rename hold "original" for the time since the section start.
        return cls.SectionElapsed if value == "original" else None


class GraphLowerPanel(DocumentedStrEnum):
    """What the lower plot on the Graph page shows. Switched in its right-click menu or in Settings > Plot."""

    Rate = ("rate", "The rate in beats per minute. The default.", "", "Rate (bpm)")
    PeakSpacing = (
        "peak_spacing",
        """
        The seconds since the previous peak, one dot at the later peak of each pair. The axis ends above the usual
        spacing, so that long pauses do not flatten the rest; the legend counts the dots above it.
        """,
        "Seconds since the previous peak, one dot per peak.",
    )


class AppColorScheme(DocumentedStrEnum):
    """Whether the application is drawn light or dark (Settings > Appearance). Applied by `appearance`."""

    System = (
        "system",
        "Follow the light or dark mode of the operating system, including later changes. The default.",
        "Follow the operating system's light or dark mode. The default.",
    )
    Light = ("light", "Always light, whatever the operating system uses.")
    Dark = (
        "dark",
        """
        Always dark, whatever the operating system uses. The windowsvista style has no dark palette and stays light.
        """,
        "Always dark. The windowsvista style stays light.",
    )


class TextFileSeparator(DocumentedStrEnum):
    """Field separator used when reading `.txt` files (Settings > Data). `.csv` and `.tsv` ignore it."""

    Tab = ("\t", "Tab character. The default.")
    Space = (" ", "Single space.")
    Comma = (",", "Comma, as in a .csv file.")
    Semicolon = (";", "Semicolon, as in a .csv file written by a German-locale Excel.")
    Pipe = ("|", "Vertical bar.")


class InputFileFormat(DocumentedStrEnum):
    """
    File extensions the Open file dialog accepts. `DataController` picks the reader by this extension.

    Lookup by value ignores case, so `InputFileFormat(".CSV")` is `InputFileFormat.CSV`. Text and Excel files need a
    column per channel; the first row holds the column names. The sampling rate is read from a time column when one
    is found (`file_io.detect_sampling_rate`), otherwise the user enters it.
    """

    @classmethod
    def _missing_(cls, value: object) -> Self | None:
        if isinstance(value, str):
            lowered = value.lower()
            for member in cls:
                if member.value == lowered:
                    return member
        return None

    CSV = (".csv", "Comma-separated text. The separator is always a comma.")
    TXT = (".txt", "Delimited text. The separator is the 'Text file separator' setting (tab by default).")
    TSV = (".tsv", "Tab-separated text.")
    XLS = (".xls", "Excel 97-2003 workbook. The first sheet is read.")
    XLSX = (".xlsx", "Excel workbook. The first sheet is read.")
    FEATHER = (".feather", "Apache Arrow IPC file (Feather v2).")
    ARROW = (".arrow", "Apache Arrow IPC file.")
    IPC = (".ipc", "Apache Arrow IPC file.")
    EDF = (
        ".edf",
        """
        European Data Format recording, read with mne. Every EDF channel is offered as a column; the sampling rate
        comes from the file header.
        """,
        "European Data Format recording. Every channel is offered as a column.",
    )


class FilterMethod(DocumentedStrEnum):
    """
    Filters of `neurokit2.signal_filter`, selectable as a filter step of a processing configuration.

    Which inputs a method uses is stated in `sv_data.processing_config.FILTER_METHOD_USES`; the descriptions below
    name the same inputs so What's This and the user guide agree.
    """

    Butterworth = (
        "butterworth",
        """
        Butterworth IIR filter applied forward and backward (zero phase, second-order sections). Uses lower cutoff,
        upper cutoff and order. The usual choice for a custom band-pass.
        """,
        "Zero-phase Butterworth filter. The usual choice for a band-pass.",
    )
    ButterworthLegacy = (
        "butterworth_ba",
        """
        Butterworth filter in transfer-function (b, a) form, forward and backward. Numerically less stable than the
        default form at high orders; kept to reproduce older results. Uses lower cutoff, upper cutoff and order.
        """,
        "Butterworth filter in (b, a) form. Kept to reproduce older results.",
    )
    ButterworthZI = (
        "butterworth_zi",
        """
        Butterworth filter applied in one direction with matched initial conditions (`lfilter_zi`). Introduces a
        phase delay but no edge artefacts; the ECG cleaning steps of Pan-Tompkins, Hamilton and Elgendi use it.
        Uses lower cutoff, upper cutoff and order.
        """,
        "One-directional Butterworth filter: phase delay, but no edge artefacts.",
    )
    SavGol = (
        "savgol",
        """
        Savitzky-Golay smoothing: a polynomial of the given order is fitted inside a moving window. Uses order
        (polynomial degree) and window size (samples).
        """,
        "Savitzky-Golay smoothing: a polynomial fitted inside a moving window.",
    )
    FIR = (
        "fir",
        """
        Finite impulse response band-pass filter, forward and backward (zero phase). Uses lower cutoff, upper cutoff
        and window size (number of taps). The minimum window size stands for neurokit2's default, about a third of
        a second of samples.
        """,
        "Zero-phase finite impulse response band-pass filter.",
    )
    Bessel = (
        "bessel",
        """
        Bessel IIR filter, forward and backward. Its group delay is nearly constant, so peak shapes are distorted
        less than by a Butterworth filter of the same order. Uses lower cutoff, upper cutoff and order.
        """,
        "Zero-phase Bessel filter. Distorts peak shapes less than Butterworth.",
    )
    Powerline = (
        "powerline",
        """
        Removes mains interference by averaging over one period of the powerline frequency (50 Hz in Europe, 60 Hz in
        North America). Uses the powerline input only.
        """,
        "Removes 50 Hz or 60 Hz mains interference.",
    )


class StandardizationMethod(DocumentedStrEnum):
    """Rescaling applied to the filtered signal (`sv_data.signal_processing.standardize_signal`)."""

    ZScore = (
        "std",
        """
        Z-score: subtract the mean and divide by the standard deviation. With 'Use rolling window' both are taken
        from a moving window, which removes slow baseline drift.
        """,
        "Subtract the mean, divide by the standard deviation.",
    )
    ZScoreRobust = (
        "mad",
        """
        Robust z-score: subtract the median and divide by the median absolute deviation (scaled by 1.4826). Outliers
        and artefacts influence the scaling far less. No rolling window.
        """,
        "Subtract the median, divide by the scaled MAD. Robust to outliers.",
    )


class PeakDetectionAlgorithm(DocumentedStrEnum):
    """
    Peak detectors: the first step of a configuration's detection steps, dispatched in
    `sv_data.peak_detection.find_peaks`. A detector turns the processed signal into candidate peaks; the refinement
    steps after it (`PeakRefinementMethod`) reduce them.

    The two local-extrema methods work on any signal; 'PPG_Elgendi' is for photoplethysmograms; the rest are ECG
    R-peak detectors from neurokit2 (and XQRS from the WFDB package). Methods without a parameter page in the
    configuration editor run with their published defaults.
    """

    LocalMaxima = (
        "local_maxima",
        """
        Local maxima: a sample is a peak when it is the highest value within the search radius on either side.
        Signal-agnostic; works on any periodic signal whose peaks point up. Every sample of a flat top is a peak;
        a 'MergeClosePeaks' step after it turns each flat top into one peak.
        """,
        "Highest sample within the search radius. Works on any signal.",
    )
    LocalMinima = (
        "local_minima",
        """
        Local minima: a sample is a peak when it is the lowest value within the search radius on either side. The
        counterpart of 'LocalMaxima' for signals whose peaks point down.
        """,
        "Lowest sample within the search radius. For peaks that point down.",
    )
    PPG_Elgendi = (
        "ppg_elgendi",
        """
        Systolic peak detector for photoplethysmograms. Two moving averages over the squared signal mark the beats,
        and the highest point of each is the peak. Elgendi M, Norton I, Brearley M, Abbott D, Schuurmans D (2013),
        PLoS ONE 8(10): e76585, doi:10.1371/journal.pone.0076585.
        """,
        "Systolic peaks of photoplethysmograms (Elgendi et al. 2013).",
    )
    ECG_Emrich_2023 = (
        "emrich2023",
        """
        FastNVG: the ECG is turned into a visibility graph and R-peaks are read from the graph's degree
        (Emrich et al. 2023, after Koka et al. 2022). Fast and sample-accurate; the 'Accelerated' option builds the
        graph from local maxima only.
        """,
        "R-peaks from a visibility graph (FastNVG, Emrich et al. 2023). Fast.",
    )
    ECG_NeuroKit = (
        "neurokit",
        """
        QRS complexes are found where the smoothed absolute gradient exceeds a moving threshold; the R-peak is the
        maximum inside each complex. neurokit2's default ECG detector; unpublished, validated in
        doi:10.21105/joss.02621.
        """,
        "R-peaks from the smoothed gradient. neurokit2's default ECG detector.",
    )
    ECG_Gamboa_2008 = (
        "gamboa2008",
        "R-peak detector of Gamboa (2008): a histogram-based amplitude threshold followed by a gradient search.",
        "R-peaks from a histogram-based amplitude threshold (Gamboa 2008).",
    )
    ECG_Promac = (
        "promac",
        """
        ProMAC: several R-peak detectors run in turn, each result is smeared with a Gaussian and the curves are
        summed; locations above a threshold of that sum are peaks. Robust but slow (runs every detector). See
        github.com/neuropsychology/NeuroKit/issues/222.
        """,
        "Combines several R-peak detectors. Robust but slow.",
    )
    ECG_XQRS = (
        "wfdb_xqrs",
        """
        XQRS detector of the WFDB package (physionet.org), followed by a correction step that moves each location to
        the real extreme within a radius and removes peaks that are too close together or far from their neighbours'
        amplitude.
        """,
        "WFDB XQRS detector with a correction of the peak positions.",
    )
    ECG_PanTompkins_1985 = ("pantompkins", "Classic R-peak detector of Pan & Tompkins (1985). No parameters.")
    ECG_Hamilton_2002 = ("hamilton2002", "R-peak detector of Hamilton (2002). No parameters.")
    ECG_Martinez_2004 = ("martinez2004", "Wavelet-based QRS detector of Martinez et al. (2004). No parameters.")
    ECG_Christov_2004 = ("christov2004", "Adaptive-threshold QRS detector of Christov (2004). No parameters.")
    ECG_Nabian_2018 = ("nabian2018", "Pan-Tompkins variant of Nabian et al. (2018). No parameters.")
    ECG_EngzeeMod_2012 = (
        "engzee2012",
        "Detector of Engelse & Zeelenberg (1979) as modified by Lourenço et al. (2012). No parameters.",
        "Engelse & Zeelenberg, modified by Lourenço et al. (2012). No parameters.",
    )
    ECG_Manikandan_2012 = (
        "manikandan2012",
        "Shannon energy envelope detector of Manikandan & Soman (2012). No parameters.",
    )
    ECG_Elgendi_2010 = ("elgendi2010", "Two-moving-average QRS detector of Elgendi et al. (2010). No parameters.")
    ECG_Kalidas_2017 = (
        "kalidas2017",
        "Stationary wavelet transform detector of Kalidas & Tamil (2017). No parameters.",
    )
    ECG_Rodrigues_2021 = (
        "rodrigues2021",
        """
        Low-complexity detector of Rodrigues et al. (2021), adapted from Sadhukhan & Mitra (2012) and
        Gutiérrez-Rivas et al. (2015). No parameters.
        """,
        "Low-complexity detector of Rodrigues et al. (2021). No parameters.",
    )


class PeakRefinementMethod(DocumentedStrEnum):
    """
    Refinement steps of a configuration's detection steps, dispatched in `sv_data.peak_detection.refine_peaks`.

    A refinement step receives the processed signal and the peaks of the step before it and returns the peaks that
    remain. Any number of them can follow the detector (`PeakDetectionAlgorithm`), in any order; the same method can
    appear more than once. The values share one namespace with the detector values, since both are the `method` of
    a step in a configuration file.
    """

    AmplitudeThreshold = (
        "amplitude_threshold",
        """
        Drops peaks that are too small: the peak value (or its prominence) has to reach a threshold that is either
        a fixed value or derived from the signal. Removes the noise a detector picks up during a pause of the
        heartbeat.
        """,
        "Drop peaks below a fixed or signal-derived threshold.",
    )
    SlopeGate = (
        "slope_gate",
        """
        Keeps the peaks that the signal rose to steeply: a peak only counts when it lies at least the minimum rise
        above the lowest point within the maximum rise time before it, and optionally rises by at least the minimum
        slope. The trough has to lie after the previous peak, so noise, slow drifts and the second hump of a double
        beat are dropped; of two humps without a real trough between them the higher one is kept. The optional pair
        rule (pair distance above 0) also keeps only the higher of two peaks closer together than that distance,
        unless they are about equally high.
        """,
        "Keep only peaks that the signal rose to steeply from a trough.",
    )
    MergeClosePeaks = (
        "merge_close_peaks",
        """
        Merges peaks that lie closer together than the minimum distance into one peak at their midpoint, repeatedly
        until none are left. After a local-extrema detector it turns the samples of a flat top into one peak.
        """,
        "Merge peaks closer than the minimum distance into one.",
    )


class PeakDirection(DocumentedStrEnum):
    """Which way the peaks of the signal point. A parameter of the refinement steps that compare peak values."""

    Up = (
        "up",
        "The peaks are maxima: a larger value is a higher peak. For every detector except 'LocalMinima'.",
        "Peaks are maxima. For every detector except LocalMinima.",
    )
    Down = (
        "down",
        """
        The peaks are minima. Everything is mirrored: a valley has to be deep enough, and the rise before a peak is
        the fall into the valley. For peaks found with 'LocalMinima'.
        """,
        "Peaks are minima; everything is mirrored. For LocalMinima.",
    )


class PeakThresholdMethod(DocumentedStrEnum):
    """
    How the 'AmplitudeThreshold' step decides that a peak is too small to count (noise, a pause of the heartbeat).
    With the direction 'Down' everything is mirrored: a valley must be low enough.
    """

    FixedValue = (
        "fixed",
        """
        The peak value must reach the given value, in the units of the processed signal (direction 'Down': must not
        exceed it). Simple, but has to be set anew for every recording, since the signal level depends on the
        sensor.
        """,
        "The peak value must reach a fixed value, in signal units.",
    )
    PercentOfRange = (
        "range_percent",
        """
        The peak value must lie in the top N % of the signal range, minimum to maximum (direction 'Down': the bottom
        N %). Sensitive to single artefact spikes, which stretch the range; with a reference window the range is
        taken locally, which follows a drifting baseline.
        """,
        "The peak value must lie in the top N % of the signal range.",
    )
    PercentOfTypicalPeak = (
        "typical_peak",
        """
        Recommended for a band-pass filtered signal, whose baseline is near 0. The peak value must reach N % of a
        typical beat, taken as the 90th percentile of all incoming peak values: high enough to ignore the many small
        noise peaks, low enough that a few artefact spikes do not raise it. Adapts to every sensor gain; 35 % is a
        good start. With a reference window the percentile is taken from the peaks within that many seconds, for a
        signal that weakens or strengthens over time.
        """,
        "The peak value must reach N % of a typical peak. Recommended after a band-pass.",
    )
    PercentOfMedianProminence = (
        "median_prominence",
        """
        For an unfiltered or drifting signal. The prominence of a peak, its height above the lower of the two
        troughs around it, must reach N % of the median prominence of all incoming peaks. Adapts to every sensor
        gain and ignores the baseline level and its drift. With a reference window the median is taken from the
        peaks within that many seconds, which follows a signal that gets weaker or stronger over time; the window
        should be much longer than any pause, or the noise of a long pause becomes its own reference.
        """,
        "The prominence must reach N % of the median prominence. For drifting signals.",
    )
    MedianPlusMAD = (
        "mad",
        """
        The peak value must exceed the median of the signal by N robust standard deviations (1.4826 times the
        median absolute deviation); direction 'Down': lie that far below it. A classic noise threshold; uses the
        whole section, so it does not follow a drifting baseline.
        """,
        "The peak value must exceed the median by N robust standard deviations.",
    )


class RiseThresholdMethod(DocumentedStrEnum):
    """
    How the 'SlopeGate' step decides that the rise from the trough before a peak is too small to be a beat. The
    rise is the height gained within the maximum rise time; with the direction 'Down' it is the depth of the fall
    into the valley.
    """

    Off = (
        "off",
        """
        No minimum rise: every peak that the signal reached from a trough counts, unless the minimum slope rejects
        it.
        """,
        "No minimum rise. Only the minimum slope can reject a peak.",
    )
    FixedValue = (
        "fixed",
        """
        The rise must reach the given value, in the units of the processed signal. Has to be set anew for every
        recording, since the signal level depends on the sensor.
        """,
        "The rise must reach a fixed value, in signal units.",
    )
    PercentOfTypicalRise = (
        "typical_rise",
        """
        Recommended. The rise must reach N % of a typical beat's rise, taken as the 90th percentile of the rises of
        all incoming peaks: high enough to ignore the many small noise peaks, low enough that a few artefacts do
        not raise it. Measured from the trough, so it adapts to every sensor gain and ignores baseline and drift;
        40 % is a good start. With a reference window the percentile is taken from the peaks within that many
        seconds, for a signal that weakens or strengthens over time.
        """,
        "The rise must reach N % of a typical beat's rise. Recommended.",
    )


class WFDBPeakDirection(DocumentedStrEnum):
    """
    Where the XQRS correction step moves each detected QRS location, within the search radius
    (`sv_data.peak_detection._adjust_peak_positions`).
    """

    Up = ("up", "To the highest sample within the radius. For R-peaks that point up (the usual case).")
    Down = ("down", "To the lowest sample within the radius. For inverted leads whose R-peaks point down.")
    Both = ("both", "To the sample with the largest absolute value within the radius, whatever its sign.")
    Compare = (
        "compare",
        """
        Tries 'Up' and 'Down' and keeps the one whose peaks have the larger mean absolute amplitude. Use when the
        polarity of the recording is unknown.
        """,
        "Tries Up and Down and keeps the one with larger peaks. For unknown polarity.",
    )


class PointSymbols(enum.StrEnum):
    """Marker symbols of `pyqtgraph.ScatterPlotItem`, by their pyqtgraph name."""

    Circle = "o"
    Square = "s"
    Diamond = "d"
    Plus = "+"
    TriangleDown = "t"
    TriangleUp = "t1"
    TriangleRight = "t2"
    TriangleLeft = "t3"
    Pentagon = "p"
    Hexagon = "h"
    Star = "star"
    Cross = "x"
    ArrowUp = "arrow_up"
    ArrowRight = "arrow_right"
    ArrowDown = "arrow_down"
    ArrowLeft = "arrow_left"
    Crosshair = "crosshair"


class MouseButtons(enum.StrEnum):
    """Mouse button / modifier combinations the editing view box tells apart (`graphic_items.EditingViewBox`)."""

    LeftButton = "left"
    MiddleButton = "middle"
    RightButton = "right"
    LeftButtonWithControl = "left+control"
    RightButtonWithControl = "right+control"
    MiddleButtonWithControl = "middle+control"
    Unknown = "unknown"


class SVGColors(enum.StrEnum):
    """
    SVG color names understood by QtGui.QColor
    """

    AliceBlue = "#f0f8ff"
    AntiqueWhite = "#faebd7"
    Aqua = "#00ffff"
    Aquamarine = "#7fffd4"
    Azure = "#f0ffff"
    Beige = "#f5f5dc"
    Bisque = "#ffe4c4"
    Black = "#000000"
    BlanchedAlmond = "#ffebcd"
    Blue = "#0000ff"
    BlueViolet = "#8a2be2"
    Brown = "#a52a2a"
    BurlyWood = "#deb887"
    CadetBlue = "#5f9ea0"
    Chartreuse = "#7fff00"
    Chocolate = "#d2691e"
    Coral = "#ff7f50"
    CornflowerBlue = "#6495ed"
    Cornsilk = "#fff8dc"
    Crimson = "#dc143c"
    Cyan = "#00ffff"
    DarkBlue = "#00008b"
    DarkCyan = "#008b8b"
    DarkGoldenRod = "#b8860b"
    DarkGray = "#a9a9a9"
    DarkGreen = "#006400"
    DarkGrey = "#a9a9a9"
    DarkKhaki = "#bdb76b"
    DarkMagenta = "#8b008b"
    DarkOliveGreen = "#556b2f"
    DarkOrange = "#ff8c00"
    DarkOrchid = "#9932cc"
    DarkRed = "#8b0000"
    DarkSalmon = "#e9967a"
    DarkSeaGreen = "#8fbc8f"
    DarkSlateBlue = "#483d8b"
    DarkSlateGray = "#2f4f4f"
    DarkSlateGrey = "#2f4f4f"
    DarkTurquoise = "#00ced1"
    DarkViolet = "#9400d3"
    DeepPink = "#ff1493"
    DeepSkyBlue = "#00bfff"
    DimGray = "#696969"
    DimGrey = "#696969"
    DodgerBlue = "#1e90ff"
    FireBrick = "#b22222"
    FloralWhite = "#fffaf0"
    ForestGreen = "#228b22"
    Fuchsia = "#ff00ff"
    Gainsboro = "#dcdcdc"
    GhostWhite = "#f8f8ff"
    Gold = "#ffd700"
    GoldenRod = "#daa520"
    Gray = "#808080"
    Green = "#008000"
    GreenYellow = "#adff2f"
    Grey = "#808080"
    HoneyDew = "#f0fff0"
    HotPink = "#ff69b4"
    IndianRed = "#cd5c5c"
    Indigo = "#4b0082"
    Ivory = "#fffff0"
    Khaki = "#f0e68c"
    Lavender = "#e6e6fa"
    LavenderBlush = "#fff0f5"
    LawnGreen = "#7cfc00"
    LemonChiffon = "#fffacd"
    LightBlue = "#add8e6"
    LightCoral = "#f08080"
    LightCyan = "#e0ffff"
    LightGoldenRodYellow = "#fafad2"
    LightGray = "#d3d3d3"
    LightGreen = "#90ee90"
    LightGrey = "#d3d3d3"
    LightPink = "#ffb6c1"
    LightSalmon = "#ffa07a"
    LightSeaGreen = "#20b2aa"
    LightSkyBlue = "#87cefa"
    LightSlateGray = "#778899"
    LightSlateGrey = "#778899"
    LightSteelBlue = "#b0c4de"
    LightYellow = "#ffffe0"
    Lime = "#00ff00"
    LimeGreen = "#32cd32"
    Linen = "#faf0e6"
    Magenta = "#ff00ff"
    Maroon = "#800000"
    MediumAquaMarine = "#66cdaa"
    MediumBlue = "#0000cd"
    MediumOrchid = "#ba55d3"
    MediumPurple = "#9370db"
    MediumSeaGreen = "#3cb371"
    MediumSlateBlue = "#7b68ee"
    MediumSpringGreen = "#00fa9a"
    MediumTurquoise = "#48d1cc"
    MediumVioletRed = "#c71585"
    MidnightBlue = "#191970"
    MintCream = "#f5fffa"
    MistyRose = "#ffe4e1"
    Moccasin = "#ffe4b5"
    NavajoWhite = "#ffdead"
    Navy = "#000080"
    OldLace = "#fdf5e6"
    Olive = "#808000"
    OliveDrab = "#6b8e23"
    Orange = "#ffa500"
    OrangeRed = "#ff4500"
    Orchid = "#da70d6"
    PaleGoldenRod = "#eee8aa"
    PaleGreen = "#98fb98"
    PaleTurquoise = "#afeeee"
    PaleVioletRed = "#db7093"
    PapayaWhip = "#ffefd5"
    PeachPuff = "#ffdab9"
    Peru = "#cd853f"
    Pink = "#ffc0cb"
    Plum = "#dda0dd"
    PowderBlue = "#b0e0e6"
    Purple = "#800080"
    Red = "#ff0000"
    RosyBrown = "#bc8f8f"
    RoyalBlue = "#4169e1"
    SaddleBrown = "#8b4513"
    Salmon = "#fa8072"
    SandyBrown = "#f4a460"
    SeaGreen = "#2e8b57"
    SeaShell = "#fff5ee"
    Sienna = "#a0522d"
    Silver = "#c0c0c0"
    SkyBlue = "#87ceeb"
    SlateBlue = "#6a5acd"
    SlateGray = "#708090"
    SlateGrey = "#708090"
    Snow = "#fffafa"
    SpringGreen = "#00ff7f"
    SteelBlue = "#4682b4"
    Tan = "#d2b48c"
    Teal = "#008080"
    Thistle = "#d8bfd8"
    Tomato = "#ff6347"
    Turquoise = "#40e0d0"
    Violet = "#ee82ee"
    Wheat = "#f5deb3"
    White = "#ffffff"
    WhiteSmoke = "#f5f5f5"
    Yellow = "#ffff00"
    YellowGreen = "#9acd32"

    def qcolor(self) -> QtGui.QColor:
        """The color as a `QColor`."""
        return QtGui.QColor(self.value)


class LogLevel(enum.IntEnum):
    """Loguru severity levels as integers, so a record's level can be compared against a threshold."""

    TRACE = 5
    DEBUG = 10
    INFO = 20
    SUCCESS = 25
    WARNING = 30
    ERROR = 40
    CRITICAL = 50


class IncompleteWindowMethod(DocumentedStrEnum):
    """
    What `sv_data.section.compute_rate_rolling` does with windows at the end of a section that hold fewer samples
    than the window length.
    """

    Drop = ("drop", "Leave the short windows out. The rate ends one window length before the section does.")
    Approximate = (
        "approximate",
        """
        Scale the peak count of a short window up to the full window length before converting it to beats per
        minute. The rate covers the whole section; the last values rest on fewer beats.
        """,
        "Scale the peak count of a short window up to the full window length.",
    )
    RepeatLast = ("repeat_last", "Give every short window the rate of the last complete window.")


class SectionChange(enum.Flag):
    """
    Which parts of a `Section` a `DataController` mutation touched.

    Carried by `DataController.sig_section_changed` so that subscribers (plot, tables, action states) refresh only
    what changed. `ALL` is what an activation sends: every view redraws from the newly active section.
    """

    SIGNAL = enum.auto()  # processed signal column (filter steps, standardization, reset)
    PEAKS = enum.auto()  # `is_peak` column
    RATE = enum.auto()  # `rate_data` frame
    LOCK = enum.auto()  # `is_locked`
    RESULT = enum.auto()  # `peak_data` / `rate_data` result frames (after locking)
    MARKERS = enum.auto()  # `is_marker` column
    # The marks of the double beat check (`constants.DOUBLE_BEAT_COLS`) when they change without the peaks changing:
    # the check got new settings or was switched on or off. A peak change moves the marks as well, so whoever shows
    # them also redraws on `PEAKS`.
    DOUBLE_BEATS = enum.auto()
    ALL = SIGNAL | PEAKS | RATE | LOCK | RESULT | MARKERS | DOUBLE_BEATS
