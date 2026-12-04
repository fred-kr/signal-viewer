"""
`DataController`: owns the open file, its channels and sections, and is the only object that mutates a `Section`.

See the class docstring for the signal contract that the GUI relies on.
"""

import functools
from collections.abc import Callable
from pathlib import Path
from typing import Any

import attrs
import mne.io
import numpy as np
import numpy.typing as npt
import polars as pl
from loguru import logger
from PySide6 import QtCore

from signal_viewer.constants import INDEX_COL, TIMESTAMP_COL
from signal_viewer.enum_defs import InputFileFormat, SectionChange, TextFileSeparator
from signal_viewer.sv_config import Config
from signal_viewer.sv_data.data_models import DataFrameModel, FileMetadata, SectionListModel
from signal_viewer.sv_data.file_io import detect_sampling_rate, read_edf
from signal_viewer.sv_data.processing_config import ProcessingConfig
from signal_viewer.sv_data.project_file import (
    ChannelState,
    ProjectContents,
    SectionState,
    SessionState,
    SourceFile,
    columns_from_schema,
    schema_from_columns,
)
from signal_viewer.sv_data.section import Section
from signal_viewer.sv_data.workers import (
    PeakDetectionResult,
    PeakDetectionWorker,
    SectionResultData,
    SectionResultWorker,
    Worker,
    WorkerRunner,
)
from signal_viewer.type_defs import (
    DoubleBeatSettings,
    PeakDetectionRequest,
    ProcessingRequest,
    RateSettings,
    UpdatePeaksAction,
)

# Rows polars inspects to infer the dtype of each text-file column. The default (100) turns a numeric column into
# `String` when one of the first rows holds a stray non-numeric value, which would hide it from the channel list.
_CSV_INFER_SCHEMA_LENGTH = 10_000


@attrs.define(eq=False)
class Channel:
    """
    One signal column of the loaded file together with everything the user did on it.

    Created the first time the channel is activated (see `DataController.set_active_channel`); the frame is read
    from the file at that moment and kept until the file is closed.
    """

    file_column: str
    """Column name as it appears in the file and in the channel dropdown."""
    name: str
    """Cleaned column name, the `signal_name` of every section of this channel."""
    base_section: Section
    sections: SectionListModel
    active_section: Section


def _detect_sampling_rate(lf: pl.LazyFrame, schema: dict[str, pl.DataType]) -> int:
    """
    The sampling rate from the file's time column, `0` when it cannot be told.

    A date-time column is the time column outright; only without one does `detect_sampling_rate` guess among the
    columns, where integer sensor columns would otherwise count as candidates and make the guess fail.

    Caught failures: `ValueError` (no time column, several candidates, unsupported dtype), `IndexError` (empty or
    all-null time column), `PolarsError` (a value further down the file does not parse) and `OSError` (file gone or
    unreadable).
    """
    time_col = next((c for c, dtype in schema.items() if dtype.base_type() is pl.Datetime), None)
    try:
        if time_col is not None:
            return detect_sampling_rate(lf.filter(pl.col(time_col).is_not_null()), time_column=time_col)
        return detect_sampling_rate(lf)
    except (ValueError, IndexError, OSError, pl.exceptions.PolarsError) as e:
        logger.debug(f"Sampling rate not detected: {e}")
        return 0


def _drop_empty_rows(df: pl.DataFrame, file_name: str) -> pl.DataFrame:
    """
    `df` without rows in which every column is empty.

    Recordings appended from hourly logger files have an empty line between the hours and at the end; read as
    rows, each would be a sample without time and signal. The row index is added after this, so it stays gapless.
    """
    empty = pl.all_horizontal(pl.all().is_null())
    n_empty = df.select(empty.sum()).item()
    if n_empty:
        logger.info(f"Skipped {n_empty} empty lines in {file_name}.")
        df = df.filter(~empty)
    return df


def _fill_missing_times(times: pl.Series, file_name: str) -> pl.Series:
    """
    The file's time column as naive microsecond date-times; rows without a time get one interpolated linearly from
    their neighbours (or extended at the ends), so the clock never has holes.
    """
    times = times.dt.replace_time_zone(None).cast(pl.Datetime("us"))
    n_missing = times.null_count()
    if n_missing == 0 or n_missing == times.len():
        return times
    logger.info(f"{n_missing} rows of {file_name} have no time; it was interpolated from the rows around them.")
    as_int = times.cast(pl.Int64).interpolate()
    known = as_int.is_not_null().to_numpy()
    if not known.all():
        # Before the first or after the last known time: continue with the mean step between known times.
        positions = np.flatnonzero(known)
        first, last = int(positions[0]), int(positions[-1])
        values = as_int.to_numpy()  # float64 with NaN where the time is unknown
        step = (values[last] - values[first]) / max(last - first, 1)
        extended = values[first] + (np.arange(values.size) - first) * step
        as_int = pl.Series(times.name, np.where(known, values, extended).round().astype(np.int64))
    return as_int.cast(pl.Datetime("us")).alias(times.name)


def _base_columns(base: Section) -> list[str]:
    """The columns of a base section that come from the file: `index`, signal, info and clock time, as present."""
    columns = [INDEX_COL, base.signal_name] + ([base.info_name] if base.info_name is not None else [])
    if TIMESTAMP_COL in base.data.columns:
        columns.append(TIMESTAMP_COL)
    return columns


class DataController(QtCore.QObject):
    """
    Owns the loaded file, its metadata, and every `Section` of every channel.

    A channel is one numeric column of the file. Each channel keeps its own base section and `SectionListModel`
    (`Channel`); `sections`, `active_section` and the other section accessors refer to the active channel.
    Switching channels keeps the sections of the previous one in memory.

    It is the only object that calls mutating methods on a `Section`. Every mutation of the active section ends in
    exactly one `sig_section_changed(section, flags)` emission, where `flags` is a `SectionChange` naming what
    changed, so views refresh only the parts named.

    Peak detection and the section result run on `thread_pool` (see `sv_data.workers`). The workers only compute; the
    result comes back to this object's thread and is applied here, so sections are never touched from two threads.
    `sig_task_started` / `sig_task_finished` bracket every background run for a busy indicator.
    """

    sig_user_input_required = QtCore.Signal(set)
    sig_new_metadata = QtCore.Signal(object)  # FileMetadata
    sig_new_data = QtCore.Signal()
    sig_channel_changed = QtCore.Signal(object)  # the now-active Channel
    sig_active_section_changed = QtCore.Signal(object)  # the now-active Section
    sig_section_changed = QtCore.Signal(object, object)  # (Section, SectionChange)
    # The Section whose peaks were rated by its double beat check as a whole: after a detection and after Check
    # Double Beats. Not after single peak edits, which rate the peaks again as well.
    sig_double_beats_checked = QtCore.Signal(object)
    sig_task_started = QtCore.Signal(str)  # description of the background task
    sig_task_finished = QtCore.Signal()
    sig_task_failed = QtCore.Signal(object)  # the raised Exception instance

    def __init__(self, parent: QtCore.QObject | None = None, thread_pool: WorkerRunner | None = None) -> None:
        super().__init__(parent)
        self.has_data = False
        self._thread_pool: WorkerRunner = thread_pool or QtCore.QThreadPool.globalInstance()
        # Keeps running workers (and their signal objects) alive until `sig_finished` arrives.
        self._running_workers: set[Worker] = set()

        self._metadata: FileMetadata | None = None
        # The source file as the opened project recorded it; `None` when the data came from a file directly.
        self._project_source: SourceFile | None = None

        self._channels: dict[str, Channel] = {}
        self._active_channel: Channel | None = None
        # What `sections` returns while no channel is active, so views bound early see an empty list.
        self._no_sections = SectionListModel(parent=self)

        self.active_section_model = DataFrameModel(self)
        self.result_model_peaks = DataFrameModel(self)
        self.result_model_rate = DataFrameModel(self)

        self._reader_funcs: dict[str, Callable[[Path], pl.LazyFrame]] = {
            # `try_parse_dates` turns a text column like `2026-08-05 17:00:00.275` into a date-time column: it
            # becomes the clock time of the recording (`FileMetadata.time_column`) and lets the sampling rate be
            # detected.
            ".csv": functools.partial(
                pl.scan_csv,
                separator=TextFileSeparator.Comma,
                infer_schema_length=_CSV_INFER_SCHEMA_LENGTH,
                try_parse_dates=True,
            ),
            ".txt": self._scan_txt,
            ".tsv": functools.partial(
                pl.scan_csv,
                separator=TextFileSeparator.Tab,
                infer_schema_length=_CSV_INFER_SCHEMA_LENGTH,
                try_parse_dates=True,
            ),
            ".feather": pl.scan_ipc,
            ".arrow": pl.scan_ipc,
            ".ipc": pl.scan_ipc,
        }

    @staticmethod
    def _scan_txt(file_path: Path) -> pl.LazyFrame:
        """Scans a `.txt` file with the separator currently set in the settings, so a change applies to the next file."""
        return pl.scan_csv(
            file_path,
            separator=Config.data.text_file_separator,
            infer_schema_length=_CSV_INFER_SCHEMA_LENGTH,
            try_parse_dates=True,
        )

    # --- Channels ----------------------------------------------------------------------------------------------------

    @property
    def channels(self) -> list[str]:
        """File column names that can be edited as a channel (the numeric columns), in file order."""
        return self._metadata.numeric_columns if self._metadata is not None else []

    @property
    def active_channel(self) -> str | None:
        """File column name of the active channel, `None` before data is loaded."""
        return self._active_channel.file_column if self._active_channel is not None else None

    @property
    def loaded_channels(self) -> list[str]:
        """Channels whose data has been read from the file, in `channels` order."""
        return [c for c in self.channels if c in self._channels]

    def _require_channel(self) -> Channel:
        if self._active_channel is None:
            raise ValueError("No data available. Select a valid file to load, and try again.")
        return self._active_channel

    @QtCore.Slot(str)
    def set_active_channel(self, file_column: str) -> None:
        """
        Makes `file_column` the channel being edited.

        The channel is read from the file the first time it is activated. Sections of the previously active channel
        stay in memory. Emits `sig_channel_changed` and then `sig_active_section_changed` for the channel's active
        section; unknown names and the already active channel are ignored.

        A channel that cannot be read (the source file of a project is gone, or no longer holds the column) is
        logged as an error. The active channel stays, and `sig_channel_changed` is emitted for it again so a
        channel selector falls back to it.
        """
        if not self.has_data or file_column not in self.channels:
            logger.warning(f"Cannot switch to channel '{file_column}': not a numeric column of the loaded file.")
            return
        if self._active_channel is not None and self._active_channel.file_column == file_column:
            return
        try:
            channel = self._get_or_create_channel(file_column)
        except Exception as e:
            logger.opt(exception=e).error(f"Channel '{file_column}' could not be loaded.\n\n{e}")
            if self._active_channel is not None:
                self.sig_channel_changed.emit(self._active_channel)
                self.sig_active_section_changed.emit(self._active_channel.active_section)
            return
        self._activate(channel)

    def _get_or_create_channel(self, file_column: str) -> Channel:
        channel = self._channels.get(file_column)
        if channel is not None:
            return channel

        metadata = self.metadata
        info_file_column = metadata.info_column_or_none
        if info_file_column == file_column:
            # A column cannot be signal and info at the same time; the channel simply has no info column.
            info_file_column = None

        if not metadata.file_exists:
            stored = " It is not stored in the project, which holds the channels that were loaded when it was saved."
            raise FileNotFoundError(
                f"The channel has to be read from '{metadata.file_name}', which was not found at "
                f"{metadata.file_path}.{stored if self._project_source is not None else ''}"
            )
        df = self._read_frame(file_column, info_file_column)
        name = metadata.name_map.get(file_column, file_column)
        info_name = None if info_file_column is None else metadata.name_map.get(info_file_column, info_file_column)

        # The base section owns the only copy of this channel's data; `base_df` and every other section are views.
        base = Section(df, signal_name=name, sampling_rate=metadata.sampling_rate, info_column=info_name)
        base.set_locked(True)
        model = SectionListModel(parent=self)
        model.add_section(base)

        channel = Channel(file_column=file_column, name=name, base_section=base, sections=model, active_section=base)
        self._channels[file_column] = channel
        logger.info(f"Loaded channel '{file_column}' from {metadata.file_name}")
        return channel

    def _activate(self, channel: Channel) -> None:
        self._active_channel = channel
        if self.metadata.signal_column != channel.file_column:
            self.metadata.signal_column = channel.file_column
            Config.internal.last_signal_column = channel.file_column
            self.sig_new_metadata.emit(self.metadata)
        self.active_section_model.set_df(channel.active_section.data)
        self.sig_channel_changed.emit(channel)
        self.sig_active_section_changed.emit(channel.active_section)

    def _reset_channels(self) -> None:
        """Drops every channel, section and result so `load_data` or `load_project` can start from nothing."""
        for channel in self._channels.values():
            channel.sections.clear()
        self._channels.clear()
        self._active_channel = None
        self.active_section_model.set_df(pl.DataFrame())
        self.result_model_peaks.set_df(pl.DataFrame())
        self.result_model_rate.set_df(pl.DataFrame())
        self.has_data = False

    def _all_sections(self) -> list[Section]:
        return [s for channel in self._channels.values() for s in channel.sections.all_sections]

    def _model_of(self, section: Section) -> SectionListModel | None:
        """The list model holding `section`, whichever channel it belongs to."""
        for channel in self._channels.values():
            if channel.sections.index_of(section).isValid():
                return channel.sections
        return None

    def channel_sections(self) -> dict[str, list[Section]]:
        """The user-created sections per channel, for every loaded channel that has at least one."""
        result: dict[str, list[Section]] = {}
        for file_column in self.loaded_channels:
            editable = self._channels[file_column].sections.editable_sections
            if editable:
                result[file_column] = editable
        return result

    # --- Active channel accessors ------------------------------------------------------------------------------------

    @property
    def base_df(self) -> pl.DataFrame:
        """
        The loaded columns (`index`, signal, info and, when the file has one, the clock time `timestamp`) of the
        whole file for the active channel.

        A column selection on the base section's frame, so no second copy of the data exists.
        """
        base = self.get_base_section()
        return base.data.select(_base_columns(base))

    @property
    def sections(self) -> SectionListModel:
        """The active channel's sections; an empty model while no data is loaded."""
        return self._active_channel.sections if self._active_channel is not None else self._no_sections

    @property
    def metadata(self) -> FileMetadata:
        """
        Metadata of the open file.

        Raises
        ------
        ValueError
            When no file is open.
        """
        if self._metadata is None:
            raise ValueError("No data available.")
        return self._metadata

    def get_base_section(self) -> Section:
        """The base section of the active channel (the whole file)."""
        return self._require_channel().base_section

    @property
    def active_section(self) -> Section:
        """The section being edited. Raises `ValueError` when no file is loaded."""
        return self._require_channel().active_section

    @QtCore.Slot(QtCore.QModelIndex)
    def set_active_section(self, model_index: QtCore.QModelIndex) -> None:
        """Makes the section at `model_index` of the active channel's list model active and emits `sig_active_section_changed`."""
        section = self.sections.data(model_index, QtCore.Qt.ItemDataRole.UserRole)
        if isinstance(section, Section):
            self._require_channel().active_section = section
            self.active_section_model.set_df(section.data)
            self.sig_active_section_changed.emit(section)

    @property
    def base_section_index(self) -> QtCore.QModelIndex:
        """Model index of the base section (always row 0)."""
        return self.sections.index(0)

    # --- File handling -----------------------------------------------------------------------------------------------

    def update_metadata(
        self,
        sampling_rate: int | None = None,
        signal_col: str | None = None,
        info_col: str | None = None,
    ) -> None:
        """Changes one or more of sampling rate, signal column and info column of the open file and re-emits `sig_new_metadata`."""
        if self._metadata is None:
            return

        if sampling_rate is not None:
            self.metadata.sampling_rate = sampling_rate
        if signal_col is not None:
            self.metadata.signal_column = signal_col
        if info_col is not None:
            self.metadata.info_column = info_col

        self.sig_new_metadata.emit(self.metadata)

    @QtCore.Slot(str)
    def open_file(self, file_path: Path | str) -> None:
        """
        Reads the metadata of `file_path` (column names, dtypes, sampling rate when detectable) without loading data.

        Emits `sig_new_metadata` so the widgets fill, then `sig_user_input_required` when a required field (sampling
        rate, signal column) is still missing. Unsupported formats and missing files are logged as errors.
        """
        file_path = Path(file_path)
        if not file_path.is_file():
            logger.error(
                f"Path: {file_path} \n\nNo file exists at the specified path. Please check the path and try again."
            )

        path_suffix = file_path.suffix.lower()
        if path_suffix not in InputFileFormat:
            logger.error(f"Unsupported file format: {path_suffix}. Allowed formats: {', '.join(InputFileFormat)}")

        other_info: dict[str, Any] = {}
        schema: dict[str, pl.DataType]
        self._project_source = None

        if path_suffix == ".edf":
            edf_info = mne.io.read_raw_edf(file_path, preload=False, verbose=False)
            sampling_rate = int(edf_info.info["sfreq"])
            column_names: list[str] = edf_info.ch_names
            schema = {c: pl.Float64() for c in column_names}
            other_info = dict(edf_info.info)
        elif path_suffix in {".feather", ".arrow", ".ipc", ".csv", ".txt", ".tsv"}:
            lf = self._reader_funcs[path_suffix](file_path)
            schema = dict(lf.collect_schema())
            column_names = list(schema)
            sampling_rate = _detect_sampling_rate(lf, schema)
        elif path_suffix in {".xls", ".xlsx"}:
            lf = pl.read_excel(file_path).lazy()
            schema = dict(lf.collect_schema())
            column_names = list(schema)
            sampling_rate = _detect_sampling_rate(lf, schema)
        elif path_suffix == ".hdf5":
            raise NotImplementedError("Reading HDF5 files is not yet supported.")
        else:
            raise ValueError(f"Unsupported file format: {path_suffix}. Please select a valid file format.")

        # `FileMetadata.__init__` pre-selects the columns and sampling rate remembered in `Config.internal`.
        metadata = FileMetadata(file_path, column_names, sampling_rate, schema=schema)
        metadata.other_info = other_info
        self._metadata = metadata
        if not metadata.numeric_columns:
            logger.error(f"'{metadata.file_name}' has no numeric column, so there is no signal to load.")

        # Widgets are filled first, so the dialog opened by the second signal already shows the current values.
        self.sig_new_metadata.emit(self.metadata)
        if self.metadata.required_fields:
            self.sig_user_input_required.emit(set(self.metadata.required_fields))

    def _read_frame(self, signal_col: str, info_col: str | None) -> pl.DataFrame:
        """
        Reads `signal_col` (and `info_col`) from the file described by `metadata`, with a row index column, and the
        file's time column as `timestamp` when it has one (`FileMetadata.time_column`).

        Column names are the file's names on input and the cleaned names (`metadata.name_map`) on output.
        """
        suffix = self.metadata.file_format
        file_path = self.metadata.file_path
        separator = Config.data.text_file_separator

        columns = [signal_col] + ([info_col] if info_col is not None else [])
        if INDEX_COL in columns:
            raise ValueError(f"Column name '{INDEX_COL}' is reserved for internal use and cannot be loaded.")
        time_col = self.metadata.time_column if suffix != ".edf" else None
        if time_col is not None:
            columns.append(time_col)

        csv_kwargs: dict[str, Any] = {"columns": columns, "try_parse_dates": True}
        if suffix == ".csv":
            df = pl.read_csv(file_path, **csv_kwargs)
        elif suffix == ".txt":
            df = pl.read_csv(file_path, separator=separator, **csv_kwargs)
        elif suffix == ".tsv":
            df = pl.read_csv(file_path, separator=TextFileSeparator.Tab, **csv_kwargs)
        elif suffix in {".feather", ".arrow", ".ipc"}:
            df = pl.read_ipc(file_path, columns=columns)
        elif suffix == ".edf":
            df = read_edf(Path(file_path), signal_col, info_col)  # brings its own row index
        elif suffix == ".hdf5":
            raise NotImplementedError("Reading HDF5 files is not yet supported.")
        elif suffix in {".xls", ".xlsx"}:
            df = pl.read_excel(file_path, columns=columns)
        else:
            raise NotImplementedError(f"Unsupported file format: {suffix}.")

        if suffix != ".edf":
            df = _drop_empty_rows(df, self.metadata.file_name).with_row_index(INDEX_COL)

        names = dict(self.metadata.name_map)
        if time_col is not None:
            names[time_col] = TIMESTAMP_COL
            df = df.with_columns(_fill_missing_times(df.get_column(time_col), self.metadata.file_name))
        return df.rename(names, strict=False)

    def load_data(self) -> None:
        """
        Reads the channel selected in `metadata` from the file and makes it the active channel.

        Other channels are read when they are first activated (`set_active_channel`). Safe to call repeatedly: an
        earlier load of the same file is discarded first. The metadata itself is not modified, so the user's column
        and sampling-rate choices survive a reload.
        """
        if self._metadata is None:
            return
        if self.metadata.required_fields:
            logger.error(f"Cannot load data. {self.metadata.missing_fields_text()}")
            return

        # The only place the "last used" values are persisted. They hold the raw file column names so they can be
        # matched against the next file's columns.
        Config.internal.last_signal_column = self.metadata.signal_column
        Config.internal.last_info_column = self.metadata.info_column
        Config.internal.last_sampling_rate = self.metadata.sampling_rate

        self._reset_channels()
        # Reading happens before `has_data` flips, so a failed read leaves the controller empty.
        channel = self._get_or_create_channel(self.metadata.signal_column)
        self.has_data = True
        self.sig_new_data.emit()  # listeners fill the channel list here; the sections follow in `_activate`
        self._activate(channel)

    # --- Project file ------------------------------------------------------------------------------------------------

    @staticmethod
    def _section_state(section: Section) -> SectionState:
        edits = section.manual_peak_edits
        has_result = section.is_locked and not section.peak_data.is_empty() and not section.rate_data.is_empty()
        return SectionState(
            bounds=section.global_bounds,
            rate=section.rate,
            double_beat_check=section.double_beat_check,
            locked=has_result,
            config=section.applied_config,
            unreadable_config=section.unreadable_config,
            peaks_detected=section.peaks_detected,
            manual_added=list(edits.added),
            manual_removed=list(edits.removed),
            markers=section.marker_ranges(),
            # An untouched section is its bounds; storing a copy of the raw signal as "processed" would only cost space.
            frame=None if section.is_pristine else section.derived_frame(),
            peak_data=section.peak_data if has_result else None,
            rate_data=section.rate_data if has_result else None,
            double_beat_windows=section.double_beat_windows if section.has_double_beat_check else None,
        )

    def snapshot_project(self, project_path: Path | str | None = None) -> ProjectContents:
        """
        Everything a project file stores, taken from the current state: the raw data of every loaded channel (with
        the clock time when the file has one), their sections with processed signal, peaks, manual edits, markers,
        configuration and (when locked) results, and what is active. `project_path` is where the project will be written; the source file is recorded relative to it.

        The frames are shared with the sections, not copied (polars frames are immutable).

        Raises
        ------
        ValueError
            When no data is loaded.
        """
        active = self._require_channel()
        metadata = self.metadata

        if metadata.file_exists:
            source = SourceFile.describe(metadata.file_path, project_path)
        elif self._project_source is not None:
            source = self._project_source  # still missing: keep what the opened project knew about it
        else:
            source = SourceFile(name=metadata.file_name, path=metadata.file_path)

        channels: list[ChannelState] = []
        for file_column in self.loaded_channels:
            channel = self._channels[file_column]
            base = channel.base_section
            channels.append(
                ChannelState(
                    column=file_column,
                    signal_name=base.signal_name,
                    info_name=base.info_name,
                    time_name=TIMESTAMP_COL if TIMESTAMP_COL in base.data.columns else None,
                    data=base.data.select(_base_columns(base)),
                    sections=[self._section_state(s) for s in channel.sections.editable_sections],
                )
            )

        return ProjectContents(
            source=source,
            sampling_rate=metadata.sampling_rate,
            info_column=metadata.info_column_or_none,
            columns=columns_from_schema(metadata.schema),
            session=SessionState(
                channels=channels,
                active_channel=active.file_column,
                active_section=max(active.sections.index_of(active.active_section).row(), 0),
            ),
        )

    def _channel_from_state(self, state: ChannelState, sampling_rate: int) -> Channel:
        base = Section(state.data, state.signal_name, sampling_rate=sampling_rate, info_column=state.info_name)
        base.set_locked(True)
        model = SectionListModel(parent=self)
        model.add_section(base)

        base_df = base.data.select(_base_columns(base))
        for stored in state.sections:
            start, stop = stored.bounds
            section = Section(
                base_df.slice(start, stop - start + 1),
                state.signal_name,
                sampling_rate=sampling_rate,
                info_column=state.info_name,
                rate=stored.rate,
                double_beat_check=stored.double_beat_check,
            )
            # Markers first: a locked section refuses them, and the rate computed below carries `contains_marker`.
            for first, last in stored.markers:
                section.set_marker_range(first, last, True)
            if stored.frame is not None:
                section.restore_state(
                    derived=stored.frame,
                    applied_config=stored.config,
                    unreadable_config=stored.unreadable_config,
                    peaks_detected=stored.peaks_detected,
                    manual_added=stored.manual_added,
                    manual_removed=stored.manual_removed,
                    peak_data=stored.peak_data if stored.locked else None,
                    rate_data=stored.rate_data if stored.locked else None,
                    double_beat_windows=stored.double_beat_windows,
                )
            model.add_section(section)
        return Channel(
            file_column=state.column, name=state.signal_name, base_section=base, sections=model, active_section=base
        )

    def load_project(self, contents: ProjectContents) -> None:
        """
        Replaces whatever is loaded by the state stored in a project (see `project_file.read_project`).

        Signals, peaks and results are taken as stored; no filter or detector runs. Emits what opening and loading a
        file emit, in the same order: `sig_new_metadata`, `sig_new_data`, `sig_channel_changed`,
        `sig_active_section_changed`.

        Channels the project does not hold stay selectable. They are read from the source file on first use, when
        `contents.source_path` says where it is.
        """
        session = contents.session
        by_column = {state.column: state for state in session.channels}
        active_state = by_column.get(session.active_channel or "", session.channels[0])

        metadata = FileMetadata.from_stored(
            contents.source_path or contents.source.path,
            schema_from_columns(contents.columns),
            contents.sampling_rate,
            signal_column=active_state.column,
            info_column=contents.info_column,
        )
        for state in session.channels:
            # Stored frames carry the names they were saved with, whatever the name cleaning does today.
            metadata.name_map[state.column] = state.signal_name

        self._reset_channels()
        self._metadata = metadata
        self._project_source = contents.source
        self.sig_new_metadata.emit(metadata)

        for state in session.channels:
            self._channels[state.column] = self._channel_from_state(state, contents.sampling_rate)

        active = self._channels[active_state.column]
        stored_sections = active.sections.all_sections
        if 0 <= session.active_section < len(stored_sections):
            active.active_section = stored_sections[session.active_section]

        self.has_data = True
        self.sig_new_data.emit()
        self._activate(active)
        logger.info(f"Loaded {len(session.channels)} channel(s) from the project")

    # --- Sections ----------------------------------------------------------------------------------------------------

    def create_section(self, start: int, stop: int) -> None:
        """Creates a section covering the global indices `[start, stop]` and appends it to the active channel."""
        if self._active_channel is None:
            return
        base = self._active_channel.base_section
        # `index` is the row number, so the row offset equals the index value; a slice is a zero-copy view.
        data = self.base_df.slice(start, stop - start + 1)
        # A new section starts with the default rate settings; Run and Update Rate replace them.
        section = Section(data, base.signal_name, sampling_rate=base.sampling_rate, info_column=base.info_name)
        self._active_channel.sections.add_section(section)

    def delete_section(self, idx: QtCore.QModelIndex) -> None:
        """Removes the section at `idx` from the active channel and makes the base section active."""
        self.sections.remove_section(idx)
        self.set_active_section(self.base_section_index)

    # --- Active-section mutations ------------------------------------------------------------------------------------
    # Each method below is the single entry point for one kind of change. It mutates the active section and emits
    # `sig_section_changed` once with the flags describing what changed. `detect_peaks` and `lock_active` compute on
    # the thread pool and apply the result in `_on_peaks_detected` / `_on_section_result`. `run_config` chains two of
    # them (processing, then detection), so it leads to two emissions.

    @QtCore.Slot(object)
    def apply_processing(self, request: ProcessingRequest) -> None:
        """Resets the active section's signal and peaks, then applies `request`."""
        section = self.active_section
        section.apply_processing(request)
        self.sig_section_changed.emit(section, SectionChange.SIGNAL | SectionChange.PEAKS | SectionChange.RATE)

    @QtCore.Slot(object)
    def run_config(self, config: ProcessingConfig) -> None:
        """
        Run: applies the processing of `config` to the active section, then starts its peak detection on the result.

        The section takes over the rate settings and the double beat check of `config` and records it as its
        `applied_config`; the detected peaks are rated by the check when they arrive. The processing
        runs on the calling thread and emits `sig_section_changed` before the detection worker is created, so the
        worker copies the freshly processed signal.

        A processing step that fails (e.g. a cutoff above the Nyquist frequency) is logged as an error; the section
        is back at the raw signal then and no detection starts. A locked section is left alone.
        """
        section = self.active_section
        if section.is_locked:
            logger.warning("The active section is locked. Unlock it before processing the signal or detecting peaks.")
            return
        changes = SectionChange.SIGNAL | SectionChange.PEAKS | SectionChange.RATE
        try:
            section.apply_config(config)
        except Exception as e:
            logger.opt(exception=e).error(
                f"Processing with the configuration '{config.name}' failed: {e}\n\n"
                "The section was reset to the raw signal. Check the filter steps of the configuration and try again."
            )
            self.sig_section_changed.emit(section, changes)
            return
        self.sig_section_changed.emit(section, changes)
        self.detect_peaks(config.detection)

    @QtCore.Slot(object)
    def update_rate(self, rate: RateSettings) -> None:
        """
        Update Rate: gives the active section new rate settings and recomputes its rate from the existing peaks.

        Signal, peaks and manual edits are untouched. The settings are stored even while the section has no peaks,
        so they apply as soon as it has. A locked section keeps the settings its result was computed with.
        """
        section = self.active_section
        if section.is_locked:
            logger.warning("The active section is locked. Unlock it before changing its rate settings.")
            return
        section.set_rate_settings(rate)
        if not section.peaks_local.is_empty():
            section.update_rate_data()
        self.sig_section_changed.emit(section, SectionChange.RATE)

    @QtCore.Slot(object)
    def update_double_beat_check(self, settings: DoubleBeatSettings | None) -> None:
        """
        Check Double Beats: gives the active section new settings for its double beat check and rates the existing
        peaks with them; `None` switches the check off and removes its marks.

        Signal, peaks and manual edits are untouched; the rate is recomputed because it carries the marks of its
        windows. The settings are stored even while the section has no peaks, so they apply as soon as it has. A
        locked section keeps the marks its result was computed with.
        """
        section = self.active_section
        if section.is_locked:
            logger.warning("The active section is locked. Unlock it before changing its double beat check.")
            return
        section.set_double_beat_check(settings)
        flags = SectionChange.DOUBLE_BEATS
        if not section.peaks_local.is_empty():
            section.update_rate_data()
            flags |= SectionChange.RATE
        self.sig_section_changed.emit(section, flags)
        if section.has_double_beat_check:
            self.sig_double_beats_checked.emit(section)

    @QtCore.Slot()
    def reset_signal(self) -> None:
        """Restores the raw signal and discards peaks and processing parameters."""
        self.apply_processing(ProcessingRequest())

    @QtCore.Slot()
    def clear_peaks(self) -> None:
        """Removes every peak of the active section and clears its result frames."""
        section = self.active_section
        section.reset_peaks()
        self.sig_section_changed.emit(section, SectionChange.PEAKS | SectionChange.RATE)

    def detect_peaks(self, request: PeakDetectionRequest) -> None:
        """
        Starts peak detection on the active section's processed signal in the background.

        The existing peaks are replaced when the result arrives (`_on_peaks_detected`).
        """
        section = self.active_section
        if section.is_locked:
            logger.warning("The active section is locked. Unlock it before detecting peaks.")
            return
        self._start_worker(PeakDetectionWorker(section, request), "Detection running...")

    @QtCore.Slot(object)
    def _on_peaks_detected(self, result: PeakDetectionResult) -> None:
        section = result.section
        if section.is_locked:
            logger.warning(f"{section.section_id.pretty_name()} was locked while detection ran; result discarded.")
            return
        section.set_detected_peaks(result.peaks, result.request.steps)
        self.sig_section_changed.emit(section, SectionChange.PEAKS | SectionChange.RATE)
        if section.has_double_beat_check:
            self.sig_double_beats_checked.emit(section)

    def detect_peaks_in_range(self, start: int, stop: int, request: PeakDetectionRequest) -> None:
        """Runs the detection steps on section indices `[start, stop]` and adds the result to the existing peaks."""
        section = self.active_section
        section.detect_peaks_in_range(start, stop, request.steps)
        self.sig_section_changed.emit(section, SectionChange.PEAKS | SectionChange.RATE)

    @QtCore.Slot(str, object)
    def update_peaks(self, action: UpdatePeaksAction, indices: npt.NDArray[np.intp]) -> None:
        """Adds or removes single peaks at section indices `indices` (manual edits from the plot)."""
        section = self.active_section
        section.update_peaks(action, indices)
        self.sig_section_changed.emit(section, SectionChange.PEAKS | SectionChange.RATE)

    def set_markers_in_range(self, start: int, stop: int, marked: bool) -> None:
        """Marks (`marked=True`) or unmarks the section indices `[start, stop]` of the active section (Ctrl+M)."""
        section = self.active_section
        if section.is_locked:
            logger.warning("Markers can only be changed in an unlocked section. Create or unlock a section first.")
            return
        section.set_marker_range(start, stop, marked)
        flags = SectionChange.MARKERS
        if not section.peaks_local.is_empty():
            # The rate carries `contains_marker` per window, so it is stale now.
            section.update_rate_data(force=True)
            flags |= SectionChange.RATE
        self.sig_section_changed.emit(section, flags)

    def lock_active(self) -> None:
        """
        Computes the final peak and rate result for the active section in the background, then locks it.

        A section with fewer than three peaks cannot be locked; the worker's `RuntimeError` arrives through
        `sig_task_failed` and nothing changes.
        """
        section = self.active_section
        if section.is_locked:
            return
        self._start_worker(SectionResultWorker(section), "Creating section result...")

    @QtCore.Slot(object)
    def _on_section_result(self, result: SectionResultData) -> None:
        section = result.section
        section.apply_lock_result(result.peak_data, result.rate_data)
        self._notify_list_model(section)  # lock icon in the list view
        self.sig_section_changed.emit(section, SectionChange.LOCK | SectionChange.RESULT)

    @QtCore.Slot()
    def unlock_active(self) -> None:
        """Unlocks the active section so it can be edited again; its result frames stay until the next change."""
        section = self.active_section
        section.set_locked(False)
        self._notify_list_model(section)
        self.sig_section_changed.emit(section, SectionChange.LOCK)

    def _notify_list_model(self, section: Section) -> None:
        """Tells the list model owning `section` that its display data changed; the channel may not be active."""
        model = self._model_of(section)
        if model is not None:
            model.notify_section_changed(section)

    # --- Settings ----------------------------------------------------------------------------------------------------

    def refresh_table_models(self) -> None:
        """Re-applies the display settings (float precision) by resetting each table model with its current frame."""
        for model in (self.active_section_model, self.result_model_peaks, self.result_model_rate):
            model.set_df(model.df)

    # --- Background workers ------------------------------------------------------------------------------------------

    def _start_worker(self, worker: Worker, description: str) -> None:
        """Wires `worker` to the result slots below and hands it to the thread pool."""
        if isinstance(worker, PeakDetectionWorker):
            worker.signals.sig_result.connect(self._on_peaks_detected)
        elif isinstance(worker, SectionResultWorker):
            worker.signals.sig_result.connect(self._on_section_result)
        worker.signals.sig_error.connect(self._on_worker_error)
        worker.signals.sig_finished.connect(self._on_worker_finished)

        self._running_workers.add(worker)
        self.sig_task_started.emit(description)
        self._thread_pool.start(worker)

    @QtCore.Slot(object)
    def _on_worker_error(self, exc: Exception) -> None:
        self.sig_task_failed.emit(exc)

    @QtCore.Slot(object)
    def _on_worker_finished(self, worker: Worker) -> None:
        self._running_workers.discard(worker)
        self.sig_task_finished.emit()
