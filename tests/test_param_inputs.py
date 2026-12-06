"""
Tests for the parameter dock (`ParameterInputs`) and the configuration editor embedded in it (`ConfigEditor`): the
dropdown lists templates and user configurations, the editor shows and returns a configuration without changing it,
Run and the other commands apply what the editor shows without saving it, and Save follows the three rules (user
configuration overwritten, unchanged template untouched, changed template saved under a new name). Unsaved changes
are kept per configuration while another one is selected. Library actions (duplicate, delete, import, export) are
covered with the prompts answered by the test.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import attrs
import pytest
from PySide6 import QtCore, QtWidgets

from signal_viewer.enum_defs import (
    FilterMethod,
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    PeakDirection,
    PeakRefinementMethod,
    PeakThresholdMethod,
    RateComputationMethod,
    RiseThresholdMethod,
    StandardizationMethod,
    WFDBPeakDirection,
)
from signal_viewer.sv_config import Config
from signal_viewer.sv_data.config_store import ConfigStore
from signal_viewer.sv_data.processing_config import (
    DEFAULT_CONFIG_ID,
    PEAK_PARAMS,
    REFINEMENT_PARAMS,
    TEMPLATE_ECG_EMRICH,
    TEMPLATE_ECG_NEUROKIT,
    TEMPLATE_PPG_ELGENDI,
    TEMPLATES,
    Issue,
    ProcessingConfig,
    config_to_dict,
    default_peak_step,
)
from signal_viewer.sv_widgets.config_editor import ConfigEditor
from signal_viewer.sv_widgets.dock_param_inputs import ParameterInputs
from signal_viewer.type_defs import DoubleBeatSettings, PeakDetectionRequest, PeakStep, RateSettings


@pytest.fixture
def store(tmp_path: Path) -> ConfigStore:
    return ConfigStore(tmp_path / "configurations")


@pytest.fixture
def inputs(qapp: QtWidgets.QApplication, store: ConfigStore) -> Iterator[ParameterInputs]:
    Config.internal.last_configuration_id = DEFAULT_CONFIG_ID
    widget = ParameterInputs(store=store)
    yield widget
    widget.deleteLater()


@attrs.define
class Prompts:
    """Answers for the prompts of `ParameterInputs`, and a record of what was asked."""

    name: str | None = None
    confirm: bool = True
    accept_report: bool = True
    name_proposals: list[str] = attrs.field(factory=list)
    confirmations: list[str] = attrs.field(factory=list)
    messages: list[str] = attrs.field(factory=list)
    reports: list[tuple[str, tuple[Issue, ...], bool]] = attrs.field(factory=list)


@pytest.fixture
def prompts(inputs: ParameterInputs, monkeypatch: pytest.MonkeyPatch) -> Prompts:
    """Replaces every modal prompt of the dock; a test that triggers one without this fixture would block."""
    answers = Prompts()

    def ask_new_name(proposal: str) -> str | None:
        answers.name_proposals.append(proposal)
        return answers.name

    def confirm(title: str, text: str) -> bool:
        answers.confirmations.append(text)
        return answers.confirm

    def show_message(title: str, text: str) -> None:
        answers.messages.append(text)

    def show_report(title: str, text: str, issues: tuple[Issue, ...], *, ask: bool) -> bool:
        answers.reports.append((text, tuple(issues), ask))
        return answers.accept_report and ask

    monkeypatch.setattr(inputs, "_ask_new_name", ask_new_name)
    monkeypatch.setattr(inputs, "_confirm", confirm)
    monkeypatch.setattr(inputs, "_show_message", show_message)
    monkeypatch.setattr(inputs, "_show_report", show_report)
    return answers


def valleys_config() -> ProcessingConfig:
    """A user configuration whose detection has a detector and one refinement of every kind."""
    gate = default_peak_step(PeakRefinementMethod.SlopeGate, PeakDirection.Down)
    threshold = default_peak_step(PeakRefinementMethod.AmplitudeThreshold, PeakDirection.Down)
    return attrs.evolve(
        TEMPLATE_PPG_ELGENDI.derive("Valleys"),
        id="5c1d0f6b8a3e4f7c9b2a1d0e6f8c3b47",
        detection=PeakDetectionRequest.of(
            PeakStep(PeakDetectionAlgorithm.LocalMinima, {"search_radius": 60}),
            PeakStep(gate.method, {**(gate.params or {}), "max_rise_time": 1.5, "pair_distance": 0.4}),
            threshold,
            PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 60}),
        ),
    )


def step_lines(editor: ConfigEditor) -> list[str]:
    return [editor.ui.peak_steps.item(row).text() for row in range(editor.ui.peak_steps.count())]


def method_choices(editor: ConfigEditor) -> list[str]:
    combo = editor.ui.peak_method
    return [combo.itemText(index) for index in range(combo.count())]


def runs(inputs: ParameterInputs) -> list[ProcessingConfig]:
    received: list[ProcessingConfig] = []
    inputs.sig_run.connect(received.append)
    return received


def dropdown_names(inputs: ParameterInputs) -> list[str]:
    """The entries of the dropdown as shown: an entry with unsaved changes ends in " *"."""
    combo = inputs.ui.combo_configuration
    return [combo.itemText(row) for row in range(combo.count()) if combo.itemData(row) is not None]


def save_enabled(inputs: ParameterInputs) -> bool:
    return inputs.ui.btn_save_configuration.isEnabled()


def select(inputs: ParameterInputs, config: ProcessingConfig) -> None:
    assert inputs.select_configuration(config.id)


# --- The dropdown and the commands ------------------------------------------------------------------------------------


def test_dropdown_lists_templates_then_user_configurations(inputs: ParameterInputs, store: ConfigStore) -> None:
    assert dropdown_names(inputs) == [template.name for template in TEMPLATES]
    assert inputs.current_config() is TEMPLATE_PPG_ELGENDI
    assert not inputs.action_delete_configuration.isEnabled()

    saved = store.save(TEMPLATE_ECG_NEUROKIT.derive("Mine"))
    inputs._reload_configurations(select=saved.id)

    assert dropdown_names(inputs) == [*(template.name for template in TEMPLATES), "Mine"]
    assert inputs.current_config() == saved
    assert inputs.action_delete_configuration.isEnabled()
    assert "Powerline 50 Hz" in inputs.ui.combo_configuration.toolTip(), "the tooltip summarizes the selection"


def test_run_emits_the_selected_configuration(inputs: ParameterInputs) -> None:
    received = runs(inputs)
    select(inputs, TEMPLATE_ECG_EMRICH)

    inputs.action_run.trigger()

    assert received == [TEMPLATE_ECG_EMRICH]
    assert received[0] is TEMPLATE_ECG_EMRICH, "a template is run as is, not as a copy"


def test_update_rate_emits_the_rate_of_the_selected_configuration(inputs: ParameterInputs, store: ConfigStore) -> None:
    received: list[RateSettings] = []
    inputs.sig_update_rate.connect(received.append)
    rate = RateSettings(window_length=30, step=5, incomplete_windows=IncompleteWindowMethod.Approximate)
    saved = store.save(attrs.evolve(TEMPLATE_PPG_ELGENDI.derive("Short windows"), rate=rate))
    inputs._reload_configurations(select=saved.id)

    inputs.action_update_rate.trigger()

    assert received == [rate]


def test_find_peaks_in_selection_uses_the_selected_configuration(inputs: ParameterInputs) -> None:
    select(inputs, TEMPLATE_ECG_NEUROKIT)
    assert inputs.get_peak_detection_request() == TEMPLATE_ECG_NEUROKIT.detection


def test_the_selection_is_remembered(inputs: ParameterInputs, store: ConfigStore) -> None:
    select(inputs, TEMPLATE_ECG_NEUROKIT)
    assert Config.internal.last_configuration_id == TEMPLATE_ECG_NEUROKIT.id

    restarted = ParameterInputs(store=ConfigStore(store.directory))
    try:
        assert restarted.current_config() is TEMPLATE_ECG_NEUROKIT
    finally:
        restarted.deleteLater()


def test_a_remembered_configuration_that_is_gone_falls_back_to_the_first_template(
    qapp: QtWidgets.QApplication, store: ConfigStore
) -> None:
    Config.internal.last_configuration_id = "0123456789abcdef0123456789abcdef"

    widget = ParameterInputs(store=store)
    try:
        assert widget.current_config() is TEMPLATE_PPG_ELGENDI
    finally:
        widget.deleteLater()


# --- The editor shows and returns a configuration unchanged ----------------------------------------------------------


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.id)
def test_the_editor_returns_a_template_unchanged(inputs: ParameterInputs, template: ProcessingConfig) -> None:
    editor = inputs.editor

    editor.set_config(template)

    assert editor.get_config() == template
    assert not editor.is_modified()
    assert editor.ui.sf_steps.count() == len(template.filters)


def test_every_parameter_has_an_input(inputs: ParameterInputs) -> None:
    expected: set[tuple[object, str]] = set()
    for method, specs in (*PEAK_PARAMS.items(), *REFINEMENT_PARAMS.items()):
        expected |= {(method, spec.name) for spec in specs}
    assert set(inputs.editor._peak_inputs) == expected


@pytest.mark.parametrize("method", list(PeakDetectionAlgorithm), ids=lambda m: m.name)
def test_every_detection_method_round_trips_through_the_editor(
    inputs: ParameterInputs, method: PeakDetectionAlgorithm
) -> None:
    config = attrs.evolve(
        TEMPLATE_PPG_ELGENDI.derive("Any"),
        detection=PeakDetectionRequest.of(default_peak_step(method)),
        rate=RateSettings(method=RateComputationMethod.Instantaneous),
    )

    inputs.editor.set_config(config)

    assert inputs.editor.get_config() == config
    has_page = bool(PEAK_PARAMS[method])
    shows_placeholder = inputs.editor.ui.stacked_widget_peak.currentWidget() is inputs.editor.ui.page_peak_no_params
    assert shows_placeholder != has_page


def test_the_editor_shows_non_default_values(inputs: ParameterInputs) -> None:
    config = attrs.evolve(
        TEMPLATE_ECG_NEUROKIT.derive("XQRS, standardized"),
        description="Inverted lead",
        filters=(
            {"method": FilterMethod.FIR, "lowcut": 1.0, "highcut": 40.0, "window_size": "default"},
            {"method": FilterMethod.SavGol, "order": 2, "window_size": 31},
        ),
        standardization={"method": StandardizationMethod.ZScore, "robust": False, "window_size": 500},
        detection=PeakDetectionRequest.of(
            PeakStep(
                PeakDetectionAlgorithm.ECG_XQRS,
                {"search_radius": 45, "peak_dir": WFDBPeakDirection.Down, "min_peak_distance": 20},
            )
        ),
        rate=RateSettings(window_length=30, step=5, incomplete_windows=IncompleteWindowMethod.RepeatLast),
    )
    editor = inputs.editor
    ui = editor.ui

    editor.set_config(config)

    assert editor.get_config() == config
    assert ui.config_name.text() == "XQRS, standardized" and not ui.config_name.isReadOnly()
    assert ui.config_description.text() == "Inverted lead"
    assert ui.sf_steps.item(0).text() == "1. FIR band-pass 1 to 40 Hz, default window"
    assert ui.sf_steps.item(1).text() == "2. SavGol, order 2, window 31 samples"
    assert ui.std_rolling_window.isChecked() and ui.std_window_size.intValue() == 500
    assert ui.peak_steps.count() == 1 and ui.peak_steps.item(0).text() == "1. ECG_XQRS"
    assert ui.peak_xqrs_direction.get_current_enum() is WFDBPeakDirection.Down
    assert ui.rate_period.intValue() == 30 and ui.rate_every.intValue() == 5


def test_a_method_chosen_for_a_step_starts_with_its_defaults(inputs: ParameterInputs) -> None:
    """Values typed for one method, or left over from another configuration, do not come back with the method."""
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_PPG_ELGENDI)
    ui.peak_ppg_elgendi_mindelay.setValue(0.9)
    assert dict(editor.get_peak_steps()[0].params or {})["mindelay"] == 0.9

    editor.set_config(TEMPLATE_ECG_EMRICH)
    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.PPG_Elgendi)

    assert ui.peak_ppg_elgendi_mindelay.floatValue() == 0.3
    assert editor.get_peak_detection_request() == TEMPLATE_PPG_ELGENDI.detection

    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.ECG_Hamilton_2002)
    assert editor.get_peak_steps() == (PeakStep(PeakDetectionAlgorithm.ECG_Hamilton_2002, None),)
    assert ui.stacked_widget_peak.currentWidget() is ui.page_peak_no_params


def test_a_template_is_shown_with_a_read_only_name(inputs: ParameterInputs, store: ConfigStore) -> None:
    ui = inputs.editor.ui

    assert inputs.editor.base_config is TEMPLATE_PPG_ELGENDI, "the editor shows the selected configuration"
    assert ui.config_name.isReadOnly() and ui.config_description.isReadOnly()
    assert not ui.config_template_note.isHidden()

    inputs._reload_configurations(select=store.duplicate(TEMPLATE_PPG_ELGENDI.id).id)

    assert inputs.editor.base_config == inputs.current_config()
    assert ui.config_name.text() == "PPG Elgendi (copy)" and not ui.config_name.isReadOnly()
    assert ui.config_template_note.isHidden()


def test_the_editor_is_part_of_the_dock(inputs: ParameterInputs) -> None:
    ui = inputs.editor.ui
    tabs = ui.tab_widget_params

    assert inputs.isAncestorOf(inputs.editor) and not inputs.editor.isWindow()
    assert [tabs.tabText(index) for index in range(tabs.count())] == ["Steps", "Double beats", "Rate", "Info"]
    assert tabs.currentWidget() is ui.tab_steps
    assert ui.tab_steps.isAncestorOf(ui.sf_steps) and ui.tab_steps.isAncestorOf(ui.peak_steps), "both lists at once"
    assert ui.tab_steps.isAncestorOf(ui.sf_lower_cutoff) and ui.tab_steps.isAncestorOf(ui.peak_ppg_elgendi_mindelay)

    inputs.setEnabled(False)
    assert not inputs.editor.isEnabled()
    inputs.setEnabled(True)
    assert inputs.editor.isEnabled()


def test_the_editor_reports_edits_but_not_being_filled(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    edits: list[int] = []
    editor.sig_edited.connect(lambda: edits.append(1))

    editor.set_config(TEMPLATE_ECG_NEUROKIT)
    editor.load_draft(TEMPLATE_PPG_ELGENDI, attrs.evolve(TEMPLATE_PPG_ELGENDI, rate=RateSettings(window_length=30)))
    assert edits == [], "showing a configuration is not an edit"
    assert editor.is_modified() and editor.base_config is TEMPLATE_PPG_ELGENDI, "a draft is shown as unsaved changes"
    assert ui.rate_period.intValue() == 30

    changes = {
        "a filter parameter": lambda: ui.sf_lower_cutoff.setValue(1.0),
        "a new filter step": editor.add_step,
        "the standardization": lambda: ui.std_method.set_current_enum(StandardizationMethod.ZScore),
        "a detection parameter": lambda: ui.peak_ppg_elgendi_mindelay.setValue(0.5),
        "a new detection step": editor.add_peak_step,
        "a reset detection step": editor.reset_peak_step,
        "the double beat check": lambda: ui.db_enabled.setChecked(True),
        "a rate setting": lambda: ui.rate_every.setValue(25),
        "the description": lambda: ui.config_description.setText("Resting fish"),
    }
    for what, change in changes.items():
        edits.clear()
        change()
        assert edits, what


# --- Running and saving what the editor shows -------------------------------------------------------------------------


def test_nothing_to_save_on_an_unchanged_configuration(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts
) -> None:
    assert not save_enabled(inputs) and not inputs.action_revert_configuration.isEnabled()

    assert inputs.save_configuration() is TEMPLATE_PPG_ELGENDI

    assert store.user_configs == [] and prompts.name_proposals == []
    assert dropdown_names(inputs) == [template.name for template in TEMPLATES]


def test_run_applies_unsaved_changes_without_saving(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts
) -> None:
    received = runs(inputs)
    ui = inputs.editor.ui
    ui.peak_ppg_elgendi_mindelay.setValue(0.5)

    assert save_enabled(inputs) and inputs.has_unsaved_changes()
    assert inputs.ui.combo_configuration.currentText() == "PPG Elgendi *"
    assert "Unsaved changes." in inputs.ui.combo_configuration.toolTip()

    inputs.action_run.trigger()

    [applied] = received
    assert applied.name == "PPG Elgendi (modified)", "the section records that this is not the template"
    assert not applied.is_template and applied.based_on == TEMPLATE_PPG_ELGENDI.id
    assert applied.description == ""
    params = applied.detection.detector.params
    assert params is not None and params["mindelay"] == 0.5
    assert applied.filters == TEMPLATE_PPG_ELGENDI.filters
    assert store.user_configs == [] and prompts.name_proposals == [], "Run neither saves nor asks"
    assert inputs.current_config() is TEMPLATE_PPG_ELGENDI
    assert ui.peak_ppg_elgendi_mindelay.floatValue() == 0.5 and save_enabled(inputs), "the edits stay for the next try"


def test_the_other_commands_use_unsaved_changes_too(inputs: ParameterInputs) -> None:
    rates: list[RateSettings] = []
    checks: list[DoubleBeatSettings | None] = []
    inputs.sig_update_rate.connect(rates.append)
    inputs.sig_update_double_beats.connect(checks.append)
    ui = inputs.editor.ui
    ui.rate_period.setValue(30)
    ui.db_enabled.setChecked(True)
    ui.peak_ppg_elgendi_mindelay.setValue(0.5)

    inputs.action_update_rate.trigger()
    inputs.action_update_double_beats.trigger()

    assert rates == [RateSettings(window_length=30)]
    assert checks == [inputs.editor.get_double_beat_settings()] and checks[0] is not None
    params = inputs.get_peak_detection_request().detector.params
    assert params is not None and params["mindelay"] == 0.5, "Find peaks in selection runs the steps shown"


def test_a_changed_name_alone_does_not_make_a_modified_run(inputs: ParameterInputs, store: ConfigStore) -> None:
    received = runs(inputs)
    mine = store.duplicate(TEMPLATE_PPG_ELGENDI.id, "Mine")
    inputs._reload_configurations(select=mine.id)
    inputs.editor.ui.config_name.setText("Mine, renamed")

    inputs.action_run.trigger()

    assert save_enabled(inputs), "the new name is an unsaved change"
    assert received == [mine], "but the steps and settings are those of the stored configuration"


def test_run_has_a_shortcut_and_does_nothing_while_the_dock_is_disabled(inputs: ParameterInputs) -> None:
    received = runs(inputs)
    assert inputs.action_run.shortcut().toString() == "Ctrl+Return"

    inputs.setEnabled(False)
    inputs.action_run.trigger()
    assert received == []

    inputs.setEnabled(True)
    inputs.action_run.trigger()
    assert received == [TEMPLATE_PPG_ELGENDI]


def test_a_changed_template_is_saved_under_a_new_name(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts
) -> None:
    received = runs(inputs)
    prompts.name = "ECG NeuroKit, 60 Hz mains"
    select(inputs, TEMPLATE_ECG_NEUROKIT)
    ui = inputs.editor.ui
    ui.sf_steps.setCurrentRow(1)
    ui.sf_powerline.setValue(60)

    inputs.ui.btn_save_configuration.click()

    assert prompts.name_proposals == ["ECG NeuroKit (custom)"]
    saved = inputs.current_config()
    assert received == [], "saving does not run"
    assert saved.name == "ECG NeuroKit, 60 Hz mains"
    assert saved.based_on == TEMPLATE_ECG_NEUROKIT.id
    assert not saved.is_template
    assert saved.description == ""
    assert saved.filters[1] == {"method": FilterMethod.Powerline, "powerline": 60.0}
    assert saved.detection == TEMPLATE_ECG_NEUROKIT.detection
    assert store.get(TEMPLATE_ECG_NEUROKIT.id) is TEMPLATE_ECG_NEUROKIT, "the template itself never changes"
    assert ConfigStore(store.directory).user_configs == [saved], "it is on disk for the next start"
    assert dropdown_names(inputs) == [*(template.name for template in TEMPLATES), saved.name], "nothing left unsaved"

    # The editor now shows the new configuration: its name can be edited, and another Save writes in place.
    assert inputs.editor.base_config == saved and not save_enabled(inputs)
    assert not ui.config_name.isReadOnly()
    assert ui.sf_steps.currentRow() == 1, "the selected step stays selected"
    ui.sf_powerline.setValue(55)
    inputs.ui.btn_save_configuration.click()
    assert len(store.user_configs) == 1
    assert store.user_configs[0].id == saved.id
    assert store.user_configs[0].filters[1]["powerline"] == 55.0
    assert prompts.name_proposals == ["ECG NeuroKit (custom)"], "no second name prompt"

    inputs.action_run.trigger()
    assert received == [store.user_configs[0]], "a saved configuration is run under its own name"


def test_cancelling_the_name_prompt_keeps_the_edits(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts
) -> None:
    prompts.name = None
    inputs.editor.ui.peak_ppg_elgendi_mindelay.setValue(0.5)

    assert inputs.save_configuration() is None

    assert inputs.editor.ui.peak_ppg_elgendi_mindelay.floatValue() == 0.5, "the edits are still there"
    assert store.user_configs == [] and save_enabled(inputs)
    assert inputs.current_config() is TEMPLATE_PPG_ELGENDI


def test_a_user_configuration_is_saved_in_place(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    original = store.duplicate(TEMPLATE_PPG_ELGENDI.id, "Mine")
    inputs._reload_configurations(select=original.id)
    ui = inputs.editor.ui
    ui.config_name.setText("Mine, slower")
    ui.config_description.setText("Resting fish")
    ui.peak_ppg_elgendi_mindelay.setValue(0.5)
    ui.rate_period.setValue(30)

    inputs.ui.btn_save_configuration.click()

    assert prompts.name_proposals == []
    saved = inputs.current_config()
    assert saved.id == original.id
    assert (saved.name, saved.description) == ("Mine, slower", "Resting fish")
    params = saved.detection.detector.params
    assert params is not None and params["mindelay"] == 0.5
    assert saved.rate.window_length == 30
    assert ConfigStore(store.directory).user_configs == [saved]
    assert dropdown_names(inputs)[-1] == "Mine, slower"
    assert not save_enabled(inputs)


def test_a_taken_or_empty_name_is_refused(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    store.duplicate(TEMPLATE_PPG_ELGENDI.id, "Taken")
    mine = store.duplicate(TEMPLATE_PPG_ELGENDI.id, "Mine")
    inputs._reload_configurations(select=mine.id)

    inputs.editor.ui.config_name.setText("taken")
    assert inputs.save_configuration() is None
    inputs.editor.ui.config_name.setText("   ")
    assert inputs.save_configuration() is None

    assert len(prompts.messages) == 2
    assert "already named 'taken'" in prompts.messages[0]
    assert "needs a name" in prompts.messages[1]
    assert store.get(mine.id) == mine
    assert save_enabled(inputs), "the edits stay in the editor"


def test_save_as_stores_a_new_configuration_and_leaves_the_original(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts
) -> None:
    mine = store.duplicate(TEMPLATE_PPG_ELGENDI.id, "Mine")
    inputs._reload_configurations(select=mine.id)
    inputs.editor.ui.config_description.setText("Resting fish")
    inputs.editor.ui.peak_ppg_elgendi_mindelay.setValue(0.5)
    prompts.name = "Mine, slower"

    inputs.action_save_configuration_as.trigger()

    assert prompts.name_proposals == ["Mine (copy)"]
    saved = inputs.current_config()
    assert saved.name == "Mine, slower" and saved.id != mine.id
    assert saved.description == "Resting fish" and saved.based_on == TEMPLATE_PPG_ELGENDI.id
    params = saved.detection.detector.params
    assert params is not None and params["mindelay"] == 0.5
    assert store.get(mine.id) == mine, "the configuration it started from keeps its stored state"
    assert dropdown_names(inputs)[-2:] == ["Mine", "Mine, slower"], "and no unsaved changes"
    assert not save_enabled(inputs)


def test_revert_discards_the_edits(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    mine = store.duplicate(TEMPLATE_ECG_NEUROKIT.id, "Mine")
    inputs._reload_configurations(select=mine.id)
    ui = inputs.editor.ui
    inputs.editor.remove_step()
    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.ECG_XQRS)
    ui.rate_every.setValue(25)
    assert inputs.action_revert_configuration.isEnabled() and dropdown_names(inputs)[-1] == "Mine *"

    inputs.action_revert_configuration.trigger()

    assert store.get(mine.id) == mine
    assert inputs.editor.get_config() == mine and not inputs.has_unsaved_changes()
    assert ui.sf_steps.count() == 2
    assert ui.peak_method.get_current_enum() is PeakDetectionAlgorithm.ECG_NeuroKit
    assert not save_enabled(inputs) and not inputs.action_revert_configuration.isEnabled()
    assert dropdown_names(inputs)[-1] == "Mine"


def test_unsaved_changes_survive_choosing_another_configuration(inputs: ParameterInputs) -> None:
    received = runs(inputs)
    ui = inputs.editor.ui
    ui.peak_ppg_elgendi_mindelay.setValue(0.5)

    select(inputs, TEMPLATE_ECG_EMRICH)

    assert inputs.editor.base_config is TEMPLATE_ECG_EMRICH and not save_enabled(inputs)
    assert dropdown_names(inputs) == ["PPG Elgendi *", "ECG NeuroKit", "ECG Emrich"]
    inputs.action_run.trigger()
    assert received == [TEMPLATE_ECG_EMRICH], "the changes to another configuration are not applied"

    select(inputs, TEMPLATE_PPG_ELGENDI)

    assert inputs.editor.base_config is TEMPLATE_PPG_ELGENDI
    assert ui.peak_ppg_elgendi_mindelay.floatValue() == 0.5 and save_enabled(inputs), "they are back"
    assert dropdown_names(inputs) == ["PPG Elgendi *", "ECG NeuroKit", "ECG Emrich"]

    inputs.action_revert_configuration.trigger()
    assert inputs.editor.get_config() == TEMPLATE_PPG_ELGENDI, "Revert goes back to the stored state"
    assert dropdown_names(inputs) == [template.name for template in TEMPLATES]


# --- Editing the parts of a configuration -----------------------------------------------------------------------------


def test_filter_steps_can_be_added_moved_and_removed(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_PPG_ELGENDI)
    band_pass = TEMPLATE_PPG_ELGENDI.filters[0]
    assert not ui.sf_move_up.isEnabled() and not ui.sf_move_down.isEnabled()

    ui.sf_add_step.click()
    assert ui.sf_steps.currentRow() == 1, "the new step is selected"
    ui.sf_method.set_current_enum(FilterMethod.Powerline)
    ui.sf_powerline.setValue(60)
    notch = {"method": FilterMethod.Powerline, "powerline": 60.0}
    assert editor.get_filter_steps() == (band_pass, notch)
    assert ui.sf_steps.item(1).text() == "2. Powerline 60 Hz"

    ui.sf_move_up.click()
    assert editor.get_filter_steps() == (notch, band_pass)
    assert ui.sf_steps.currentRow() == 0
    assert ui.sf_powerline.floatValue() == 60.0, "the inputs follow the moved step"

    ui.sf_steps.setCurrentRow(1)
    assert ui.sf_method.get_current_enum() is FilterMethod.Butterworth
    assert (ui.sf_lower_cutoff.floatValue(), ui.sf_upper_cutoff.floatValue()) == (0.5, 8.0)

    ui.sf_remove_step.click()
    ui.sf_remove_step.click()
    assert editor.get_filter_steps() == ()
    assert not ui.sf_groupBox.isEnabled(), "nothing to edit without a step"
    assert not ui.sf_remove_step.isEnabled()
    assert editor.get_config().filters == ()


# --- Detection steps -------------------------------------------------------------------------------------------------


def test_detection_steps_are_listed_and_returned_unchanged(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    config = valleys_config()

    editor.set_config(config)

    assert editor.get_config() == config
    assert not editor.is_modified()
    assert step_lines(editor) == [
        "1. LocalMinima, radius 60 samples",
        "2. Slope gate: rise of 40 % of typical within 1.5 s, pairs within 0.4 s, valleys",
        "3. Amplitude threshold: 35 % of typical peak, valleys",
        "4. Merge peaks closer than 60 samples",
    ]
    assert ui.peak_steps.currentRow() == 0
    assert ui.stacked_widget_peak.currentWidget() is ui.page_peak_localmin


def test_selecting_a_step_shows_its_method_and_parameters(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(valleys_config())

    assert ui.peak_method.get_current_enum() == PeakDetectionAlgorithm.LocalMinima
    assert method_choices(editor) == [method.name for method in PeakDetectionAlgorithm]
    assert ui.peak_localmin_radius.intValue() == 60

    ui.peak_steps.setCurrentRow(1)
    assert ui.peak_method.get_current_enum() == PeakRefinementMethod.SlopeGate
    assert method_choices(editor) == [method.name for method in PeakRefinementMethod], "refinements only"
    assert ui.stacked_widget_peak.currentWidget() is ui.page_peak_slope
    assert ui.peak_slope_direction.get_current_enum() == PeakDirection.Down
    assert ui.peak_slope_max_rise_time.floatValue() == 1.5
    assert ui.peak_slope_pair_distance.floatValue() == 0.4

    ui.peak_steps.setCurrentRow(2)
    assert ui.stacked_widget_peak.currentWidget() is ui.page_peak_threshold
    assert ui.peak_threshold_method.get_current_enum() == PeakThresholdMethod.PercentOfTypicalPeak
    assert ui.peak_threshold_value.floatValue() == 35.0

    ui.peak_steps.setCurrentRow(3)
    assert ui.stacked_widget_peak.currentWidget() is ui.page_peak_merge
    assert ui.peak_merge_min_distance.intValue() == 60

    assert not editor.is_modified(), "looking at the steps changes nothing"


def test_the_detector_stays_first(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(valleys_config())

    def enabled() -> tuple[bool, bool, bool]:
        return ui.peak_remove_step.isEnabled(), ui.peak_move_up.isEnabled(), ui.peak_move_down.isEnabled()

    assert enabled() == (False, False, False), "the detector cannot be removed or moved"
    editor.remove_peak_step()
    editor.move_peak_step(1)
    assert editor.get_peak_steps() == valleys_config().detection.steps

    ui.peak_steps.setCurrentRow(1)
    assert enabled() == (True, False, True), "nothing moves above the detector"
    editor.move_peak_step(-1)
    assert editor.get_peak_steps() == valleys_config().detection.steps

    ui.peak_steps.setCurrentRow(2)
    assert enabled() == (True, True, True)
    ui.peak_steps.setCurrentRow(3)
    assert enabled() == (True, True, False)


def test_detection_steps_can_be_added_moved_and_removed(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(valleys_config())
    detector, gate, threshold, merge = valleys_config().detection.steps

    ui.peak_steps.setCurrentRow(3)
    ui.peak_move_up.click()
    assert editor.get_peak_steps() == (detector, gate, merge, threshold)
    assert ui.peak_steps.currentRow() == 2, "the selection follows the moved step"
    assert ui.peak_merge_min_distance.intValue() == 60

    ui.peak_move_down.click()
    assert editor.get_peak_steps() == (detector, gate, threshold, merge)

    ui.peak_steps.setCurrentRow(1)
    ui.peak_remove_step.click()
    assert editor.get_peak_steps() == (detector, threshold, merge)
    assert ui.peak_steps.currentRow() == 1 and ui.stacked_widget_peak.currentWidget() is ui.page_peak_threshold

    ui.peak_steps.setCurrentRow(0)
    ui.peak_add_step.click()
    added = default_peak_step(PeakRefinementMethod.AmplitudeThreshold, PeakDirection.Down)
    assert editor.get_peak_steps() == (detector, added, threshold, merge), "added below the selected step"
    assert ui.peak_steps.currentRow() == 1, "the new step is selected"
    assert step_lines(editor)[1] == "2. Amplitude threshold: 35 % of typical peak, valleys"

    ui.peak_remove_step.click()
    ui.peak_remove_step.click()
    ui.peak_remove_step.click()
    assert editor.get_peak_steps() == (detector,)
    assert not ui.peak_remove_step.isEnabled()
    assert editor.is_modified()


def test_a_new_step_takes_the_direction_of_the_detector(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui

    editor.set_config(TEMPLATE_PPG_ELGENDI)
    ui.peak_add_step.click()
    assert ui.peak_threshold_direction.get_current_enum() == PeakDirection.Up
    ui.peak_method.set_current_enum(PeakRefinementMethod.SlopeGate)
    assert ui.peak_slope_direction.get_current_enum() == PeakDirection.Up

    editor.set_config(valleys_config())
    ui.peak_steps.setCurrentRow(3)
    ui.peak_add_step.click()
    ui.peak_method.set_current_enum(PeakRefinementMethod.SlopeGate)
    step = editor.get_peak_steps()[4]
    assert step == default_peak_step(PeakRefinementMethod.SlopeGate, PeakDirection.Down)

    # The steps already in the list keep their direction when the detector changes.
    ui.peak_steps.setCurrentRow(0)
    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.LocalMaxima)
    assert [s.params["direction"] for s in editor.get_peak_steps() if s.params and "direction" in s.params] == [
        PeakDirection.Down
    ] * 3


def test_editing_a_step_updates_its_line_and_the_configuration(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(valleys_config())

    ui.peak_localmin_radius.setValue(45)
    assert step_lines(editor)[0] == "1. LocalMinima, radius 45 samples"

    ui.peak_steps.setCurrentRow(3)
    ui.peak_merge_min_distance.setValue(45)
    assert step_lines(editor)[3] == "4. Merge peaks closer than 45 samples"

    ui.peak_steps.setCurrentRow(1)
    ui.peak_slope_direction.set_current_enum(PeakDirection.Up)
    ui.peak_slope_min_slope.setValue(2.5)
    assert step_lines(editor)[1] == (
        "2. Slope gate: rise of 40 % of typical within 1.5 s, slope 2.5/s, pairs within 0.4 s"
    )

    steps = editor.get_config().detection.steps
    assert steps[0].params == {"search_radius": 45}
    assert steps[1].params is not None
    assert (steps[1].params["direction"], steps[1].params["min_slope"]) == (PeakDirection.Up, 2.5)
    assert steps[2] == valleys_config().detection.steps[2], "the step that was not edited is as it was"
    assert steps[3].params == {"min_distance": 45}
    assert editor.is_modified()


def test_changing_the_method_of_a_refinement_starts_it_over(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(valleys_config())
    ui.peak_steps.setCurrentRow(1)

    ui.peak_method.set_current_enum(PeakRefinementMethod.MergeClosePeaks)

    assert editor.get_peak_steps()[1] == PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 111})
    assert ui.stacked_widget_peak.currentWidget() is ui.page_peak_merge
    assert len(editor.get_peak_steps()) == 4, "only the selected step changes"

    ui.peak_method.set_current_enum(PeakRefinementMethod.SlopeGate)
    assert editor.get_peak_steps()[1] == default_peak_step(PeakRefinementMethod.SlopeGate, PeakDirection.Down)
    assert ui.peak_slope_max_rise_time.floatValue() == 2.0, "the earlier 1.5 s is not brought back"


def test_a_local_extrema_detector_brings_its_merge_step(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_ECG_NEUROKIT)

    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.LocalMaxima)

    assert editor.get_peak_steps() == (
        PeakStep(PeakDetectionAlgorithm.LocalMaxima, {"search_radius": 111}),
        PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 111}),
    )
    assert ui.peak_steps.currentRow() == 0, "the detector stays selected"

    # Not a second time: the list has a refinement now, and the user may have removed the merge step on purpose.
    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.LocalMinima)
    assert [step.method for step in editor.get_peak_steps()] == [
        PeakDetectionAlgorithm.LocalMinima,
        PeakRefinementMethod.MergeClosePeaks,
    ]
    ui.peak_steps.setCurrentRow(1)
    ui.peak_remove_step.click()
    ui.peak_steps.setCurrentRow(0)
    ui.peak_add_step.click()
    ui.peak_steps.setCurrentRow(0)
    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.LocalMaxima)
    assert [step.method for step in editor.get_peak_steps()] == [
        PeakDetectionAlgorithm.LocalMaxima,
        PeakRefinementMethod.AmplitudeThreshold,
    ]

    # Another detector leaves the refinements alone.
    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.PPG_Elgendi)
    assert [step.method for step in editor.get_peak_steps()] == [
        PeakDetectionAlgorithm.PPG_Elgendi,
        PeakRefinementMethod.AmplitudeThreshold,
    ]


@pytest.mark.parametrize(
    ("method", "enabled", "suffix", "value"),
    [
        (PeakThresholdMethod.FixedValue, set(), "", 35.0),
        (PeakThresholdMethod.PercentOfRange, {"fixed_minimum", "reference_window"}, " %", 30.0),
        (
            PeakThresholdMethod.PercentOfMedianProminence,
            {"fixed_minimum", "reference_window", "prominence_window"},
            " %",
            30.0,
        ),
        (PeakThresholdMethod.MedianPlusMAD, {"fixed_minimum"}, " × MAD", 5.0),
    ],
    ids=lambda value: value.name if isinstance(value, PeakThresholdMethod) else "",
)
def test_the_threshold_method_sets_inputs_unit_and_starting_value(
    inputs: ParameterInputs, method: PeakThresholdMethod, enabled: set[str], suffix: str, value: float
) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_PPG_ELGENDI)
    ui.peak_add_step.click()
    assert ui.peak_threshold_value.suffix() == " %"
    assert not ui.peak_threshold_prominence_window.isEnabled(), "the typical peak has no prominence"

    ui.peak_threshold_method.set_current_enum(method)

    optional = ("fixed_minimum", "reference_window", "prominence_window")
    assert {name for name in optional if getattr(ui, f"peak_threshold_{name}").isEnabled()} == enabled
    assert ui.peak_threshold_direction.isEnabled() and ui.peak_threshold_value.isEnabled()
    assert ui.peak_threshold_value.suffix() == suffix
    assert ui.peak_threshold_value.floatValue() == value, "a fixed value keeps the number, the others start over"
    step = editor.get_peak_steps()[1]
    assert step.params is not None
    assert (step.params["method"], step.params["value"]) == (method, value)
    assert set(step.params) == {spec.name for spec in REFINEMENT_PARAMS[PeakRefinementMethod.AmplitudeThreshold]}


def test_a_typed_threshold_value_survives_everything_but_a_change_of_method(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_PPG_ELGENDI)
    ui.peak_add_step.click()

    ui.peak_threshold_value.setValue(50)
    ui.peak_threshold_reference_window.setValue(120)
    ui.peak_threshold_direction.set_current_enum(PeakDirection.Down)
    assert ui.peak_threshold_value.floatValue() == 50.0
    assert step_lines(editor)[1] == "2. Amplitude threshold: 50 % of typical peak, 120 s window, valleys"

    ui.peak_steps.setCurrentRow(0)
    ui.peak_steps.setCurrentRow(1)
    assert ui.peak_threshold_value.floatValue() == 50.0, "selecting the step again shows what was typed"

    ui.peak_threshold_method.set_current_enum(PeakThresholdMethod.MedianPlusMAD)
    assert ui.peak_threshold_value.floatValue() == 5.0
    assert step_lines(editor)[1] == "2. Amplitude threshold: median + 5 MAD, valleys"


def test_the_slope_gate_enables_what_its_settings_use(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_PPG_ELGENDI)
    ui.peak_add_step.click()
    ui.peak_method.set_current_enum(PeakRefinementMethod.SlopeGate)

    def enabled() -> set[str]:
        names = ("rise_value", "rise_fixed", "rise_window", "pair_ratio")
        return {name for name in names if getattr(ui, f"peak_slope_{name}").isEnabled()}

    assert enabled() == {"rise_value", "rise_fixed", "rise_window"}
    assert ui.peak_slope_rise_value.suffix() == " %"

    ui.peak_slope_pair_distance.setValue(0.4)
    assert enabled() == {"rise_value", "rise_fixed", "rise_window", "pair_ratio"}

    ui.peak_slope_rise_method.set_current_enum(RiseThresholdMethod.FixedValue)
    assert enabled() == {"rise_value", "pair_ratio"}
    assert ui.peak_slope_rise_value.suffix() == ""
    assert ui.peak_slope_rise_value.floatValue() == 40.0, "a fixed rise keeps the number"

    ui.peak_slope_rise_method.set_current_enum(RiseThresholdMethod.Off)
    assert enabled() == {"pair_ratio"}
    assert step_lines(editor)[1] == "2. Slope gate: any rise within 2 s, pairs within 0.4 s"

    ui.peak_slope_rise_value.setValue(7)
    ui.peak_slope_rise_method.set_current_enum(RiseThresholdMethod.PercentOfTypicalRise)
    assert ui.peak_slope_rise_value.floatValue() == 40.0, "the percentage starts over"
    always = ("direction", "max_rise_time", "rise_method", "min_slope", "pair_distance")
    assert all(getattr(ui, f"peak_slope_{name}").isEnabled() for name in always)


def test_reset_restores_the_defaults_of_the_selected_detection_step(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(valleys_config())
    detector, _, threshold, merge = valleys_config().detection.steps
    ui.peak_steps.setCurrentRow(1)

    ui.peak_reset_step.click()

    assert editor.get_peak_steps() == (
        detector,
        default_peak_step(PeakRefinementMethod.SlopeGate, PeakDirection.Down),
        threshold,
        merge,
    ), "the method and the direction of the detector stay, the other steps too"
    assert ui.peak_steps.currentRow() == 1
    assert ui.peak_slope_max_rise_time.floatValue() == 2.0 and ui.peak_slope_pair_distance.floatValue() == 0.0


def test_edited_detection_steps_are_saved_and_run(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts
) -> None:
    received = runs(inputs)
    mine = store.save(valleys_config())
    inputs._reload_configurations(select=mine.id)
    assert "Slope gate" in inputs.ui.combo_configuration.toolTip(), "the tooltip names every step"
    ui = inputs.editor.ui

    ui.peak_steps.setCurrentRow(2)
    ui.peak_threshold_method.set_current_enum(PeakThresholdMethod.PercentOfMedianProminence)
    ui.peak_steps.setCurrentRow(1)
    ui.peak_remove_step.click()
    assert "Slope gate" not in inputs.ui.combo_configuration.toolTip(), "the tooltip follows the edits"
    inputs.ui.btn_save_configuration.click()
    inputs.action_run.trigger()

    saved = inputs.current_config()
    assert received == [saved] and saved.id == mine.id
    assert [step.method for step in saved.detection.steps] == [
        PeakDetectionAlgorithm.LocalMinima,
        PeakRefinementMethod.AmplitudeThreshold,
        PeakRefinementMethod.MergeClosePeaks,
    ]
    threshold = saved.detection.steps[1].params
    assert threshold is not None
    assert (threshold["method"], threshold["value"]) == (PeakThresholdMethod.PercentOfMedianProminence, 30.0)
    assert ConfigStore(store.directory).user_configs == [saved], "the steps are on disk for the next start"
    assert inputs.get_peak_detection_request() == saved.detection, "Find peaks in selection runs the same steps"
    assert ui.peak_steps.currentRow() == 1, "the selected step stays selected after Save and Run"


def test_a_configuration_with_values_between_the_spin_box_steps_is_not_modified(inputs: ParameterInputs) -> None:
    """Steps are kept as they are stored; only the step that is edited goes through the inputs."""
    editor = inputs.editor
    gate = default_peak_step(PeakRefinementMethod.SlopeGate)
    config = attrs.evolve(
        valleys_config(),
        detection=PeakDetectionRequest.of(
            PeakStep(PeakDetectionAlgorithm.LocalMaxima, {"search_radius": 33}),
            PeakStep(gate.method, {**(gate.params or {}), "max_rise_time": 1.234567}),
        ),
    )

    editor.set_config(config)
    editor.ui.peak_steps.setCurrentRow(1)
    editor.ui.peak_steps.setCurrentRow(0)

    assert editor.get_config() == config
    assert not editor.is_modified()


@pytest.mark.parametrize(
    ("method", "enabled"),
    [
        (FilterMethod.ButterworthZI, {"sf_lower_cutoff", "sf_upper_cutoff", "sf_order"}),
        (FilterMethod.FIR, {"sf_lower_cutoff", "sf_upper_cutoff", "sf_window_size"}),
        (FilterMethod.SavGol, {"sf_order", "sf_window_size"}),
        (FilterMethod.Powerline, {"sf_powerline"}),
    ],
    ids=lambda value: value.name if isinstance(value, FilterMethod) else "",
)
def test_a_step_holds_only_the_parameters_its_method_uses(
    inputs: ParameterInputs, method: FilterMethod, enabled: set[str]
) -> None:
    editor = inputs.editor
    editor.set_config(TEMPLATE_PPG_ELGENDI)

    editor.ui.sf_method.set_current_enum(method)

    step_inputs = ("sf_lower_cutoff", "sf_upper_cutoff", "sf_order", "sf_window_size", "sf_powerline")
    assert {name for name in step_inputs if getattr(editor.ui, name).isEnabled()} == enabled
    assert {name for name in step_inputs if not getattr(editor.ui, name).isHidden()} == enabled, "the rest is hidden"
    step = editor.get_filter_steps()[0]
    widget_of = {"lowcut": "sf_lower_cutoff", "highcut": "sf_upper_cutoff", "order": "sf_order"}
    widget_of |= {"window_size": "sf_window_size", "powerline": "sf_powerline"}
    assert {widget_of[key] for key in step if key != "method"} == enabled


def test_zero_cutoff_and_minimum_window_have_a_meaning(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_PPG_ELGENDI)

    ui.sf_upper_cutoff.setValue(0)
    assert editor.get_filter_steps()[0]["highcut"] is None, "0 means no cutoff on that side"
    assert ui.sf_steps.item(0).text() == "1. Butterworth high-pass 0.5 Hz, order 3"

    ui.sf_method.set_current_enum(FilterMethod.SavGol)
    ui.sf_window_size.setValue(ui.sf_window_size.minimum())
    assert editor.get_filter_steps()[0]["window_size"] == "default"
    ui.sf_window_size.setValue(51)
    assert editor.get_filter_steps()[0]["window_size"] == 51


def test_standardization_inputs(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_PPG_ELGENDI)
    assert editor.get_standardization() is None
    assert not ui.std_rolling_window.isEnabled() and not ui.std_window_size.isEnabled()

    ui.std_method.set_current_enum(StandardizationMethod.ZScore)
    assert editor.get_standardization() == {
        "method": StandardizationMethod.ZScore,
        "robust": False,
        "window_size": None,
    }
    ui.std_rolling_window.setChecked(True)
    ui.std_window_size.setValue(400)
    assert editor.get_standardization() == {"method": StandardizationMethod.ZScore, "robust": False, "window_size": 400}

    ui.std_method.set_current_enum(StandardizationMethod.ZScoreRobust)
    assert not ui.std_rolling_window.isEnabled() and not ui.std_rolling_window.isChecked()
    assert editor.get_standardization() == {
        "method": StandardizationMethod.ZScoreRobust,
        "robust": True,
        "window_size": None,
    }


def test_instantaneous_rate_disables_the_window_inputs(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_PPG_ELGENDI)
    assert ui.rate_period.isEnabled()

    ui.rate_method.set_current_enum(RateComputationMethod.Instantaneous)

    assert not (ui.rate_period.isEnabled() or ui.rate_every.isEnabled() or ui.rate_handle_incomplete.isEnabled())
    assert editor.get_config().rate.method is RateComputationMethod.Instantaneous
    assert editor.is_modified()


def test_each_reset_restores_its_own_inputs_only(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_ECG_NEUROKIT)
    ui.sf_steps.setCurrentRow(1)
    ui.sf_powerline.setValue(60)
    ui.std_method.set_current_enum(StandardizationMethod.ZScore)
    ui.peak_ecg_nk_mindelay.setValue(0.5)
    ui.rate_every.setValue(25)
    ui.rate_method.set_current_enum(RateComputationMethod.Instantaneous)
    ui.db_enabled.setChecked(True)
    ui.db_window_length.setValue(120)

    ui.peak_reset_step.click()
    assert ui.peak_ecg_nk_mindelay.floatValue() == 0.3
    assert ui.peak_method.get_current_enum() is PeakDetectionAlgorithm.ECG_NeuroKit
    assert ui.sf_powerline.floatValue() == 60.0 and ui.rate_every.intValue() == 25

    ui.sf_reset_step.click()
    assert editor.get_filter_steps() == TEMPLATE_ECG_NEUROKIT.filters[:1] + (
        {"method": FilterMethod.Powerline, "powerline": 50.0},
    ), "the selected step is reset, the other one and the number of steps stay"
    assert editor.get_standardization() is not None, "the standardization is not part of a step"
    assert ui.rate_every.intValue() == 25

    ui.rate_restore_defaults.click()
    assert editor.get_rate_settings() == RateSettings()
    assert ui.rate_period.isEnabled()
    assert ui.db_window_length.floatValue() == 120.0

    ui.db_restore_defaults.click()
    assert ui.db_window_length.floatValue() == 60.0
    assert ui.db_enabled.isChecked(), "whether the check is on stays"


def test_set_default_search_radius_updates_default_and_tooltip(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    inputs.set_default_search_radius(250)

    for spin in (ui.peak_localmax_radius, ui.peak_localmin_radius, ui.peak_merge_min_distance):
        assert spin.property("defaultValue") == 250
        assert "Default 250 samples" in spin.toolTip()

    # The default is what a step starts with when its method is chosen: the detector and the merge step added with it.
    editor.set_config(TEMPLATE_PPG_ELGENDI)
    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.LocalMaxima)
    assert editor.get_peak_steps() == (
        PeakStep(PeakDetectionAlgorithm.LocalMaxima, {"search_radius": 250}),
        PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 250}),
    )


def test_set_default_search_radius_leaves_the_steps_of_the_shown_configuration(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    config = valleys_config()  # built once: every call stamps the current second
    editor.set_config(config)

    inputs.set_default_search_radius(250)

    assert editor.get_config() == config
    assert not editor.is_modified()
    assert editor.ui.peak_localmin_radius.intValue() == 60

    # Reset on the detector sets the new default.
    editor.ui.peak_reset_step.click()
    assert editor.get_peak_steps()[0] == PeakStep(PeakDetectionAlgorithm.LocalMinima, {"search_radius": 250})
    assert editor.get_peak_steps()[1:] == valleys_config().detection.steps[1:]


# --- Collapsible groups of the Steps tab -------------------------------------------------------------------------------


def test_step_inputs_sit_in_collapsible_groups_and_the_lists_do_not(inputs: ParameterInputs) -> None:
    """The user guide names what a click on each group title hides; the lists and their buttons are always shown."""
    ui = inputs.editor.ui
    preprocessing, detection = ui.sf_steps_collapsible, ui.peak_steps_collapsible
    groups = (preprocessing, detection)

    assert [group.get_title() for group in groups] == ["Preprocessing parameters", "Peak detection parameters"]
    assert all(group.get_expanded() for group in groups), "every group starts expanded"

    # Filter inputs and standardization sit in two fixed sections of the Preprocessing group and hide together.
    assert [ui.sf_groupBox.title().strip(), ui.std_groupBox.title().strip()] == ["Filtering", "Standardization"]
    assert preprocessing.isAncestorOf(ui.sf_groupBox) and ui.sf_groupBox.isAncestorOf(ui.sf_method)
    assert preprocessing.isAncestorOf(ui.std_groupBox) and ui.std_groupBox.isAncestorOf(ui.std_method)
    assert not ui.std_groupBox.isAncestorOf(ui.sf_method)
    assert detection.isAncestorOf(ui.peak_method) and detection.isAncestorOf(ui.stacked_widget_peak)

    always_shown = (ui.sf_steps, ui.sf_add_step, ui.sf_reset_step, ui.peak_steps, ui.peak_add_step, ui.peak_reset_step)
    assert not any(group.isAncestorOf(widget) for group in groups for widget in always_shown)


def test_collapsing_a_group_hides_its_inputs_and_keeps_the_configuration(inputs: ParameterInputs) -> None:
    editor = inputs.editor
    ui = editor.ui
    editor.set_config(TEMPLATE_ECG_NEUROKIT)
    shown = editor.get_config()
    edits: list[None] = []
    editor.sig_edited.connect(lambda: edits.append(None))
    groups = (ui.sf_steps_collapsible, ui.peak_steps_collapsible)
    group_inputs = (ui.sf_method, ui.std_method, ui.peak_method)
    assert all(widget.isVisibleTo(editor) for widget in group_inputs)

    for group in groups:
        group.collapse()

    assert not any(widget.isVisibleTo(editor) for widget in group_inputs)
    assert ui.sf_steps.isVisibleTo(editor) and ui.peak_steps.isVisibleTo(editor)
    assert not edits, "collapsing is not an edit"
    assert editor.get_config() == shown and not editor.is_modified()

    # The lists and their buttons work while the inputs are hidden, and the hidden inputs follow the selected step.
    ui.sf_steps.setCurrentRow(1)
    assert ui.sf_powerline.floatValue() == 50.0
    ui.sf_add_step.click()
    assert len(editor.get_filter_steps()) == 3 and edits

    for group in groups:
        group.expand()

    assert all(widget.isVisibleTo(editor) for widget in group_inputs)
    assert ui.sf_method.get_current_enum() is FilterMethod.Butterworth, "the step added while the group was collapsed"
    assert ui.sf_powerline.isHidden() and not ui.sf_lower_cutoff.isHidden()


# --- Library actions ----------------------------------------------------------------------------------------------------


def test_duplicate_stores_and_selects_a_copy(inputs: ParameterInputs, store: ConfigStore) -> None:
    select(inputs, TEMPLATE_ECG_EMRICH)

    inputs.action_duplicate_configuration.trigger()

    copy = inputs.current_config()
    assert copy.name == "ECG Emrich (copy)"
    assert copy.same_recipe(TEMPLATE_ECG_EMRICH) and not copy.is_template
    assert store.user_configs == [copy]


def test_duplicate_copies_the_stored_configuration_and_keeps_the_unsaved_changes(
    inputs: ParameterInputs, store: ConfigStore
) -> None:
    inputs.editor.ui.peak_ppg_elgendi_mindelay.setValue(0.5)

    inputs.action_duplicate_configuration.trigger()

    copy = inputs.current_config()
    assert copy.same_recipe(TEMPLATE_PPG_ELGENDI) and inputs.editor.get_config() == copy
    assert dropdown_names(inputs) == ["PPG Elgendi *", "ECG NeuroKit", "ECG Emrich", "PPG Elgendi (copy)"]


def test_a_deleted_configuration_takes_its_unsaved_changes_along(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts
) -> None:
    mine = store.duplicate(TEMPLATE_ECG_EMRICH.id, "Mine")
    inputs._reload_configurations(select=mine.id)
    inputs.editor.ui.rate_every.setValue(25)

    inputs.action_delete_configuration.trigger()

    assert inputs.current_config() is TEMPLATE_ECG_EMRICH
    assert inputs.editor.get_config() == TEMPLATE_ECG_EMRICH and not save_enabled(inputs)
    assert dropdown_names(inputs) == [template.name for template in TEMPLATES]


def test_delete_asks_first(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    mine = store.duplicate(TEMPLATE_ECG_EMRICH.id, "Mine")
    inputs._reload_configurations(select=mine.id)

    prompts.confirm = False
    inputs.action_delete_configuration.trigger()
    assert store.user_configs == [mine]

    prompts.confirm = True
    inputs.action_delete_configuration.trigger()
    assert store.user_configs == []
    assert len(prompts.confirmations) == 2 and "'Mine'" in prompts.confirmations[0]
    assert inputs.current_config() is TEMPLATE_ECG_EMRICH, "the template it came from is selected"
    assert dropdown_names(inputs) == [template.name for template in TEMPLATES]


def test_templates_cannot_be_deleted(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    inputs.delete_configuration()

    assert prompts.confirmations == []
    assert dropdown_names(inputs) == [template.name for template in TEMPLATES]


def test_export_then_import_on_another_computer(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts, tmp_path: Path
) -> None:
    mine = store.save(attrs.evolve(TEMPLATE_ECG_NEUROKIT.derive("Lab standard"), rate=RateSettings(window_length=30)))
    inputs._reload_configurations(select=mine.id)
    exported = inputs.export_configuration(tmp_path / "lab_standard.json")
    assert exported is not None and exported.is_file()

    Config.internal.last_configuration_id = DEFAULT_CONFIG_ID
    other = ParameterInputs(store=ConfigStore(tmp_path / "colleague"))
    try:
        imported = other.import_configuration(exported)

        assert imported == [mine]
        assert other.current_config() == mine
        assert ConfigStore(tmp_path / "colleague").user_configs == [mine]
    finally:
        other.deleteLater()

    # Importing into the library it came from adds a second entry instead of replacing the first.
    again = inputs.import_configuration(exported)
    assert [config.name for config in again] == ["Lab standard (2)"]
    assert len(store.user_configs) == 2
    assert prompts.reports == [], "a file written by this version has nothing to report"


def _write_config(path: Path, change: dict[str, object]) -> Path:
    """Writes a configuration file with the values at the dotted paths of `change` replaced (a number: list index)."""
    data = config_to_dict(TEMPLATE_ECG_NEUROKIT.derive("From elsewhere"))
    for dotted, value in change.items():
        target: Any = data
        *parents, key = dotted.split(".")
        for parent in parents:
            target = target[int(parent)] if isinstance(target, list) else target[parent]
        target[key] = value
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_import_with_warnings_asks_before_importing(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts, tmp_path: Path
) -> None:
    path = _write_config(
        tmp_path / "newer.json", {"rate.unit": "bpm", "peak_detection.steps.0.parameters.mindelay": 99.0}
    )

    prompts.accept_report = False
    assert inputs.import_configuration(path) == []
    assert store.user_configs == []

    prompts.accept_report = True
    imported = inputs.import_configuration(path)

    assert len(imported) == 1 and store.user_configs == imported
    params = imported[0].detection.detector.params
    assert params is not None and params["mindelay"] == 10.0, "clamped to the current range"
    assert inputs.current_config() == imported[0]
    text, issues, ask = prompts.reports[-1]
    assert ask and "newer.json" in text
    assert {issue.severity for issue in issues} == {"warning"}
    assert {issue.path for issue in issues} == {"rate.unit", "peak_detection.steps[0].parameters.mindelay"}


def test_import_with_errors_is_refused(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts, tmp_path: Path
) -> None:
    removed_method = _write_config(tmp_path / "old.json", {"peak_detection.steps.0.method": "nonexistent"})
    from_the_future = _write_config(tmp_path / "future.json", {"format_version": 99})
    not_json = tmp_path / "broken.json"
    not_json.write_text("{ not json", encoding="utf-8")

    for path in (removed_method, from_the_future, not_json):
        assert inputs.import_configuration(path) == []

    assert store.user_configs == []
    assert len(prompts.reports) == 3
    assert all(not ask for _, _, ask in prompts.reports)
    assert all(any(issue.severity == "error" for issue in issues) for _, issues, _ in prompts.reports)
    assert inputs.current_config() is TEMPLATE_PPG_ELGENDI


def test_library_actions_have_tooltips(inputs: ParameterInputs) -> None:
    menu = inputs.ui.btn_manage_configurations.menu()
    assert menu is not None
    actions = [action for action in menu.actions() if not action.isSeparator()]
    assert [action.text() for action in actions] == [
        "Save as...",
        "Revert",
        "Duplicate",
        "Delete...",
        "Import...",
        "Export...",
    ]
    assert all(action.toolTip() and action.toolTip() != action.text() for action in actions)
    assert inputs.ui.btn_save_configuration.toolTip()
    tooltip_role = QtCore.Qt.ItemDataRole.ToolTipRole
    assert "Built-in template." in inputs.ui.combo_configuration.itemData(0, tooltip_role)
