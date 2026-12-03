"""
Tests for the clock time of the recording: the file's time column is read along with the signal, the top axis of
the plots can show the time of day (see `test_time_axis.py`), and the Excel export has
`date` and `time` columns for every peak and every rate window, taken from the file's own timestamps.

The CSV imitates the user's recordings: a `time` column like `2026-08-05 17:00:00.275`, about 20 Hz with a few
milliseconds of jitter, and several sensor columns.
"""

import datetime as dt
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from signal_viewer.constants import TIMESTAMP_COL
from signal_viewer.enum_defs import IncompleteWindowMethod
from signal_viewer.sv_data.data_controller import DataController
from signal_viewer.sv_data.file_io import write_xlsx
from signal_viewer.type_defs import RateSettings

FS = 20
N = FS * 300  # 5 minutes
START = dt.datetime(2026, 8, 5, 17, 0, 0, 275_000)  # noqa: DTZ001  (a logger writes local time without a zone)


class SyncRunner:
    def start(self, runnable, /) -> None:
        runnable.run()


def timestamps(n: int = N) -> list[dt.datetime]:
    rng = np.random.default_rng(1)
    offsets_ms = np.arange(n) * 50 + rng.integers(-3, 4, n)  # 20 Hz with jitter, like the real logger
    offsets_ms[0] = 0
    return [START + dt.timedelta(milliseconds=int(ms)) for ms in offsets_ms]


@pytest.fixture
def csv_file(tmp_path: Path) -> Path:
    """Written with the timestamps as text, exactly like the user's file."""
    t = np.arange(N) / FS
    stamps = timestamps()
    pl.DataFrame(
        {
            "time": [s.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] for s in stamps],
            "Sensor_1": (1500 + 100 * np.sin(2 * np.pi * t / 3)).round(),
            "Sensor_5": (1500 + 300 * np.sin(2 * np.pi * t / 3)).round(),
        }
    ).write_csv(tmp_path / "mussels.csv")
    return tmp_path / "mussels.csv"


def load(csv_file: Path, signal: str = "Sensor_5") -> DataController:
    dc = DataController(thread_pool=SyncRunner())
    dc.open_file(csv_file)
    dc.update_metadata(signal_col=signal)
    dc.load_data()
    return dc


# --- Reading the file ----------------------------------------------------------------------------------------------


def test_time_column_is_recognized_and_the_sampling_rate_detected(csv_file: Path) -> None:
    dc = DataController()
    dc.open_file(csv_file)
    assert dc.metadata.time_column == "time"
    assert dc.metadata.sampling_rate == FS, "detected from the timestamps; it had to be typed in before"
    assert dc.metadata.valid_columns == ["Sensor_1", "Sensor_5"], "the time column is no signal"


def test_loaded_sections_carry_the_timestamps(csv_file: Path) -> None:
    dc = load(csv_file)
    base = dc.get_base_section()
    assert base.data.schema[TIMESTAMP_COL] == pl.Datetime("us")
    assert base.data.get_column(TIMESTAMP_COL).to_list() == timestamps()

    dc.create_section(1000, 2999)
    section = dc.sections.get_section(dc.sections.index(1))
    assert section.data.get_column(TIMESTAMP_COL).to_list() == timestamps()[1000:3000]


def test_switching_channels_keeps_the_timestamps(csv_file: Path) -> None:
    dc = load(csv_file)
    dc.set_active_channel("Sensor_1")
    assert dc.get_base_section().data.get_column(TIMESTAMP_COL).to_list()[:3] == timestamps()[:3]


def test_file_without_clock_time_still_works(tmp_path: Path) -> None:
    path = tmp_path / "plain.csv"
    pl.DataFrame({"time": np.arange(N) / FS, "sig": np.sin(np.arange(N) / 5)}).write_csv(path)
    dc = DataController()
    dc.open_file(path)
    dc.update_metadata(signal_col="sig")
    dc.load_data()
    assert dc.metadata.time_column is None
    assert TIMESTAMP_COL not in dc.get_base_section().data.columns


# --- Results and export ----------------------------------------------------------------------------------------------


def locked_section(dc: DataController):
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))
    dc.update_peaks("add", np.arange(15, N, 3 * FS, dtype=np.intp))
    dc.update_rate(RateSettings(window_length=60, step=60, incomplete_windows=IncompleteWindowMethod.Drop))
    dc.lock_active()
    return dc.active_section


def test_peaks_get_date_and_time_of_their_sample(csv_file: Path) -> None:
    section = locked_section(load(csv_file))
    peaks = section.peak_data
    assert peaks.columns[1:3] == ["date", "time"], "right after the section index"
    assert peaks.schema["date"] == pl.Date and peaks.schema["time"] == pl.Time
    expected = [timestamps()[i] for i in range(15, N, 3 * FS)]
    assert peaks.get_column("date").to_list() == [s.date() for s in expected]
    assert peaks.get_column("time").to_list() == [s.time() for s in expected], "the file's own time, to the ms"


def test_rate_windows_get_date_and_time_of_their_start(csv_file: Path) -> None:
    section = locked_section(load(csv_file))
    rate = section.rate_data
    assert rate.columns[1:3] == ["date", "time"]
    window_starts = [timestamps()[i] for i in range(0, N, 60 * FS)]
    assert rate.get_column("time").to_list() == [s.time() for s in window_starts]
    simple = section.get_simple_result()
    assert simple.columns[1:3] == ["date", "time"]
    assert simple.get_column("time").to_list() == [s.time() for s in window_starts]


def test_unlocked_rate_has_date_and_time_too(csv_file: Path) -> None:
    dc = load(csv_file)
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))
    dc.update_peaks("add", np.arange(15, N, 3 * FS, dtype=np.intp))
    assert {"date", "time"} <= set(dc.active_section.rate_data.columns)


def test_excel_has_date_and_time_for_peaks_and_rate(csv_file: Path, tmp_path: Path) -> None:
    dc = load(csv_file)
    locked_section(dc)
    out = tmp_path / "result.xlsx"
    write_xlsx(dc.channel_sections(), out)

    sheets = pl.read_excel(out, sheet_id=0)
    for name in ("Detected Peaks", "Rate Data", "r_data"):
        df = sheets[name]
        assert {"date", "time"} <= set(df.columns), name
        first_date = df.get_column("date")[0]
        assert str(first_date).startswith("2026-08-05"), (name, first_date)
    first_peak_time = str(sheets["Detected Peaks"].get_column("time")[0])
    assert "17:00:01" in first_peak_time and ".02" in first_peak_time, first_peak_time


def test_excel_shows_milliseconds(csv_file: Path, tmp_path: Path) -> None:
    import openpyxl

    dc = load(csv_file)
    locked_section(dc)
    out = tmp_path / "result.xlsx"
    write_xlsx(dc.channel_sections(), out)
    sheet = openpyxl.load_workbook(out)["Detected Peaks"]
    header = [c.value for c in sheet[1]]
    assert sheet.cell(2, header.index("time") + 1).number_format == "hh:mm:ss.000"
    assert sheet.cell(2, header.index("date") + 1).number_format == "yyyy-mm-dd"


# --- Files like the user's real recordings ---------------------------------------------------------------------------
# Hourly logger files appended into one: integer sensor values, an empty line between the hours and one at the end,
# with Windows line endings.

BLOCK = FS * 60  # one "hour" of the test file


@pytest.fixture
def concatenated_csv(tmp_path: Path) -> Path:
    stamps = timestamps()
    t = np.arange(N) / FS
    sensor_1 = (1500 + 100 * np.sin(2 * np.pi * t / 3)).round().astype(int)
    sensor_5 = (1500 + 300 * np.sin(2 * np.pi * t / 3)).round().astype(int)
    lines = ["time,Sensor_1,Sensor_5"]
    for i in range(N):
        if i > 0 and i % BLOCK == 0:
            lines.append("")
        lines.append(f"{stamps[i].strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]},{sensor_1[i]},{sensor_5[i]}")
    lines.append("")
    path = tmp_path / "Rep2_concatenated_raw.csv"
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode())
    return path


def test_integer_sensors_do_not_block_the_sampling_rate_detection(concatenated_csv: Path) -> None:
    dc = DataController()
    dc.open_file(concatenated_csv)
    assert dc.metadata.time_column == "time"
    assert dc.metadata.sampling_rate == FS, "the date-time column is the time, not the integer sensor columns"


def test_empty_lines_are_not_samples(concatenated_csv: Path) -> None:
    dc = load(concatenated_csv)
    base = dc.get_base_section()
    assert base.data.height == N, "the empty lines between the hours and at the end are skipped"
    assert base.data.get_column(TIMESTAMP_COL).null_count() == 0
    assert base.data.get_column("sensor_5").null_count() == 0
    assert base.data.get_column(TIMESTAMP_COL).to_list() == timestamps()
    assert base.data.get_column("index").to_list() == list(range(N)), "rows numbered without gaps"

    dc.create_section(BLOCK - 10, BLOCK + 10)  # across a former empty line
    section = dc.sections.get_section(dc.sections.index(1))
    assert section.data.get_column(TIMESTAMP_COL).to_list() == timestamps()[BLOCK - 10 : BLOCK + 11]


def test_a_row_with_values_but_no_time_gets_an_interpolated_time(tmp_path: Path) -> None:
    stamps = timestamps(200)
    lines = ["time,Sensor_5"] + [f"{s.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]},{1500 + i}" for i, s in enumerate(stamps)]
    lines[51] = ",1550"  # row 50 keeps its value but lost its time
    lines[-1] = ",1699"  # and so does the last row
    path = tmp_path / "gaps.csv"
    path.write_text("\n".join(lines) + "\n")
    dc = DataController()
    dc.open_file(path)
    dc.update_metadata(signal_col="Sensor_5", sampling_rate=FS)
    dc.load_data()
    times = dc.get_base_section().data.get_column(TIMESTAMP_COL)
    assert times.null_count() == 0
    assert dc.get_base_section().data.height == 200, "rows with a value are kept"
    assert abs((times[50] - stamps[50]).total_seconds()) < 0.01
    assert abs((times[199] - stamps[199]).total_seconds()) < 0.01


def test_axis_gets_the_clock_even_with_gaps_in_the_time_column(qapp, concatenated_csv: Path, monkeypatch) -> None:
    """The user's report: the axis fell back to 1 s per sample because the last row had no time."""
    from signal_viewer.sv_app import SVApp
    from signal_viewer.sv_gui import SVGUI

    monkeypatch.setattr(SVGUI, "maybe_show_error_dialog", lambda self, *args, **kwargs: None)
    sv_app = SVApp()
    try:
        sv_app._on_file_opened(str(concatenated_csv))
        sv_app.data.update_metadata(signal_col="Sensor_5")
        sv_app.read_data()
        top = sv_app.plot.pw_main.getPlotItem().getAxis("top")
        assert top.clock_start == START
        assert top.seconds_per_sample == pytest.approx(1 / FS, rel=1e-3)
    finally:
        sv_app.close_file()
        sv_app.gui.close()


def test_time_reference_survives_missing_timestamps() -> None:
    """Missing times at the ends (from any source) still give the clock of sample 0 and the right step."""
    from signal_viewer.sv_plots.plot_controller import clock_reference

    stamps = [START + dt.timedelta(milliseconds=50 * i) for i in range(N)]
    series = pl.Series(TIMESTAMP_COL, stamps, dtype=pl.Datetime("us")).scatter([0, 1, N // 2, N - 1], None)

    reference = clock_reference(series)
    assert reference is not None
    start, seconds_per_sample = reference

    assert seconds_per_sample == pytest.approx(0.05, rel=1e-9)
    assert start == START, "extrapolated back from the first time that is there"
    assert clock_reference(pl.Series(TIMESTAMP_COL, [None, None], dtype=pl.Datetime("us"))) is None

