"""
The examples on the two file-format reference pages are checked against the code, so they cannot go stale:

- the configuration file shown on `reference/configuration_file.html` passes the compatibility check,
- `project.json` and `session.json` shown on `reference/project_file.html` are the ones `build_example_project`
  writes (apart from the fields that differ per machine and run),
- the Python example on that page runs against that project and prints the output shown below it.

`build_example_project` is the single description of the documented project. After changing it or the file format,
run this module's tests and copy the new values into the page.
"""

import contextlib
import html
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

import attrs
import numpy as np
import polars as pl
import pytest
from PySide6 import QtCore

from signal_viewer.enum_defs import PeakDetectionAlgorithm, PeakRefinementMethod
from signal_viewer.sv_data.data_controller import DataController
from signal_viewer.sv_data.processing_config import TEMPLATE_ECG_NEUROKIT, config_from_dict
from signal_viewer.sv_data.project_file import read_project, write_project
from signal_viewer.sv_site import DOCDIR
from signal_viewer.type_defs import PeakDetectionRequest, PeaksLocalMaxima, PeakStep, RateSettings

CONFIGURATION_PAGE = DOCDIR / "reference" / "configuration_file.html"
PROJECT_PAGE = DOCDIR / "reference" / "project_file.html"

FS = 100
N = FS * 60


class SyncRunner:
    """Stands in for `QThreadPool`: runs each worker immediately on the calling thread."""

    def start(self, runnable: QtCore.QRunnable, /) -> None:
        runnable.run()


def example(page: Path, example_id: str) -> str:
    """The text of `<pre id="example_id">` on `page`, with HTML entities resolved."""
    match = re.search(rf'<pre id="{example_id}"[^>]*>(.*?)</pre>', page.read_text(encoding="utf-8"), re.DOTALL)
    assert match is not None, f"{page.name} has no <pre id=\"{example_id}\">"
    return html.unescape(match.group(1)).strip("\n")


def build_example_project(directory: Path) -> Path:
    """
    Writes `fish_07.csv` and the project `fish_07.svproj` the reference page describes into `directory`.

    The recording is 60 s at 100 Hz: `ECG` is a 1.5 Hz sine (90 peaks per minute), `temperature` rises from 18 to
    20. Section 1 (rows 0 to 2999) is run, gets one peak added by hand and a marker over its rows 1200 to 1499, and
    is locked; section 2 (rows 3000 to 5999) is run and left unlocked.
    """
    t = np.arange(N) / FS
    recording = directory / "fish_07.csv"
    pl.DataFrame(
        {"time": t, "ECG": np.sin(2 * np.pi * 1.5 * t), "temperature": np.linspace(18.0, 20.0, N)}
    ).write_csv(recording)

    config = attrs.evolve(
        TEMPLATE_ECG_NEUROKIT,
        id="0f3c9a5e7b1d4c2e9a6f8d2b4e7c1a35",
        name="Local maxima, 0.3 s radius",
        description="Test recording: a sine instead of an ECG",
        based_on=TEMPLATE_ECG_NEUROKIT.id,
        created="2026-12-02T18:20:11+00:00",
        modified="2026-12-02T18:42:03+00:00",
        detection=PeakDetectionRequest.of(
            PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=30)),
            PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 30}),
        ),
        rate=RateSettings(window_length=10, step=5),
    )

    dc = DataController(thread_pool=SyncRunner())  # type: ignore[arg-type]
    dc.open_file(recording)
    dc.update_metadata(signal_col="ECG", info_col="temperature")
    dc.load_data()

    dc.create_section(0, 2999)
    dc.set_active_section(dc.sections.index(1))
    dc.run_config(config)
    dc.update_peaks("add", np.array([3]))
    dc.set_markers_in_range(1200, 1499, True)
    dc.lock_active()

    dc.create_section(3000, 5999)
    dc.set_active_section(dc.sections.index(2))
    dc.run_config(config)

    project = directory / "fish_07.svproj"
    write_project(project, dc.snapshot_project(project))
    return project


def without_volatile_fields(member: str, data: dict[str, Any]) -> dict[str, Any]:
    """Drops what differs per machine and run: the time of saving, package versions, the absolute path."""
    if member == "project.json":
        data = dict(data, saved=None, environment=None)
        data["source_file"] = dict(data["source_file"], path=None, size_bytes=None)
    return data


def test_the_configuration_example_passes_the_compatibility_check() -> None:
    data = json.loads(example(CONFIGURATION_PAGE, "example-configuration"))

    result = config_from_dict(data)

    assert result.config is not None
    assert [str(issue) for issue in result.issues if issue.severity != "info"] == []
    assert result.config.name == "ECG NeuroKit, 60 Hz mains" and result.config.filters[1]["powerline"] == 60


@pytest.mark.parametrize("member", ["project.json", "session.json", "configurations/ch00_s001.json"])
def test_the_project_page_shows_the_members_as_they_are_written(tmp_path: Path, member: str) -> None:
    project = build_example_project(tmp_path)
    with zipfile.ZipFile(project) as archive:
        written = json.loads(archive.read(member))
    if member.startswith("configurations/"):
        written = dict(written, environment=None)
        shown = dict(json.loads(example(PROJECT_PAGE, "example-configuration-member")), environment=None)
    else:
        shown = json.loads(example(PROJECT_PAGE, "example-" + member.replace(".", "-")))

    assert without_volatile_fields(member, shown) == without_volatile_fields(member, written)


def test_the_project_page_lists_the_members_of_the_archive(tmp_path: Path) -> None:
    project = build_example_project(tmp_path)
    with zipfile.ZipFile(project) as archive:
        names = sorted(archive.namelist())

    layout = example(PROJECT_PAGE, "example-layout")

    assert sorted(re.findall(r"^(\S+\.(?:json|arrow))", layout, re.MULTILINE)) == names


def test_the_python_example_runs_and_prints_what_the_page_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_example_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    printed = io.StringIO()

    with contextlib.redirect_stdout(printed):
        exec(compile(example(PROJECT_PAGE, "example-read"), "project_file.html", "exec"), {})

    assert printed.getvalue().strip("\n") == example(PROJECT_PAGE, "example-read-output")


def test_the_example_project_opens_without_findings(tmp_path: Path) -> None:
    result = read_project(build_example_project(tmp_path))

    assert result.contents is not None and result.issues == ()
