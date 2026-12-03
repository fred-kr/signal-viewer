"""
Tests for `sv_data.config_store.ConfigStore`: user configurations persist in a directory and survive a restart,
templates are protected, names stay unique, and broken files neither stop the store from loading nor get deleted.
"""

from __future__ import annotations

import json
from pathlib import Path

import attrs
import pytest

from signal_viewer.sv_data.config_store import CONFIG_DIR_ENV, ConfigStore, default_store_directory
from signal_viewer.sv_data.processing_config import (
    TEMPLATE_ECG_NEUROKIT,
    TEMPLATE_PPG_ELGENDI,
    TEMPLATES,
    ProcessingConfig,
    config_to_dict,
    current_environment,
    read_config_file,
)
from signal_viewer.type_defs import RateSettings


@pytest.fixture
def store(tmp_path: Path) -> ConfigStore:
    return ConfigStore(tmp_path / "configurations")


def user_config(name: str = "Mine", base: ProcessingConfig = TEMPLATE_ECG_NEUROKIT) -> ProcessingConfig:
    return base.derive(name)


def test_a_new_store_lists_the_templates_only(store: ConfigStore) -> None:
    assert store.all() == list(TEMPLATES)
    assert store.user_configs == []
    assert not store.directory.exists()  # nothing is written until something is saved


def test_default_directory_follows_the_environment_variable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(CONFIG_DIR_ENV, str(tmp_path / "shared"))

    assert default_store_directory() == tmp_path / "shared"
    assert ConfigStore().directory == tmp_path / "shared"


def test_saved_configurations_survive_a_restart(store: ConfigStore) -> None:
    saved = store.save(user_config("60 Hz mains"))

    restarted = ConfigStore(store.directory)

    assert restarted.user_configs == [saved]
    assert restarted.get(saved.id) == saved
    assert restarted.load_issues == {}


def test_save_stamps_modified_and_environment(store: ConfigStore) -> None:
    config = attrs.evolve(user_config(), modified="2020-01-01T00:00:00+00:00", environment={})

    saved = store.save(config)

    assert saved.modified > "2020-01-01T00:00:00+00:00"
    assert saved.created == config.created
    assert saved.environment == current_environment()
    assert read_config_file(store.directory / f"{saved.id}.json").config == saved


def test_saving_again_replaces_the_stored_configuration(store: ConfigStore) -> None:
    saved = store.save(user_config())
    edited = attrs.evolve(saved, rate=RateSettings(window_length=30))

    store.save(edited)

    assert [c.rate.window_length for c in ConfigStore(store.directory).user_configs] == [30]
    assert len(list(store.directory.glob("*.json"))) == 1


def test_templates_cannot_be_saved_or_deleted(store: ConfigStore) -> None:
    with pytest.raises(ValueError, match="built-in template"):
        store.save(attrs.evolve(TEMPLATE_PPG_ELGENDI, rate=RateSettings(window_length=30)))
    with pytest.raises(ValueError, match="built-in template"):
        store.delete(TEMPLATE_PPG_ELGENDI.id)

    assert store.get(TEMPLATE_PPG_ELGENDI.id) is TEMPLATE_PPG_ELGENDI


def test_names_must_be_present_and_unique(store: ConfigStore) -> None:
    store.save(user_config("Mine"))

    with pytest.raises(ValueError, match="needs a name"):
        store.save(user_config("   "))
    with pytest.raises(ValueError, match="already named 'mine'"):
        store.save(user_config("mine"))
    with pytest.raises(ValueError, match="already named"):
        store.save(user_config(TEMPLATE_PPG_ELGENDI.name))


def test_a_configuration_can_be_renamed_to_a_variant_of_its_own_name(store: ConfigStore) -> None:
    saved = store.save(user_config("Mine"))

    renamed = store.save(attrs.evolve(saved, name="  MINE  "))

    assert renamed.name == "MINE"
    assert [c.name for c in store.user_configs] == ["MINE"]


def test_unique_name_counts_up(store: ConfigStore) -> None:
    store.save(user_config("Mine"))
    store.save(user_config("Mine (2)"))

    assert store.unique_name("Mine") == "Mine (3)"
    assert store.unique_name("Other") == "Other"
    assert store.unique_name(TEMPLATE_PPG_ELGENDI.name) == f"{TEMPLATE_PPG_ELGENDI.name} (2)"


def test_delete_removes_the_file(store: ConfigStore) -> None:
    saved = store.save(user_config())

    store.delete(saved.id)

    assert store.user_configs == []
    assert list(store.directory.glob("*.json")) == []
    assert ConfigStore(store.directory).user_configs == []
    with pytest.raises(KeyError):
        store.delete(saved.id)


def test_duplicate_a_template_gives_an_editable_copy(store: ConfigStore) -> None:
    duplicate = store.duplicate(TEMPLATE_PPG_ELGENDI.id)

    assert duplicate.name == "PPG Elgendi (copy)"
    assert duplicate.based_on == TEMPLATE_PPG_ELGENDI.id
    assert duplicate.same_recipe(TEMPLATE_PPG_ELGENDI)
    assert not duplicate.is_template
    assert store.duplicate(TEMPLATE_PPG_ELGENDI.id).name == "PPG Elgendi (copy) (2)"


def test_user_configurations_are_sorted_by_name(store: ConfigStore) -> None:
    for name in ("beta", "Alpha", "gamma"):
        store.save(user_config(name))

    assert [c.name for c in store.user_configs] == ["Alpha", "beta", "gamma"]
    assert [c.name for c in store.all()][: len(TEMPLATES)] == [t.name for t in TEMPLATES]


def test_a_broken_file_is_skipped_reported_and_left_on_disk(store: ConfigStore) -> None:
    good = store.save(user_config("Good"))
    broken = store.directory / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    outdated = config_to_dict(user_config("Outdated"))
    outdated["peak_detection"]["steps"][0]["method"] = "removed_detector"
    (store.directory / "outdated.json").write_text(json.dumps(outdated), encoding="utf-8")

    restarted = ConfigStore(store.directory)

    assert restarted.user_configs == [good]
    assert set(restarted.load_issues) == {"broken.json", "outdated.json"}
    assert broken.exists() and (store.directory / "outdated.json").exists()
    restarted.log_load_issues()  # must not raise


def test_a_stored_file_with_warnings_is_loaded_and_reported(store: ConfigStore) -> None:
    data = config_to_dict(user_config("Adjusted"))
    data["rate"]["unit"] = "bpm"
    store.directory.mkdir(parents=True)
    (store.directory / "adjusted.json").write_text(json.dumps(data), encoding="utf-8")

    restarted = ConfigStore(store.directory)

    assert [c.name for c in restarted.user_configs] == ["Adjusted"]
    assert [i.severity for i in restarted.load_issues["adjusted.json"]] == ["warning"]


def test_export_then_import_gives_an_equal_configuration(store: ConfigStore, tmp_path: Path) -> None:
    saved = store.save(user_config("Shared"))
    exported = tmp_path / "shared.json"
    store.export(saved.id, exported)
    other = ConfigStore(tmp_path / "colleague")

    result = other.read_file(exported)
    assert result.config is not None and result.issues == ()
    imported = other.add_imported(result.config)

    assert imported == saved
    assert ConfigStore(other.directory).user_configs == [saved]


def test_importing_twice_never_replaces_an_entry(store: ConfigStore, tmp_path: Path) -> None:
    saved = store.save(user_config("Shared"))
    exported = tmp_path / "shared.json"
    store.export(saved.id, exported)
    config = store.read_file(exported).config
    assert config is not None

    second = store.add_imported(config)

    assert second.id != saved.id
    assert second.name == "Shared (2)"
    assert second.modified == saved.modified  # an import keeps the date of the file
    assert len(store.user_configs) == 2


def test_an_exported_template_is_imported_as_a_user_configuration(store: ConfigStore, tmp_path: Path) -> None:
    exported = tmp_path / "template.json"
    store.export(TEMPLATE_PPG_ELGENDI.id, exported)
    data = json.loads(exported.read_text(encoding="utf-8"))
    assert data["environment"] == current_environment()
    config = store.read_file(exported).config
    assert config is not None

    imported = store.add_imported(config)

    assert not imported.is_template
    assert imported.based_on == TEMPLATE_PPG_ELGENDI.id
    assert imported.name == "PPG Elgendi (2)"
    assert imported.same_recipe(TEMPLATE_PPG_ELGENDI)


def test_a_hand_copied_file_with_a_duplicate_id_is_kept_under_a_new_id(store: ConfigStore) -> None:
    saved = store.save(user_config("Original"))
    copy_data = config_to_dict(attrs.evolve(saved, name="Copy"))
    (store.directory / "copy.json").write_text(json.dumps(copy_data), encoding="utf-8")

    restarted = ConfigStore(store.directory)

    assert sorted(c.name for c in restarted.user_configs) == ["Copy", "Original"]
    assert len({c.id for c in restarted.user_configs}) == 2
