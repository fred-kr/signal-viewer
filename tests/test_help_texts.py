"""
Tests for the help texts of the parameter dock, its configuration editor and the documented enums: every input has a
tooltip and a What's This text, every `HELP_TEXTS` entry names a real widget and has a row on the reference page, the default/range
trailer quotes the widget, and every `DocumentedStrEnum` member describes itself.
"""

from __future__ import annotations

import inspect

import pytest
from PySide6 import QtCore, QtGui, QtWidgets
from pyside_widgets import DecimalSpinBox, EnumComboBox

from signal_viewer import enum_defs
from signal_viewer.enum_defs import DocumentedStrEnum, PeakDetectionAlgorithm, PeakRefinementMethod
from signal_viewer.help_texts import HELP_TEXTS, PARAMETER_REFERENCE_PAGE, anchor_for, enum_doc, find_help_target
from signal_viewer.sv_site import DOCDIR
from signal_viewer.sv_widgets.dock_param_inputs import ParameterInputs

INPUT_TYPES = (DecimalSpinBox, EnumComboBox, QtWidgets.QCheckBox)


@pytest.fixture(scope="module")
def inputs(qapp: QtWidgets.QApplication) -> ParameterInputs:
    return ParameterInputs()


def input_widgets(inputs: ParameterInputs) -> list[QtWidgets.QWidget]:
    # The editor is a descendant of the dock widget, so its inputs are found as well.
    return [w for w in inputs.findChildren(QtWidgets.QWidget) if isinstance(w, INPUT_TYPES)]


def test_every_input_has_tooltip_and_whats_this(inputs: ParameterInputs) -> None:
    missing = [w.objectName() for w in input_widgets(inputs) if not (w.toolTip() and w.whatsThis())]
    assert not missing


def test_every_input_has_a_help_text(inputs: ParameterInputs) -> None:
    names = {w.objectName() for w in input_widgets(inputs)}
    assert names <= set(HELP_TEXTS), f"inputs without a HELP_TEXTS entry: {sorted(names - set(HELP_TEXTS))}"


def test_every_help_text_names_a_widget_or_action(inputs: ParameterInputs) -> None:
    unknown = [key for key in HELP_TEXTS if find_help_target(inputs, key) is None]
    assert not unknown


def test_every_tooltip_is_rich_text(inputs: ParameterInputs) -> None:
    # Qt shows a plain-text tooltip on one line, however long; only rich text is wrapped.
    tips: dict[str, str] = {}
    for widget in [inputs, *inputs.findChildren(QtWidgets.QWidget)]:
        tips[f"widget {widget.objectName()}"] = widget.toolTip()
        for action in widget.actions():
            tips[f"action {action.text()}"] = action.toolTip()
        if isinstance(widget, EnumComboBox):
            for row in range(widget.count()):
                tip = widget.itemData(row, QtCore.Qt.ItemDataRole.ToolTipRole) or ""
                tips[f"{widget.objectName()} item {widget.itemText(row)}"] = tip
    # A QAction without a tooltip reports its text; those are short and stay as they are.
    plain = [where for where, tip in tips.items() if len(tip) > 60 and not QtGui.Qt.mightBeRichText(tip)]
    assert not plain, f"plain-text tooltips: {plain}"


def test_tooltips_are_short() -> None:
    # The full explanation belongs in `whats_this`; a tooltip is read at a glance.
    long = {key: len(text.tooltip) for key, text in HELP_TEXTS.items() if len(text.tooltip) > 85}
    assert not long


def test_reference_page_has_a_row_for_every_help_text() -> None:
    html = (DOCDIR / PARAMETER_REFERENCE_PAGE).read_text(encoding="utf-8")
    missing = [key for key in HELP_TEXTS if f'name="{anchor_for(key)}"' not in html]
    assert not missing


def test_whats_this_links_into_the_user_guide(inputs: ParameterInputs) -> None:
    for widget in input_widgets(inputs):
        assert f'href="help:{PARAMETER_REFERENCE_PAGE}#{anchor_for(widget.objectName())}"' in widget.whatsThis()


def test_spin_box_tooltip_quotes_default_range_and_unit(inputs: ParameterInputs) -> None:
    spin = inputs.editor.ui.sf_lower_cutoff
    assert "Default 0.5 Hz" in spin.toolTip()
    assert "range 0.0 to 100000.0 Hz" in spin.toolTip()
    assert spin.suffix() == " Hz"
    assert spin.floatValue() == 0.5  # the suffix does not disturb the value


def test_sentinel_minimum_is_explained(inputs: ParameterInputs) -> None:
    assert "minimum value stands for" in inputs.editor.ui.sf_window_size.toolTip()


def test_label_shares_the_tooltip(inputs: ParameterInputs) -> None:
    spin = inputs.editor.ui.sf_lower_cutoff
    parent = spin.parentWidget()
    assert parent is not None
    layout = parent.layout()
    assert isinstance(layout, QtWidgets.QFormLayout)
    label = layout.labelForField(spin)
    assert label is not None
    assert label.toolTip() == spin.toolTip()
    # Explicit label name in `HelpText`; the dropdown itself appends the summary of the selected configuration.
    assert inputs.ui.combo_configuration.toolTip().startswith(inputs.ui.label_configuration.toolTip())
    assert inputs.ui.combo_configuration.toolTip() != inputs.ui.label_configuration.toolTip()
    rate_method = inputs.editor.ui.rate_method
    assert rate_method.toolTip().startswith(inputs.editor.ui.label_rate_method.toolTip())


def test_method_labels_carry_their_own_tooltip(inputs: ParameterInputs) -> None:
    # Both "Method" labels sit in form layouts; neither may pick up the text of the other combo box.
    ui = inputs.editor.ui
    assert ui.sf_method.toolTip().startswith(ui.label.toolTip())
    assert ui.std_method.toolTip().startswith(ui.label_2.toolTip())
    assert ui.label.toolTip() != ui.label_2.toolTip()


def test_combo_box_whats_this_follows_selection(inputs: ParameterInputs) -> None:
    combo = inputs.editor.ui.peak_method
    combo.set_current_enum(PeakDetectionAlgorithm.ECG_XQRS)
    assert enum_doc(PeakDetectionAlgorithm.ECG_XQRS) in combo.whatsThis()
    assert enum_doc(PeakDetectionAlgorithm.ECG_XQRS) not in combo.toolTip(), "the tooltip stays short"
    item_tip = combo.itemData(combo.currentIndex(), QtCore.Qt.ItemDataRole.ToolTipRole)
    assert item_tip == f"<p>{PeakDetectionAlgorithm.ECG_XQRS.summary}</p>", "the entry shows the summary"
    combo.set_current_enum(PeakDetectionAlgorithm.LocalMaxima)
    assert enum_doc(PeakDetectionAlgorithm.LocalMaxima) in combo.whatsThis()
    assert f'href="help:{PARAMETER_REFERENCE_PAGE}#peak-method"' in combo.whatsThis()


def test_step_method_whats_this_describes_the_selected_refinement(inputs: ParameterInputs) -> None:
    """The same dropdown offers detectors for the first step and refinements for the others."""
    editor = inputs.editor
    combo = editor.ui.peak_method
    editor.ui.peak_steps.setCurrentRow(0)

    editor.add_peak_step()
    assert enum_doc(PeakRefinementMethod.AmplitudeThreshold) in combo.whatsThis()
    combo.set_current_enum(PeakRefinementMethod.SlopeGate)
    assert enum_doc(PeakRefinementMethod.SlopeGate) in combo.whatsThis()

    editor.ui.peak_steps.setCurrentRow(0)
    assert enum_doc(PeakDetectionAlgorithm.LocalMaxima) in combo.whatsThis()
    assert enum_doc(PeakRefinementMethod.SlopeGate) not in combo.whatsThis()


def test_value_inputs_whose_unit_follows_the_method_have_no_fixed_unit() -> None:
    """The editor sets their suffix (%, x MAD, none); a unit in the help text would overwrite it."""
    assert HELP_TEXTS["peak_threshold_value"].unit == ""
    assert HELP_TEXTS["peak_slope_rise_value"].unit == ""


def test_refresh_is_idempotent(inputs: ParameterInputs) -> None:
    before = {w.objectName(): (w.toolTip(), w.whatsThis()) for w in input_widgets(inputs)}
    inputs.refresh_help_texts()
    after = {w.objectName(): (w.toolTip(), w.whatsThis()) for w in input_widgets(inputs)}
    assert before == after


def test_refresh_picks_up_a_changed_default(inputs: ParameterInputs) -> None:
    spin = inputs.editor.ui.peak_localmax_radius
    spin.setProperty("defaultValue", 250)
    inputs.refresh_help_texts()
    assert "Default 250 samples" in spin.toolTip()


def test_butterworth_zi_enables_cutoffs_and_order(inputs: ParameterInputs) -> None:
    ui = inputs.editor.ui
    ui.sf_method.set_current_enum(enum_defs.FilterMethod.ButterworthZI)
    assert ui.sf_lower_cutoff.isEnabled()
    assert ui.sf_order.isEnabled()
    assert not ui.sf_window_size.isEnabled()
    assert not ui.sf_powerline.isEnabled()


def documented_enums() -> list[type[DocumentedStrEnum]]:
    return [
        obj
        for obj in vars(enum_defs).values()
        if isinstance(obj, type) and issubclass(obj, DocumentedStrEnum) and obj is not DocumentedStrEnum
    ]


@pytest.mark.parametrize("enum_class", documented_enums(), ids=lambda cls: cls.__name__)
def test_documented_enum_members_describe_themselves(enum_class: type[DocumentedStrEnum]) -> None:
    class_doc = inspect.getdoc(enum_class)
    for member in enum_class:
        doc = enum_doc(member)
        assert doc, f"{enum_class.__name__}.{member.name} has no description"
        assert doc != class_doc, f"{enum_class.__name__}.{member.name} repeats the class docstring"
        assert "\n" not in doc, "member descriptions are single paragraphs"
        assert len(member.summary) <= 85, (
            f"{enum_class.__name__}.{member.name} needs a summary of at most 85 characters"
        )


@pytest.mark.parametrize(
    ("member", "label"),
    [
        (enum_defs.TimeAxisMode.TimeOfDay, "Time of day"),
        (enum_defs.TimeAxisMode.SectionElapsed, "Elapsed time since section start"),
        (enum_defs.GraphLowerPanel.PeakSpacing, "Peak spacing"),
        (enum_defs.GraphLowerPanel.Rate, "Rate (bpm)"),
        (enum_defs.StandardizationMethod.ZScoreRobust, "Z score robust"),
        (enum_defs.FilterMethod.FIR, "FIR"),
        (enum_defs.AppColorScheme.System, "System"),
    ],
)
def test_enum_labels_are_sentence_case(member: DocumentedStrEnum, label: str) -> None:
    assert member.label == label


def test_settings_combo_boxes_show_the_labels(qapp: QtWidgets.QApplication) -> None:
    from signal_viewer.sv_config import _enum_combo_box

    combo = _enum_combo_box(enum_defs.TimeAxisMode)
    assert [combo.itemText(i) for i in range(combo.count())] == [m.label for m in enum_defs.TimeAxisMode]
    assert "Time of day" in [combo.itemText(i) for i in range(combo.count())]


def test_documented_enum_values_still_round_trip() -> None:
    assert enum_defs.FilterMethod("butterworth_zi") is enum_defs.FilterMethod.ButterworthZI
    assert str(enum_defs.PeakDetectionAlgorithm.ECG_Emrich_2023) == "emrich2023"
    assert ".arrow" in enum_defs.InputFileFormat
