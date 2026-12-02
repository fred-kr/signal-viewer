"""
Tests for the parameter dock (`ParameterInputs`) and its configuration editor (`ParameterDialog`): the dropdown lists
templates and user configurations, Run and Update Rate carry the selected configuration, the editor shows and returns
a configuration without changing it, and saving follows the three rules (user configuration overwritten, unchanged
template untouched, changed template saved under a new name). Library actions (duplicate, delete, import, export) are
covered with the prompts answered by the test.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import attrs
import pytest
from PySide6 import QtCore, QtWidgets

from signal_viewer.enum_defs import (
    FilterMethod,
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    RateComputationMethod,
    StandardizationMethod,
    WFDBPeakDirection,
)
from signal_viewer.sv_config import Config
from signal_viewer.sv_data.config_store import ConfigStore
from signal_viewer.sv_data.processing_config import (
    DEFAULT_CONFIG_ID,
    PEAK_PARAMS,
    TEMPLATE_ECG_EMRICH,
    TEMPLATE_ECG_NEUROKIT,
    TEMPLATE_PPG_ELGENDI,
    TEMPLATES,
    Issue,
    ProcessingConfig,
    config_to_dict,
    default_peak_params,
)
from signal_viewer.sv_widgets.dock_param_inputs import ParameterInputs
from signal_viewer.type_defs import PeakDetectionRequest, RateSettings


@pytest.fixture
def store(tmp_path: Path) -> ConfigStore:
    return ConfigStore(tmp_path / "configurations")


@pytest.fixture
def inputs(qapp: QtWidgets.QApplication, store: ConfigStore) -> Iterator[ParameterInputs]:
    Config.internal.last_configuration_id = DEFAULT_CONFIG_ID
    widget = ParameterInputs(store=store)
    yield widget
    widget.dialog.close()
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


def runs(inputs: ParameterInputs) -> list[ProcessingConfig]:
    received: list[ProcessingConfig] = []
    inputs.sig_run.connect(received.append)
    return received


def dropdown_names(inputs: ParameterInputs) -> list[str]:
    combo = inputs.ui.combo_configuration
    return [combo.itemText(row) for row in range(combo.count()) if combo.itemData(row) is not None]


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
    dialog = inputs.dialog

    dialog.set_config(template)

    assert dialog.get_config() == template
    assert not dialog.is_modified()
    assert dialog.ui.sf_steps.count() == len(template.filters)


def test_every_parameter_has_an_input(inputs: ParameterInputs) -> None:
    expected = {(method, spec.name) for method, specs in PEAK_PARAMS.items() for spec in specs}
    assert set(inputs.dialog._peak_inputs) == expected


@pytest.mark.parametrize("method", list(PeakDetectionAlgorithm), ids=lambda m: m.name)
def test_every_detection_method_round_trips_through_the_editor(
    inputs: ParameterInputs, method: PeakDetectionAlgorithm
) -> None:
    config = attrs.evolve(
        TEMPLATE_PPG_ELGENDI.derive("Any"),
        detection=PeakDetectionRequest(method, default_peak_params(method)),
        rate=RateSettings(method=RateComputationMethod.Instantaneous),
    )

    inputs.dialog.set_config(config)

    assert inputs.dialog.get_config() == config
    has_page = bool(PEAK_PARAMS[method])
    shows_placeholder = inputs.dialog.ui.stacked_widget_peak.currentWidget() is inputs.dialog.ui.page_peak_no_params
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
        detection=PeakDetectionRequest(
            PeakDetectionAlgorithm.ECG_XQRS,
            {"search_radius": 45, "peak_dir": WFDBPeakDirection.Down, "min_peak_distance": 20},
        ),
        rate=RateSettings(window_length=30, step=5, incomplete_windows=IncompleteWindowMethod.RepeatLast),
    )
    dialog = inputs.dialog
    ui = dialog.ui

    dialog.set_config(config)

    assert dialog.get_config() == config
    assert ui.config_name.text() == "XQRS, standardized" and not ui.config_name.isReadOnly()
    assert ui.config_description.text() == "Inverted lead"
    assert ui.sf_steps.item(0).text() == "1. FIR band-pass 1 to 40 Hz, default window"
    assert ui.sf_steps.item(1).text() == "2. SavGol, order 2, window 31 samples"
    assert ui.std_rolling_window.isChecked() and ui.std_window_size.intValue() == 500
    assert ui.peak_xqrs_direction.get_current_enum() is WFDBPeakDirection.Down
    assert ui.rate_period.intValue() == 30 and ui.rate_every.intValue() == 5


def test_inputs_of_other_methods_go_back_to_their_defaults(inputs: ParameterInputs) -> None:
    dialog = inputs.dialog
    dialog.set_config(TEMPLATE_PPG_ELGENDI)
    dialog.ui.peak_ppg_elgendi_mindelay.setValue(0.9)
    dialog.ui.peak_ecg_nk_mindelay.setValue(0.9)

    dialog.set_config(TEMPLATE_ECG_EMRICH)

    assert dialog.ui.peak_ppg_elgendi_mindelay.floatValue() == 0.3
    assert dialog.ui.peak_ecg_nk_mindelay.floatValue() == 0.3


def test_a_template_is_shown_with_a_read_only_name(inputs: ParameterInputs, store: ConfigStore) -> None:
    ui = inputs.dialog.ui

    inputs.ui.btn_edit_configuration.click()

    assert inputs.dialog.isVisible()
    assert inputs.dialog.base_config is TEMPLATE_PPG_ELGENDI
    assert ui.config_name.isReadOnly() and ui.config_description.isReadOnly()
    assert not ui.config_template_note.isHidden()

    inputs.dialog.reject()
    inputs._reload_configurations(select=store.duplicate(TEMPLATE_PPG_ELGENDI.id).id)
    inputs.ui.btn_edit_configuration.click()

    assert not ui.config_name.isReadOnly()
    assert ui.config_template_note.isHidden()
    assert inputs.dialog.windowTitle() == "Configuration: PPG Elgendi (copy)"


# --- Saving from the editor ---------------------------------------------------------------------------------------------


def test_ok_on_an_unchanged_template_saves_nothing(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    inputs.edit_configuration()

    inputs.dialog.accept()

    assert not inputs.dialog.isVisible()
    assert store.user_configs == []
    assert prompts.name_proposals == []
    assert inputs.current_config() is TEMPLATE_PPG_ELGENDI


def test_run_on_an_unchanged_template_runs_the_template(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    received = runs(inputs)
    inputs.edit_configuration()

    inputs.dialog.btn_run.click()

    assert received == [TEMPLATE_PPG_ELGENDI]
    assert inputs.dialog.isVisible(), "the editor stays open for the next try"
    assert store.user_configs == [] and prompts.name_proposals == []


def test_a_changed_template_is_saved_under_a_new_name(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    received = runs(inputs)
    prompts.name = "ECG NeuroKit, 60 Hz mains"
    select(inputs, TEMPLATE_ECG_NEUROKIT)
    inputs.edit_configuration()
    ui = inputs.dialog.ui
    ui.sf_steps.setCurrentRow(1)
    ui.sf_powerline.setValue(60)

    inputs.dialog.btn_run.click()

    assert prompts.name_proposals == ["ECG NeuroKit (custom)"]
    saved = inputs.current_config()
    assert received == [saved]
    assert saved.name == "ECG NeuroKit, 60 Hz mains"
    assert saved.based_on == TEMPLATE_ECG_NEUROKIT.id
    assert not saved.is_template
    assert saved.description == ""
    assert saved.filters[1] == {"method": FilterMethod.Powerline, "powerline": 60.0}
    assert saved.detection == TEMPLATE_ECG_NEUROKIT.detection
    assert store.get(TEMPLATE_ECG_NEUROKIT.id) is TEMPLATE_ECG_NEUROKIT, "the template itself never changes"
    assert ConfigStore(store.directory).user_configs == [saved], "it is on disk for the next start"

    # The editor now shows the new configuration: its name can be edited, and another Run saves in place.
    assert inputs.dialog.isVisible()
    assert inputs.dialog.base_config == saved
    assert not ui.config_name.isReadOnly()
    assert ui.sf_steps.currentRow() == 1, "the selected step stays selected"
    ui.sf_powerline.setValue(55)
    inputs.dialog.btn_run.click()
    assert len(store.user_configs) == 1
    assert store.user_configs[0].id == saved.id
    assert store.user_configs[0].filters[1]["powerline"] == 55.0
    assert prompts.name_proposals == ["ECG NeuroKit (custom)"], "no second name prompt"


def test_cancelling_the_name_prompt_keeps_the_editor_open(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    received = runs(inputs)
    prompts.name = None
    inputs.edit_configuration()
    inputs.dialog.ui.peak_ppg_elgendi_mindelay.setValue(0.5)

    inputs.dialog.accept()

    assert inputs.dialog.isVisible()
    assert inputs.dialog.ui.peak_ppg_elgendi_mindelay.floatValue() == 0.5, "the edits are still there"
    assert store.user_configs == [] and received == []
    assert inputs.current_config() is TEMPLATE_PPG_ELGENDI


def test_a_user_configuration_is_saved_in_place(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    original = store.duplicate(TEMPLATE_PPG_ELGENDI.id, "Mine")
    inputs._reload_configurations(select=original.id)
    inputs.edit_configuration()
    ui = inputs.dialog.ui
    ui.config_name.setText("Mine, slower")
    ui.config_description.setText("Resting fish")
    ui.peak_ppg_elgendi_mindelay.setValue(0.5)
    ui.rate_period.setValue(30)

    inputs.dialog.accept()

    assert not inputs.dialog.isVisible()
    assert prompts.name_proposals == []
    saved = inputs.current_config()
    assert saved.id == original.id
    assert (saved.name, saved.description) == ("Mine, slower", "Resting fish")
    assert saved.detection.params is not None and dict(saved.detection.params)["mindelay"] == 0.5
    assert saved.rate.window_length == 30
    assert ConfigStore(store.directory).user_configs == [saved]
    assert dropdown_names(inputs)[-1] == "Mine, slower"


def test_a_taken_or_empty_name_is_refused(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    store.duplicate(TEMPLATE_PPG_ELGENDI.id, "Taken")
    mine = store.duplicate(TEMPLATE_PPG_ELGENDI.id, "Mine")
    inputs._reload_configurations(select=mine.id)
    inputs.edit_configuration()

    inputs.dialog.ui.config_name.setText("taken")
    inputs.dialog.accept()
    inputs.dialog.ui.config_name.setText("   ")
    inputs.dialog.accept()

    assert inputs.dialog.isVisible()
    assert len(prompts.messages) == 2
    assert "already named 'taken'" in prompts.messages[0]
    assert "needs a name" in prompts.messages[1]
    assert store.get(mine.id) == mine


def test_cancel_discards_the_edits(inputs: ParameterInputs, store: ConfigStore, prompts: Prompts) -> None:
    mine = store.duplicate(TEMPLATE_ECG_NEUROKIT.id, "Mine")
    inputs._reload_configurations(select=mine.id)
    inputs.edit_configuration()
    ui = inputs.dialog.ui
    inputs.dialog.remove_step()
    ui.peak_method.set_current_enum(PeakDetectionAlgorithm.ECG_XQRS)
    ui.rate_every.setValue(25)

    inputs.dialog.reject()
    assert not inputs.dialog.isVisible()
    assert store.get(mine.id) == mine

    inputs.edit_configuration()
    assert inputs.dialog.get_config() == mine
    assert ui.sf_steps.count() == 2
    assert ui.peak_method.get_current_enum() is PeakDetectionAlgorithm.ECG_NeuroKit


# --- Editing the parts of a configuration -----------------------------------------------------------------------------


def test_filter_steps_can_be_added_moved_and_removed(inputs: ParameterInputs) -> None:
    dialog = inputs.dialog
    ui = dialog.ui
    dialog.set_config(TEMPLATE_PPG_ELGENDI)
    band_pass = TEMPLATE_PPG_ELGENDI.filters[0]
    assert not ui.sf_move_up.isEnabled() and not ui.sf_move_down.isEnabled()

    ui.sf_add_step.click()
    assert ui.sf_steps.currentRow() == 1, "the new step is selected"
    ui.sf_method.set_current_enum(FilterMethod.Powerline)
    ui.sf_powerline.setValue(60)
    notch = {"method": FilterMethod.Powerline, "powerline": 60.0}
    assert dialog.get_filter_steps() == (band_pass, notch)
    assert ui.sf_steps.item(1).text() == "2. Powerline 60 Hz"

    ui.sf_move_up.click()
    assert dialog.get_filter_steps() == (notch, band_pass)
    assert ui.sf_steps.currentRow() == 0
    assert ui.sf_powerline.floatValue() == 60.0, "the inputs follow the moved step"

    ui.sf_steps.setCurrentRow(1)
    assert ui.sf_method.get_current_enum() is FilterMethod.Butterworth
    assert (ui.sf_lower_cutoff.floatValue(), ui.sf_upper_cutoff.floatValue()) == (0.5, 8.0)

    ui.sf_remove_step.click()
    ui.sf_remove_step.click()
    assert dialog.get_filter_steps() == ()
    assert not ui.sf_groupBox.isEnabled(), "nothing to edit without a step"
    assert not ui.sf_remove_step.isEnabled()
    assert dialog.get_config().filters == ()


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
    dialog = inputs.dialog
    dialog.set_config(TEMPLATE_PPG_ELGENDI)

    dialog.ui.sf_method.set_current_enum(method)

    step_inputs = ("sf_lower_cutoff", "sf_upper_cutoff", "sf_order", "sf_window_size", "sf_powerline")
    assert {name for name in step_inputs if getattr(dialog.ui, name).isEnabled()} == enabled
    step = dialog.get_filter_steps()[0]
    widget_of = {"lowcut": "sf_lower_cutoff", "highcut": "sf_upper_cutoff", "order": "sf_order"}
    widget_of |= {"window_size": "sf_window_size", "powerline": "sf_powerline"}
    assert {widget_of[key] for key in step if key != "method"} == enabled


def test_zero_cutoff_and_minimum_window_have_a_meaning(inputs: ParameterInputs) -> None:
    dialog = inputs.dialog
    ui = dialog.ui
    dialog.set_config(TEMPLATE_PPG_ELGENDI)

    ui.sf_upper_cutoff.setValue(0)
    assert dialog.get_filter_steps()[0]["highcut"] is None, "0 means no cutoff on that side"
    assert ui.sf_steps.item(0).text() == "1. Butterworth high-pass 0.5 Hz, order 3"

    ui.sf_method.set_current_enum(FilterMethod.SavGol)
    ui.sf_window_size.setValue(ui.sf_window_size.minimum())
    assert dialog.get_filter_steps()[0]["window_size"] == "default"
    ui.sf_window_size.setValue(51)
    assert dialog.get_filter_steps()[0]["window_size"] == 51


def test_standardization_inputs(inputs: ParameterInputs) -> None:
    dialog = inputs.dialog
    ui = dialog.ui
    dialog.set_config(TEMPLATE_PPG_ELGENDI)
    assert dialog.get_standardization() is None
    assert not ui.std_rolling_window.isEnabled() and not ui.std_window_size.isEnabled()

    ui.std_method.set_current_enum(StandardizationMethod.ZScore)
    assert dialog.get_standardization() == {
        "method": StandardizationMethod.ZScore,
        "robust": False,
        "window_size": None,
    }
    ui.std_rolling_window.setChecked(True)
    ui.std_window_size.setValue(400)
    assert dialog.get_standardization() == {"method": StandardizationMethod.ZScore, "robust": False, "window_size": 400}

    ui.std_method.set_current_enum(StandardizationMethod.ZScoreRobust)
    assert not ui.std_rolling_window.isEnabled() and not ui.std_rolling_window.isChecked()
    assert dialog.get_standardization() == {
        "method": StandardizationMethod.ZScoreRobust,
        "robust": True,
        "window_size": None,
    }


def test_instantaneous_rate_disables_the_window_inputs(inputs: ParameterInputs) -> None:
    dialog = inputs.dialog
    ui = dialog.ui
    dialog.set_config(TEMPLATE_PPG_ELGENDI)
    assert ui.rate_period.isEnabled()

    ui.rate_method.set_current_enum(RateComputationMethod.Instantaneous)

    assert not (ui.rate_period.isEnabled() or ui.rate_every.isEnabled() or ui.rate_handle_incomplete.isEnabled())
    assert dialog.get_config().rate.method is RateComputationMethod.Instantaneous
    assert dialog.is_modified()


def test_restore_defaults_resets_only_the_visible_tab(inputs: ParameterInputs) -> None:
    dialog = inputs.dialog
    ui = dialog.ui
    dialog.set_config(TEMPLATE_ECG_NEUROKIT)
    ui.sf_steps.setCurrentRow(1)
    ui.sf_powerline.setValue(60)
    ui.std_method.set_current_enum(StandardizationMethod.ZScore)
    ui.peak_ecg_nk_mindelay.setValue(0.5)
    ui.rate_every.setValue(25)
    ui.rate_method.set_current_enum(RateComputationMethod.Instantaneous)

    ui.tab_widget_params.setCurrentWidget(ui.tab_peak)
    dialog.btn_restore_defaults.click()
    assert ui.peak_ecg_nk_mindelay.floatValue() == 0.3
    assert ui.peak_method.get_current_enum() is PeakDetectionAlgorithm.ECG_NeuroKit
    assert ui.sf_powerline.floatValue() == 60.0 and ui.rate_every.intValue() == 25

    ui.tab_widget_params.setCurrentWidget(ui.tab_processing)
    dialog.btn_restore_defaults.click()
    assert dialog.get_filter_steps() == TEMPLATE_ECG_NEUROKIT.filters[:1] + (
        {"method": FilterMethod.Powerline, "powerline": 50.0},
    ), "the selected step is reset, the other one and the number of steps stay"
    assert ui.std_method.get_current_enum() is None
    assert ui.rate_every.intValue() == 25

    ui.tab_widget_params.setCurrentWidget(ui.tab_rate)
    dialog.btn_restore_defaults.click()
    assert dialog.get_rate_settings() == RateSettings()
    assert ui.rate_period.isEnabled()


def test_set_default_search_radius_updates_value_default_and_tooltip(inputs: ParameterInputs) -> None:
    inputs.set_default_search_radius(250)

    for spin in (inputs.dialog.ui.peak_localmax_radius, inputs.dialog.ui.peak_localmin_radius):
        assert spin.intValue() == 250
        assert spin.property("defaultValue") == 250
        assert "Default 250 samples" in spin.toolTip()

    # The default is what a configuration without local extrema shows on those pages.
    inputs.dialog.set_config(TEMPLATE_PPG_ELGENDI)
    assert inputs.dialog.ui.peak_localmax_radius.intValue() == 250


def test_dialog_is_disabled_together_with_the_dock_widget(inputs: ParameterInputs) -> None:
    inputs.setEnabled(False)
    assert not inputs.dialog.isEnabled()
    inputs.setEnabled(True)
    assert inputs.dialog.isEnabled()


# --- Library actions ----------------------------------------------------------------------------------------------------


def test_duplicate_stores_and_selects_a_copy(inputs: ParameterInputs, store: ConfigStore) -> None:
    select(inputs, TEMPLATE_ECG_EMRICH)

    inputs.action_duplicate_configuration.trigger()

    copy = inputs.current_config()
    assert copy.name == "ECG Emrich (copy)"
    assert copy.same_recipe(TEMPLATE_ECG_EMRICH) and not copy.is_template
    assert store.user_configs == [copy]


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
    data = config_to_dict(TEMPLATE_ECG_NEUROKIT.derive("From elsewhere"))
    for dotted, value in change.items():
        target = data
        *parents, key = dotted.split(".")
        for parent in parents:
            target = target[parent]
        target[key] = value
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_import_with_warnings_asks_before_importing(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts, tmp_path: Path
) -> None:
    path = _write_config(tmp_path / "newer.json", {"rate.unit": "bpm", "peak_detection.parameters.mindelay": 99.0})

    prompts.accept_report = False
    assert inputs.import_configuration(path) == []
    assert store.user_configs == []

    prompts.accept_report = True
    imported = inputs.import_configuration(path)

    assert len(imported) == 1 and store.user_configs == imported
    assert imported[0].detection.params is not None
    assert dict(imported[0].detection.params)["mindelay"] == 10.0, "clamped to the current range"
    assert inputs.current_config() == imported[0]
    text, issues, ask = prompts.reports[-1]
    assert ask and "newer.json" in text
    assert {issue.severity for issue in issues} == {"warning"}
    assert {issue.path for issue in issues} == {"rate.unit", "peak_detection.parameters.mindelay"}


def test_import_with_errors_is_refused(
    inputs: ParameterInputs, store: ConfigStore, prompts: Prompts, tmp_path: Path
) -> None:
    removed_method = _write_config(tmp_path / "old.json", {"peak_detection.method": "nonexistent"})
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
    assert [action.text() for action in actions] == ["Duplicate", "Delete...", "Import...", "Export..."]
    assert all(action.toolTip() and action.toolTip() != action.text() for action in actions)
    assert inputs.ui.btn_edit_configuration.toolTip()
    tooltip_role = QtCore.Qt.ItemDataRole.ToolTipRole
    assert "Built-in template." in inputs.ui.combo_configuration.itemData(0, tooltip_role)
