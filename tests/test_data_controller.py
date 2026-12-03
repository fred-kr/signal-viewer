"""
End-to-end tests for `DataController` on a real CSV file: open, edit metadata, load, section, reload.

`DataController` is a `QObject`, which works without a running `QApplication`. Background work is run through
`SyncRunner`, so results are applied before the call returns; `test_workers_deliver_on_the_gui_thread` covers the real
thread pool.
"""

import threading
import time
from collections.abc import Callable
from pathlib import Path

import attrs
import numpy as np
import polars as pl
import pytest
from loguru import logger
from PySide6 import QtCore

from signal_viewer.constants import COMBO_BOX_NO_SELECTION, INDEX_COL
from signal_viewer.enum_defs import (
    FilterMethod,
    InputFileFormat,
    PeakDetectionAlgorithm,
    PeakRefinementMethod,
    PeakThresholdMethod,
    RateComputationMethod,
    SectionChange,
)
from signal_viewer.sv_data.data_controller import DataController
from signal_viewer.sv_data.processing_config import TEMPLATE_PPG_ELGENDI, ProcessingConfig, default_peak_step
from signal_viewer.sv_data.workers import SectionResultWorker
from signal_viewer.type_defs import (
    PeakDetectionRequest,
    PeaksLocalMaxima,
    PeakStep,
    ProcessingRequest,
    RateSettings,
)

FS = 100
N = FS * 20


class SyncRunner:
    """Stands in for `QThreadPool`: runs each worker immediately on the calling thread."""

    def start(self, runnable: QtCore.QRunnable, /) -> None:
        runnable.run()


@pytest.fixture
def csv_file(tmp_path: Path) -> Path:
    """20 s at 100 Hz with a float `time` column so the sampling rate can be detected, plus a text column."""
    t = np.arange(N) / FS
    pl.DataFrame(
        {
            "time": t,
            "Alpha Sig": np.sin(2 * np.pi * t),
            "Beta Temp": np.linspace(20.0, 30.0, N),
            "Label": ["rest"] * (N // 2) + ["active"] * (N - N // 2),
        }
    ).write_csv(tmp_path / "recording.csv")
    return tmp_path / "recording.csv"


def test_open_file_reads_schema_and_sampling_rate(csv_file: Path) -> None:
    dc = DataController()
    emitted: list[object] = []
    dc.sig_new_metadata.connect(emitted.append)

    dc.open_file(csv_file)

    assert dc.metadata.valid_columns == ["time", "Alpha Sig", "Beta Temp"]
    assert dc.metadata.sampling_rate == FS
    assert not dc.has_data
    assert emitted == [dc.metadata]


def test_load_data_keeps_metadata_and_uses_cleaned_names(csv_file: Path) -> None:
    dc = DataController()
    dc.open_file(csv_file)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")

    dc.load_data()

    assert dc.has_data
    assert dc.base_df.columns == [INDEX_COL, "alpha_sig", "beta_temp"]
    assert dc.base_df.height == N
    # The metadata still describes the file; only the data frame carries cleaned names.
    assert dc.metadata.signal_column == "Alpha Sig"
    assert dc.metadata.info_column == "Beta Temp"

    base = dc.get_base_section()
    assert dc.sections.rowCount() == 1
    assert dc.active_section is base
    assert base.signal_name == "alpha_sig"
    assert base.info_name == "beta_temp"
    assert base.sampling_rate == FS
    assert base.is_locked


@pytest.mark.parametrize("name", ["recording.CSV", "recording.Csv"])
def test_open_and_load_ignore_extension_case(csv_file: Path, name: str) -> None:
    path = csv_file.with_name(name)
    csv_file.rename(path)
    dc = DataController()

    dc.open_file(path)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")
    dc.load_data()

    assert dc.metadata.file_format == InputFileFormat.CSV
    assert dc.has_data
    assert dc.base_df.height == N


@pytest.mark.parametrize("suffix", [".feather", ".ARROW", ".Ipc"])
def test_open_and_load_arrow_ipc_variants(csv_file: Path, suffix: str) -> None:
    path = csv_file.with_suffix(suffix)
    pl.read_csv(csv_file).write_ipc(path)
    dc = DataController()

    dc.open_file(path)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")
    dc.load_data()

    assert dc.metadata.file_format == InputFileFormat(suffix.lower())
    assert dc.base_df.height == N


def test_load_data_without_info_column(csv_file: Path) -> None:
    dc = DataController()
    dc.open_file(csv_file)
    dc.update_metadata(signal_col="Alpha Sig", info_col=COMBO_BOX_NO_SELECTION)

    dc.load_data()

    assert dc.base_df.columns == [INDEX_COL, "alpha_sig"]
    assert dc.get_base_section().info_name is None


def test_create_section_and_reload(csv_file: Path) -> None:
    dc = DataController()
    dc.open_file(csv_file)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")
    dc.load_data()

    dc.create_section(100, 299)
    assert dc.sections.rowCount() == 2
    section = dc.sections.editable_sections[0]
    assert section.global_bounds == (100, 299)
    assert section.data.height == 200
    assert section.signal_name == "alpha_sig"
    assert not section.is_locked
    # A section is a slice of the base data, not a filtered copy.
    base = dc.get_base_section()
    assert section.raw_signal.equals(base.raw_signal.slice(100, 200))
    assert section.data.get_column(INDEX_COL).to_list() == list(range(100, 300))
    assert dc.base_df.height == base.data.height, "base_df is a view on the base section"

    # Loading again discards sections but keeps the user's metadata choices.
    dc.load_data()
    assert dc.sections.rowCount() == 1
    assert dc.sections.editable_sections == []
    assert dc.metadata.signal_column == "Alpha Sig"
    assert dc.active_section is dc.get_base_section()


def test_new_sections_start_with_the_default_rate_settings(csv_file: Path) -> None:
    dc = DataController()
    dc.open_file(csv_file)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")
    dc.load_data()
    dc.create_section(100, 299)

    assert all(s.rate == RateSettings() for s in dc.sections.all_sections)


# --- Facade: every mutation goes through the controller and emits one `sig_section_changed` ---------------------------


def _loaded_with_section(csv_file: Path) -> tuple[DataController, list[tuple[object, SectionChange]]]:
    """A controller with one 20 s editable section active, and a recorder for `sig_section_changed`."""
    dc = DataController(thread_pool=SyncRunner())
    dc.open_file(csv_file)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")
    dc.load_data()
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))

    emitted: list[tuple[object, SectionChange]] = []
    dc.sig_section_changed.connect(lambda section, flags: emitted.append((section, flags)))
    return dc, emitted


def sine_peaks() -> np.ndarray:
    """Maxima of the fixture's 1 Hz sine: one per second."""
    return np.arange(25, N, FS)


def test_active_section_signal_carries_the_section(csv_file: Path) -> None:
    dc = DataController()
    dc.open_file(csv_file)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")
    activated: list[object] = []
    dc.sig_active_section_changed.connect(activated.append)

    dc.load_data()
    dc.create_section(0, 199)
    dc.set_active_section(dc.sections.index(1))

    assert activated == [dc.get_base_section(), dc.sections.editable_sections[0]]
    assert dc.active_section_model.df.height == 200


def test_apply_processing_emits_signal_peaks_and_rate(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section

    dc.apply_processing(ProcessingRequest(filters=TEMPLATE_PPG_ELGENDI.filters))
    assert emitted == [(section, SectionChange.SIGNAL | SectionChange.PEAKS | SectionChange.RATE)]
    assert section.is_filtered

    dc.reset_signal()
    assert emitted[-1] == (section, SectionChange.SIGNAL | SectionChange.PEAKS | SectionChange.RATE)
    assert not section.is_filtered
    assert section.processed_signal.equals(section.raw_signal)


def test_peak_edits_emit_peaks_and_rate(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section
    request = PeakDetectionRequest.of(PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=40)))

    dc.detect_peaks(request)
    assert section.peaks_local.to_list() == sine_peaks().tolist()
    assert emitted[-1] == (section, SectionChange.PEAKS | SectionChange.RATE)

    dc.update_peaks("remove", np.array([25]))
    assert section.peaks_local.to_list() == sine_peaks().tolist()[1:]
    assert section.manual_peak_edits.removed == [25]
    assert emitted[-1] == (section, SectionChange.PEAKS | SectionChange.RATE)

    dc.clear_peaks()
    assert section.peaks_local.is_empty()
    assert section.rate_data.is_empty()
    assert emitted[-1] == (section, SectionChange.PEAKS | SectionChange.RATE)

    dc.detect_peaks_in_range(1000, 1500, request)
    assert section.peaks_local.to_list() == [1025, 1125, 1225, 1325, 1425]
    assert emitted[-1] == (section, SectionChange.PEAKS | SectionChange.RATE)
    assert len(emitted) == 4, "exactly one emission per mutation"


SHORT_RATE = RateSettings(window_length=10, step=2)
"""10 s windows every 2 s: in the 20 s fixture the starts 0, 2, ..., 10 are complete, each holding 10 peaks."""


def _config() -> ProcessingConfig:
    """The PPG band-pass with a detector whose result on the 1 Hz sine is known, and a rate that fits 20 s."""
    return attrs.evolve(
        TEMPLATE_PPG_ELGENDI.derive("Sine"),
        detection=PeakDetectionRequest.of(
            PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=40))
        ),
        rate=SHORT_RATE,
    )


def test_run_config_processes_then_detects(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section
    dc.update_peaks("add", np.array([3]))  # an earlier peak that the run has to replace
    emitted.clear()
    config = _config()

    dc.run_config(config)

    assert section.applied_config is config
    assert section.peaks_detected
    assert not section.processed_signal.equals(section.raw_signal)
    peaks = section.peaks_local.to_list()
    assert 3 not in peaks
    assert len(peaks) == len(sine_peaks()), "one peak per second of the 1 Hz sine, found on the processed signal"
    assert section.manual_peak_edits.added == [], "a run discards manual edits"
    assert section.rate == SHORT_RATE
    assert section.rate_data.get_column("rate_bpm").to_list() == pytest.approx([60.0] * 6)
    summary = section.get_summary()["processing_parameters"]
    assert summary["configuration"] == "Sine"
    assert summary["peak_detection_steps"] == [{"method": "local_maxima", "parameters": {"search_radius": 40}}]
    assert emitted == [
        (section, SectionChange.SIGNAL | SectionChange.PEAKS | SectionChange.RATE),
        (section, SectionChange.PEAKS | SectionChange.RATE),
    ]


def _threshold(value: float) -> PeakStep:
    step = default_peak_step(PeakRefinementMethod.AmplitudeThreshold)
    return PeakStep(step.method, {**(step.params or {}), "method": PeakThresholdMethod.FixedValue, "value": value})


def test_run_config_runs_every_detection_step(csv_file: Path) -> None:
    """The filtered sine peaks near 1: a threshold of 5 leaves no peak, one of -5 leaves all of them."""
    dc, _ = _loaded_with_section(csv_file)
    section = dc.active_section
    detector = _config().detection.detector

    dc.run_config(attrs.evolve(_config(), detection=PeakDetectionRequest.of(detector, _threshold(-5.0))))
    assert len(section.peaks_local) == len(sine_peaks())

    strict = attrs.evolve(_config(), name="Strict", detection=PeakDetectionRequest.of(detector, _threshold(5.0)))
    dc.run_config(strict)

    assert section.applied_config is strict
    assert section.peaks_detected and section.peaks_local.is_empty()
    assert section.get_summary()["processing_parameters"]["peak_detection_steps"] == [
        step.to_dict() for step in strict.detection.steps
    ]


def test_detection_steps_that_cannot_run_are_reported_and_change_nothing(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section
    dc.update_peaks("add", np.array([3]))
    emitted.clear()
    failures: list[Exception] = []
    dc.sig_task_failed.connect(failures.append)

    dc.detect_peaks(PeakDetectionRequest.of(_threshold(0.5)))

    assert len(failures) == 1 and isinstance(failures[0], ValueError)
    assert "has to be a peak detector" in str(failures[0])
    assert section.peaks_local.to_list() == [3] and not section.peaks_detected
    assert emitted == []


def test_run_config_skips_detection_when_processing_fails(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section
    tasks: list[str] = []
    dc.sig_task_started.connect(tasks.append)
    errors: list[str] = []
    sink = logger.add(lambda message: errors.append(message.record["message"]), level="ERROR")
    # A 60 Hz cutoff is above the Nyquist frequency of the 100 Hz fixture.
    broken = attrs.evolve(
        _config(),
        name="Broken",
        filters=({"method": FilterMethod.Butterworth, "lowcut": 60.0, "highcut": None, "order": 2},),
    )

    try:
        dc.run_config(broken)
    finally:
        logger.remove(sink)

    assert tasks == [], "no detection worker was started"
    assert len(errors) == 1 and "'Broken' failed" in errors[0]
    assert section.applied_config is None
    assert section.processed_signal.equals(section.raw_signal)
    assert emitted == [(section, SectionChange.SIGNAL | SectionChange.PEAKS | SectionChange.RATE)], (
        "the views are told that the section was reset"
    )


def test_run_config_leaves_a_locked_section_alone(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section
    section.set_locked(True)

    dc.run_config(_config())

    assert emitted == []
    assert section.applied_config is None
    assert section.peaks_local.is_empty()


def test_lock_and_unlock(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section
    tasks: list[str] = []
    dc.sig_task_started.connect(tasks.append)
    dc.sig_task_finished.connect(lambda: tasks.append("finished"))
    failures: list[Exception] = []
    dc.sig_task_failed.connect(failures.append)

    dc.lock_active()
    assert len(failures) == 1 and isinstance(failures[0], RuntimeError) and "at least 3" in str(failures[0])
    assert emitted == [], "a failed lock changes nothing"
    assert not section.is_locked
    assert tasks == ["Creating section result...", "finished"], "the busy indicator is released on failure too"

    dc.update_peaks("add", sine_peaks())
    dc.lock_active()
    assert section.is_locked
    assert not section.peak_data.is_empty()
    assert "global_index" in section.peak_data.columns and "beta_temp" in section.peak_data.columns
    assert "beta_temp_mean" in section.rate_data.columns, "the locked rate carries the full info statistics"
    assert emitted[-1] == (section, SectionChange.LOCK | SectionChange.RESULT)
    assert len(failures) == 1

    # A locked section is not touched by a late detection result or another lock.
    emitted.clear()
    dc.detect_peaks(
        PeakDetectionRequest.of(PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=40)))
    )
    dc.lock_active()
    assert emitted == []

    dc.unlock_active()
    assert not section.is_locked
    assert emitted[-1] == (section, SectionChange.LOCK)


def test_update_rate_keeps_signal_peaks_and_manual_edits(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section
    dc.run_config(attrs.evolve(_config(), rate=RateSettings()))
    last_peak = section.peaks_local.to_list()[-1]
    dc.update_peaks("remove", np.array([last_peak]))
    dc.update_peaks("add", np.array([3]))
    processed = section.processed_signal
    peaks = section.peaks_local.to_list()
    assert section.rate_data.is_empty(), "60 s windows never complete in a 20 s section"
    emitted.clear()

    dc.update_rate(SHORT_RATE)

    assert emitted == [(section, SectionChange.RATE)]
    assert section.rate == SHORT_RATE
    assert section.applied_config is not None and section.applied_config.rate == SHORT_RATE
    assert section.processed_signal.equals(processed)
    assert section.peaks_local.to_list() == peaks
    assert section.manual_peak_edits.added == [3]
    assert section.manual_peak_edits.removed == [last_peak]
    assert section.rate_data.height == 6

    emitted.clear()
    dc.update_rate(RateSettings(method=RateComputationMethod.Instantaneous))
    assert section.rate_data.height == N, "the instantaneous rate has one value per sample"
    assert emitted == [(section, SectionChange.RATE)]


def test_update_rate_without_peaks_stores_the_settings(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section

    dc.update_rate(SHORT_RATE)

    assert section.rate == SHORT_RATE
    assert section.rate_data.is_empty()
    assert emitted == [(section, SectionChange.RATE)]

    dc.update_peaks("add", sine_peaks())
    assert section.rate_data.height == 6, "the stored settings apply as soon as there are peaks"


def test_update_rate_leaves_a_locked_section_alone(csv_file: Path) -> None:
    dc, emitted = _loaded_with_section(csv_file)
    section = dc.active_section
    dc.run_config(_config())
    dc.lock_active()
    locked_rate = section.rate_data
    emitted.clear()

    dc.update_rate(RateSettings(window_length=5, step=1))

    assert emitted == []
    assert section.rate == SHORT_RATE
    assert section.rate_data is locked_rate


def test_rate_settings_are_per_section(csv_file: Path) -> None:
    dc, _ = _loaded_with_section(csv_file)
    first = dc.active_section
    dc.create_section(0, 999)

    dc.update_rate(SHORT_RATE)

    assert first.rate == SHORT_RATE
    assert dc.sections.editable_sections[-1].rate == RateSettings()


def test_workers_deliver_on_the_gui_thread(csv_file: Path, qapp: QtCore.QCoreApplication) -> None:
    """With the real thread pool, results are applied on the controller's thread, not the worker's."""
    dc = DataController()  # global QThreadPool
    dc.open_file(csv_file)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")
    dc.load_data()
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))
    section = dc.active_section

    seen: list[tuple[int, SectionChange]] = []
    dc.sig_section_changed.connect(lambda s, f: seen.append((threading.get_ident(), f)))
    finished: list[bool] = []
    dc.sig_task_finished.connect(lambda: finished.append(True))

    dc.detect_peaks(
        PeakDetectionRequest.of(PeakStep(PeakDetectionAlgorithm.LocalMaxima, PeaksLocalMaxima(search_radius=40)))
    )
    _wait_until(qapp, lambda: len(finished) == 1)
    assert section.peaks_local.to_list() == sine_peaks().tolist()
    assert seen == [(threading.get_ident(), SectionChange.PEAKS | SectionChange.RATE)]

    dc.lock_active()
    _wait_until(qapp, lambda: len(finished) == 2)
    assert section.is_locked
    assert seen[-1] == (threading.get_ident(), SectionChange.LOCK | SectionChange.RESULT)


def _wait_until(qapp: QtCore.QCoreApplication, condition: Callable[[], bool], timeout_s: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError("background task did not finish in time")
        qapp.processEvents()
        time.sleep(0.01)


def test_refresh_table_models_keeps_frames(csv_file: Path) -> None:
    dc, _ = _loaded_with_section(csv_file)
    before = dc.active_section_model.df
    resets: list[bool] = []
    dc.active_section_model.modelReset.connect(lambda: resets.append(True))

    dc.refresh_table_models()

    assert dc.active_section_model.df is before
    assert resets == [True]


# --- Channels: one file, several signal columns, each with its own sections -------------------------------------------


def _loaded(csv_file: Path) -> DataController:
    dc = DataController(thread_pool=SyncRunner())
    dc.open_file(csv_file)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")
    dc.load_data()
    return dc


def _count_reads(dc: DataController, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None]]:
    reads: list[tuple[str, str | None]] = []
    original = dc._read_frame

    def counting(signal_col: str, info_col: str | None) -> pl.DataFrame:
        reads.append((signal_col, info_col))
        return original(signal_col, info_col)

    monkeypatch.setattr(dc, "_read_frame", counting)
    return reads


def test_load_data_reads_only_the_selected_channel(csv_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dc = DataController(thread_pool=SyncRunner())
    dc.open_file(csv_file)
    dc.update_metadata(signal_col="Alpha Sig", info_col="Beta Temp")
    reads = _count_reads(dc, monkeypatch)
    order: list[object] = []
    dc.sig_new_data.connect(lambda: order.append("new_data"))
    dc.sig_channel_changed.connect(lambda ch: order.append(("channel", ch.file_column)))
    dc.sig_active_section_changed.connect(lambda s: order.append(("section", s.signal_name)))

    dc.load_data()

    assert dc.channels == ["time", "Alpha Sig", "Beta Temp"], "the text column is not a channel"
    assert dc.active_channel == "Alpha Sig"
    assert dc.loaded_channels == ["Alpha Sig"]
    assert reads == [("Alpha Sig", "Beta Temp")]
    assert order == ["new_data", ("channel", "Alpha Sig"), ("section", "alpha_sig")], (
        "listeners fill the channel list on sig_new_data before the first channel is announced"
    )


def test_switching_channels_keeps_sections(csv_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dc = _loaded(csv_file)
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))
    first = dc.active_section
    dc.update_peaks("add", sine_peaks())
    first_model = dc.sections
    reads = _count_reads(dc, monkeypatch)
    metadata_emits: list[object] = []
    dc.sig_new_metadata.connect(metadata_emits.append)

    dc.set_active_channel("Beta Temp")

    assert dc.active_channel == "Beta Temp"
    assert dc.metadata.signal_column == "Beta Temp" and metadata_emits == [dc.metadata]
    assert dc.sections is not first_model and dc.sections.rowCount() == 1
    base = dc.get_base_section()
    assert base.signal_name == "beta_temp"
    assert base.info_name is None, "the info column cannot be its own info column"
    assert dc.base_df.columns == [INDEX_COL, "beta_temp"]
    assert dc.active_section is base
    assert dc.active_section_model.df.height == N
    dc.create_section(100, 299)
    assert str(dc.sections.editable_sections[0].section_id) == "Section_beta_temp_001"

    dc.set_active_channel("Alpha Sig")

    assert dc.sections is first_model
    assert dc.sections.editable_sections == [first]
    assert dc.active_section is first, "a channel remembers its active section"
    assert first.peaks_local.to_list() == sine_peaks().tolist()
    assert reads == [("Beta Temp", None)], "a channel is read once, on its first activation"
    assert dc.loaded_channels == ["Alpha Sig", "Beta Temp"]


def test_set_active_channel_ignores_unknown_and_current(csv_file: Path) -> None:
    dc = _loaded(csv_file)
    emitted: list[object] = []
    dc.sig_channel_changed.connect(emitted.append)

    dc.set_active_channel("Label")
    dc.set_active_channel("Alpha Sig")
    dc.set_active_channel("does not exist")

    assert emitted == []
    assert dc.active_channel == "Alpha Sig"


def test_results_reach_sections_of_inactive_channels(csv_file: Path) -> None:
    dc = _loaded(csv_file)
    dc.create_section(0, N - 1)
    dc.set_active_section(dc.sections.index(1))
    section = dc.active_section
    model = dc.sections
    dc.update_peaks("add", sine_peaks())
    result = SectionResultWorker(section).compute()  # what the thread pool would deliver later

    dc.set_active_channel("Beta Temp")
    changed: list[int] = []
    model.dataChanged.connect(lambda tl, br, roles=None: changed.append(tl.row()))
    emitted: list[tuple[object, SectionChange]] = []
    dc.sig_section_changed.connect(lambda s, f: emitted.append((s, f)))

    dc._on_section_result(result)

    assert section.is_locked
    assert changed == [1], "the lock icon of the inactive channel's list is refreshed"
    assert emitted == [(section, SectionChange.LOCK | SectionChange.RESULT)]
    assert dc.channel_sections() == {"Alpha Sig": [section]}, "only channels with sections are exported"


def test_reload_drops_every_channel(csv_file: Path) -> None:
    dc = _loaded(csv_file)
    dc.create_section(0, 199)
    dc.set_active_channel("Beta Temp")
    dc.create_section(0, 199)

    dc.load_data()

    assert dc.active_channel == "Beta Temp", "the last active channel is the one loaded"
    assert dc.loaded_channels == ["Beta Temp"]
    assert dc.channel_sections() == {}


def test_load_data_refuses_incomplete_metadata(csv_file: Path) -> None:
    dc = DataController()
    dc.open_file(csv_file)
    dc.update_metadata(sampling_rate=0, signal_col="Alpha Sig", info_col=COMBO_BOX_NO_SELECTION)

    dc.load_data()

    assert not dc.has_data
    assert dc.loaded_channels == []
