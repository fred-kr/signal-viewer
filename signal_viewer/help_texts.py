"""
User-facing help texts of the parameter dock and its configuration editor, and the code that puts them on the widgets.

Every input of `ParameterInputs` and of its `ConfigEditor` has one entry in `HELP_TEXTS`, keyed by the widget's
object name in `generated/param_inputs_new.ui` or `generated/config_editor.ui` (or the attribute name of an action
created in code). An entry has a short tooltip and a full What's This text. `apply_help_texts` puts both on the
widget, repeats them on the widget's label, appends the default value and range read from the spin box itself (so the
numbers cannot drift from the parameter specs in `sv_data.processing_config`), and shows the unit as the spin box
suffix.

The reference page `doc/reference/dock_parameters.html` describes the same inputs in the words of the What's This
texts. Its row anchors are the keys of `HELP_TEXTS` with `-` in place of `_`; the "Open the user guide" link that ends
every What's This text points there through the `help:` scheme, which `sv_help.HelpController` resolves to a page of
the bundled guide. `tests/test_help_texts.py` checks that every input has an entry and every entry names a real widget.
"""

from __future__ import annotations

import decimal
import inspect
from typing import TYPE_CHECKING

import attrs
from PySide6 import QtGui, QtWidgets
from pyside_widgets import DecimalSpinBox, EnumComboBox

if TYPE_CHECKING:
    from signal_viewer.sv_widgets.dock_param_inputs import ParameterInputs

HELP_URL_SCHEME = "help:"
"""Prefix of a link in a What's This text that opens a page of the bundled user guide (`sv_help.HelpController`)."""

PARAMETER_REFERENCE_PAGE = "reference/dock_parameters.html"
"""Help page that documents every input of the parameter dock, one anchored row per `HELP_TEXTS` key."""

_BOUND_PROPERTY = "helpTextWhatsThisBound"


def help_url(page: str, anchor: str = "") -> str:
    """A `help:` link to `page` (relative to `DOCDIR`), optionally scrolled to `anchor`."""
    return f"{HELP_URL_SCHEME}{page}#{anchor}" if anchor else f"{HELP_URL_SCHEME}{page}"


def enum_doc(member: object) -> str:
    """The member's own description (see `enum_defs.DocumentedStrEnum`), or an empty string."""
    return inspect.getdoc(member) or ""


def enum_tooltip(member: object) -> str:
    """
    The member's one-line summary (`DocumentedStrEnum.summary`) as a rich-text tooltip, so Qt wraps it, or an empty
    string. Pass as `doc_data` to combo boxes. The full description (`enum_doc`) goes into What's This.
    """
    summary = getattr(member, "summary", "") or enum_doc(member)
    return f"<p>{summary}</p>" if summary else ""


def anchor_for(widget_name: str) -> str:
    """Anchor of `widget_name`'s row on the parameter reference page."""
    return widget_name.replace("_", "-")


@attrs.frozen
class HelpText:
    """Help texts of one input. Plain text; `apply_help_texts` wraps it in the HTML Qt needs for word wrapping."""

    tooltip: str
    """One short sentence, at most 85 characters: what the input does. Shown on hover."""
    whats_this: str = ""
    """
    Full explanation for What's This mode: what the input does, how to choose a value, what it interacts with.
    Defaults to `tooltip`, for inputs the short sentence explains completely.
    """
    unit: str = ""
    """Unit shown as the spin box suffix and after the default/range numbers, e.g. "s", "Hz", "samples"."""
    minimum_means: str = ""
    """What the minimum value stands for when it is a sentinel rather than a real value."""
    label: str = ""
    """Object name of the input's label when `QFormLayout.labelForField` cannot find it (grid layouts)."""
    page: str = PARAMETER_REFERENCE_PAGE
    """Help page the What's This link opens."""


_RADIUS = (
    "Half-width of the search window in samples. A sample is a peak when it is the {extreme} value within this many "
    "samples on either side. Where several neighbouring samples share that value (a flat or clipped {top}), every "
    "one of them is returned; a Merge close peaks step below the detector turns them into one peak. When a file is "
    "loaded the default is set to half the sampling rate; values between a quarter and three times the sampling "
    "rate are worth trying, as is running the detection on the unprocessed signal."
)

_DIRECTION = (
    "Which way the peaks point. Up for maxima, the result of every detector except LocalMinima; Down for the "
    "valleys LocalMinima finds, which mirrors the step: {mirrored}. A new step starts with the direction of the "
    "detector; changing the detector later does not change the steps already in the list."
)

_REFERENCE_WINDOW = (
    "Time span around each peak from which the {reference} is taken, so the limit follows a signal that gets weaker "
    "or stronger over the recording. 0 uses all peaks of the section. Should be much longer than the longest pause "
    "between beats; otherwise the noise of a pause becomes its own reference. {used_by}"
)

HELP_TEXTS: dict[str, HelpText] = {
    # --- Dock ----------------------------------------------------------------------------------------------------
    "action_run": HelpText(
        "Process the active section with this configuration (Ctrl+Return). Discards its peaks.",
        whats_this="Apply the configuration as the dock shows it to the active section (Ctrl+Return): reset to the raw signal, "
        "run the filter steps and the standardization, detect peaks, compute the rate and, when the check is "
        "switched on, run the double beat check. Earlier processing and all peaks, including manual edits, are "
        "discarded first. Changes do not have to be saved before a run; a section processed with unsaved changes "
        "records the configuration as '(modified)'.",
    ),
    "action_update_rate": HelpText(
        "Recompute the rate of the active section. Peaks stay as they are.",
        whats_this="Recompute the rate of the active section with the rate settings on the Rate tab, saved or not. The "
        "processed signal, the peaks and the manual edits stay as they are.",
    ),
    "action_update_double_beats": HelpText(
        "Run the double beat check again on the current peaks.",
        whats_this="Rate the peaks of the active section again with the double beat check on the Double beats tab, saved or "
        "not, without detecting them again. Use it after changing a threshold of the check. With the check "
        "switched off the marks are removed. No peak is changed.",
    ),
    "action_clear_peaks": HelpText("Remove every peak of the active section. The processed signal is kept."),
    "action_reset_data": HelpText(
        "Restore the raw signal of the active section and remove all peaks.",
        whats_this="Restore the raw signal of the active section. Every processing step and every peak is removed.",
    ),
    "combo_configuration": HelpText(
        "The configuration shown below and applied by Run. * marks unsaved changes.",
        whats_this="The processing configuration shown below and applied by Run: filter steps, standardization, detection "
        "steps, double beat check and rate settings. Entries with a lock are built-in templates; the others are "
        "your own configurations. An entry ending in * has changes that are not saved; they are kept while you "
        "look at another configuration and are lost when the application closes.",
        label="label_configuration",
    ),
    "btn_save_configuration": HelpText(
        "Save the changes. A changed template is saved under a new name.",
        whats_this="Save the changes made below. Changes to one of your configurations are saved under its name. A changed "
        "template is saved as a new configuration under a name you are asked for; the template itself stays as it "
        "is. Enabled while there are unsaved changes. Run does not need a save.",
    ),
    "btn_manage_configurations": HelpText(
        "Save as, revert, duplicate, delete, import or export configurations.",
        whats_this="Save under a new name, revert, duplicate, delete, import or export configurations. Your configurations "
        "are stored on this computer and are available again the next time the application starts.",
    ),
    "action_save_configuration_as": HelpText(
        "Save what is shown below as a new configuration.",
        whats_this="Save what is shown below as a new configuration under a name you are asked for, and select it. The "
        "configuration you started from keeps its saved state.",
    ),
    "action_revert_configuration": HelpText(
        "Discard the unsaved changes of the selected configuration.",
        whats_this="Discard the unsaved changes and show the selected configuration as it was last saved. Does not touch the "
        "signal or the peaks of any section.",
    ),
    "action_duplicate_configuration": HelpText(
        "Copy the saved state of the selected configuration under a new name.",
        whats_this="Store a copy of the selected configuration, as it was last saved, under a new name. The way to start your "
        "own configuration from a template without changing anything yet.",
    ),
    "action_delete_configuration": HelpText(
        "Delete the selected configuration. Templates cannot be deleted.",
        whats_this="Delete the selected configuration from this computer. Templates cannot be deleted. Sections already "
        "processed with it are not affected.",
    ),
    "action_import_configuration": HelpText(
        "Add configurations from a JSON file or a project file.",
        whats_this="Add a configuration from a JSON file, or the configurations stored in a project file. The file is "
        "checked against this version of the application first; anything that does not fit is listed before the "
        "import.",
    ),
    "action_export_configuration": HelpText(
        "Write the selected configuration to a JSON file.",
        whats_this="Write the selected configuration, as it was last saved, to a JSON file that can be imported on another "
        "computer.",
    ),
    # --- Configuration editor: Info tab ----------------------------------------------------------------------------
    "config_name": HelpText(
        "Unique name shown in the configuration dropdown.",
        whats_this="Name shown in the configuration dropdown. Must be unique. Read-only for a built-in template: a changed "
        "template is saved under a new name that you are asked for.",
    ),
    "config_description": HelpText(
        "Free text shown in the tooltip of the configuration.",
        whats_this="Free text shown in the tooltip of the configuration, e.g. the species, sensor or recording setup the "
        "configuration was tuned for.",
    ),
    # --- Configuration editor: Steps tab, preprocessing ------------------------------------------------------------
    "sf_steps": HelpText(
        "Filter steps, applied from top to bottom. Select one to edit it.",
        whats_this="The filter steps of the configuration. They are applied from top to bottom, each to the outcome of the one "
        "before. Select a step to edit it in the Preprocessing parameters group below the list. An empty list means the signal "
        "is not filtered.",
    ),
    "sf_add_step": HelpText("Add a Butterworth filter step below the selected one."),
    "sf_remove_step": HelpText("Remove the selected filter step."),
    "sf_move_up": HelpText("Move the selected filter step up, so it is applied earlier."),
    "sf_move_down": HelpText("Move the selected filter step down, so it is applied later."),
    "sf_reset_step": HelpText(
        "Reset the selected filter step to the defaults of its method.",
        whats_this="Give the selected filter step the default values of its method. The other steps and the standardization "
        "stay as they are. Does not touch the signal or the peaks, and nothing is saved until Save.",
    ),
    "sf_method": HelpText(
        "Filter method of the selected step. Only the inputs it uses are shown.",
        whats_this="Filter method of the selected step. Each method uses a different subset of the filter parameters; only "
        "the inputs the method uses are shown.",
    ),
    "sf_lower_cutoff": HelpText(
        "Frequencies below this are removed. 0: no lower cutoff.",
        whats_this="Lower cutoff frequency. Frequencies below it are removed (the high-pass part of a band-pass). 0 means no "
        "lower cutoff. Used by the Butterworth, Bessel and FIR methods.",
        unit="Hz",
    ),
    "sf_upper_cutoff": HelpText(
        "Frequencies above this are removed. 0: no upper cutoff.",
        whats_this="Upper cutoff frequency. Frequencies above it are removed (the low-pass part of a band-pass). 0 means no "
        "upper cutoff. Used by the Butterworth, Bessel and FIR methods.",
        unit="Hz",
    ),
    "sf_order": HelpText(
        "Filter order (polynomial degree for Savitzky-Golay). 2 to 5 is typical.",
        whats_this="Filter order. Higher orders cut off more sharply but can ring near steep edges; 2 to 5 is typical. For "
        "Savitzky-Golay it is the degree of the fitted polynomial. Used by the Butterworth, Bessel and "
        "Savitzky-Golay methods.",
    ),
    "sf_window_size": HelpText(
        "Window length of the FIR and Savitzky-Golay methods.",
        whats_this="Window length for the FIR filter (number of taps) and for Savitzky-Golay smoothing. Longer windows smooth "
        "more. Used by the FIR and Savitzky-Golay methods.",
        unit="samples",
        minimum_means="The minimum value stands for the neurokit2 default (about 0.3 s of samples).",
    ),
    "sf_powerline": HelpText(
        "Mains frequency to remove: 50 Hz (Europe) or 60 Hz (North America).",
        whats_this="Mains frequency to remove: 50 Hz in Europe and most of the world, 60 Hz in North America. Used by the "
        "Powerline method only.",
        unit="Hz",
    ),
    "std_method": HelpText(
        "Rescale the filtered signal to zero centre and unit spread.",
        whats_this="Rescales the filtered signal to zero centre and unit spread, which makes the amplitude thresholds of the "
        "peak detectors comparable between recordings. Applied after the last filter step.",
    ),
    "std_rolling_window": HelpText(
        "Standardize within a moving window to remove slow drift. Z-score only.",
        whats_this="Compute the mean and standard deviation inside a moving window instead of over the whole section. Removes "
        "slow drift of baseline and amplitude. Z-score only.",
    ),
    "std_window_size": HelpText(
        "Length of the moving window. Should span several beats.",
        whats_this="Length of the moving window for rolling standardization. Should span several beats; a few seconds of "
        "samples is a good start.",
        unit="samples",
    ),
    # --- Configuration editor: Steps tab, peak detection -----------------------------------------------------------
    "peak_steps": HelpText(
        "Detector first, then refinements, applied from top to bottom. Select one to edit it.",
        whats_this="The detection steps of the configuration. The first step is the peak detector, which finds the candidate "
        "peaks in the processed signal. Every step below it is a refinement that works on the peaks the step above "
        "it left, from top to bottom. Select a step to edit it in the Peak detection parameters group below the list. Find "
        "Peaks in Selection (Ctrl+F) runs the same steps on the selected stretch of the signal only.",
    ),
    "peak_add_step": HelpText(
        "Add a refinement step below the selected one.",
        whats_this="Add an amplitude threshold below the selected step. Choose another refinement with Method in the Peak "
        "detection group.",
    ),
    "peak_remove_step": HelpText(
        "Remove the selected refinement step. The detector cannot be removed.",
        whats_this="Remove the selected refinement step. The detector, the first step, cannot be removed; choose another "
        "detector with Method instead.",
    ),
    "peak_move_up": HelpText(
        "Move the selected refinement step up. The detector stays first.",
        whats_this="Move the selected refinement step up, so it runs earlier. The detector stays first.",
    ),
    "peak_move_down": HelpText("Move the selected refinement step down, so it runs later."),
    "peak_reset_step": HelpText(
        "Reset the selected detection step to the defaults of its method.",
        whats_this="Give the selected detection step the default values of its method. For the local-extrema radius and the "
        "merge distance that is half the sampling rate once a file is loaded. The other steps stay as they are. "
        "Does not touch the signal or the peaks, and nothing is saved until Save.",
    ),
    "peak_method": HelpText(
        "Detector (first step) or refinement (other steps) of the selected step.",
        whats_this="Method of the selected detection step. For the first step: the detector that finds the peaks. For every "
        "other step: the refinement applied to the peaks of the step above. The tooltip of each entry describes the "
        "method; the inputs below change with the selection. Choosing another method resets the step to the defaults "
        "of that method.",
        label="detectionMethodLabel",
    ),
    "peak_ppg_elgendi_peakwindow": HelpText(
        "Moving average for systolic peaks. About the duration of one peak.",
        whats_this="Length of the moving average that smooths the squared signal to bring out systolic peaks. About the "
        "duration of one systolic peak.",
        unit="s",
    ),
    "peak_ppg_elgendi_beatwindow": HelpText(
        "Moving average for whole beats. About the duration of one heartbeat.",
        whats_this="Length of the moving average that follows whole beats. About the duration of one heartbeat; it forms the "
        "threshold the peak average has to exceed.",
        unit="s",
    ),
    "peak_ppg_elgendi_beatoffset": HelpText(
        "Raises the detection threshold. Larger values reject smaller peaks.",
        whats_this="Fraction of the mean of the squared signal that is added to the beat average to form the detection "
        "threshold. Larger values reject smaller peaks.",
    ),
    "peak_ppg_elgendi_mindelay": HelpText(
        "Minimum time between two peaks (0.3 s = 200 bpm).",
        whats_this="Minimum time between two peaks. Of two peaks closer than this, the later one is dropped. 0.3 s corresponds "
        "to 200 beats per minute.",
        unit="s",
    ),
    "peak_localmax_radius": HelpText(
        "A peak is the highest sample within this many samples on either side.",
        whats_this=_RADIUS.format(extreme="highest", top="top"),
        unit="samples",
    ),
    "peak_localmin_radius": HelpText(
        "A valley is the lowest sample within this many samples on either side.",
        whats_this=_RADIUS.format(extreme="lowest", top="bottom"),
        unit="samples",
    ),
    "peak_xqrs_direction": HelpText(
        "Where each XQRS location is moved: highest, lowest, largest absolute or best fit.",
        whats_this="Where each QRS location found by XQRS is moved within the search radius: to the highest sample, the lowest, "
        "the largest absolute value, or whichever of the first two fits the recording better.",
    ),
    "peak_xqrs_radius": HelpText(
        "Samples searched on either side of every XQRS location for the actual peak.",
        unit="samples",
    ),
    "peak_xqrs_min_dist": HelpText(
        "Minimum distance between peaks. The smaller of two closer peaks is dropped.",
        whats_this="Minimum distance between two peaks. Of two closer peaks the smaller one is dropped; afterwards peaks whose "
        "amplitude is far from that of their neighbours are removed as well.",
        unit="samples",
    ),
    "peak_ecg_nk_smoothwindow": HelpText(
        "Moving average that smooths the gradient of the signal.",
        whats_this="Length of the moving average that smooths the absolute gradient of the signal. The neurokit2 default is "
        "0.1 s.",
        unit="s",
    ),
    "peak_ecg_nk_avgwindow": HelpText(
        "Moving average that the detection threshold follows.",
        whats_this="Length of the moving average that tracks the local level of the smoothed gradient. The detection threshold "
        "follows it.",
        unit="s",
    ),
    "peak_ecg_nk_gradthreshweight": HelpText(
        "Gradient threshold factor. Larger values reject more candidates.",
        whats_this="Factor applied to the averaged gradient to form the QRS threshold. Larger values demand steeper QRS "
        "complexes and reject more candidates.",
    ),
    "peak_ecg_nk_minlenweight": HelpText(
        "Minimum QRS length as a fraction of the mean candidate length.",
        whats_this="QRS candidates shorter than this fraction of the mean candidate length are rejected.",
    ),
    "peak_ecg_nk_mindelay": HelpText(
        "Minimum time between two R-peaks (0.3 s = 200 bpm).",
        whats_this="Minimum time between two R-peaks. 0.3 s corresponds to 200 beats per minute.",
        unit="s",
    ),
    "peak_ecg_gamboa_tol": HelpText(
        "Threshold tolerance as a fraction of the amplitude range.",
        whats_this="Tolerance of the histogram-based amplitude threshold, as a fraction of the amplitude range. Gamboa (2008) "
        "uses 0.002.",
    ),
    "peak_ecg_emrich_window_seconds": HelpText(
        "Length of the segments turned into visibility graphs.",
        whats_this="Length of the segments the signal is cut into before each is turned into a visibility graph.",
        unit="s",
    ),
    "peak_ecg_emrich_window_overlap": HelpText(
        "Overlap of consecutive segments (0.5 = half a segment).",
        whats_this="Overlap of consecutive segments as a fraction of the segment length (0.5 = half a segment).",
    ),
    "peak_ecg_emrich_accelerated": HelpText(
        "Build the graph from local maxima only (FastNVG). Much faster.",
        whats_this="Build the visibility graph from the local maxima only instead of from every sample (FastNVG). Many times "
        "faster with the same peaks in practice.",
    ),
    "peak_ecg_promac_threshold": HelpText(
        "Fraction of the summed detector maximum a peak has to reach.",
        whats_this="Fraction of the maximum of the summed detector curves that a location has to reach to count as a peak.",
    ),
    "peak_ecg_promac_gaussian_sd": HelpText(
        "Width of the Gaussian placed on the peaks of each detector.",
        whats_this="Standard deviation of the Gaussian placed on every peak of every detector before the curves are summed. "
        "Wider Gaussians let detectors agree on peaks that lie a little apart.",
        unit="ms",
    ),
    # Refinement step: amplitude threshold
    "peak_threshold_direction": HelpText(
        "Up for peaks, Down for valleys (after LocalMinima).",
        whats_this=_DIRECTION.format(mirrored="a valley has to be deep enough instead of a peak high enough"),
    ),
    "peak_threshold_method": HelpText(
        "How a peak is judged too small. Each entry's tooltip describes the method.",
        whats_this="How the step decides that a peak is too small to count. The tooltip of each entry describes the method. "
        "Inputs the method does not use are disabled. Choosing a method sets Threshold Value to a starting point for that "
        "method, because the number means something else for each of them.",
    ),
    "peak_threshold_value": HelpText(
        "The N of the chosen method. Its unit follows the method.",
        whats_this="The N of the chosen method: a signal value for the fixed method, a percentage for the range, typical peak "
        "and median prominence methods, the number of robust standard deviations for the median + MAD method. The "
        "unit shown in the input follows the method. The threshold that results is written to the status log on "
        "every run, in signal units, so the methods can be compared.",
    ),
    "peak_threshold_fixed_minimum": HelpText(
        "Additional fixed limit a peak has to pass, in signal units. 0: off.",
        whats_this="A second, fixed limit on top of a relative method: a peak has to pass both. In signal units (direction "
        "Down: the valley must not lie above it); for the median prominence method a prominence. Keeps a relative "
        "threshold from sinking into the noise during a long pause. 0 switches it off. Not used by the fixed method.",
    ),
    "peak_threshold_reference_window": HelpText(
        "Time span around each peak the reference is taken from. 0: all peaks.",
        whats_this=_REFERENCE_WINDOW.format(
            reference="range, the typical peak or the median prominence",
            used_by="Used by the range, typical peak and median prominence methods.",
        ),
        unit="s",
    ),
    "peak_threshold_prominence_window": HelpText(
        "Search distance for the troughs that define prominence. About one beat.",
        whats_this="How far on either side of a peak the troughs that define its prominence are searched. Should reach the "
        "troughs next to a beat: about one beat interval. Used by the median prominence method only.",
        unit="s",
    ),
    # Refinement step: slope gate
    "peak_slope_direction": HelpText(
        "Up for peaks, Down for valleys (after LocalMinima).",
        whats_this=_DIRECTION.format(mirrored="the rise before a peak becomes the fall into a valley"),
    ),
    "peak_slope_max_rise_time": HelpText(
        "How far back before a peak the trough it rose from is searched.",
        whats_this="How far back before a peak the trough it rose from is searched: the lowest point within this time, but "
        "after the previous accepted peak. About the duration of the upstroke of the slowest beat; longer values "
        "let slow drifts count as a rise.",
        unit="s",
    ),
    "peak_slope_rise_method": HelpText(
        "How a rise is judged too small. Each entry's tooltip describes the method.",
        whats_this="How the step decides that the rise from the trough to a peak is too small to be a beat. The tooltip of each "
        "entry describes the method. Inputs the method does not use are disabled.",
    ),
    "peak_slope_rise_value": HelpText(
        "The N of the chosen rise method.",
        whats_this="The N of the chosen rise method: a rise in signal units for the fixed method, a percentage of a typical "
        "beat's rise for the typical rise method. The minimum rise that results is written to the status log on "
        "every run.",
    ),
    "peak_slope_rise_fixed": HelpText(
        "Fixed floor under the typical-rise limit, in signal units. 0: off.",
        whats_this="A fixed floor under the percentage of the typical rise method, in signal units: the minimum rise never "
        "falls below it. Keeps the limit from sinking into the noise of a pause when a reference window is used. "
        "0 switches it off.",
    ),
    "peak_slope_rise_window": HelpText(
        "Time span around each peak the typical rise is taken from. 0: all peaks.",
        whats_this=_REFERENCE_WINDOW.format(reference="typical rise", used_by="Used by the typical rise method only."),
        unit="s",
    ),
    "peak_slope_min_slope": HelpText(
        "Minimum steepness of the rise, in signal units per second. 0: off.",
        whats_this="Minimum steepness of the ascent in signal units per second, measured between 10 % and 90 % of the rise. "
        "Rejects peaks that are high enough but were reached slowly, such as a drifting baseline. 0 switches it "
        "off. Applies with every rise method.",
    ),
    "peak_slope_pair_distance": HelpText(
        "Peaks closer than this count as one beat; the lower one is dropped. 0: off.",
        whats_this="Switches on the pair rule for double beats. A peak closer than this to the previous one is taken for the "
        "second hump of the same beat: the lower of the two is dropped, unless both are about equally high (Pair "
        "ratio). Set it a little above the distance between the two humps and well below the shortest beat "
        "interval. 0 switches the rule off.",
        unit="s",
    ),
    "peak_slope_pair_ratio": HelpText(
        "Of two close peaks, one below this fraction of the other's height is dropped.",
        whats_this="How much lower one of two close peaks has to be for the pair rule to drop it. With 0.8 a peak below 80 % of "
        "its neighbour's height is dropped; two peaks within that margin are both kept, so a run of fast, evenly "
        "high beats is not halved. Heights are measured from the lowest point of the beat. Used only while Pair "
        "distance is above 0.",
    ),
    # Refinement step: merge close peaks
    "peak_merge_min_distance": HelpText(
        "Peaks closer than this are merged into one at their midpoint.",
        whats_this="Peaks closer together than this many samples are merged into one peak at their midpoint. After LocalMaxima "
        "or LocalMinima, use the search radius of the detector: every flat top then becomes one peak. When a file "
        "is loaded the default is set to half the sampling rate.",
        unit="samples",
    ),
    # --- Configuration editor: Double beats tab --------------------------------------------------------------------
    "db_enabled": HelpText(
        "Mark stretches where beats may be counted twice. No peak is changed.",
        whats_this="Rate the peaks of a section, window by window, for height steps, spacing patterns, irregular spacing and "
        "an elevated rate. Meant for signals with two humps per beat, where a detector can count a beat twice. "
        "Stretches are only marked, on the plots, in the result tables and in the export; no peak is changed. The "
        "marks follow the peaks: they are rated again after every detection and every peak edit.",
    ),
    "db_window_length": HelpText(
        "Length of the windows rated one by one. Each needs at least 6 peaks.",
        whats_this="Length of the windows the check rates one by one. A window needs at least 6 peaks to be rated, so "
        "shorter windows miss slow stretches; longer ones miss short episodes.",
        unit="s",
    ),
    "db_height_difference": HelpText(
        "Mark windows whose peak heights step by at least this much (orange).",
        whats_this="Height steps (orange strip): a window is marked when its peaks typically differ from the peak before by "
        "at least this much, as a percentage of the typical peak height in the window. Lower values mark more. "
        "The log names how large the measure is in the checked section.",
        unit="%",
        minimum_means="The minimum value stands for off.",
    ),
    "db_spacing_difference": HelpText(
        "Mark windows whose intervals alternate by at least this much (green).",
        whats_this="Spacing pattern (green strip): a window is marked when the time between peaks is not uniform but repeats "
        "in a pattern of two (short, long, short, long) or three, and one interval typically differs from the "
        "next by at least this much, as a percentage of the typical interval. Lower values mark more.",
        unit="%",
        minimum_means="The minimum value stands for off.",
    ),
    "db_irregularity": HelpText(
        "Mark windows whose intervals scatter by at least this much (pink).",
        whats_this="Irregular spacing (pink strip): a window is marked when its intervals jump around their local trend by at "
        "least this much (the range from the 10th to the 90th percentile, as a percentage of the typical "
        "interval) without following a pattern of two or three. A rate that rises or falls smoothly is not "
        "irregular. Lower values mark more. Meant for finding messy stretches to set a marker on.",
        unit="%",
        minimum_means="The minimum value stands for off.",
    ),
    "db_rate_factor": HelpText(
        "Mark windows with this many times the surrounding peak count (grey).",
        whats_this="Elevated rate (grey strip): a window is marked when it holds more than this many times the median peak "
        "count of the windows around it. Finds stretches where only some beats were counted twice, but marks a "
        "real, short acceleration as well.",
        minimum_means="The minimum value stands for off.",
    ),
    "db_neighbourhood": HelpText(
        "Span on either side that sets the surrounding peak count.",
        whats_this="How far to either side the windows reach whose median peak count a window is compared with for the "
        "elevated rate mark. Windows slower than 5 peaks per minute are left out of the median. The default is "
        "half an hour.",
        unit="s",
    ),
    "db_restore_defaults": HelpText(
        "Restore the default windows and thresholds of the check.",
        whats_this="Restore the default window lengths and thresholds of the double beat check. Whether the check is switched "
        "on stays. Does not touch the signal or the peaks, and nothing is saved until Save.",
    ),
    # --- Configuration editor: Rate tab ----------------------------------------------------------------------------
    "rate_method": HelpText(
        "Rate per rolling window, or per sample from the distance between peaks.",
        whats_this="How the rate is derived from the peaks: one value per window of the rolling-window inputs below, or one "
        "value per sample from the distance between neighbouring peaks.",
        label="label_rate_method",
    ),
    "rate_handle_incomplete": HelpText(
        "How to treat the shorter windows at the end of a section.",
        whats_this="What to do with the windows at the end of a section that are shorter than the window length: drop them, "
        "scale their peak count up to a full window, or repeat the rate of the last complete window. Rolling-window "
        "method only.",
        label="label_35",
    ),
    "rate_every": HelpText(
        "Time between the starts of consecutive rate windows.",
        whats_this="Time between the starts of consecutive rate windows. Sets how many rate values a section produces; the "
        "export table has one row per window.",
        unit="s",
    ),
    "rate_period": HelpText(
        "Length of each rate window. Longer windows give a smoother rate.",
        whats_this="Length of each rate window. The peaks inside it are counted and scaled to beats per minute. Longer windows "
        "give a smoother rate.",
        unit="s",
    ),
    "rate_restore_defaults": HelpText(
        "Restore the default rate settings.",
        whats_this="Restore the default rate settings: the method, the handling of incomplete windows and both window "
        "inputs. Does not touch the rate of any section, and nothing is saved until Save.",
    ),
}


def _format_value(spin: DecimalSpinBox, value: object) -> str:
    try:
        return spin.textFromValue(decimal.Decimal(str(value)))
    except decimal.InvalidOperation, TypeError, ValueError:
        return str(value)


def default_and_range(widget: QtWidgets.QWidget, text: HelpText) -> str:
    """
    The sentence describing the default value and range of `widget`, read from the widget itself.

    Spin boxes give "Default 0.5 Hz, range 0 to 100000 Hz."; check boxes "Default: on." or "Default: off."; other
    widgets an empty string. `text.minimum_means` is appended when set.
    """
    unit = f" {text.unit}" if text.unit else ""
    parts: list[str] = []
    if isinstance(widget, DecimalSpinBox):
        low = _format_value(widget, widget.minimum())
        high = _format_value(widget, widget.maximum())
        default = widget.property("defaultValue")
        if default is not None:
            parts.append(f"Default {_format_value(widget, default)}{unit}, range {low} to {high}{unit}.")
        else:
            parts.append(f"Range {low} to {high}{unit}.")
    elif isinstance(widget, QtWidgets.QCheckBox):
        default = widget.property("defaultValue")
        if default is not None:
            parts.append(f"Default: {'on' if default else 'off'}.")
    if text.minimum_means:
        parts.append(text.minimum_means)
    return " ".join(parts)


def tooltip_html(text: HelpText, trailer: str = "") -> str:
    """Rich-text tooltip. Qt wraps rich text at a readable width; plain text it shows on one line."""
    html = f"<p>{text.tooltip}</p>"
    if trailer:
        html += f"<p><i>{trailer}</i></p>"
    return html


def whats_this_html(text: HelpText, trailer: str, anchor: str, selected: str = "") -> str:
    """
    Rich-text What's This: the long explanation, the default/range line, the description of the `selected` dropdown
    entry and the link into the user guide.
    """
    html = f"<p>{text.whats_this or text.tooltip}</p>"
    if trailer:
        html += f"<p>{trailer}</p>"
    if selected:
        html += f"<p><b>Selected:</b> {selected}</p>"
    html += f'<p><a href="{help_url(text.page, anchor)}">Open the user guide</a></p>'
    return html


def find_help_target(inputs: ParameterInputs, name: str) -> object | None:
    """
    The widget, action or button `name` refers to, or `None`.

    Looked up on the editor form, the dock form, the editor and the dock, in that order: the forms hold the widgets by
    object name, the two classes hold the actions created in code.
    """
    for owner in (inputs.editor.ui, inputs.ui, inputs.editor, inputs):
        target = getattr(owner, name, None)
        if target is not None:
            return target
    return None


def _label_for(inputs: ParameterInputs, widget: QtWidgets.QWidget, label_name: str) -> QtWidgets.QLabel | None:
    if label_name:
        label = find_help_target(inputs, label_name)
        return label if isinstance(label, QtWidgets.QLabel) else None
    parent = widget.parentWidget()
    layout = parent.layout() if parent is not None else None
    if isinstance(layout, QtWidgets.QFormLayout):
        label = layout.labelForField(widget)
        if isinstance(label, QtWidgets.QLabel):
            return label
    return None


def _bind_enum_whats_this(combo: EnumComboBox, text: HelpText, trailer: str, anchor: str) -> None:
    """
    Adds the description of the selected member to the combo box What's This text and keeps it current.

    The tooltip stays short; the entries of the open dropdown carry the one-line summaries as their own tooltips.
    """

    def refresh(*_args: object) -> None:
        combo.setWhatsThis(whats_this_html(text, trailer, anchor, enum_doc(combo.get_current_enum())))

    refresh()
    if not combo.property(_BOUND_PROPERTY):
        combo.sig_current_enum_changed.connect(refresh)
        combo.setProperty(_BOUND_PROPERTY, True)


def apply_help_texts(inputs: ParameterInputs) -> None:
    """
    Sets tooltip, What's This and unit suffix on every input of `inputs` and its editor from `HELP_TEXTS`.

    Call after the spin box ranges and `defaultValue` properties are set, and again whenever a default changes
    (`ParameterInputs.set_default_search_radius` does, for the local-extrema radius and the merge distance).
    Idempotent.

    Raises
    ------
    AttributeError
        If a key of `HELP_TEXTS` names nothing `find_help_target` can find.
    TypeError
        If it names something that is neither a `QWidget` nor a `QAction`.
    """
    for name, text in HELP_TEXTS.items():
        target = find_help_target(inputs, name)
        if target is None:
            raise AttributeError(
                f"HELP_TEXTS names '{name}', which is not a widget or action of ParameterInputs or its editor"
            )
        anchor = anchor_for(name)

        if isinstance(target, QtGui.QAction):
            target.setToolTip(tooltip_html(text))
            target.setWhatsThis(whats_this_html(text, "", anchor))
            continue
        if not isinstance(target, QtWidgets.QWidget):
            raise TypeError(f"HELP_TEXTS names '{name}', which is neither a QWidget nor a QAction")

        widget = target
        if isinstance(widget, DecimalSpinBox) and text.unit:
            widget.setSuffix(f" {text.unit}")
        trailer = default_and_range(widget, text)
        tip = tooltip_html(text, trailer)
        whats = whats_this_html(text, trailer, anchor)
        widget.setToolTip(tip)
        widget.setWhatsThis(whats)
        if isinstance(widget, EnumComboBox):
            _bind_enum_whats_this(widget, text, trailer, anchor)

        label = _label_for(inputs, widget, text.label)
        if label is not None:
            label.setToolTip(tip)
            label.setWhatsThis(whats)
