"""
The user's library of processing configurations, kept as one JSON file per configuration.

`ConfigStore` lists the built-in templates followed by the user's own configurations and persists the latter in a
directory, in the same format as an exported file (`processing_config.write_config_file`). That makes a stored file
readable by hand and an export a plain copy. Files that fail the compatibility check are skipped, left on disk and
reported in `load_issues`.

The store has no signals: `ParameterInputs` is its only user and reloads its dropdown after every change it makes.
"""

import os
from pathlib import Path

import attrs
from loguru import logger

from signal_viewer.sv_data.processing_config import (
    TEMPLATES,
    ConfigReadResult,
    Issue,
    ProcessingConfig,
    current_environment,
    new_config_id,
    read_config_file,
    utc_now,
    write_config_file,
)

CONFIG_DIR_ENV = "SIGNAL_VIEWER_CONFIG_DIR"
"""Environment variable that replaces the default directory of the store, e.g. for a shared lab folder or the tests."""


def default_store_directory() -> Path:
    """
    Where user configurations are stored: `$SIGNAL_VIEWER_CONFIG_DIR`, else `<app data>/configurations`.

    The app data location depends on the organization and application name set in `start.gui`, so the debug build
    (`--debug`) keeps its own library, like it keeps its own settings.
    """
    override = os.environ.get(CONFIG_DIR_ENV)
    if override:
        return Path(override)
    from PySide6 import QtCore

    base = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.StandardLocation.AppDataLocation)
    return Path(base) / "configurations"


class ConfigStore:
    """
    Templates plus the user configurations found in `directory`.

    Every mutating method writes to disk before it returns, so a second store on the same directory (the next start
    of the application) sees the same configurations.
    """

    def __init__(self, directory: Path | str | None = None) -> None:
        self.directory = Path(directory) if directory is not None else default_store_directory()
        self._user: dict[str, ProcessingConfig] = {}
        self.load_issues: dict[str, tuple[Issue, ...]] = {}
        """File name -> issues, for every stored file that could not be loaded or was adjusted while loading."""
        self.reload()

    # --- Reading -----------------------------------------------------------------------------------------------------

    def reload(self) -> None:
        """Reads the directory again, replacing what is in memory."""
        self._user.clear()
        self.load_issues.clear()
        if not self.directory.is_dir():
            return
        for path in sorted(self.directory.glob("*.json")):
            result = read_config_file(path)
            notable = tuple(issue for issue in result.issues if issue.severity != "info")
            if notable:
                self.load_issues[path.name] = notable
            config = result.config
            if config is None:
                continue
            if config.is_template or config.id in self._user:
                # A hand-copied file: keep it usable under a new id instead of shadowing another entry.
                config = attrs.evolve(config, id=new_config_id())
            self._user[config.id] = config

    def log_load_issues(self) -> None:
        """Reports `load_issues` in one log message (info level: nothing here needs the user's attention at once)."""
        if not self.load_issues:
            return
        lines = [f"{name}: {issue}" for name, issues in self.load_issues.items() for issue in issues]
        logger.info(f"Stored configurations in {self.directory} were adjusted or skipped:\n" + "\n".join(lines))

    @property
    def templates(self) -> tuple[ProcessingConfig, ...]:
        """The built-in configurations, in display order."""
        return TEMPLATES

    @property
    def user_configs(self) -> list[ProcessingConfig]:
        """The user's configurations, sorted by name."""
        return sorted(self._user.values(), key=lambda config: (config.name.casefold(), config.id))

    def all(self) -> list[ProcessingConfig]:
        """Templates first, then the user's configurations."""
        return [*self.templates, *self.user_configs]

    def get(self, config_id: str) -> ProcessingConfig | None:
        """The configuration with `config_id`, or `None`."""
        for template in self.templates:
            if template.id == config_id:
                return template
        return self._user.get(config_id)

    def names(self, *, excluding: str | None = None) -> set[str]:
        """Case-folded names of all configurations, optionally without the one whose id is `excluding`."""
        return {config.name.casefold() for config in self.all() if config.id != excluding}

    def unique_name(self, base: str, *, excluding: str | None = None) -> str:
        """`base`, or `base (2)`, `base (3)`, ... when the name is taken."""
        taken = self.names(excluding=excluding)
        if base.casefold() not in taken:
            return base
        counter = 2
        while f"{base} ({counter})".casefold() in taken:
            counter += 1
        return f"{base} ({counter})"

    # --- Writing -----------------------------------------------------------------------------------------------------

    def _path(self, config_id: str) -> Path:
        return self.directory / f"{config_id}.json"

    def save(self, config: ProcessingConfig, *, stamp: bool = True) -> ProcessingConfig:
        """
        Stores a user configuration (new or changed) and returns it as stored.

        With `stamp` (the default) `modified` and `environment` are set to now and to the running versions, which is
        right after an edit. An import passes `stamp=False` to keep the date and versions the file was written with.

        Raises
        ------
        ValueError
            For a template, for an empty name, and for a name another configuration already has.
        """
        if config.is_template:
            raise ValueError(f"'{config.name}' is a built-in template and cannot be changed.")
        name = config.name.strip()
        if not name:
            raise ValueError("A configuration needs a name.")
        if name.casefold() in self.names(excluding=config.id):
            raise ValueError(f"Another configuration is already named '{name}'.")

        stamped = attrs.evolve(config, name=name)
        if stamp:
            stamped = attrs.evolve(stamped, modified=utc_now(), environment=current_environment())
        self.directory.mkdir(parents=True, exist_ok=True)
        write_config_file(stamped, self._path(stamped.id))
        self._user[stamped.id] = stamped
        return stamped

    def delete(self, config_id: str) -> None:
        """
        Removes a user configuration and its file.

        Raises
        ------
        ValueError
            For a template.
        KeyError
            For an id the store does not hold.
        """
        config = self.get(config_id)
        if config is None:
            raise KeyError(config_id)
        if config.is_template:
            raise ValueError(f"'{config.name}' is a built-in template and cannot be deleted.")
        del self._user[config_id]
        self._path(config_id).unlink(missing_ok=True)

    def duplicate(self, config_id: str, name: str | None = None) -> ProcessingConfig:
        """Stores a copy of any configuration (template or not) as a new user configuration and returns it."""
        source = self.get(config_id)
        if source is None:
            raise KeyError(config_id)
        return self.save(source.derive(self.unique_name(name or f"{source.name} (copy)")))

    def add_imported(self, config: ProcessingConfig) -> ProcessingConfig:
        """
        Stores a configuration read from somewhere else as a new entry and returns it.

        Never replaces an existing entry: an id the store already knows (or a template id) is replaced by a fresh
        one, and a taken name gets a counter.
        """
        if config.is_template:
            config = attrs.evolve(config, id=new_config_id(), based_on=config.based_on or config.id)
        elif config.id in self._user:
            config = attrs.evolve(config, id=new_config_id())
        name = self.unique_name(config.name.strip() or "Imported configuration")
        return self.save(attrs.evolve(config, name=name), stamp=False)

    def export(self, config_id: str, path: Path | str) -> None:
        """
        Writes a configuration to `path`. A template is written with the current package versions as its environment.

        Raises
        ------
        KeyError
            For an id the store does not hold.
        """
        config = self.get(config_id)
        if config is None:
            raise KeyError(config_id)
        if not config.environment:
            config = attrs.evolve(config, environment=current_environment())
        write_config_file(config, path)

    @staticmethod
    def read_file(path: Path | str) -> ConfigReadResult:
        """Reads and checks a configuration file without storing it; `add_imported` stores the result."""
        return read_config_file(path)
