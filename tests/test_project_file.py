"""
Tests for the project file (`sv_data.project_file`) and the two `DataController` methods that use it.

`analysed` builds the state most tests start from: two channels of a CSV recording with four sections that cover
every way a section can look (run, edited by hand and locked; run and peaks cleared; peaks set by hand only; run with
other rate settings). A project written from it is read into a second controller and compared part by part.

The issue tests damage a written project member by member with `rewrite` and check what the reader reports and what
it still restores.
"""

import datetime as dt
import io
import json
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import attrs
import numpy as np
import polars as pl
import pytest
from loguru import logger
from PySide6 import QtCore

from signal_viewer.constants import INDEX_COL, IS_MANUAL_COL, IS_MARKER_COL, IS_PEAK_COL, TIMESTAMP_COL
from signal_viewer.enum_defs import (
    PeakDetectionAlgorithm,
    PeakRefinementMethod,
    RateComputationMethod,
    SectionChange,
)
from signal_viewer.sv_data.data_controller import DataController
from signal_viewer.sv_data.processing_config import TEMPLATE_PPG_ELGENDI, Issue, ProcessingConfig
from signal_viewer.sv_data.project_file import (
    PROJECT_FORMAT_VERSION,
    PROJECT_MEMBER,
    SESSION_FORMAT_VERSION,
    SESSION_MEMBER,
    ProjectContents,
    read_project,
    read_project_configurations,
    schema_from_columns,
    session_to_dict,
    write_project,
)
from signal_viewer.sv_data.section import Section
from signal_viewer.type_defs import PeakDetectionRequest, PeaksLocalMaxima, PeakStep, RateSettings

FS = 100
N = FS * 40


class SyncRunner:
    """Stands in for `QThreadPool`: runs each worker immediately on the calling thread."""

    def start(self, runnable: QtCore.QRunnable, /) -> None:
        runnable.run()


def sine_config(name: str = "Sine", **changes: Any) -> ProcessingConfig:
    """The PPG band-pass with a detector whose result on a 1 Hz sine is known, and a rate that fits 20 s."""
    changes.setdefault("rate", RateSettings(window_length=10, step=2))
    return attrs.evolve(
        TEMPLATE_PPG_ELGENDI.derive(name),
        detection=PeakDetectionRequest.of(
            PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=40))
        ),
        **changes,
    )


@pytest.fixture
def recording(tmp_path: Path) -> Path:
    """40 s at 100 Hz: two sines, a temperature ramp and a text column, with `time` for the sampling rate."""
    t = np.arange(N) / FS
    pl.DataFrame(
        {
            "time": t,
            "PPG A": np.sin(2 * np.pi * t),
            "PPG B": np.sin(2 * np.pi * 1.25 * t),
            "Temp": np.linspace(20.0, 30.0, N),
            "Label": ["rest"] * (N // 2) + ["active"] * (N - N // 2),
        }
    ).write_csv(tmp_path / "recording.csv")
    return tmp_path / "recording.csv"


def new_controller() -> DataController:
    return DataController(thread_pool=SyncRunner())  # type: ignore[arg-type]


def add_section(dc: DataController, start: int, stop: int) -> Section:
    dc.create_section(start, stop)
    dc.set_active_section(dc.sections.index(dc.sections.rowCount() - 1))
    return dc.active_section


@pytest.fixture
def analysed(recording: Path) -> DataController:
    """
    Channel "PPG A": section 1 run, edited by hand and locked; section 2 run, peaks cleared; section 3 peaks by hand.
    Channel "PPG B": section 1 run with a 5 s rate window, left unlocked and active.
    """
    dc = new_controller()
    dc.open_file(recording)
    dc.update_metadata(signal_col="PPG A", info_col="Temp")
    dc.load_data()

    first = add_section(dc, 0, 1999)
    dc.run_config(sine_config())
    dc.update_peaks("remove", np.array([first.peaks_local[-1]]))
    dc.update_peaks("add", np.array([3]))
    dc.lock_active()
    assert first.is_locked

    add_section(dc, 2000, 2999)
    dc.run_config(sine_config("Cleared"))
    dc.clear_peaks()

    add_section(dc, 3000, 3999)
    dc.update_peaks("add", np.array([50, 250, 450, 650, 850]))
    dc.update_rate(RateSettings(method=RateComputationMethod.Instantaneous))

    dc.set_active_channel("PPG B")
    add_section(dc, 500, 2499)
    dc.run_config(sine_config("Short window", rate=RateSettings(window_length=5, step=1)))
    return dc


def save(dc: DataController, path: Path) -> Path:
    write_project(path, dc.snapshot_project(path))
    return path


def opened(path: Path) -> DataController:
    result = read_project(path)
    assert result.contents is not None, result.issues
    dc = new_controller()
    dc.load_project(result.contents)
    return dc


@pytest.fixture
def project(analysed: DataController, tmp_path: Path) -> Path:
    return save(analysed, tmp_path / "analysis.svproj")


type Change = Callable[[dict[str, bytes]], None]


def rewrite(path: Path, change: Change) -> None:
    """Rewrites the archive at `path` after `change` edited its members (name to bytes) in place."""
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    change(members)
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)


def remove(*names: str) -> Change:
    """A `rewrite` change that takes members out of the archive."""

    def apply(members: dict[str, bytes]) -> None:
        for name in names:
            del members[name]

    return apply


def replace(name: str, content: bytes) -> Change:
    """A `rewrite` change that replaces the content of one member."""

    def apply(members: dict[str, bytes]) -> None:
        members[name] = content

    return apply


def edit_json(member: str, change: Callable[[dict[str, Any]], object]) -> Change:
    """A `rewrite` change that edits one JSON member."""

    def apply(members: dict[str, bytes]) -> None:
        data = json.loads(members[member])
        change(data)
        members[member] = json.dumps(data).encode()

    return apply


def severities(issues: tuple[Issue, ...]) -> list[str]:
    return [issue.severity for issue in issues]


@pytest.fixture
def errors() -> Iterator[list[str]]:
    """Messages logged at error level while the test runs."""
    collected: list[str] = []
    sink = logger.add(lambda message: collected.append(message.record["message"]), level="ERROR")
    yield collected
    logger.remove(sink)


# --- Layout ------------------------------------------------------------------------------------------------------------


def test_the_archive_holds_the_documented_members(project: Path) -> None:
    with zipfile.ZipFile(project) as archive:
        names = sorted(archive.namelist())
        compression = {info.compress_type for info in archive.infolist()}

    assert names == [
        "configurations/ch00_s001.json",
        "configurations/ch00_s002.json",
        "configurations/ch01_s001.json",
        "data/ch00.arrow",
        "data/ch01.arrow",
        "project.json",
        "results/ch00_s001_peaks.arrow",
        "results/ch00_s001_rate.arrow",
        "sections/ch00_s001.arrow",
        "sections/ch00_s002.arrow",
        "sections/ch00_s003.arrow",
        "sections/ch01_s001.arrow",
        "session.json",
    ]
    assert compression == {zipfile.ZIP_STORED}, "the Arrow members are compressed themselves"
    assert not project.with_name(project.name + ".tmp").exists()


def test_the_members_are_readable_without_the_application(project: Path, recording: Path) -> None:
    with zipfile.ZipFile(project) as archive:
        header = json.loads(archive.read("project.json"))
        session = json.loads(archive.read("session.json"))
        raw = pl.read_ipc(archive.open("data/ch00.arrow"))
        section = pl.read_ipc(archive.open("sections/ch00_s001.arrow"))
        configuration = json.loads(archive.read("configurations/ch00_s001.json"))

    assert header["format"] == "signal-viewer/project" and header["format_version"] == PROJECT_FORMAT_VERSION
    assert header["source_file"] == {
        "name": "recording.csv",
        "path": recording.resolve().as_posix(),
        "relative_path": "recording.csv",
        "size_bytes": recording.stat().st_size,
    }
    assert header["metadata"] == {
        "sampling_rate": FS,
        "info_column": "Temp",
        "columns": {"time": "Float64", "PPG A": "Float64", "PPG B": "Float64", "Temp": "Float64", "Label": "String"},
    }
    assert session["active"] == {"channel": "PPG B", "section": 1}
    assert [channel["column"] for channel in session["channels"]] == ["PPG A", "PPG B"]
    first = session["channels"][0]["sections"][0]
    assert first["bounds"] == [0, 1999] and first["locked"] and first["peaks_detected"]
    assert first["manual_peak_edits"] == {"added": [3], "removed": [1927]}
    assert first["rate"] == {"method": "rolling_window", "window_length": 10, "step": 2, "incomplete_windows": "drop"}
    assert raw.columns == [INDEX_COL, "ppg_a", "temp"] and raw.height == N
    assert section.columns == ["ppg_a_processed", IS_PEAK_COL, IS_MANUAL_COL] and section.height == 2000
    assert section.filter(pl.col(IS_MANUAL_COL) != 0).get_column(IS_MANUAL_COL).to_list() == [1, -1]
    assert configuration["name"] == "Sine" and configuration["rate"] == first["rate"]


# --- Round trip --------------------------------------------------------------------------------------------------------


def assert_same_section(restored: Section, original: Section) -> None:
    name = original.section_id
    assert restored.section_id == name
    assert restored.global_bounds == original.global_bounds, name
    assert restored.raw_signal.equals(original.raw_signal), name
    assert restored.processed_signal.equals(original.processed_signal), name
    assert restored.peaks_local.to_list() == original.peaks_local.to_list(), name
    assert restored.manual_peak_edits.added == original.manual_peak_edits.added, name
    assert restored.manual_peak_edits.removed == original.manual_peak_edits.removed, name
    assert restored.rate == original.rate, name
    assert restored.is_locked == original.is_locked, name
    assert restored.peaks_detected == original.peaks_detected, name
    assert restored.is_filtered == original.is_filtered, name
    assert restored.peak_data.equals(original.peak_data), name
    assert restored.rate_data.equals(original.rate_data), name
    assert restored.get_summary() == original.get_summary(), name
    assert restored.marker_ranges() == original.marker_ranges(), name
    if original.applied_config is None:
        assert restored.applied_config is None, name
    else:
        assert restored.applied_config is not None, name
        assert attrs.evolve(restored.applied_config, environment={}) == attrs.evolve(
            original.applied_config, environment={}
        ), name


def assert_same_state(restored: DataController, original: DataController) -> None:
    assert restored.channels == original.channels
    assert restored.loaded_channels == original.loaded_channels
    assert restored.active_channel == original.active_channel
    assert restored.active_section.section_id == original.active_section.section_id
    assert restored.metadata.sampling_rate == original.metadata.sampling_rate
    assert restored.metadata.info_column == original.metadata.info_column
    for column in original.loaded_channels:
        mine, theirs = restored._channels[column], original._channels[column]
        assert mine.base_section.data.equals(theirs.base_section.data), column
        assert mine.base_section.is_locked
        assert len(mine.sections.all_sections) == len(theirs.sections.all_sections), column
        for a, b in zip(mine.sections.editable_sections, theirs.sections.editable_sections, strict=True):
            assert_same_section(a, b)


def test_a_project_restores_every_channel_and_section(analysed: DataController, project: Path) -> None:
    result = read_project(project)

    assert result.issues == ()
    restored = new_controller()
    assert result.contents is not None
    restored.load_project(result.contents)
    assert_same_state(restored, analysed)

    first, cleared, by_hand = restored._channels["PPG A"].sections.editable_sections
    assert first.is_locked and first.manual_peak_edits.added == [3] and len(first.peaks_local) == 20
    assert first.rate_data.height == 6 and "temp_mean" in first.rate_data.columns, "the locked result, with info"
    assert cleared.applied_config is not None and cleared.peaks_local.is_empty() and not cleared.peaks_detected
    assert by_hand.applied_config is None and by_hand.peaks_local.to_list() == [50, 250, 450, 650, 850]
    assert by_hand.rate.method == RateComputationMethod.Instantaneous and by_hand.rate_data.height == 1000
    other = restored.active_section
    assert other.signal_name == "ppg_b" and other.rate == RateSettings(window_length=5, step=1)


def test_opening_emits_what_loading_a_file_emits(project: Path) -> None:
    contents = read_project(project).contents
    assert contents is not None
    dc = new_controller()
    order: list[str] = []
    dc.sig_new_metadata.connect(lambda _: order.append("metadata"))
    dc.sig_new_data.connect(lambda: order.append("data"))
    dc.sig_channel_changed.connect(lambda channel: order.append(f"channel {channel.file_column}"))
    dc.sig_active_section_changed.connect(lambda section: order.append(f"section {section.section_id.as_num()}"))

    dc.load_project(contents)

    assert order == ["metadata", "data", "channel PPG B", "section 1"]
    assert dc.active_section_model.df.height == 2000


def test_a_restored_project_can_be_edited_and_saved_again(project: Path, tmp_path: Path) -> None:
    dc = opened(project)
    changes: list[SectionChange] = []
    dc.sig_section_changed.connect(lambda _, flags: changes.append(flags))

    dc.update_peaks("add", np.array([7]))
    dc.lock_active()
    dc.set_active_channel("PPG A")
    dc.set_active_section(dc.sections.index(1))
    dc.unlock_active()
    dc.run_config(sine_config("Again"))

    again = opened(save(dc, tmp_path / "second.svproj"))
    assert_same_state(again, dc)
    assert again._channels["PPG B"].sections.editable_sections[0].manual_peak_edits.added == [7]
    rerun = again.active_section
    assert rerun.applied_config is not None and rerun.applied_config.name == "Again"
    assert not rerun.is_locked and len(rerun.peaks_local) == 20 and rerun.manual_peak_edits.added == []


def test_opening_computes_nothing_but_the_rate_preview(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object, **__: object) -> None:
        raise AssertionError("opening a project must not process or detect")

    monkeypatch.setattr("signal_viewer.sv_data.section.filter_signal", fail)
    monkeypatch.setattr("signal_viewer.sv_data.section.run_peak_steps", fail)
    monkeypatch.setattr("signal_viewer.sv_data.section.compute_peak_data", fail)

    dc = opened(project)

    assert len(dc._channels["PPG A"].sections.editable_sections[0].peaks_local) == 20


def test_a_template_run_as_is_is_stored_with_the_versions_of_the_save(recording: Path, tmp_path: Path) -> None:
    dc = new_controller()
    dc.open_file(recording)
    dc.update_metadata(signal_col="PPG A", info_col="Temp")
    dc.load_data()
    add_section(dc, 0, 1999)
    dc.run_config(TEMPLATE_PPG_ELGENDI)
    assert TEMPLATE_PPG_ELGENDI.environment == {}

    path = save(dc, tmp_path / "template.svproj")

    with zipfile.ZipFile(path) as archive:
        stored = json.loads(archive.read("configurations/ch00_s001.json"))
    assert stored["id"] == "template.ppg_elgendi" and "signal_viewer" in stored["environment"]
    restored = opened(path).sections.editable_sections[0].applied_config
    assert restored is not None and restored.is_template and restored.same_recipe(TEMPLATE_PPG_ELGENDI)


def test_an_untouched_section_is_stored_as_its_bounds(recording: Path, tmp_path: Path) -> None:
    dc = new_controller()
    dc.open_file(recording)
    dc.update_metadata(signal_col="PPG A", info_col="Temp")
    dc.load_data()
    add_section(dc, 100, 899)

    path = save(dc, tmp_path / "bounds.svproj")

    with zipfile.ZipFile(path) as archive:
        assert not any(name.startswith(("sections/", "configurations/")) for name in archive.namelist())
    result = read_project(path)
    assert result.issues == ()
    section = opened(path).sections.editable_sections[0]
    assert section.global_bounds == (100, 899) and section.is_pristine and not section.is_locked


def test_the_session_export_holds_the_configurations_and_no_data(analysed: DataController) -> None:
    exported = session_to_dict(analysed.snapshot_project().session)

    assert json.loads(json.dumps(exported)) == exported, "plain JSON"
    assert exported["format"] == "signal-viewer/session" and exported["active"] == {"channel": "PPG B", "section": 1}
    first, cleared, by_hand = exported["channels"][0]["sections"]
    assert first["configuration"]["name"] == "Sine" and first["manual_peak_edits"]["added"] == [3]
    assert cleared["configuration"]["name"] == "Cleared" and not cleared["peaks_detected"]
    assert by_hand["configuration"] is None and by_hand["rate"]["method"] == "instantaneous"
    assert "frame" not in first and "data" not in exported["channels"][0]


def test_the_configurations_of_a_project_can_be_listed_for_import(project: Path, tmp_path: Path) -> None:
    found = read_project_configurations(project)

    assert [label for label, _ in found] == [
        "analysis.svproj, PPG A, section 1",
        "analysis.svproj, PPG A, section 2",
        "analysis.svproj, PPG B, section 1",
    ]
    assert [result.config.name for _, result in found if result.config] == ["Sine", "Cleared", "Short window"]

    (tmp_path / "text.svproj").write_text("not a zip")
    [(label, result)] = read_project_configurations(tmp_path / "text.svproj")
    assert label == "text.svproj" and result.config is None and severities(result.issues) == ["error"]


def test_sections_sharing_a_configuration_are_listed_once(recording: Path, tmp_path: Path) -> None:
    dc = new_controller()
    dc.open_file(recording)
    dc.update_metadata(signal_col="PPG A", info_col="Temp")
    dc.load_data()
    config = sine_config()
    for start in (0, 2000):
        add_section(dc, start, start + 1999)
        dc.run_config(config)
    add_section(dc, 500, 1499)
    path = save(dc, tmp_path / "shared.svproj")

    assert [label for label, _ in read_project_configurations(path)] == ["shared.svproj, PPG A, section 1"]

    rewrite(path, remove("configurations/ch00_s001.json", "configurations/ch00_s002.json"))
    for _, result in read_project_configurations(path):
        assert result.config is None and "The member is missing" in result.issues[0].message


# --- Errors: the project is not opened ---------------------------------------------------------------------------------


def test_a_file_that_is_not_an_archive_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "text.svproj").write_text("not a zip")

    result = read_project(tmp_path / "text.svproj")

    assert result.contents is None and not result.ok
    assert severities(result.issues) == ["error"] and "Not a project file" in result.issues[0].message
    assert read_project(tmp_path / "missing.svproj").contents is None


@pytest.mark.parametrize("member", [PROJECT_MEMBER, SESSION_MEMBER])
def test_a_missing_or_malformed_description_is_an_error(project: Path, member: str) -> None:
    rewrite(project, replace(member, b"{ not json"))
    malformed = read_project(project)
    rewrite(project, remove(member))
    missing = read_project(project)

    assert malformed.contents is None and "Not readable as JSON" in malformed.issues[0].message
    assert missing.contents is None and missing.issues[0] == Issue("error", member, "The member is missing from the archive.")


def test_another_format_or_a_newer_version_is_an_error(project: Path) -> None:
    rewrite(project, edit_json(PROJECT_MEMBER, lambda data: data.update(format="something/else")))
    wrong_format = read_project(project)
    rewrite(project, edit_json(PROJECT_MEMBER, lambda data: data.update(format="signal-viewer/project")))
    rewrite(project, edit_json(SESSION_MEMBER, lambda data: data.update(format_version=SESSION_FORMAT_VERSION + 1)))
    newer = read_project(project)

    assert wrong_format.contents is None and "Not a project file" in wrong_format.issues[0].message
    assert newer.contents is None
    assert newer.issues[0].path == "session.json: format_version" and "newer application" in newer.issues[0].message


def test_missing_or_unreadable_raw_data_is_an_error(project: Path) -> None:
    rewrite(project, replace("data/ch01.arrow", b"garbage"))
    unreadable = read_project(project)
    rewrite(project, remove("data/ch01.arrow"))
    missing = read_project(project)

    for result in (unreadable, missing):
        assert result.contents is None
        assert severities(result.issues) == ["error"] and result.issues[0].path == "data/ch01.arrow"
        assert "channel 'PPG B' cannot be loaded" in result.issues[0].message


def test_a_project_without_a_sampling_rate_or_a_channel_is_an_error(project: Path) -> None:
    rewrite(project, edit_json(PROJECT_MEMBER, lambda data: data["metadata"].update(sampling_rate=0)))
    assert read_project(project).contents is None

    rewrite(project, edit_json(PROJECT_MEMBER, lambda data: data["metadata"].update(sampling_rate=FS)))
    rewrite(project, edit_json(SESSION_MEMBER, lambda data: data.update(channels=[])))
    result = read_project(project)
    assert result.contents is None and result.issues[0].message == "The project holds no channel."


# --- Warnings: a section is restored in a reduced form -----------------------------------------------------------------


def test_a_missing_section_frame_restores_the_bounds_only(project: Path) -> None:
    rewrite(project, remove("sections/ch00_s001.arrow"))

    result = read_project(project)

    assert severities(result.issues) == ["warning"]
    assert result.issues[0].path == "sections/ch00_s001.arrow" and "bounds only" in result.issues[0].message
    first, cleared, _ = opened(project)._channels["PPG A"].sections.editable_sections
    assert first.global_bounds == (0, 1999) and first.is_pristine and not first.is_locked
    assert first.rate == RateSettings(window_length=10, step=2), "the rate settings are kept"
    assert cleared.applied_config is not None, "the other sections are untouched"


def test_a_section_frame_that_does_not_match_the_bounds_restores_the_bounds_only(project: Path) -> None:
    with zipfile.ZipFile(project) as archive:
        frame = pl.read_ipc(archive.open("sections/ch01_s001.arrow"))
    shortened = io.BytesIO()
    frame.head(10).write_ipc(shortened)
    rewrite(project, replace("sections/ch01_s001.arrow", shortened.getvalue()))

    result = read_project(project)

    assert severities(result.issues) == ["warning"]
    assert "10 rows do not match the bounds 500 to 2499" in result.issues[0].message
    assert opened(project).active_section.is_pristine


def test_a_locked_section_without_its_result_is_restored_unlocked(project: Path) -> None:
    rewrite(project, remove("results/ch00_s001_rate.arrow"))

    result = read_project(project)

    assert severities(result.issues) == ["warning"] and "restored unlocked" in result.issues[0].message
    first = opened(project)._channels["PPG A"].sections.editable_sections[0]
    assert not first.is_locked and len(first.peaks_local) == 20 and first.manual_peak_edits.added == [3]
    assert first.applied_config is not None and first.rate_data.height == 6, "the rate is computed from the peaks"
    assert first.peak_data.is_empty()


def test_a_section_with_unusable_bounds_is_skipped(project: Path) -> None:
    def change(data: dict[str, Any]) -> None:
        data["channels"][0]["sections"][1]["bounds"] = [3000, N + 5]

    rewrite(project, edit_json(SESSION_MEMBER, change))

    result = read_project(project)

    assert severities(result.issues) == ["warning"] and "the section is skipped" in result.issues[0].message
    sections = opened(project)._channels["PPG A"].sections.editable_sections
    assert [section.global_bounds for section in sections] == [(0, 1999), (3000, 3999)]


def test_an_unusable_configuration_keeps_signal_peaks_and_results(project: Path, tmp_path: Path) -> None:
    def change(data: dict[str, Any]) -> None:
        data["peak_detection"]["steps"][0]["method"] = "a_method_of_the_future"
        data["future_field"] = {"kept": True}

    rewrite(project, edit_json("configurations/ch00_s001.json", change))
    with zipfile.ZipFile(project) as archive:
        stored = json.loads(archive.read("configurations/ch00_s001.json"))

    result = read_project(project)

    assert set(severities(result.issues)) == {"warning"}
    assert any("a_method_of_the_future" in issue.message for issue in result.issues)
    assert "cannot be used by this version" in result.issues[-1].message
    dc = opened(project)
    first = dc._channels["PPG A"].sections.editable_sections[0]
    assert first.applied_config is None and first.unreadable_config == stored
    assert first.is_locked and len(first.peaks_local) == 20 and first.rate_data.height == 6
    assert first.is_filtered and first.manual_peak_edits.added == [3]

    # Saving again writes the stored configuration back unchanged ...
    again = save(dc, tmp_path / "again.svproj")
    with zipfile.ZipFile(again) as archive:
        assert json.loads(archive.read("configurations/ch00_s001.json")) == stored

    # ... until the section is processed with a configuration this version knows.
    dc.set_active_channel("PPG A")
    dc.set_active_section(dc.sections.index(1))
    dc.unlock_active()
    dc.run_config(sine_config("Replacement"))
    assert dc.active_section.unreadable_config is None
    with zipfile.ZipFile(save(dc, again)) as archive:
        assert json.loads(archive.read("configurations/ch00_s001.json"))["name"] == "Replacement"


def test_a_version_1_configuration_in_a_project_opens_with_its_steps(project: Path) -> None:
    """A project saved before detection steps existed: one detector per configuration, no `steps`."""

    def change(data: dict[str, Any]) -> None:
        data["format_version"] = 1
        data["peak_detection"] = data["peak_detection"]["steps"][0]

    rewrite(project, edit_json("configurations/ch00_s001.json", change))

    result = read_project(project)

    assert result.issues == (), "the conversion changes no result, so it is not reported on opening"
    first = opened(project)._channels["PPG A"].sections.editable_sections[0]
    assert first.applied_config is not None
    assert [step.method for step in first.applied_config.detection.steps] == [
        PeakDetectionAlgorithm.LocalMaxima,
        PeakRefinementMethod.MergeClosePeaks,
    ]
    assert first.applied_config.detection.steps[1].params == {"min_distance": 40}
    assert first.is_locked and len(first.peaks_local) == 20, "the stored peaks are kept as they are"


def test_configuration_warnings_are_reported_with_their_member(project: Path) -> None:
    def change(data: dict[str, Any]) -> None:
        data["processing"]["filters"][0]["order"] = 99
        data["unknown_field"] = 1

    rewrite(project, edit_json("configurations/ch01_s001.json", change))

    result = read_project(project)

    assert severities(result.issues) == ["warning", "warning"]
    assert {issue.path for issue in result.issues} == {
        "configurations/ch01_s001.json: unknown_field",
        "configurations/ch01_s001.json: processing.filters[0].order",
    }
    config = opened(project).active_section.applied_config
    assert config is not None and config.filters[0]["order"] < 99, "clamped as on import"


def test_unusable_rate_settings_fall_back_to_the_configuration(project: Path) -> None:
    def change(data: dict[str, Any]) -> None:
        data["channels"][1]["sections"][0]["rate"] = {"method": "no_such_method"}
        del data["channels"][0]["sections"][0]["rate"]

    rewrite(project, edit_json(SESSION_MEMBER, change))

    result = read_project(project)

    assert severities(result.issues) == ["warning"] and result.issues[0].path.endswith("sections[0].rate")
    dc = opened(project)
    assert dc.active_section.rate == RateSettings(window_length=5, step=1)
    assert dc._channels["PPG A"].sections.editable_sections[0].rate == RateSettings(window_length=10, step=2)


# --- Info: the source file ---------------------------------------------------------------------------------------------


def test_a_channel_that_is_not_stored_is_read_from_the_source_file(project: Path, errors: list[str]) -> None:
    dc = opened(project)
    assert dc.channels == ["time", "PPG A", "PPG B", "Temp"] and dc.loaded_channels == ["PPG A", "PPG B"]

    dc.set_active_channel("time")

    assert errors == []
    assert dc.active_channel == "time" and dc.base_df.columns == [INDEX_COL, "time", "temp"]
    assert dc.base_df.height == N


def test_without_the_source_file_the_stored_channels_still_open(
    project: Path, recording: Path, errors: list[str]
) -> None:
    recording.unlink()

    result = read_project(project)

    assert severities(result.issues) == ["info"]
    assert "'recording.csv' was not found" in result.issues[0].message
    assert result.issues[0].message.endswith("cannot be loaded: time, Temp.")
    assert result.contents is not None and result.contents.source_path is None
    dc = new_controller()
    dc.load_project(result.contents)
    changes: list[str] = []
    dc.sig_channel_changed.connect(lambda channel: changes.append(channel.file_column))

    dc.set_active_channel("PPG A")
    assert dc.active_channel == "PPG A" and errors == [], "stored channels need no file"
    dc.set_active_channel("Temp")

    assert dc.active_channel == "PPG A", "the active channel stays"
    assert changes == ["PPG A", "PPG A"], "announced again, so a channel selector falls back"
    assert len(errors) == 1
    assert "Channel 'Temp' could not be loaded" in errors[0] and "not stored in the project" in errors[0]


def test_saving_without_the_source_file_keeps_what_was_known_about_it(
    project: Path, recording: Path, tmp_path: Path
) -> None:
    size = recording.stat().st_size
    recording.unlink()
    dc = opened(project)

    contents = dc.snapshot_project(tmp_path / "elsewhere" / "copy.svproj")

    assert contents.source.name == "recording.csv" and contents.source.size_bytes == size
    assert contents.source.relative_path == "recording.csv"
    assert contents.columns["Label"] == "String"


def test_a_source_file_moved_with_the_project_is_found(project: Path, recording: Path, tmp_path: Path) -> None:
    moved = tmp_path / "moved"
    moved.mkdir()
    project = project.rename(moved / project.name)
    recording.rename(moved / recording.name)

    result = read_project(project)

    assert result.issues == ()
    assert result.contents is not None and result.contents.source_path == moved / "recording.csv"
    dc = new_controller()
    dc.load_project(result.contents)
    dc.set_active_channel("Temp")
    assert dc.active_channel == "Temp"
    assert dc.snapshot_project(project).source.path == (moved / "recording.csv").resolve().as_posix()


def test_a_source_file_of_another_size_is_reported(project: Path, recording: Path) -> None:
    with recording.open("a") as file:
        file.write("40.0,0.0,0.0,30.0,active\n")

    result = read_project(project)

    assert severities(result.issues) == ["info"] and "another size" in result.issues[0].message
    assert result.contents is not None


def test_other_package_versions_are_reported(project: Path) -> None:
    rewrite(project, edit_json(PROJECT_MEMBER, lambda data: data["environment"].update(polars="0.1.0")))

    result = read_project(project)

    assert severities(result.issues) == ["info"] and "polars 0.1.0" in result.issues[0].message
    assert result.contents is not None


# --- Writing -----------------------------------------------------------------------------------------------------------


def test_a_failed_save_leaves_the_previous_file_intact(
    analysed: DataController, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = project.read_bytes()
    analysed.clear_peaks()
    written = 0

    def fail_at_the_third_frame(_: pl.DataFrame) -> bytes:
        nonlocal written
        written += 1
        if written == 3:
            raise OSError("No space left on device")
        return b"partial"

    monkeypatch.setattr("signal_viewer.sv_data.project_file._frame_bytes", fail_at_the_third_frame)

    with pytest.raises(OSError, match="No space left"):
        write_project(project, analysed.snapshot_project(project))

    assert project.read_bytes() == before
    assert not project.with_name(project.name + ".tmp").exists()


def test_column_dtypes_survive_as_names() -> None:
    schema = schema_from_columns({"a": "Float64", "b": "Int16", "c": "String", "d": "Decimal128Fancy", "e": "col"})

    assert schema == {"a": pl.Float64(), "b": pl.Int16(), "c": pl.String(), "d": pl.String(), "e": pl.String()}


def test_a_date_time_column_survives_as_a_date_time() -> None:
    stored = str(pl.Datetime("us"))
    assert "(" in stored, "a dtype with parameters, which is not an attribute of polars under that name"

    schema = schema_from_columns({"time": stored, "day": "Date", "values": "List(Float64)"})

    assert schema["time"].base_type() is pl.Datetime and schema["day"] == pl.Date()
    assert schema["values"] == pl.String(), "a nested dtype cannot be rebuilt from its name alone"


def test_contents_name_the_channels_that_are_not_stored(project: Path) -> None:
    contents = read_project(project).contents

    assert isinstance(contents, ProjectContents)
    assert contents.missing_channels == ["time", "Temp"]


# --- Clock time and markers ---------------------------------------------------------------------------------------------

CLOCK_START = dt.datetime(2026, 8, 5, 17, 0, 0, 250_000)  # noqa: DTZ001  (a logger writes local time without a zone)


@pytest.fixture
def clock_recording(tmp_path: Path) -> Path:
    """40 s at 100 Hz with the time of every row written as text, as a logger does: `2026-08-05 17:00:00.250`."""
    t = np.arange(N) / FS
    stamps = [CLOCK_START + dt.timedelta(milliseconds=10 * i) for i in range(N)]
    pl.DataFrame(
        {
            "time": [stamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] for stamp in stamps],
            "PPG A": np.sin(2 * np.pi * t),
            "PPG B": np.sin(2 * np.pi * 1.25 * t),
        }
    ).write_csv(tmp_path / "clock.csv")
    return tmp_path / "clock.csv"


@pytest.fixture
def marked(clock_recording: Path) -> DataController:
    """
    A recording with a clock time. Section 1: run, two markers, locked. Section 2: nothing but a marker. Section 3:
    peaks by hand and a marker, unlocked.
    """
    dc = new_controller()
    dc.open_file(clock_recording)
    dc.update_metadata(signal_col="PPG A")
    dc.load_data()

    add_section(dc, 0, 1999)
    dc.run_config(sine_config())
    dc.set_markers_in_range(300, 449, True)
    dc.set_markers_in_range(1000, 1000, True)
    dc.lock_active()

    add_section(dc, 2000, 2999)
    dc.set_markers_in_range(0, 99, True)

    add_section(dc, 3000, 3999)
    dc.update_peaks("add", np.array([50, 250, 450, 650, 850]))
    dc.update_rate(RateSettings(window_length=5, step=1))
    dc.set_markers_in_range(200, 299, True)
    return dc


def marked_rows(section: Section) -> list[int]:
    return np.flatnonzero(section.data.get_column(IS_MARKER_COL).to_numpy()).tolist()


def test_the_clock_time_is_stored_with_the_raw_data(marked: DataController, tmp_path: Path) -> None:
    project = save(marked, tmp_path / "clock.svproj")
    with zipfile.ZipFile(project) as archive:
        header = json.loads(archive.read("project.json"))
        session = json.loads(archive.read("session.json"))
        raw = pl.read_ipc(archive.open("data/ch00.arrow"))

    assert header["format_version"] == session["format_version"] == 2
    assert header["metadata"]["columns"]["time"].startswith("Datetime")
    assert session["channels"][0]["time"] == TIMESTAMP_COL
    assert raw.columns == [INDEX_COL, "ppg_a", TIMESTAMP_COL] and raw.schema[TIMESTAMP_COL] == pl.Datetime("us")
    assert raw.item(0, TIMESTAMP_COL) == CLOCK_START


def test_clock_time_and_markers_survive_save_and_open(marked: DataController, tmp_path: Path) -> None:
    result = read_project(save(marked, tmp_path / "clock.svproj"))

    assert result.issues == ()
    restored = new_controller()
    assert result.contents is not None
    restored.load_project(result.contents)
    assert_same_state(restored, marked)

    assert restored.metadata.time_column == "time" and restored.channels == ["PPG A", "PPG B"]
    locked, untouched, by_hand = restored._channels["PPG A"].sections.editable_sections
    assert marked_rows(locked) == [*range(300, 450), 1000] and locked.is_locked
    assert locked.peak_data.columns[1:3] == ["date", "time"], "the stored result, with the time of each peak"
    assert locked.peak_data.get_column("contains_marker").sum() == 2, "the peaks at 325 and 425"
    assert marked_rows(untouched) == list(range(100)) and untouched.is_pristine, "a marker is no processing"
    assert marked_rows(by_hand) == list(range(200, 300))
    assert by_hand.rate_data.get_column("contains_marker").any(), "the rate preview is computed with the markers"
    assert by_hand.data.item(0, TIMESTAMP_COL) == CLOCK_START + dt.timedelta(seconds=30)


def test_markers_are_in_the_session_description(marked: DataController) -> None:
    sections = session_to_dict(marked.snapshot_project().session)["channels"][0]["sections"]

    assert [section["markers"] for section in sections] == [[[300, 449], [1000, 1000]], [[0, 99]], [[200, 299]]]


def test_a_channel_read_from_the_source_file_later_has_the_clock_time(
    marked: DataController, tmp_path: Path, errors: list[str]
) -> None:
    dc = opened(save(marked, tmp_path / "clock.svproj"))

    dc.set_active_channel("PPG B")

    assert errors == []
    assert dc.base_df.columns == [INDEX_COL, "ppg_b", TIMESTAMP_COL]
    assert dc.base_df.item(N - 1, TIMESTAMP_COL) == CLOCK_START + dt.timedelta(milliseconds=10 * (N - 1))


def test_a_version_1_project_opens_without_clock_time_and_markers(
    analysed: DataController, project: Path
) -> None:
    def as_version_1(data: dict[str, Any]) -> None:
        data["format_version"] = 1
        for channel in data.get("channels", []):
            del channel["time"]
            for section in channel["sections"]:
                del section["markers"]

    rewrite(project, edit_json(PROJECT_MEMBER, as_version_1))
    rewrite(project, edit_json(SESSION_MEMBER, as_version_1))

    result = read_project(project)

    assert result.issues == ()
    restored = new_controller()
    assert result.contents is not None
    restored.load_project(result.contents)
    assert_same_state(restored, analysed)
    assert all(not s.has_markers for s in restored._channels["PPG A"].sections.editable_sections)


def test_unusable_markers_are_skipped_one_by_one(marked: DataController, tmp_path: Path) -> None:
    project = save(marked, tmp_path / "clock.svproj")

    def change(data: dict[str, Any]) -> None:
        sections = data["channels"][0]["sections"]
        sections[0]["markers"] = [[300, 449], [1500, 2000], [5, 2], "x", [7, 7.5], [1000, 1000]]
        sections[1]["markers"] = "all of it"

    rewrite(project, edit_json(SESSION_MEMBER, change))

    result = read_project(project)

    assert severities(result.issues) == ["warning"] * 5
    assert [issue.path for issue in result.issues] == [
        *(f"session.json: channels[0].sections[0].markers[{i}]" for i in (1, 2, 3, 4)),
        "session.json: channels[0].sections[1].markers",
    ]
    assert "not a range inside the 2000 samples of the section" in result.issues[0].message
    dc = opened(project)
    locked, untouched, _ = dc._channels["PPG A"].sections.editable_sections
    assert locked.marker_ranges() == [(300, 449), (1000, 1000)] and locked.is_locked
    assert untouched.marker_ranges() == []


def test_a_time_that_names_no_date_time_column_is_dropped(marked: DataController, tmp_path: Path) -> None:
    project = save(marked, tmp_path / "clock.svproj")
    rewrite(project, edit_json(SESSION_MEMBER, lambda data: data["channels"][0].update(time="ppg_a")))

    result = read_project(project)

    assert severities(result.issues) == ["warning"] and result.issues[0].path == "session.json: channels[0].time"
    assert "restored without a clock time" in result.issues[0].message
    dc = opened(project)
    assert dc.base_df.columns == [INDEX_COL, "ppg_a"], "the stored column is not taken for a clock time unasked"
    assert dc.active_section.marker_ranges() == [(200, 299)], "everything else is restored"
