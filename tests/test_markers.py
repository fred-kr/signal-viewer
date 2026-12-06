"""
Tests for markers (Ctrl+M / Ctrl+Shift+M): marking a range of a section and the `contains_marker` column that every
sheet of the Excel export gets.

The signal is the 1 Hz sine of `test_section.py`: 120 s at 100 Hz, one peak per second at sample 25 + 100k. With the
default rate parameters (60 s windows, a new one every 10 s, short windows dropped) the rate has 7 windows starting
at 0, 10, ..., 60 s.
"""

from pathlib import Path

import numpy as np
import polars as pl
import pytest

from signal_viewer.constants import INDEX_COL, IS_MARKER_COL, RESERVED_COLUMN_NAMES
from signal_viewer.enum_defs import RateComputationMethod, SectionChange
from signal_viewer.sv_data.data_controller import DataController
from signal_viewer.sv_data.file_io import write_xlsx
from signal_viewer.sv_data.section import Section, compute_peak_data, compute_rate_data
from signal_viewer.sv_data.workers import SectionResultWorker
from signal_viewer.type_defs import ProcessingRequest, RateSettings

FS = 100
N = FS * 120
MARKER_COLUMN = "contains_marker"


def make_section(start: int = 0, stop: int = N - 1) -> Section:
    t = np.arange(start, stop + 1) / FS
    df = pl.DataFrame(
        {
            INDEX_COL: np.arange(start, stop + 1, dtype=np.uint32),
            "sig": np.sin(2 * np.pi * t),
            "temp": np.linspace(20.0, 30.0, stop - start + 1),
        }
    )
    return Section(df, "sig", FS, info_column="temp")


def with_peaks(section: Section) -> Section:
    section.set_peaks(np.arange(25, section.data.height, FS), update_rate=False)
    return section


def lock(section: Section) -> None:
    """Locks the way the app does: `SectionResultWorker` computes, `apply_lock_result` stores."""
    result = SectionResultWorker(section).compute()
    section.apply_lock_result(result.peak_data, result.rate_data)


def marked_rows(section: Section) -> list[int]:
    return np.flatnonzero(section.data.get_column(IS_MARKER_COL).to_numpy()).tolist()


# --- Section ---------------------------------------------------------------------------------------------------------


def test_new_section_has_no_markers() -> None:
    s = make_section()
    assert IS_MARKER_COL in s.data.columns
    assert s.data.schema[IS_MARKER_COL] == pl.Int8
    assert marked_rows(s) == []
    assert IS_MARKER_COL in RESERVED_COLUMN_NAMES


def test_set_marker_range_marks_inclusive_bounds() -> None:
    s = make_section()
    s.set_marker_range(100, 199, True)
    assert marked_rows(s) == list(range(100, 200))


def test_marker_range_is_clamped_to_the_section() -> None:
    s = make_section()
    s.set_marker_range(-50, 4, True)
    s.set_marker_range(N - 3, N + 500, True)
    assert marked_rows(s) == [0, 1, 2, 3, 4, N - 3, N - 2, N - 1]


def test_marker_range_outside_the_section_changes_nothing() -> None:
    s = make_section()
    s.set_marker_range(N + 10, N + 20, True)
    s.set_marker_range(-20, -10, True)
    assert marked_rows(s) == []


def test_removing_markers_clears_only_the_range() -> None:
    s = make_section()
    s.set_marker_range(100, 199, True)
    s.set_marker_range(150, 300, False)
    assert marked_rows(s) == list(range(100, 150))


def test_markers_survive_peak_reset_and_reprocessing() -> None:
    s = with_peaks(make_section())
    s.set_marker_range(500, 550, True)

    s.reset_peaks()
    s.apply_processing(ProcessingRequest())

    assert marked_rows(s) == list(range(500, 551))


def test_locked_section_refuses_markers() -> None:
    s = make_section()
    s.set_locked(True)
    s.set_marker_range(100, 199, True)
    assert marked_rows(s) == []


# --- Result frames ---------------------------------------------------------------------------------------------------


def test_peak_data_flags_peaks_inside_markers() -> None:
    s = with_peaks(make_section())
    s.set_marker_range(1000, 1100, True)  # contains the peak at 1025 only

    peaks = compute_peak_data(s.data, s.processed_signal_name, FS, s.info_name, include_marker=True)

    assert peaks.schema[MARKER_COLUMN] == pl.Boolean
    flagged = peaks.filter(pl.col(MARKER_COLUMN)).get_column("section_index").to_list()
    assert flagged == [1025]


def test_peak_data_without_marker_request_is_unchanged() -> None:
    s = with_peaks(make_section())
    peaks = compute_peak_data(s.data, s.processed_signal_name, FS, s.info_name)
    assert MARKER_COLUMN not in peaks.columns


def test_rate_windows_flag_any_marker_inside() -> None:
    s = with_peaks(make_section())
    s.set_marker_range(500, 550, True)  # 5.0 to 5.5 s: only the first window [0, 60) s
    s.set_marker_range(6500, 6500, True)  # 65 s: every window except the first

    rate = compute_rate_data(s.data, FS, s.info_name, s.rate, full_info=True)

    assert rate.schema[MARKER_COLUMN] == pl.Boolean
    assert rate.get_column(MARKER_COLUMN).to_list() == [True, True, True, True, True, True, True]

    s.set_marker_range(6500, 6500, False)
    rate = compute_rate_data(s.data, FS, s.info_name, s.rate, full_info=True)
    assert rate.get_column(MARKER_COLUMN).to_list() == [True, False, False, False, False, False, False]

    s.set_marker_range(0, N - 1, False)
    s.set_marker_range(6500, 6500, True)
    rate = compute_rate_data(s.data, FS, s.info_name, s.rate, full_info=True)
    assert rate.get_column(MARKER_COLUMN).to_list() == [False, True, True, True, True, True, True]


def test_instantaneous_rate_flags_marked_samples() -> None:
    s = with_peaks(make_section())
    s.set_marker_range(10, 12, True)
    rate = compute_rate_data(
        s.data, FS, s.info_name, RateSettings(method=RateComputationMethod.Instantaneous), full_info=True
    )
    assert np.flatnonzero(rate.get_column(MARKER_COLUMN).to_numpy()).tolist() == [10, 11, 12]


def test_global_bounds_flag_marked_sections() -> None:
    s = make_section()
    assert s.global_bounds_df.get_column(MARKER_COLUMN).to_list() == [False]
    s.set_marker_range(3, 3, True)
    assert s.global_bounds_df.get_column(MARKER_COLUMN).to_list() == [True]


def test_locking_puts_markers_into_the_result() -> None:
    s = with_peaks(make_section())
    s.set_marker_range(500, 550, True)

    lock(s)

    assert MARKER_COLUMN in s.peak_data.columns
    assert s.rate_data.get_column(MARKER_COLUMN).to_list()[:2] == [True, False]
    simple = s.get_simple_result()
    assert simple.get_column(MARKER_COLUMN).to_list()[:2] == [True, False]


# --- Excel export ----------------------------------------------------------------------------------------------------


def test_every_export_sheet_has_contains_marker(tmp_path: Path) -> None:
    marked = with_peaks(make_section(0, N - 1))
    marked.set_marker_range(1000, 1100, True)
    lock(marked)
    clean = with_peaks(make_section(N, 2 * N - 1))
    lock(clean)
    unlocked = make_section(2 * N, 3 * N - 1)
    out = tmp_path / "result.xlsx"

    write_xlsx({"Sig": [marked, clean, unlocked]}, out)

    sheets = pl.read_excel(out, sheet_id=0)
    assert set(sheets) == {"r_data", "Detected Peaks", "Rate Data", "Global Bounds"}
    for name, df in sheets.items():
        assert MARKER_COLUMN in df.columns, f"sheet '{name}' has no {MARKER_COLUMN} column"
        assert df.schema[MARKER_COLUMN] == pl.Boolean, f"sheet '{name}' does not hold TRUE/FALSE"

    bounds = sheets["Global Bounds"]
    assert bounds.get_column(MARKER_COLUMN).to_list() == [True, False, False]

    peaks = sheets["Detected Peaks"]
    flagged = peaks.filter(pl.col(MARKER_COLUMN)).select("section_id", "section_index").rows()
    assert flagged == [(1, 1025)]

    # The marker at 10 to 11 s lies in the windows starting at 0 s and at 10 s, not in later ones. `r_data` has no
    # `section_id`; its `index` (file row of the window start) tells the sections apart.
    expected = [True, True] + [False] * 5
    rate = sheets["Rate Data"]
    assert rate.filter(pl.col("section_id") == 1).get_column(MARKER_COLUMN).to_list() == expected
    assert not rate.filter(pl.col("section_id") == 2).get_column(MARKER_COLUMN).any()
    r_data = sheets["r_data"]
    assert r_data.filter(pl.col(INDEX_COL) < N).get_column(MARKER_COLUMN).to_list() == expected
    assert not r_data.filter(pl.col(INDEX_COL) >= N).get_column(MARKER_COLUMN).any()


# --- DataController --------------------------------------------------------------------------------------------------


class SyncRunner:
    """Stands in for `QThreadPool`: runs each worker immediately on the calling thread."""

    def start(self, runnable, /) -> None:
        runnable.run()


@pytest.fixture
def loaded_controller(tmp_path: Path) -> DataController:
    t = np.arange(N) / FS
    path = tmp_path / "recording.csv"
    pl.DataFrame({"time": t, "sig": np.sin(2 * np.pi * t), "temp": np.linspace(20.0, 30.0, N)}).write_csv(path)
    dc = DataController(thread_pool=SyncRunner())
    dc.open_file(path)
    dc.update_metadata(signal_col="sig", info_col="temp")
    dc.load_data()
    return dc


def test_controller_marks_the_active_section(loaded_controller: DataController) -> None:
    dc = loaded_controller
    dc.create_section(1000, 2999)
    dc.set_active_section(dc.sections.index(1))
    changes: list[SectionChange] = []
    dc.sig_section_changed.connect(lambda section, flags: changes.append(flags))

    dc.set_markers_in_range(10, 20, True)

    assert marked_rows(dc.active_section) == list(range(10, 21))
    assert changes == [SectionChange.MARKERS], "no peaks yet, so there is no rate to update"

    dc.set_markers_in_range(0, 2000, False)
    assert marked_rows(dc.active_section) == []


def test_controller_refuses_markers_on_the_base_section(loaded_controller: DataController) -> None:
    dc = loaded_controller
    changes: list[SectionChange] = []
    dc.sig_section_changed.connect(lambda section, flags: changes.append(flags))

    dc.set_markers_in_range(10, 20, True)

    assert marked_rows(dc.active_section) == []
    assert changes == []


def test_lock_through_the_controller_exports_markers(loaded_controller: DataController) -> None:
    """Locking through the controller (a worker on the thread pool) carries the marker flags into the result."""
    dc = loaded_controller
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))
    dc.update_peaks("add", np.arange(25, N, FS, dtype=np.intp))
    dc.set_markers_in_range(1000, 1100, True)

    dc.lock_active()

    section = dc.active_section
    assert section.is_locked
    flagged = section.peak_data.filter(pl.col(MARKER_COLUMN)).get_column("section_index").to_list()
    assert flagged == [1025]
    assert section.rate_data.get_column(MARKER_COLUMN).to_list() == [True, True] + [False] * 5
    assert section.global_bounds_df.get_column(MARKER_COLUMN).to_list() == [True]


def test_rate_keeps_markers_after_unlock_and_new_rate_params(
    loaded_controller: DataController, tmp_path: Path
) -> None:
    """
    Reported bug: lock, unlock, change the rate windows (e.g. to 300 s), export without locking again. The rate was
    then recomputed without `contains_marker`, so Rate Data and r_data lost the column.
    """
    dc = loaded_controller
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))
    dc.update_peaks("add", np.arange(25, N, FS, dtype=np.intp))
    dc.set_markers_in_range(1000, 1100, True)
    dc.lock_active()
    dc.unlock_active()

    dc.update_rate(RateSettings(window_length=30, step=30))

    rate = dc.active_section.rate_data
    assert rate.get_column(MARKER_COLUMN).to_list() == [True] + [False] * 3
    out = tmp_path / "result.xlsx"
    write_xlsx(dc.channel_sections(), out)
    sheets = pl.read_excel(out, sheet_id=0)
    for name in ("Rate Data", "r_data", "Detected Peaks", "Global Bounds"):
        assert MARKER_COLUMN in sheets[name].columns, name
    assert sheets["r_data"].get_column(MARKER_COLUMN).to_list() == [True] + [False] * 3


def test_never_locked_section_still_exports_markers_with_the_rate(
    loaded_controller: DataController, tmp_path: Path
) -> None:
    dc = loaded_controller
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))
    dc.update_peaks("add", np.arange(25, N, FS, dtype=np.intp))
    dc.set_markers_in_range(6500, 6500, True)

    write_xlsx(dc.channel_sections(), tmp_path / "result.xlsx")

    rate = pl.read_excel(tmp_path / "result.xlsx", sheet_name="Rate Data")
    assert rate.get_column(MARKER_COLUMN).to_list() == [False] + [True] * 6


def test_changing_markers_updates_the_rate_of_an_unlocked_section(loaded_controller: DataController) -> None:
    dc = loaded_controller
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))
    dc.update_peaks("add", np.arange(25, N, FS, dtype=np.intp))
    changes: list[SectionChange] = []
    dc.sig_section_changed.connect(lambda section, flags: changes.append(flags))

    dc.set_markers_in_range(500, 550, True)

    assert dc.active_section.rate_data.get_column(MARKER_COLUMN).to_list() == [True] + [False] * 6
    assert changes == [SectionChange.MARKERS | SectionChange.RATE], "the bpm plot and rate table refresh too"


def test_markers_are_part_of_a_full_refresh() -> None:
    assert SectionChange.MARKERS in SectionChange.ALL
