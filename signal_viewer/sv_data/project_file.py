"""
The project file (`.svproj`): one analysis in one file.

A project is a ZIP archive. Its JSON members describe the analysis (`project.json`: where the data came from;
`session.json`: channels, sections, manual peak edits, markers; `configurations/*.json`: the configuration of each section, in
the format of an exported configuration). Its Arrow IPC members hold the numbers: the raw data of every loaded
channel (with the clock time of every row when the recording has one), the processed signal and peaks of every section, and the result tables of locked sections. See
`doc/reference/project_file.html` for the layout.

Opening a project loads the stored state; nothing is computed again. That keeps a project readable by a later version
of the application that changed or dropped a method. The configuration and the manual edit list say how the state came
about.

This module converts between the archive and plain objects (`ProjectContents`). `DataController.snapshot_project` and
`DataController.load_project` convert between those objects and live sections. No Qt in here.

Reading never raises for bad content: `read_project` returns the contents (or `None`) with a list of `Issue`s.
"""

import io
import json
import os
import zipfile
from pathlib import Path
from typing import Any, cast

import attrs
import polars as pl

from signal_viewer.constants import DOUBLE_BEAT_COLS, INDEX_COL, IS_MANUAL_COL, IS_PEAK_COL, TIMESTAMP_COL
from signal_viewer.sv_data.processing_config import (
    ConfigReadResult,
    Issue,
    ProcessingConfig,
    config_from_dict,
    config_to_dict,
    current_environment,
    double_beat_check_from_dict,
    environment_issue,
    has_errors,
    rate_from_dict,
    utc_now,
)
from signal_viewer.type_defs import DoubleBeatSettings, RateSettings

PROJECT_SUFFIX = ".svproj"
PROJECT_FORMAT = "signal-viewer/project"
PROJECT_FORMAT_VERSION = 2
"""
Version 2 added the clock time of a channel (`time`), the markers of a section and its double beat check. Version 1
files are read as they are.
"""
SESSION_FORMAT = "signal-viewer/session"
SESSION_FORMAT_VERSION = 2

PROJECT_MEMBER = "project.json"
SESSION_MEMBER = "session.json"

ARROW_COMPRESSION = "zstd"
"""Compression inside the Arrow members. The ZIP itself stores them as they are, so nothing is compressed twice."""


@attrs.frozen
class SourceFile:
    """
    The recording a project was made from. A project embeds the channels that were loaded; the others are read from
    this file when it can still be found.
    """

    name: str
    path: str
    """Absolute path at the time of saving."""
    relative_path: str | None = None
    """Path relative to the project's folder, which still works after both were moved together."""
    size_bytes: int | None = None

    @classmethod
    def describe(cls, source: Path | str, project_path: Path | str | None = None) -> SourceFile:
        """The entry for `source`, with its path relative to the folder of `project_path` when there is one."""
        source = Path(source)
        relative: str | None = None
        if project_path is not None:
            try:
                relative = Path(os.path.relpath(source, Path(project_path).resolve().parent)).as_posix()
            except ValueError:  # another drive on Windows
                relative = None
        size = source.stat().st_size if source.is_file() else None
        return cls(name=source.name, path=source.as_posix(), relative_path=relative, size_bytes=size)

    def find(self, project_dir: Path | None) -> Path | None:
        """The file where it is now: at the stored path, else relative to `project_dir`, else `None`."""
        candidates = [Path(self.path)]
        if project_dir is not None and self.relative_path:
            candidates.append(project_dir / self.relative_path)
        if project_dir is not None:
            candidates.append(project_dir / self.name)
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return None


@attrs.define
class SectionState:
    """
    One section as a project stores it.

    `frame` holds the derived columns of the section (`<signal>_processed`, `is_peak`, `is_manual`), one row per
    sample of `bounds`. `peak_data` and `rate_data` are the result tables of a locked section. `unreadable_config` is
    the stored configuration as raw JSON when it failed the compatibility check; it is written back unchanged.
    `markers` are the marked ranges as inclusive `(first, last)` indices counted from the start of the section.
    `double_beat_check` are the settings of the section's double beat check, `None` when it has none. A section that
    carries the marks of the check has them as extra columns of `frame` (`constants.DOUBLE_BEAT_COLS`) and its
    window table in `double_beat_windows`.
    """

    bounds: tuple[int, int]
    rate: RateSettings = attrs.field(factory=RateSettings)
    double_beat_check: DoubleBeatSettings | None = None
    locked: bool = False
    config: ProcessingConfig | None = None
    unreadable_config: dict[str, Any] | None = None
    peaks_detected: bool = False
    manual_added: list[int] = attrs.field(factory=list)
    manual_removed: list[int] = attrs.field(factory=list)
    markers: list[tuple[int, int]] = attrs.field(factory=list)
    frame: pl.DataFrame | None = None
    peak_data: pl.DataFrame | None = None
    rate_data: pl.DataFrame | None = None
    double_beat_windows: pl.DataFrame | None = None


@attrs.define
class ChannelState:
    """
    One loaded channel: `data` holds `index`, the signal (`signal_name`), when there is one the info column
    (`info_name`), and when the recording has a clock time the date-time of every row (`time_name`, always
    `timestamp`), under the cleaned names the application uses inside its frames. `column` is the name in the file.
    """

    column: str
    signal_name: str
    info_name: str | None
    data: pl.DataFrame
    time_name: str | None = None
    sections: list[SectionState] = attrs.field(factory=list)


@attrs.define
class SessionState:
    """The channels with their sections, and what was active. `active_section` 0 is the base section."""

    channels: list[ChannelState] = attrs.field(factory=list)
    active_channel: str | None = None
    active_section: int = 0


@attrs.define
class ProjectContents:
    """
    Everything a project file holds.

    `columns` maps every column of the source file to the name of its polars dtype, so the channel list is complete
    without the source file. `source_path` is filled by `read_project`: where the source file was found, or `None`.
    """

    source: SourceFile
    sampling_rate: int
    info_column: str | None
    columns: dict[str, str]
    session: SessionState
    saved: str = attrs.field(factory=utc_now)
    environment: dict[str, str] = attrs.field(factory=current_environment)
    source_path: Path | None = None

    @property
    def missing_channels(self) -> list[str]:
        """Numeric columns of the source file that the project does not embed."""
        embedded = {channel.column for channel in self.session.channels}
        return [name for name, dtype in schema_from_columns(self.columns).items() if dtype.is_numeric() and name not in embedded]


@attrs.frozen
class ProjectReadResult:
    """Outcome of reading a project: `contents` is `None` when `issues` holds an error."""

    contents: ProjectContents | None
    issues: tuple[Issue, ...] = ()

    @property
    def ok(self) -> bool:
        """Whether the project can be opened."""
        return self.contents is not None


def schema_from_columns(columns: dict[str, str]) -> dict[str, pl.DataType]:
    """
    Column name to polars dtype from the stored dtype names (`str(dtype)`, e.g. `"Float64"`).

    Of a dtype with parameters (`"Datetime(time_unit='us', time_zone=None)"`) only the kind is restored, which is
    all the application asks of a column: whether it is numeric, and whether it is a date-time (the clock time of the
    recording). A name this polars version does not know becomes `String`: the column is then not offered as a
    channel, which is the safe reading of a dtype that cannot be checked.
    """
    schema: dict[str, pl.DataType] = {}
    for name, dtype_name in columns.items():
        dtype = getattr(pl, dtype_name.split("(", 1)[0], None)
        try:
            schema[name] = dtype() if isinstance(dtype, type) and issubclass(dtype, pl.DataType) else pl.String()
        except TypeError:  # a nested dtype, which needs its inner dtype
            schema[name] = pl.String()
    return schema


def columns_from_schema(schema: dict[str, pl.DataType] | dict[str, Any]) -> dict[str, str]:
    """The stored form of a schema: column name to dtype name."""
    return {name: str(dtype) for name, dtype in schema.items()}


# --- Writing ---------------------------------------------------------------------------------------------------------


def _member_stem(channel_index: int, section_index: int | None = None) -> str:
    """`ch00` or `ch00_s001`. Generated, so a column name never becomes part of a path."""
    stem = f"ch{channel_index:02}"
    return stem if section_index is None else f"{stem}_s{section_index:03}"


def _section_to_dict(section: SectionState) -> dict[str, Any]:
    return {
        "bounds": [int(section.bounds[0]), int(section.bounds[1])],
        "locked": section.locked,
        "rate": section.rate.to_dict(),
        "double_beat_check": None if section.double_beat_check is None else dict(section.double_beat_check.to_dict()),
        "peaks_detected": section.peaks_detected,
        "manual_peak_edits": {
            "added": sorted({int(i) for i in section.manual_added}),
            "removed": sorted({int(i) for i in section.manual_removed}),
        },
        "markers": [[int(first), int(last)] for first, last in section.markers],
    }


def _config_dict(section: SectionState) -> dict[str, Any] | None:
    if section.config is not None:
        config = section.config
        if not config.environment:  # a template that was run as is
            config = attrs.evolve(config, environment=current_environment())
        return config_to_dict(config)
    return section.unreadable_config


def session_to_dict(session: SessionState) -> dict[str, Any]:
    """
    The session without any data, for "Export Session State": channels, sections, lock state, manual peak edits and
    the configuration of each section written out in place.

    `session.json` inside a project has the same structure, except that the configuration and the data are given
    as archive member names.
    """
    channels: list[dict[str, Any]] = []
    for channel in session.channels:
        sections = []
        for section in channel.sections:
            entry = _section_to_dict(section)
            entry["configuration"] = _config_dict(section)
            sections.append(entry)
        channels.append({"column": channel.column, "sections": sections})
    return {
        "format": SESSION_FORMAT,
        "format_version": SESSION_FORMAT_VERSION,
        "active": {"channel": session.active_channel, "section": session.active_section},
        "channels": channels,
    }


def _frame_bytes(frame: pl.DataFrame) -> bytes:
    buffer = io.BytesIO()
    frame.write_ipc(buffer, compression=ARROW_COMPRESSION)
    return buffer.getvalue()


def _json_bytes(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def write_project(path: Path | str, contents: ProjectContents) -> None:
    """
    Writes `contents` to the project file at `path`.

    The archive is written next to `path` and moved into place when it is complete, so a failed save (full disk,
    crash) leaves the previous file intact.

    Raises
    ------
    OSError
        When the file cannot be written.
    """
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")

    project = {
        "format": PROJECT_FORMAT,
        "format_version": PROJECT_FORMAT_VERSION,
        "saved": contents.saved,
        "environment": dict(contents.environment),
        "source_file": attrs.asdict(contents.source),
        "metadata": {
            "sampling_rate": contents.sampling_rate,
            "info_column": contents.info_column,
            "columns": dict(contents.columns),
        },
    }

    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED) as archive:
            channels: list[dict[str, Any]] = []
            for channel_index, channel in enumerate(contents.session.channels):
                data_member = f"data/{_member_stem(channel_index)}.arrow"
                archive.writestr(data_member, _frame_bytes(channel.data))

                sections: list[dict[str, Any]] = []
                for section_index, section in enumerate(channel.sections, start=1):
                    stem = _member_stem(channel_index, section_index)
                    entry = _section_to_dict(section)

                    config = _config_dict(section)
                    entry["configuration"] = None
                    if config is not None:
                        entry["configuration"] = f"configurations/{stem}.json"
                        archive.writestr(entry["configuration"], _json_bytes(config))

                    entry["frame"] = None
                    if section.frame is not None:
                        entry["frame"] = f"sections/{stem}.arrow"
                        archive.writestr(entry["frame"], _frame_bytes(section.frame))

                    entry["peaks"] = entry["rate_result"] = None
                    if section.locked and section.peak_data is not None and section.rate_data is not None:
                        entry["peaks"] = f"results/{stem}_peaks.arrow"
                        entry["rate_result"] = f"results/{stem}_rate.arrow"
                        archive.writestr(entry["peaks"], _frame_bytes(section.peak_data))
                        archive.writestr(entry["rate_result"], _frame_bytes(section.rate_data))

                    entry["double_beats"] = None
                    if section.frame is not None and section.double_beat_windows is not None:
                        entry["double_beats"] = f"results/{stem}_double_beats.arrow"
                        archive.writestr(entry["double_beats"], _frame_bytes(section.double_beat_windows))
                    sections.append(entry)

                channels.append(
                    {
                        "column": channel.column,
                        "signal": channel.signal_name,
                        "info": channel.info_name,
                        "time": channel.time_name,
                        "data": data_member,
                        "sections": sections,
                    }
                )

            session = {
                "format": SESSION_FORMAT,
                "format_version": SESSION_FORMAT_VERSION,
                "active": {
                    "channel": contents.session.active_channel,
                    "section": contents.session.active_section,
                },
                "channels": channels,
            }
            archive.writestr(PROJECT_MEMBER, _json_bytes(project))
            archive.writestr(SESSION_MEMBER, _json_bytes(session))
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


# --- Reading ---------------------------------------------------------------------------------------------------------


class _Archive:
    """An open project archive with the issues found so far."""

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self.archive = archive
        self.names = set(archive.namelist())
        self.issues: list[Issue] = []

    def error(self, path: str, message: str) -> None:
        self.issues.append(Issue("error", path, message))

    def warning(self, path: str, message: str) -> None:
        self.issues.append(Issue("warning", path, message))

    def info(self, path: str, message: str) -> None:
        self.issues.append(Issue("info", path, message))

    def json(self, member: str) -> tuple[object, str | None]:
        """The parsed member, or `None` and the reason it could not be read."""
        if member not in self.names:
            return None, "The member is missing from the archive."
        try:
            return json.loads(self.archive.read(member).decode("utf-8")), None
        except (ValueError, OSError, zipfile.BadZipFile) as e:
            return None, f"Not readable as JSON: {e}"

    def frame(self, member: object) -> tuple[pl.DataFrame | None, str | None]:
        """The Arrow member as a frame, or `None` and the reason it could not be read."""
        if not isinstance(member, str) or member not in self.names:
            return None, "The member is missing from the archive."
        try:
            return pl.read_ipc(io.BytesIO(self.archive.read(member))), None
        except Exception as e:  # polars raises its own exception types for a damaged file
            return None, f"Not readable as an Arrow file: {e}"

    def header(self, member: str, expected_format: str, newest_version: int, what: str) -> dict[str, Any] | None:
        """The JSON object of `member` after the format and version check; `None` after an error."""
        data, problem = self.json(member)
        if problem is not None:
            self.error(member, problem)
            return None
        if not isinstance(data, dict):
            self.error(member, f"Expected a JSON object, found {type(data).__name__}.")
            return None
        raw = cast(dict[str, Any], data)
        if raw.get("format") != expected_format:
            self.error(f"{member}: format", f"Not a {what}: expected {expected_format!r}, found {raw.get('format')!r}.")
            return None
        version = raw.get("format_version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            self.error(f"{member}: format_version", f"Expected a version number, found {version!r}.")
            return None
        if version > newest_version:
            self.error(
                f"{member}: format_version",
                f"Version {version} was written by a newer application; this one reads up to version "
                f"{newest_version}.",
            )
            return None
        return raw


def _int_list(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    return [item for item in cast(list[object], value) if isinstance(item, int) and not isinstance(item, bool)]


def _read_markers(archive: _Archive, value: object, where: str, n_samples: int) -> list[tuple[int, int]]:
    """The marked ranges of a section entry; a range that does not lie inside the section is skipped with a warning."""
    if value is None:
        return []
    if not isinstance(value, list):
        archive.warning(where, "Expected a list of [first, last] pairs; the section is restored without markers.")
        return []
    markers: list[tuple[int, int]] = []
    for position, item in enumerate(cast(list[object], value)):
        pair = _int_list(item)
        if not isinstance(item, list) or len(cast(list[object], item)) != 2 or len(pair) != 2 or not 0 <= pair[0] <= pair[1] < n_samples:
            archive.warning(
                f"{where}[{position}]",
                f"{item!r} is not a range inside the {n_samples} samples of the section; this marker is skipped.",
            )
            continue
        markers.append((pair[0], pair[1]))
    return markers


def _read_section_config(
    archive: _Archive, member: object, where: str
) -> tuple[ProcessingConfig | None, dict[str, Any] | None]:
    """The configuration of a section and, when it cannot be used by this version, its raw JSON instead."""
    if member is None:
        return None, None
    if not isinstance(member, str):
        archive.warning(f"{where}.configuration", "Expected a member name; the section is restored without one.")
        return None, None
    data, problem = archive.json(member)
    if problem is not None:
        archive.warning(member, f"{problem} The section is restored without its configuration.")
        return None, None

    result = config_from_dict(data)
    for issue in result.issues:
        if issue.severity == "info":
            continue  # version differences are reported once for the whole project
        archive.warning(f"{member}: {issue.path}" if issue.path else member, issue.message)
    if result.config is not None:
        return result.config, None
    archive.warning(
        member,
        "This configuration cannot be used by this version. Signal, peaks and results of the section are loaded; "
        "to process the section again, choose another configuration. The stored configuration is kept in the project.",
    )
    return None, cast(dict[str, Any], data) if isinstance(data, dict) else None


def _read_section(
    archive: _Archive, raw: object, where: str, channel: ChannelState, default_rate: RateSettings
) -> SectionState | None:
    """One section entry of `session.json`; `None` when its bounds cannot be used (the section is skipped)."""
    if not isinstance(raw, dict):
        archive.warning(where, "Expected an object; the section is skipped.")
        return None
    entry = cast(dict[str, Any], raw)

    bounds = entry.get("bounds")
    height = channel.data.height
    if (
        not isinstance(bounds, list)
        or len(cast(list[object], bounds)) != 2
        or not all(isinstance(value, int) and not isinstance(value, bool) for value in cast(list[object], bounds))
        or not 0 <= bounds[0] <= bounds[1] < height
    ):
        archive.warning(f"{where}.bounds", f"{bounds!r} is not a range inside the {height} samples; the section is skipped.")
        return None
    start, stop = int(bounds[0]), int(bounds[1])
    section = SectionState(bounds=(start, stop), rate=default_rate)
    # Markers annotate the recording, so they are restored whatever happens to the rest of the entry.
    section.markers = _read_markers(archive, entry.get("markers"), f"{where}.markers", stop - start + 1)

    config, unreadable = _read_section_config(archive, entry.get("configuration"), where)

    # The section's own rate settings win over the ones in its configuration: they are also there for a section
    # without a configuration (peaks added by hand, then Update Rate).
    rate: RateSettings | None = None
    if "rate" in entry:
        rate, rate_issues = rate_from_dict(entry["rate"], f"{where}.rate")
        if rate is None:
            reasons = " ".join(issue.message for issue in rate_issues if issue.severity == "error")
            archive.warning(
                f"{where}.rate",
                f"{reasons} The rate settings of the section's configuration are used instead, or the defaults "
                "when it has none.",
            )
        else:
            archive.issues.extend(issue for issue in rate_issues if issue.severity == "warning")
    if rate is None:
        rate = config.rate if config is not None else default_rate
    section.rate = rate

    # The same holds for the double beat check. A project written before the check existed has no such key, and
    # its configurations have no such block.
    section.double_beat_check = config.double_beat_check if config is not None else None
    if "double_beat_check" in entry:
        check, check_issues = double_beat_check_from_dict(entry["double_beat_check"], f"{where}.double_beat_check")
        if has_errors(check_issues):
            reasons = " ".join(issue.message for issue in check_issues if issue.severity == "error")
            archive.warning(
                f"{where}.double_beat_check",
                f"{reasons} The double beat check of the section's configuration is used instead, or none when it "
                "has none.",
            )
        else:
            archive.issues.extend(issue for issue in check_issues if issue.severity == "warning")
            section.double_beat_check = check

    frame_member = entry.get("frame")
    if frame_member is None:
        # A section saved before anything was done to it has nothing derived; that is not a finding.
        if config is not None or unreadable is not None:
            archive.warning(
                f"{where}.frame",
                "The section names a configuration but no processed signal. It is restored with its bounds only: "
                "raw signal, no peaks, not locked.",
            )
        return section

    frame, problem = archive.frame(frame_member)
    processed_name = f"{channel.signal_name}_processed"
    if frame is not None:
        missing = [name for name in (processed_name, IS_PEAK_COL, IS_MANUAL_COL) if name not in frame.columns]
        if missing:
            problem = f"The column(s) {', '.join(missing)} are missing."
        elif frame.height != stop - start + 1:
            problem = f"{frame.height} rows do not match the bounds {start} to {stop}."
    if frame is None or problem is not None:
        archive.warning(
            str(frame_member),
            f"{problem} The section is restored with its bounds only: raw signal, no peaks, not locked.",
        )
        return section

    section.frame = frame.select(processed_name, IS_PEAK_COL, IS_MANUAL_COL)
    # The marks of the double beat check are kept only as a whole: all four columns and the window table. A
    # section whose marks cannot be read gets them rated again when it is restored unlocked.
    windows_member = entry.get("double_beats")
    if section.double_beat_check is not None and windows_member is not None:
        windows, windows_problem = archive.frame(windows_member)
        if windows is None or not all(name in frame.columns for name in DOUBLE_BEAT_COLS):
            archive.warning(
                f"{where}.double_beats",
                f"{windows_problem or 'The section data lacks the columns of the double beat check.'} The marks of "
                "the double beat check are not restored; an unlocked section is checked again.",
            )
        else:
            section.frame = frame.select(processed_name, IS_PEAK_COL, IS_MANUAL_COL, *DOUBLE_BEAT_COLS)
            section.double_beat_windows = windows
    section.config = config
    section.unreadable_config = unreadable
    section.peaks_detected = bool(entry.get("peaks_detected", False))
    edits = entry.get("manual_peak_edits")
    if isinstance(edits, dict):
        section.manual_added = _int_list(cast(dict[str, Any], edits).get("added"))
        section.manual_removed = _int_list(cast(dict[str, Any], edits).get("removed"))

    if bool(entry.get("locked", False)):
        peak_data, peak_problem = archive.frame(entry.get("peaks"))
        rate_data, rate_problem = archive.frame(entry.get("rate_result"))
        if peak_data is None or rate_data is None:
            archive.warning(
                f"{where}.peaks" if peak_data is None else f"{where}.rate_result",
                f"{peak_problem or rate_problem} The section is restored unlocked with its signal and peaks; lock "
                "it again to compute the result.",
            )
        else:
            section.locked = True
            section.peak_data = peak_data
            section.rate_data = rate_data
    return section


def _read_channel(archive: _Archive, raw: object, where: str) -> ChannelState | None:
    """One channel entry of `session.json`; `None` after an error."""
    if not isinstance(raw, dict):
        archive.error(where, f"Expected an object, found {type(raw).__name__}.")
        return None
    entry = cast(dict[str, Any], raw)
    column = entry.get("column")
    if not isinstance(column, str) or not column:
        archive.error(f"{where}.column", "Missing. Every channel needs the name of its column in the source file.")
        return None

    data_member = entry.get("data")
    data, problem = archive.frame(data_member)
    if data is None:
        archive.error(str(data_member), f"{problem} The raw data of channel '{column}' cannot be loaded.")
        return None

    time_name = entry.get("time")
    if time_name is not None and (
        not isinstance(time_name, str)
        or time_name not in data.columns
        or data.schema[time_name].base_type() is not pl.Datetime
    ):
        archive.warning(
            f"{where}.time",
            f"{time_name!r} is not a date-time column of the stored data; the channel is restored without a clock time.",
        )
        time_name = None
    if time_name is None and TIMESTAMP_COL in data.columns:
        data = data.drop(TIMESTAMP_COL)  # the name is reserved for the clock time
    elif time_name is not None and time_name != TIMESTAMP_COL:
        data = data.drop(TIMESTAMP_COL, strict=False).rename({time_name: TIMESTAMP_COL})
        time_name = TIMESTAMP_COL

    others = [name for name in data.columns if name not in (INDEX_COL, TIMESTAMP_COL)]
    signal_name = entry.get("signal") if isinstance(entry.get("signal"), str) else (others[0] if others else None)
    info_name = entry.get("info") if isinstance(entry.get("info"), str) else None
    if INDEX_COL not in data.columns or signal_name not in data.columns:
        archive.error(str(data_member), f"The raw data of channel '{column}' lacks its index or signal column.")
        return None
    if info_name is not None and info_name not in data.columns:
        archive.warning(f"{where}.info", f"The info column '{info_name}' is not in the stored data and is ignored.")
        info_name = None

    channel = ChannelState(
        column=column, signal_name=cast(str, signal_name), info_name=info_name, data=data, time_name=time_name
    )
    raw_sections = entry.get("sections", [])
    if not isinstance(raw_sections, list):
        archive.warning(f"{where}.sections", "Expected a list; the channel is restored without sections.")
        raw_sections = []
    default_rate = RateSettings()
    for number, raw_section in enumerate(cast(list[object], raw_sections), start=1):
        section = _read_section(archive, raw_section, f"{where}.sections[{number - 1}]", channel, default_rate)
        if section is not None:
            channel.sections.append(section)
    return channel


def _read_contents(archive: _Archive, project_dir: Path) -> ProjectContents | None:
    project = archive.header(PROJECT_MEMBER, PROJECT_FORMAT, PROJECT_FORMAT_VERSION, "project file")
    session = archive.header(SESSION_MEMBER, SESSION_FORMAT, SESSION_FORMAT_VERSION, "session description")
    if project is None or session is None:
        return None

    metadata = project.get("metadata")
    if not isinstance(metadata, dict):
        archive.error(f"{PROJECT_MEMBER}: metadata", "Missing. A project needs the sampling rate and columns of its data.")
        return None
    metadata = cast(dict[str, Any], metadata)
    sampling_rate = metadata.get("sampling_rate")
    if isinstance(sampling_rate, bool) or not isinstance(sampling_rate, int) or sampling_rate <= 0:
        archive.error(f"{PROJECT_MEMBER}: metadata.sampling_rate", f"Expected a positive whole number, found {sampling_rate!r}.")
        return None
    raw_columns = metadata.get("columns")
    columns = {str(k): str(v) for k, v in cast(dict[str, Any], raw_columns).items()} if isinstance(raw_columns, dict) else {}

    raw_channels = session.get("channels")
    if not isinstance(raw_channels, list) or not raw_channels:
        archive.error(f"{SESSION_MEMBER}: channels", "The project holds no channel.")
        return None
    channels: list[ChannelState] = []
    for index, raw_channel in enumerate(cast(list[object], raw_channels)):
        channel = _read_channel(archive, raw_channel, f"{SESSION_MEMBER}: channels[{index}]")
        if channel is not None:
            channels.append(channel)
    if has_errors(archive.issues):
        return None
    for channel in channels:
        # The column list decides which channels the application offers; an embedded channel is always one of them.
        if channel.column not in columns or not schema_from_columns(columns)[channel.column].is_numeric():
            columns[channel.column] = str(channel.data.schema[channel.signal_name])

    active = session.get("active")
    active = cast(dict[str, Any], active) if isinstance(active, dict) else {}
    active_channel = active.get("channel")
    by_column = {channel.column: channel for channel in channels}
    if active_channel not in by_column:
        active_channel = channels[0].column
    active_section = active.get("section")
    if isinstance(active_section, bool) or not isinstance(active_section, int):
        active_section = 0
    if not 0 <= active_section <= len(by_column[active_channel].sections):
        active_section = 0

    raw_source = project.get("source_file")
    raw_source = cast(dict[str, Any], raw_source) if isinstance(raw_source, dict) else {}
    size = raw_source.get("size_bytes")
    relative = raw_source.get("relative_path")
    source = SourceFile(
        name=str(raw_source.get("name") or "unknown"),
        path=str(raw_source.get("path") or raw_source.get("name") or "unknown"),
        relative_path=relative if isinstance(relative, str) else None,
        size_bytes=size if isinstance(size, int) and not isinstance(size, bool) else None,
    )
    info_column = metadata.get("info_column")
    raw_environment = project.get("environment")
    environment = (
        {str(k): str(v) for k, v in cast(dict[str, Any], raw_environment).items()}
        if isinstance(raw_environment, dict)
        else {}
    )
    contents = ProjectContents(
        source=source,
        sampling_rate=sampling_rate,
        info_column=info_column if isinstance(info_column, str) else None,
        columns=columns,
        session=SessionState(channels=channels, active_channel=active_channel, active_section=active_section),
        saved=str(project.get("saved") or ""),
        environment=environment,
        source_path=source.find(project_dir),
    )

    versions = environment_issue(environment)
    if versions is not None:
        archive.issues.append(versions)
    missing = contents.missing_channels
    if contents.source_path is None:
        if missing:
            archive.info(
                "source_file",
                f"The source file '{source.name}' was not found at {source.path} or next to the project. Channels "
                f"that are not stored in the project cannot be loaded: {', '.join(missing)}.",
            )
    elif source.size_bytes is not None and contents.source_path.stat().st_size != source.size_bytes and missing:
        archive.info(
            "source_file",
            f"'{source.name}' has another size than when the project was saved "
            f"({contents.source_path.stat().st_size} instead of {source.size_bytes} bytes). Channels read from it now "
            "may not match the ones stored in the project.",
        )
    return contents


def read_project(path: Path | str) -> ProjectReadResult:
    """
    Reads the project file at `path` and checks it against this version.

    Never raises for bad content. Errors (not a project, written by a newer version, raw data unreadable) give
    `contents=None`. Warnings name what was restored in a reduced form (a section without its configuration, with
    its bounds only, or unlocked). Info entries name what differs without changing what was read.
    """
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as zip_file:
            archive = _Archive(zip_file)
            contents = _read_contents(archive, path.resolve().parent)
            issues = tuple(archive.issues)
    except (zipfile.BadZipFile, OSError) as e:
        return ProjectReadResult(None, (Issue("error", "", f"Not a project file: {e}"),))
    if contents is None or has_errors(issues):
        return ProjectReadResult(None, issues)
    return ProjectReadResult(contents, issues)


def read_project_configurations(path: Path | str) -> list[tuple[str, ConfigReadResult]]:
    """
    The configurations stored in a project, each with a label naming where it was found, for importing them into
    the configuration library. Sections that share a configuration (same name and same recipe) give one entry.

    A file that is not a project, or a project without any configuration, gives one entry with an error.
    """
    path = Path(path)
    found: list[tuple[str, ConfigReadResult]] = []
    try:
        with zipfile.ZipFile(path) as zip_file:
            archive = _Archive(zip_file)
            session = archive.header(SESSION_MEMBER, SESSION_FORMAT, SESSION_FORMAT_VERSION, "session description")
            if session is None:
                return [(path.name, ConfigReadResult(None, tuple(archive.issues)))]
            raw_channels = session.get("channels")
            for raw_channel in cast(list[object], raw_channels) if isinstance(raw_channels, list) else []:
                if not isinstance(raw_channel, dict):
                    continue
                channel = cast(dict[str, Any], raw_channel)
                raw_sections = channel.get("sections")
                for number, raw_section in enumerate(
                    cast(list[object], raw_sections) if isinstance(raw_sections, list) else [], start=1
                ):
                    member = cast(dict[str, Any], raw_section).get("configuration") if isinstance(raw_section, dict) else None
                    if not isinstance(member, str):
                        continue
                    label = f"{path.name}, {channel.get('column')}, section {number}"
                    data, problem = archive.json(member)
                    if problem is not None:
                        found.append((label, ConfigReadResult(None, (Issue("error", member, problem),))))
                        continue
                    result = config_from_dict(data)
                    duplicate = result.config is not None and any(
                        other.config is not None
                        and other.config.name == result.config.name
                        and other.config.same_recipe(result.config)
                        for _, other in found
                    )
                    if not duplicate:
                        found.append((label, result))
    except (zipfile.BadZipFile, OSError) as e:
        return [(path.name, ConfigReadResult(None, (Issue("error", "", f"Not a project file: {e}"),)))]
    if not found:
        problem = Issue("error", "", "The project holds no configuration: none of its sections was processed with one.")
        return [(path.name, ConfigReadResult(None, (problem,)))]
    return found
