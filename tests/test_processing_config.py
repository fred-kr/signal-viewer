"""
Tests for `sv_data.processing_config`: the templates keep the numbers of the former built-in pipelines, a
configuration survives a round trip through its file format, and the compatibility check reports every kind of
deviation as the documented severity.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from neurokit2.signal import signal_filter as nk_signal_filter

from signal_viewer.enum_defs import (
    FilterMethod,
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    RateComputationMethod,
    StandardizationMethod,
    WFDBPeakDirection,
)
from signal_viewer.sv_data.processing_config import (
    CONFIG_FORMAT,
    CONFIG_FORMAT_VERSION,
    FILTER_METHOD_USES,
    FILTER_PARAMS,
    PEAK_PARAMS,
    TEMPLATE_ECG_EMRICH,
    TEMPLATE_ECG_NEUROKIT,
    TEMPLATE_PPG_ELGENDI,
    TEMPLATES,
    ConfigReadResult,
    Issue,
    ProcessingConfig,
    config_from_dict,
    config_to_dict,
    current_environment,
    default_filter_step,
    default_peak_params,
    describe_config,
    describe_filter_step,
    has_errors,
    read_config_file,
    slugify,
    write_config_file,
)
from signal_viewer.sv_data.signal_processing import filter_signal
from signal_viewer.type_defs import PeakDetectionRequest, RateSettings, SignalFilterKwargs

SAMPLING_RATE = 250


@pytest.fixture(scope="module")
def signal() -> npt.NDArray[np.float64]:
    rng = np.random.default_rng(7)
    t = np.arange(20 * SAMPLING_RATE) / SAMPLING_RATE
    return np.sin(2 * np.pi * 1.2 * t) + 0.4 * np.sin(2 * np.pi * 50 * t) + 0.1 * rng.standard_normal(t.size) + 0.3 * t


def apply_filters(
    sig: npt.NDArray[np.float64], steps: tuple[SignalFilterKwargs, ...]
) -> npt.NDArray[np.float64]:
    for step in steps:
        sig, _ = filter_signal(sig, SAMPLING_RATE, **step)
    return sig


def file_dict(config: ProcessingConfig = TEMPLATE_ECG_NEUROKIT) -> dict[str, Any]:
    """The file form of `config` as it comes back from disk: plain JSON types only."""
    return json.loads(json.dumps(config_to_dict(config)))


def severities(result: ConfigReadResult, path: str) -> list[str]:
    return [issue.severity for issue in result.issues if issue.path == path]


# --- Templates -------------------------------------------------------------------------------------------------------


def test_template_ids_and_names_are_unique() -> None:
    assert len({t.id for t in TEMPLATES}) == len(TEMPLATES) == 3
    assert len({t.name for t in TEMPLATES}) == 3
    assert all(t.is_template for t in TEMPLATES)


def test_ppg_elgendi_template_filters_like_the_former_pipeline(signal: npt.NDArray[np.float64]) -> None:
    expected = nk_signal_filter(
        signal, sampling_rate=SAMPLING_RATE, lowcut=0.5, highcut=8, method="butterworth", order=3
    )
    np.testing.assert_allclose(apply_filters(signal, TEMPLATE_PPG_ELGENDI.filters), expected)


def test_ecg_neurokit_template_filters_like_the_former_pipeline(signal: npt.NDArray[np.float64]) -> None:
    expected = nk_signal_filter(signal, sampling_rate=SAMPLING_RATE, lowcut=0.5, method="butterworth", order=5)
    expected = nk_signal_filter(expected, sampling_rate=SAMPLING_RATE, method="powerline", powerline=50)
    np.testing.assert_allclose(apply_filters(signal, TEMPLATE_ECG_NEUROKIT.filters), expected)


def test_ecg_emrich_template_filters_like_the_former_pipeline(signal: npt.NDArray[np.float64]) -> None:
    expected = nk_signal_filter(signal, sampling_rate=SAMPLING_RATE, lowcut=4, method="butterworth", order=2)
    np.testing.assert_allclose(apply_filters(signal, TEMPLATE_ECG_EMRICH.filters), expected)


def test_templates_use_the_detector_and_parameters_of_the_former_pipelines() -> None:
    assert TEMPLATE_PPG_ELGENDI.detection == PeakDetectionRequest(
        PeakDetectionAlgorithm.PPG_Elgendi,
        {"peakwindow": 0.111, "beatwindow": 0.667, "beatoffset": 0.02, "mindelay": 0.3},
    )
    assert TEMPLATE_ECG_NEUROKIT.detection == PeakDetectionRequest(
        PeakDetectionAlgorithm.ECG_NeuroKit,
        {"smoothwindow": 0.01, "avgwindow": 0.75, "gradthreshweight": 1.5, "minlenweight": 0.3, "mindelay": 0.3},
    )
    assert TEMPLATE_ECG_EMRICH.detection == PeakDetectionRequest(
        PeakDetectionAlgorithm.ECG_Emrich_2023,
        {"window_seconds": 2.0, "window_overlap": 0.5, "accelerated": True},
    )
    assert all(t.rate == RateSettings() for t in TEMPLATES)
    assert all(t.standardization is None for t in TEMPLATES)


# --- Registries ------------------------------------------------------------------------------------------------------


def test_every_detection_method_and_filter_method_is_registered() -> None:
    assert set(PEAK_PARAMS) == set(PeakDetectionAlgorithm)
    assert set(FILTER_METHOD_USES) == set(FilterMethod)
    assert all(uses <= set(FILTER_PARAMS) for uses in FILTER_METHOD_USES.values())


def test_defaults_lie_inside_their_ranges() -> None:
    specs = [spec for group in PEAK_PARAMS.values() for spec in group] + list(FILTER_PARAMS.values())
    for spec in specs:
        if spec.kind in ("int", "float"):
            assert spec.minimum is not None and spec.maximum is not None
            assert spec.minimum <= spec.default <= spec.maximum, spec.name


def test_default_filter_step_holds_only_what_the_method_uses() -> None:
    assert default_filter_step(FilterMethod.Powerline) == {"method": FilterMethod.Powerline, "powerline": 50.0}
    assert set(default_filter_step(FilterMethod.FIR)) == {"method", "lowcut", "highcut", "window_size"}


def test_default_peak_params() -> None:
    assert default_peak_params(PeakDetectionAlgorithm.ECG_Hamilton_2002) is None
    assert default_peak_params(PeakDetectionAlgorithm.ECG_XQRS) == {
        "search_radius": 90,
        "peak_dir": WFDBPeakDirection.Up,
        "min_peak_distance": 10,
    }


# --- Round trip ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.id)
def test_templates_round_trip_without_issues(template: ProcessingConfig) -> None:
    result = config_from_dict(file_dict(template))

    assert result.issues == ()
    assert result.config == template


def test_a_configuration_using_every_block_round_trips(tmp_path: Path) -> None:
    config = ProcessingConfig(
        id="0f3c9a5e7b1d4c2e9a6f8d2b4e7c1a35",
        name="Everything",
        description="All blocks set",
        based_on=TEMPLATE_ECG_NEUROKIT.id,
        filters=(
            {"method": FilterMethod.FIR, "lowcut": 1.0, "highcut": 40.0, "window_size": "default"},
            {"method": FilterMethod.SavGol, "order": 3, "window_size": 51},
            {"method": FilterMethod.ButterworthZI, "lowcut": 52.0, "highcut": 48.0, "order": 4},
        ),
        standardization={"method": StandardizationMethod.ZScore, "robust": False, "window_size": 500},
        detection=PeakDetectionRequest(
            PeakDetectionAlgorithm.ECG_XQRS,
            {"search_radius": 40, "peak_dir": WFDBPeakDirection.Compare, "min_peak_distance": 25},
        ),
        rate=RateSettings(RateComputationMethod.Instantaneous, 30, 5, IncompleteWindowMethod.RepeatLast),
        environment=current_environment(),
    )
    path = tmp_path / "everything.json"

    write_config_file(config, path)
    result = read_config_file(path)

    assert result.issues == ()
    assert result.config == config
    assert isinstance(result.config.filters[0]["method"], FilterMethod)
    assert not (tmp_path / "everything.json.tmp").exists()


def test_file_holds_only_json_types() -> None:
    data = config_to_dict(TEMPLATE_ECG_NEUROKIT)

    assert data["format"] == CONFIG_FORMAT
    assert data["format_version"] == CONFIG_FORMAT_VERSION
    assert data["processing"]["filters"][0] == {"method": "butterworth", "lowcut": 0.5, "highcut": None, "order": 5}
    assert type(data["peak_detection"]["method"]) is str
    assert type(data["rate"]["method"]) is str


def test_same_recipe_ignores_name_and_dates() -> None:
    copy_ = TEMPLATE_PPG_ELGENDI.derive("Mine")

    assert copy_.same_recipe(TEMPLATE_PPG_ELGENDI)
    assert not copy_.is_template
    assert copy_.based_on == TEMPLATE_PPG_ELGENDI.id
    assert copy_.id != TEMPLATE_PPG_ELGENDI.id
    assert not copy_.same_recipe(TEMPLATE_ECG_EMRICH)


# --- Compatibility check: errors -------------------------------------------------------------------------------------


@pytest.mark.parametrize("data", [None, [], "text", 3])
def test_not_an_object_is_an_error(data: object) -> None:
    result = config_from_dict(data)

    assert result.config is None
    assert has_errors(result.issues)


def test_wrong_format_marker_is_an_error() -> None:
    data = file_dict()
    data["format"] = "something/else"

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "format") == ["error"]


def test_newer_format_version_is_an_error() -> None:
    data = file_dict()
    data["format_version"] = CONFIG_FORMAT_VERSION + 98

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "format_version") == ["error"]
    assert "newer" in result.issues[0].message


@pytest.mark.parametrize(
    ("path", "mutate"),
    [
        ("processing.filters[1].method", lambda d: d["processing"]["filters"][1].update(method="notch2030")),
        ("peak_detection.method", lambda d: d["peak_detection"].update(method="nonexistent")),
        ("rate.method", lambda d: d["rate"].update(method="per_beat")),
        ("rate.incomplete_windows", lambda d: d["rate"].update(incomplete_windows="pad")),
        (
            "processing.standardization.method",
            lambda d: d["processing"].update(standardization={"method": "minmax", "window_size": None}),
        ),
    ],
)
def test_a_method_that_no_longer_exists_is_an_error(path: str, mutate: Any) -> None:
    data = file_dict()
    mutate(data)

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, path) == ["error"]
    assert "does not exist in this version" in next(i.message for i in result.issues if i.path == path)


def test_an_enum_parameter_value_that_no_longer_exists_is_an_error() -> None:
    config = TEMPLATE_ECG_NEUROKIT.derive("XQRS")
    data = file_dict(config)
    data["peak_detection"] = {
        "method": "wfdb_xqrs",
        "parameters": {"search_radius": 90, "peak_dir": "sideways", "min_peak_distance": 10},
    }

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "peak_detection.parameters.peak_dir") == ["error"]


@pytest.mark.parametrize("value", ["0.5", None, True, [1]])
def test_a_value_of_the_wrong_type_is_an_error(value: object) -> None:
    data = file_dict()
    data["peak_detection"]["parameters"]["avgwindow"] = value

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "peak_detection.parameters.avgwindow") == ["error"]


def test_a_fraction_for_a_whole_number_is_an_error() -> None:
    data = file_dict()
    data["processing"]["filters"][0]["order"] = 2.5

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "processing.filters[0].order") == ["error"]


def test_missing_detection_method_is_an_error() -> None:
    data = file_dict()
    del data["peak_detection"]["method"]
    assert severities(config_from_dict(data), "peak_detection.method") == ["error"]

    data = file_dict()
    del data["peak_detection"]
    result = config_from_dict(data)
    assert result.config is None
    assert severities(result, "peak_detection.method") == ["error"]


def test_every_error_is_reported_not_only_the_first() -> None:
    data = file_dict()
    data["processing"]["filters"][0]["method"] = "gone"
    data["peak_detection"]["method"] = "gone_too"

    result = config_from_dict(data)

    assert [i.path for i in result.issues if i.severity == "error"] == [
        "processing.filters[0].method",
        "peak_detection.method",
    ]


# --- Compatibility check: warnings -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "mutate"),
    [
        ("colour", lambda d: d.update(colour="red")),
        ("processing.resample", lambda d: d["processing"].update(resample=100)),
        ("processing.filters[0].ripple", lambda d: d["processing"]["filters"][0].update(ripple=0.5)),
        ("peak_detection.parameters.adaptive", lambda d: d["peak_detection"]["parameters"].update(adaptive=True)),
        ("rate.unit", lambda d: d["rate"].update(unit="bpm")),
    ],
)
def test_an_unknown_field_is_ignored_with_a_warning(path: str, mutate: Any) -> None:
    data = file_dict()
    mutate(data)

    result = config_from_dict(data)

    assert severities(result, path) == ["warning"]
    assert result.config is not None
    assert result.config.same_recipe(TEMPLATE_ECG_NEUROKIT)


def test_a_parameter_the_filter_method_does_not_use_is_ignored_with_a_warning() -> None:
    data = file_dict()
    data["processing"]["filters"][1]["order"] = 4  # the powerline filter has no order

    result = config_from_dict(data)

    assert severities(result, "processing.filters[1].order") == ["warning"]
    assert result.config is not None
    assert result.config.filters[1] == {"method": FilterMethod.Powerline, "powerline": 50.0}


def test_a_missing_parameter_gets_its_default_with_a_warning() -> None:
    data = file_dict()
    del data["peak_detection"]["parameters"]["mindelay"]
    del data["processing"]["filters"][0]["order"]
    del data["rate"]["step"]

    result = config_from_dict(data)

    assert result.config is not None
    assert severities(result, "peak_detection.parameters.mindelay") == ["warning"]
    assert severities(result, "processing.filters[0].order") == ["warning"]
    assert severities(result, "rate.step") == ["warning"]
    assert result.config.detection.params is not None
    assert dict(result.config.detection.params)["mindelay"] == 0.3
    assert result.config.filters[0]["order"] == FILTER_PARAMS["order"].default
    assert result.config.rate.step == 10


def test_a_missing_rate_block_gets_the_defaults_with_a_warning() -> None:
    data = file_dict()
    del data["rate"]

    result = config_from_dict(data)

    assert result.config is not None
    assert result.config.rate == RateSettings()
    assert severities(result, "rate") == ["warning"]


def test_a_value_outside_the_range_is_clamped_with_a_warning() -> None:
    data = file_dict()
    data["peak_detection"]["parameters"]["avgwindow"] = 25
    data["processing"]["filters"][0]["order"] = 0
    data["rate"]["window_length"] = 99_999

    result = config_from_dict(data)

    assert result.config is not None
    assert result.config.detection.params is not None
    assert dict(result.config.detection.params)["avgwindow"] == 10.0
    assert result.config.filters[0]["order"] == 1
    assert result.config.rate.window_length == 10_000
    for path in ("peak_detection.parameters.avgwindow", "processing.filters[0].order", "rate.window_length"):
        assert severities(result, path) == ["warning"]
    assert "25" in next(i.message for i in result.issues if i.path == "peak_detection.parameters.avgwindow")


def test_a_rolling_window_on_the_robust_z_score_is_dropped_with_a_warning() -> None:
    data = file_dict()
    data["processing"]["standardization"] = {"method": "mad", "window_size": 200}

    result = config_from_dict(data)

    assert result.config is not None
    assert result.config.standardization == {
        "method": StandardizationMethod.ZScoreRobust,
        "robust": True,
        "window_size": None,
    }
    assert severities(result, "processing.standardization.window_size") == ["warning"]


def test_a_missing_id_and_name_are_replaced_with_a_warning() -> None:
    data = file_dict()
    del data["id"]
    data["name"] = 7

    result = config_from_dict(data)

    assert result.config is not None
    assert result.config.id and not result.config.is_template
    assert result.config.name == "Unnamed configuration"
    assert severities(result, "id") == ["warning"]
    assert severities(result, "name") == ["warning"]


# --- Compatibility check: info ---------------------------------------------------------------------------------------


def test_other_package_versions_are_reported_as_info() -> None:
    data = file_dict()
    data["environment"] = {**current_environment(), "neurokit2": "0.0.1", "some_other_tool": "9"}

    result = config_from_dict(data)

    assert result.config is not None
    assert severities(result, "environment") == ["info"]
    assert "neurokit2 0.0.1" in result.issues[0].message
    assert "some_other_tool" not in result.issues[0].message


def test_the_same_versions_are_not_reported() -> None:
    data = file_dict()
    data["environment"] = current_environment()

    assert config_from_dict(data).issues == ()


# --- Files -----------------------------------------------------------------------------------------------------------


def test_invalid_json_and_missing_files_are_errors(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")

    assert read_config_file(broken).config is None
    assert "not valid JSON" in read_config_file(broken).issues[0].message
    assert "cannot be read" in read_config_file(tmp_path / "absent.json").issues[0].message


def test_reading_does_not_modify_the_input() -> None:
    data = file_dict()
    data["peak_detection"]["parameters"]["avgwindow"] = 25
    before = copy.deepcopy(data)

    config_from_dict(data)

    assert data == before


# --- Describing ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("step", "text"),
    [
        (
            {"method": FilterMethod.Butterworth, "lowcut": 0.5, "highcut": 8.0, "order": 3},
            "Butterworth band-pass 0.5 to 8 Hz, order 3",
        ),
        ({"method": FilterMethod.Bessel, "lowcut": 4.0, "highcut": None, "order": 2}, "Bessel high-pass 4 Hz, order 2"),
        ({"method": FilterMethod.Bessel, "lowcut": None, "highcut": 40.0, "order": 2}, "Bessel low-pass 40 Hz, order 2"),
        (
            {"method": FilterMethod.ButterworthZI, "lowcut": 52.0, "highcut": 48.0, "order": 4},
            "ButterworthZI band-stop 48 to 52 Hz, order 4",
        ),
        (
            {"method": FilterMethod.FIR, "lowcut": 1.0, "highcut": 40.0, "window_size": "default"},
            "FIR band-pass 1 to 40 Hz, default window",
        ),
        ({"method": FilterMethod.SavGol, "order": 3, "window_size": 51}, "SavGol, order 3, window 51 samples"),
        ({"method": FilterMethod.Powerline, "powerline": 60.0}, "Powerline 60 Hz"),
    ],
)
def test_describe_filter_step(step: SignalFilterKwargs, text: str) -> None:
    assert describe_filter_step(step) == text


def test_describe_config_names_steps_detector_and_rate() -> None:
    text = describe_config(TEMPLATE_ECG_NEUROKIT)

    assert "Butterworth high-pass 0.5 Hz, order 5; Powerline 50 Hz" in text
    assert "ECG_NeuroKit" in text
    assert "60 s window every 10 s" in text


def test_issue_reads_as_a_sentence() -> None:
    assert str(Issue("warning", "rate.step", "Missing.")) == "Warning: rate.step: Missing."
    assert str(Issue("error", "", "Not a configuration.")) == "Error: Not a configuration."


def test_slugify() -> None:
    assert slugify("ECG NeuroKit, 60 Hz mains") == "ECG_NeuroKit_60_Hz_mains"
    assert slugify("///") == "configuration"
