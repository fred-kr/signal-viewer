"""
Tests that need the whole application (`SVApp` with its main window, off-screen): the warning in front of manual peak
edits on a section that was processed with a configuration, and projects (open, save, the question about unsaved
work, the exports of the File menu), and the section dropdown and section commands of the toolbar.

Background work runs through `SyncRunner`, so a Run has finished when the call returns. Everything that would block
is replaced: log messages at warning level and above are collected in `App.messages` instead of being shown, the
prompts answer from fields of `App` and record that they were asked.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

import attrs
import numpy as np
import polars as pl
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from signal_viewer.constants import INDEX_COL
from signal_viewer.enum_defs import LogLevel, PeakDetectionAlgorithm
from signal_viewer.sv_app import SVApp
from signal_viewer.sv_data.processing_config import TEMPLATE_PPG_ELGENDI, Issue, ProcessingConfig, read_config_file
from signal_viewer.sv_data.project_file import read_project
from signal_viewer.sv_data.section import Section
from signal_viewer.sv_gui import SVGUI
from signal_viewer.type_defs import PeakDetectionRequest, PeaksLocalMaxima, PeakStep, RateSettings, UpdatePeaksAction

FS = 100
N = FS * 20


class SyncRunner:
    """Stands in for `QThreadPool`: runs each worker immediately on the calling thread."""

    def start(self, runnable: QtCore.QRunnable, /) -> None:
        runnable.run()


@attrs.define
class App:
    """The application under test with a loaded recording, plus what the replaced dialogs recorded."""

    sv_app: SVApp
    messages: list[str]
    warnings_shown: list[str] = attrs.field(factory=list)
    answer: tuple[bool, bool] = (True, False)
    """What the manual-edit warning returns: (proceed, do not show again)."""
    save_answer: Literal["save", "discard", "cancel"] = "discard"
    """What the question about unsaved work returns."""
    save_questions: list[str] = attrs.field(factory=list)
    """The document name of every time that question was asked."""
    chosen_path: Path | None = None
    """What the open and save file dialogs return (`None`: cancelled)."""
    reports: list[tuple[str, tuple[Issue, ...]]] = attrs.field(factory=list)
    """Text and findings of every report shown after reading a project."""
    saved: list[Path] = attrs.field(factory=list)
    """Every file an export reported as written."""

    @property
    def section(self) -> Section:
        return self.sv_app.data.active_section

    def run(self, config: ProcessingConfig | None = None) -> None:
        self.sv_app.run_analysis(config if config is not None else sine_config())

    def click_peak(self, action: UpdatePeaksAction, index: int) -> None:
        """What the plot emits when the user adds or removes a peak by hand."""
        self.sv_app._on_sig_scatter_data_changed(action, np.array([index]))


def sine_config() -> ProcessingConfig:
    """The PPG band-pass with a detector whose result on the 1 Hz sine is known, and a rate that fits 20 s."""
    return attrs.evolve(
        TEMPLATE_PPG_ELGENDI.derive("Sine"),
        detection=PeakDetectionRequest.of(
            PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=40))
        ),
        rate=RateSettings(window_length=10, step=2),
    )


@pytest.fixture
def recording(tmp_path: Path) -> Path:
    """20 s at 100 Hz: a 1 Hz sine and a temperature ramp, with a `time` column for the sampling rate."""
    t = np.arange(N) / FS
    pl.DataFrame({"time": t, "ppg": np.sin(2 * np.pi * t), "temperature": np.linspace(20.0, 30.0, N)}).write_csv(
        tmp_path / "recording.csv"
    )
    return tmp_path / "recording.csv"


@pytest.fixture
def app(qapp: QtWidgets.QApplication, recording: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[App]:
    messages: list[str] = []

    def collect(self: SVGUI, message: str, level: int, record: object, threshold: object = None) -> None:
        if level >= LogLevel.WARNING:  # what the real slot shows in a message box
            messages.append(message)

    # Replaced on the class before the window connects it to the status log.
    monkeypatch.setattr(SVGUI, "maybe_show_error_dialog", collect)

    sv_app = SVApp()
    sv_app.thread_pool = SyncRunner()  # type: ignore[assignment]
    sv_app.close_file()  # builds the controller again, now on the synchronous runner
    under_test = App(sv_app, messages)

    def confirm_manual_edit(config_name: str) -> tuple[bool, bool]:
        under_test.warnings_shown.append(config_name)
        return under_test.answer

    def ask_save_changes(name: str) -> str:
        under_test.save_questions.append(name)
        return under_test.save_answer

    monkeypatch.setattr(sv_app.gui, "confirm_manual_edit", confirm_manual_edit)
    monkeypatch.setattr(sv_app.gui, "ask_save_changes", ask_save_changes)
    monkeypatch.setattr(
        sv_app.gui, "show_issue_report", lambda title, text, issues: under_test.reports.append((text, tuple(issues)))
    )
    monkeypatch.setattr(sv_app, "_ask_open_path", lambda title, file_filter: under_test.chosen_path)
    monkeypatch.setattr(sv_app, "_ask_save_path", lambda title, file_name, file_filter: under_test.chosen_path)
    monkeypatch.setattr(sv_app, "_show_saved", under_test.saved.extend)

    sv_app._on_file_opened(str(recording))
    sv_app.data.update_metadata(signal_col="ppg", info_col="temperature")
    sv_app.read_data()
    sv_app.data.create_section(0, N - 1)
    sv_app.data.set_active_section(sv_app.data.sections.index(1))

    yield under_test

    under_test.save_answer = "discard"
    sv_app.gui.close()
    sv_app.gui.deleteLater()


# --- The warning in front of manual peak edits -------------------------------------------------------------------------


def test_no_warning_on_a_section_without_a_configuration(app: App) -> None:
    app.click_peak("add", 25)
    app.click_peak("add", 125)

    assert app.warnings_shown == []
    assert app.section.peaks_local.to_list() == [25, 125]


def test_the_first_manual_edit_after_each_run_warns(app: App) -> None:
    app.run()
    detected = app.section.peaks_local.to_list()
    assert len(detected) == 20 and app.messages == []

    app.click_peak("add", 3)
    assert app.warnings_shown == ["Sine"]
    assert app.section.peaks_local.to_list() == [3, *detected]

    app.click_peak("remove", detected[-1])
    assert app.warnings_shown == ["Sine"], "not at the second edit"
    assert app.section.manual_peak_edits.removed == [detected[-1]]

    app.run()
    assert app.section.manual_peak_edits.added == [], "Run discards manual edits"
    app.click_peak("add", 3)
    assert app.warnings_shown == ["Sine", "Sine"], "again after the next Run"


def test_cancel_leaves_the_peaks_unchanged(app: App) -> None:
    app.run()
    detected = app.section.peaks_local.to_list()
    app.answer = (False, False)

    app.click_peak("add", 3)
    app.click_peak("remove", detected[0])

    assert app.warnings_shown == ["Sine", "Sine"], "asked again, because nothing was edited"
    assert app.section.peaks_local.to_list() == detected
    assert app.section.manual_peak_edits.added == [] and app.section.manual_peak_edits.removed == []


def test_do_not_show_again_lasts_for_the_session(app: App) -> None:
    app.run()
    app.answer = (True, True)

    app.click_peak("add", 3)
    app.run()
    app.click_peak("add", 3)

    assert app.warnings_shown == ["Sine"]
    assert app.section.manual_peak_edits.added == [3]
    assert not SVApp.__dict__.get("_manual_edit_warning_suppressed", False), "the flag lives on the instance"


def test_do_not_show_again_is_ignored_when_the_edit_is_cancelled(app: App) -> None:
    app.run()
    app.answer = (False, True)

    app.click_peak("add", 3)
    app.click_peak("add", 3)

    assert app.warnings_shown == ["Sine", "Sine"]


def test_clearing_the_peaks_keeps_the_configuration_so_adding_by_hand_warns(app: App) -> None:
    app.run()
    app.sv_app.clear_peaks()

    app.click_peak("add", 25)

    assert app.warnings_shown == ["Sine"]
    assert app.section.peaks_local.to_list() == [25]


def test_find_peaks_in_selection_goes_through_the_same_gate(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    app.run()
    app.sv_app.clear_peaks()
    monkeypatch.setattr(app.sv_app.plot, "get_selection_area", lambda: QtCore.QRectF(1000, -2, 500, 4))
    select(app, sine_config())

    app.answer = (False, False)
    app.sv_app._on_find_peaks_in_selection()
    assert app.section.peaks_local.is_empty()

    app.answer = (True, False)
    app.sv_app._on_find_peaks_in_selection()
    assert app.warnings_shown == ["Sine", "Sine"]
    assert len(app.section.peaks_local) == 5, "one per second inside the 5 s selection"
    assert app.section.manual_peak_edits.added == app.section.peaks_local.to_list()


def select(app: App, config: ProcessingConfig) -> None:
    """Puts `config` into the dock's library and selects it, as if the user had created it."""
    inputs = app.sv_app.gui.dock_parameters.ui
    saved = inputs.store.add_imported(config)
    inputs._reload_configurations(select=saved.id)


def test_update_rate_from_the_dock_reaches_the_active_section(app: App) -> None:
    app.run()
    app.click_peak("add", 3)
    peaks = app.section.peaks_local.to_list()
    select(app, attrs.evolve(sine_config(), name="Shorter", rate=RateSettings(window_length=5, step=1)))

    app.sv_app.gui.dock_parameters.ui.action_update_rate.trigger()

    assert app.section.rate == RateSettings(window_length=5, step=1)
    assert app.section.peaks_local.to_list() == peaks
    assert app.section.manual_peak_edits.added == [3]
    assert app.section.rate_data.height == 16, "5 s windows every second in 20 s"


# --- Projects ----------------------------------------------------------------------------------------------------------


def title(app: App) -> str:
    return app.sv_app.gui.windowTitle()


def analyse(app: App) -> list[int]:
    """Run, one manual edit and a lock on the fixture's section. Returns the peaks."""
    app.run()
    app.click_peak("add", 3)
    app.sv_app._lock_section()
    assert app.section.is_locked
    return app.section.peaks_local.to_list()


def test_a_loaded_recording_is_clean_until_something_is_done(app: App, recording: Path) -> None:
    sv_app = app.sv_app
    assert sv_app.gui.action_save_project.isEnabled() and sv_app.gui.action_export_raw_data.isEnabled()
    assert not sv_app.has_unsaved_changes, "the fixture created its section behind the application's back"
    assert title(app) == "SignalViewer - recording.csv[*]" and not sv_app.gui.isWindowModified()

    app.run()

    assert sv_app.has_unsaved_changes and sv_app.gui.isWindowModified()


def test_creating_and_deleting_a_section_is_unsaved_work(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    sv_app = app.sv_app
    sv_app.data.set_active_section(sv_app.data.base_section_index)
    sv_app.gui.ui.action_create_new_section.setChecked(True)
    monkeypatch.setattr(sv_app.plot, "get_region_bounds", lambda: (100, 899))
    assert sv_app.plot.region_selector is not None
    sv_app.plot.region_selector.setVisible(True)

    sv_app._on_confirm_section()

    assert sv_app.data.sections.rowCount() == 3 and sv_app.has_unsaved_changes
    sv_app._set_dirty(False)
    sv_app.delete_section(sv_app.data.sections.index(2))
    assert sv_app.data.sections.rowCount() == 2 and sv_app.has_unsaved_changes


def test_save_as_then_save_then_open(app: App, tmp_path: Path, recording: Path) -> None:
    sv_app = app.sv_app
    peaks = analyse(app)
    result = app.section.rate_data

    app.chosen_path = None
    assert not sv_app.save_project() and sv_app.has_unsaved_changes, "the file dialog was cancelled"

    app.chosen_path = tmp_path / "analysis"  # typed without the extension
    assert sv_app.save_project()
    project = tmp_path / "analysis.svproj"
    assert project.is_file() and not sv_app.has_unsaved_changes
    assert title(app) == "SignalViewer - analysis.svproj[*]" and not sv_app.gui.isWindowModified()
    assert sv_app.gui.ui.line_edit_active_file.text() == "analysis.svproj"

    # Further saves go to the same file without asking.
    sv_app._unlock_section()
    app.click_peak("add", 7)
    app.chosen_path = tmp_path / "must_not_be_used.svproj"
    assert sv_app.gui.isWindowModified()
    sv_app.gui.action_save_project.trigger()
    assert not sv_app.has_unsaved_changes and not app.chosen_path.exists()

    sv_app._on_close_file()
    assert app.save_questions == [] and not sv_app.data.has_data and title(app) == "SignalViewer"
    assert not sv_app.gui.action_save_project.isEnabled()
    recording.unlink()  # the project needs the recording for other channels only

    app.chosen_path = project
    sv_app.gui.action_open_project.trigger()

    assert app.messages == [] and sv_app.data.has_data and not sv_app.has_unsaved_changes
    [(text, issues)] = app.reports
    assert "was opened. Notes" in text and [issue.severity for issue in issues] == ["info"]
    assert title(app) == "SignalViewer - analysis.svproj[*]"
    assert sv_app.gui.ui.tab_widget_main.currentWidget() is sv_app.gui.ui.tab_edit
    assert sv_app.gui.combo_box_channel.currentText() == "ppg"
    assert [sv_app.gui.combo_box_channel.itemText(i) for i in range(3)] == ["time", "ppg", "temperature"]
    section = app.section
    assert section.section_id.as_num() == 1 and not section.is_locked
    assert sv_app.gui.combo_box_section.currentIndex() == 1
    assert section.peaks_local.to_list() == sorted([*peaks, 7]) and section.manual_peak_edits.added == [3, 7]
    assert section.applied_config is not None and section.applied_config.name == "Sine"
    assert section.rate_data.height == result.height
    assert sv_app.data.active_section_model.df.height == N
    assert sv_app.gui.dock_parameters.isEnabled() and sv_app.gui.combo_box_section.isEnabled()
    assert project.as_posix() in sv_app.recent_data_files.get_recent_files()


def test_a_locked_section_shows_its_results_after_opening(app: App, tmp_path: Path) -> None:
    sv_app = app.sv_app
    analyse(app)
    peak_table, rate_table = app.section.peak_data, app.section.rate_data
    assert sv_app.save_project(tmp_path / "locked.svproj")

    sv_app.close_file()
    assert sv_app.open_project(tmp_path / "locked.svproj")

    assert app.reports == [] and app.section.is_locked
    assert sv_app.data.result_model_peaks.df.equals(peak_table)
    assert sv_app.data.result_model_rate.df.equals(rate_table)
    assert sv_app.gui.ui.table_view_result_rate.model() is sv_app.data.result_model_rate
    assert not sv_app.gui.dock_parameters.isEnabled(), "a locked section cannot be processed"
    assert sv_app.gui.ui.action_unlock_section.isEnabled()


def test_the_manual_edit_warning_knows_a_section_from_a_project(app: App, tmp_path: Path) -> None:
    app.run()
    assert app.sv_app.save_project(tmp_path / "run.svproj")
    app.sv_app.close_file()
    assert app.sv_app.open_project(tmp_path / "run.svproj")

    app.click_peak("add", 3)

    assert app.warnings_shown == ["Sine"]
    assert app.sv_app.has_unsaved_changes


@pytest.mark.parametrize("answer", ["save", "discard", "cancel"])
def test_closing_with_unsaved_work_asks(app: App, tmp_path: Path, answer: Literal["save", "discard", "cancel"]) -> None:
    sv_app = app.sv_app
    app.run()
    app.save_answer = answer
    app.chosen_path = tmp_path / "asked.svproj"

    sv_app.gui.ui.action_close_file.trigger()

    assert app.save_questions == ["recording.csv"]
    assert sv_app.data.has_data == (answer == "cancel")
    assert (tmp_path / "asked.svproj").exists() == (answer == "save")


def test_a_cancelled_or_failed_save_keeps_the_file_open(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sv_app = app.sv_app
    app.run()
    app.save_answer = "save"

    app.chosen_path = None  # the file dialog of the save is cancelled
    sv_app._on_close_file()
    assert sv_app.data.has_data and sv_app.has_unsaved_changes

    def no_space(path: Path, contents: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("signal_viewer.sv_app.write_project", no_space)
    app.chosen_path = tmp_path / "full.svproj"
    sv_app._on_close_file()

    assert sv_app.data.has_data and sv_app.has_unsaved_changes
    assert len(app.messages) == 1 and "was not saved" in app.messages[0] and "No space left" in app.messages[0]


def test_every_way_to_replace_the_loaded_state_asks_first(app: App, tmp_path: Path, recording: Path) -> None:
    sv_app = app.sv_app
    app.run()
    app.save_answer = "cancel"
    app.chosen_path = recording
    sv_app.recent_data_files.add_file(str(recording))
    event = QtGui.QCloseEvent()

    sv_app._on_open_file()
    sv_app._on_open_project()
    sv_app._open_recent_file(sv_app.recent_data_files.index(0))
    sv_app.read_data()
    sv_app.gui.closeEvent(event)

    assert len(app.save_questions) == 5 and not event.isAccepted()
    assert sv_app.data.has_data and len(app.section.peaks_local) == 20, "nothing was discarded"


def test_load_data_again_discards_the_sections_after_asking(app: App) -> None:
    app.run()
    app.save_answer = "discard"

    app.sv_app.read_data()

    assert app.save_questions == ["recording.csv"]
    assert app.sv_app.data.sections.rowCount() == 1 and not app.sv_app.has_unsaved_changes


def test_load_data_is_refused_when_a_project_lost_its_recording(app: App, tmp_path: Path, recording: Path) -> None:
    sv_app = app.sv_app
    app.run()
    assert sv_app.save_project(tmp_path / "kept.svproj")
    sv_app.close_file()
    recording.unlink()
    assert sv_app.open_project(tmp_path / "kept.svproj")

    sv_app.read_data()
    sv_app.gui.combo_box_channel.setCurrentText("temperature")

    assert len(app.messages) == 2
    assert "cannot be loaded again" in app.messages[0]
    assert "Channel 'temperature' could not be loaded" in app.messages[1]
    assert sv_app.data.sections.rowCount() == 2 and len(app.section.peaks_local) == 20, "the stored state stays"
    assert sv_app.gui.combo_box_channel.currentText() == "ppg", "the dropdown falls back to the active channel"


def test_open_file_routes_a_project_by_its_extension(app: App, tmp_path: Path) -> None:
    sv_app = app.sv_app
    app.run()
    assert sv_app.save_project(tmp_path / "routed.svproj")
    sv_app.close_file()

    app.chosen_path = tmp_path / "routed.svproj"
    sv_app._on_open_file()
    assert sv_app.data.has_data and sv_app._project_path == tmp_path / "routed.svproj"

    sv_app._open_recent_file(sv_app.recent_data_files.index(0))
    assert sv_app.data.has_data and len(app.section.peaks_local) == 20


def test_a_project_with_errors_is_not_opened_and_nothing_is_closed(app: App, tmp_path: Path) -> None:
    app.run()
    (tmp_path / "broken.svproj").write_text("not an archive")

    assert not app.sv_app.open_project(tmp_path / "broken.svproj")

    [(text, issues)] = app.reports
    assert text == "'broken.svproj' cannot be opened." and issues[0].severity == "error"
    assert app.sv_app.data.has_data and len(app.section.peaks_local) == 20


def test_export_configuration_of_the_active_section(app: App, tmp_path: Path) -> None:
    sv_app = app.sv_app
    assert sv_app.export_configuration(tmp_path / "none.json") is None
    assert len(app.messages) == 1 and "has no configuration to export" in app.messages[0]

    app.run()
    select(app, attrs.evolve(sine_config(), name="Shorter", rate=RateSettings(window_length=5, step=1)))
    sv_app.gui.dock_parameters.ui.action_update_rate.trigger()
    app.chosen_path = tmp_path / "exported.json"
    sv_app.gui.action_export_configuration.trigger()

    assert app.saved == [tmp_path / "exported.json"]
    result = read_config_file(tmp_path / "exported.json")
    assert result.issues == () and result.config is not None
    assert result.config.name == "Sine", "the configuration the section was run with"
    assert result.config.rate == RateSettings(window_length=5, step=1), "with the section's current rate settings"


def test_export_session_state_and_raw_data(app: App, tmp_path: Path) -> None:
    sv_app = app.sv_app
    analyse(app)

    assert sv_app.export_session(tmp_path / "session.json") == tmp_path / "session.json"
    assert sv_app.export_raw_data(tmp_path / "raw.arrow") == tmp_path / "raw.arrow"
    assert sv_app.export_raw_data(tmp_path / "raw.csv") == tmp_path / "raw.csv"

    session = json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))
    [channel] = session["channels"]
    assert channel["column"] == "ppg" and channel["sections"][0]["locked"]
    assert channel["sections"][0]["configuration"]["name"] == "Sine"
    assert channel["sections"][0]["manual_peak_edits"] == {"added": [3], "removed": []}
    raw = pl.read_ipc(tmp_path / "raw.arrow")
    assert raw.columns == [INDEX_COL, "ppg", "temperature"] and raw.height == N
    assert pl.read_csv(tmp_path / "raw.csv").get_column("ppg").to_list() == pytest.approx(raw.get_column("ppg").to_list())
    assert app.saved == [tmp_path / "session.json", tmp_path / "raw.arrow", tmp_path / "raw.csv"]
    assert read_project(tmp_path / "session.json").contents is None, "a session export is not a project"


def test_the_file_menu_holds_the_project_and_export_actions(app: App) -> None:
    gui = app.sv_app.gui
    entries = [a.text() for a in gui.ui.menu_file.actions() if not a.isSeparator()]
    exports = [a.text() for a in gui.menu_export.actions() if not a.isSeparator()]

    assert entries[:5] == ["Open File...", "Open Project...", "Save Project", "Save Project As...", "Export"]
    assert exports == [
        "Results to Excel...",
        "Results to CSV...",
        "Configuration of Active Section...",
        "Session State...",
        "Raw Data of Active Channel...",
    ]
    assert gui.action_save_project.shortcut().toString() == "Ctrl+S"


# --- The section dropdown and the section commands of the toolbar ------------------------------------------------------


def choose_section(app: App, row: int) -> None:
    """What the section dropdown does when the user picks the entry at `row`."""
    combo = app.sv_app.gui.combo_box_section
    combo.setCurrentIndex(row)
    combo.activated.emit(row)


def test_the_dropdown_lists_the_sections_and_shows_the_active_one(app: App) -> None:
    combo = app.sv_app.gui.combo_box_section
    names = [section.section_id.pretty_name() for section in app.sv_app.data.sections.all_sections]

    assert [combo.itemText(row) for row in range(combo.count())] == names and len(names) == 2
    assert combo.isEnabled()
    assert combo.currentIndex() == 1, "the fixture made its section active behind the window's back"


def test_choosing_an_entry_makes_that_section_active(app: App) -> None:
    sv_app = app.sv_app

    choose_section(app, 0)
    assert app.section is sv_app.data.get_base_section()
    assert not sv_app.gui.dock_parameters.isEnabled(), "the base section cannot be processed"

    choose_section(app, 1)
    assert app.section.section_id.as_num() == 1 and sv_app.gui.dock_parameters.isEnabled()


def test_the_dropdown_follows_region_clicks_new_and_removed_sections(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    sv_app = app.sv_app
    combo = sv_app.gui.combo_box_section
    base = sv_app.data.get_base_section()

    sv_app.plot.sig_section_clicked.emit(base)
    assert app.section is base and combo.currentIndex() == 0

    sv_app.gui.ui.action_create_new_section.setChecked(True)
    monkeypatch.setattr(sv_app.plot, "get_region_bounds", lambda: (100, 899))
    assert sv_app.plot.region_selector is not None
    sv_app.plot.region_selector.setVisible(True)
    sv_app.gui.ui.action_confirm_section.trigger()
    assert combo.count() == 3 and combo.currentIndex() == 2
    assert app.section.section_id.as_num() == 2

    sv_app.gui.ui.action_remove_section.trigger()
    assert combo.count() == 2 and combo.currentIndex() == 0
    assert app.section is base, "Remove Section deleted the active section, not another one"


def test_show_section_summary_shows_the_active_section(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    shown: list[str] = []
    monkeypatch.setattr(app.sv_app.gui, "show_section_summary_box", lambda summary: shown.append(summary["name"]))

    app.sv_app.gui.action_show_section_summary.trigger()

    assert shown == [app.section.get_summary()["name"]]


def test_confirm_and_cancel_are_shown_only_while_a_section_is_being_selected(app: App) -> None:
    sv_app = app.sv_app
    callout = sv_app.gui.section_callout
    confirm, cancel = sv_app.gui.ui.action_confirm_section, sv_app.gui.ui.action_cancel_section
    assert not confirm.isVisible() and not cancel.isVisible() and callout.isHidden()

    choose_section(app, 0)
    sv_app.gui.ui.action_create_new_section.setChecked(True)
    assert confirm.isVisible() and cancel.isVisible() and not callout.isHidden()

    cancel.trigger()
    assert not confirm.isVisible() and not cancel.isVisible() and callout.isHidden()
    assert not sv_app.gui.ui.action_create_new_section.isChecked()
    assert sv_app.data.sections.rowCount() == 2, "nothing was created"


def test_confirm_and_cancel_open_under_the_new_section_button(app: App) -> None:
    gui = app.sv_app.gui
    callout = gui.section_callout
    assert gui.tb_sections.actions() and gui.ui.action_confirm_section not in gui.tb_sections.actions()
    assert gui.ui.action_cancel_section not in gui.tb_sections.actions(), "the toolbar does not change width"
    anchor = gui.tb_sections.widgetForAction(gui.ui.action_create_new_section)

    def expected_x() -> int:
        """Left-aligned with the button, moved left as far as needed to stay inside the window."""
        below = anchor.mapTo(gui, QtCore.QPoint(0, anchor.height()))
        return max(0, min(below.x(), gui.width() - callout.width()))

    gui.show()
    QtWidgets.QApplication.processEvents()
    try:
        choose_section(app, 0)
        gui.ui.action_create_new_section.setChecked(True)
        QtWidgets.QApplication.processEvents()
        below = anchor.mapTo(gui, QtCore.QPoint(0, anchor.height()))
        assert callout.isVisible()
        assert callout.x() == expected_x() and 0 < callout.y() - below.y() <= 8
        assert callout.btn_confirm.defaultAction() is gui.ui.action_confirm_section

        # The offscreen screen is small and its font wide, so the panel often has to move left: check both rules.
        for width in (gui.width() - 100, gui.width() - 300):
            gui.resize(width, gui.height())
            QtWidgets.QApplication.processEvents()
            assert callout.x() == expected_x(), "follows the button and the window edge"
    finally:
        gui.ui.action_cancel_section.trigger()
        gui.hide()


def test_escape_cancels_the_new_section(app: App) -> None:
    from PySide6.QtTest import QTest

    gui = app.sv_app.gui
    gui.show()
    gui.activateWindow()
    assert QTest.qWaitForWindowActive(gui)
    try:
        choose_section(app, 0)
        gui.ui.action_create_new_section.setChecked(True)
        QTest.keyClick(gui, QtCore.Qt.Key.Key_Escape)
        assert gui.section_callout.isHidden() and not gui.ui.action_create_new_section.isChecked()
        assert app.sv_app.data.sections.rowCount() == 2, "nothing was created"
    finally:
        gui.hide()


def test_the_section_commands_need_the_graph_page_and_the_dropdown_does_not(app: App) -> None:
    gui = app.sv_app.gui
    assert gui.ui.tab_widget_main.currentWidget() is gui.ui.tab_edit and gui.tb_sections.isEnabled()

    gui.switch_to(gui.ui.tab_export)
    assert not gui.tb_sections.isEnabled() and gui.combo_box_section.isEnabled()
    choose_section(app, 0)
    assert app.section is app.sv_app.data.get_base_section(), "sections can be switched on the Results page"

    gui.switch_to(gui.ui.tab_edit)
    assert gui.tb_sections.isEnabled()


def test_closing_the_file_empties_and_disables_the_section_controls(app: App) -> None:
    gui = app.sv_app.gui

    app.sv_app.close_file()

    assert gui.combo_box_section.count() == 0 and not gui.combo_box_section.isEnabled()
    assert not gui.tb_sections.isEnabled()
    gui.combo_box_section.activated.emit(0)  # nothing to activate
    assert not app.sv_app.data.has_data
