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

import attrs
import numpy as np
import numpy.typing as npt
import pytest
from neurokit2.signal import signal_filter as nk_signal_filter

from signal_viewer.enum_defs import (
    FilterMethod,
    IncompleteWindowMethod,
    PeakDetectionAlgorithm,
    PeakDirection,
    PeakRefinementMethod,
    PeakThresholdMethod,
    RateComputationMethod,
    RiseThresholdMethod,
    StandardizationMethod,
    WFDBPeakDirection,
)
from signal_viewer.sv_data.peak_detection import run_peak_steps
from signal_viewer.sv_data.processing_config import (
    CONFIG_FORMAT,
    CONFIG_FORMAT_VERSION,
    FILTER_METHOD_USES,
    FILTER_PARAMS,
    PEAK_PARAMS,
    REFINEMENT_PARAMS,
    RISE_METHOD_USES,
    TEMPLATE_ECG_EMRICH,
    TEMPLATE_ECG_NEUROKIT,
    TEMPLATE_PPG_ELGENDI,
    TEMPLATES,
    THRESHOLD_METHOD_USES,
    ConfigReadResult,
    Issue,
    ProcessingConfig,
    config_from_dict,
    config_to_dict,
    current_environment,
    default_detection,
    default_filter_step,
    default_peak_params,
    default_peak_step,
    describe_config,
    describe_filter_step,
    describe_peak_step,
    direction_of,
    has_errors,
    merge_step_for,
    peak_step_uses,
    read_config_file,
    slugify,
    write_config_file,
)
from signal_viewer.sv_data.signal_processing import filter_signal
from signal_viewer.type_defs import PeakDetectionRequest, PeakStep, RateSettings, SignalFilterKwargs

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


def detector_file_params(data: dict[str, Any]) -> dict[str, Any]:
    """The parameters of the detector step in the file form `data`."""
    return data["peak_detection"]["steps"][0]["parameters"]


def detector_params(result: ConfigReadResult) -> dict[str, Any]:
    assert result.config is not None
    params = result.config.detection.detector.params
    assert params is not None
    return dict(params)


def version_1(data: dict[str, Any], method: str, parameters: dict[str, Any]) -> dict[str, Any]:
    """`data` as a format version 1 file: one detector as `method` and `parameters`, no steps."""
    data["format_version"] = 1
    data["peak_detection"] = {"method": method, "parameters": parameters}
    return data


THREE_STEPS = PeakDetectionRequest.of(
    PeakStep(PeakDetectionAlgorithm.LocalMinima, {"search_radius": 60}),
    PeakStep(
        PeakRefinementMethod.SlopeGate,
        {
            "direction": PeakDirection.Down,
            "max_rise_time": 1.5,
            "rise_method": RiseThresholdMethod.PercentOfTypicalRise,
            "rise_value": 40.0,
            "rise_fixed": 0.0,
            "rise_window": 120.0,
            "min_slope": 0.0,
            "pair_distance": 0.4,
            "pair_ratio": 0.8,
        },
    ),
    PeakStep(
        PeakRefinementMethod.AmplitudeThreshold,
        {
            "direction": PeakDirection.Down,
            "method": PeakThresholdMethod.PercentOfMedianProminence,
            "value": 30.0,
            "fixed_minimum": 0.0,
            "reference_window": 0.0,
            "prominence_window": 2.0,
        },
    ),
    PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 25}),
)
"""A detector followed by one refinement step of every kind."""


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
    assert TEMPLATE_PPG_ELGENDI.detection == PeakDetectionRequest.of(
        PeakStep(
            PeakDetectionAlgorithm.PPG_Elgendi,
            {"peakwindow": 0.111, "beatwindow": 0.667, "beatoffset": 0.02, "mindelay": 0.3},
        )
    )
    assert TEMPLATE_ECG_NEUROKIT.detection == PeakDetectionRequest.of(
        PeakStep(
            PeakDetectionAlgorithm.ECG_NeuroKit,
            {"smoothwindow": 0.01, "avgwindow": 0.75, "gradthreshweight": 1.5, "minlenweight": 0.3, "mindelay": 0.3},
        )
    )
    assert TEMPLATE_ECG_EMRICH.detection == PeakDetectionRequest.of(
        PeakStep(
            PeakDetectionAlgorithm.ECG_Emrich_2023,
            {"window_seconds": 2.0, "window_overlap": 0.5, "accelerated": True},
        )
    )
    assert all(t.rate == RateSettings() for t in TEMPLATES)
    assert all(t.standardization is None for t in TEMPLATES)


# --- Registries ------------------------------------------------------------------------------------------------------


def test_every_detection_method_and_filter_method_is_registered() -> None:
    assert set(PEAK_PARAMS) == set(PeakDetectionAlgorithm)
    assert set(REFINEMENT_PARAMS) == set(PeakRefinementMethod)
    assert set(THRESHOLD_METHOD_USES) == set(PeakThresholdMethod)
    assert set(RISE_METHOD_USES) == set(RiseThresholdMethod)
    assert set(FILTER_METHOD_USES) == set(FilterMethod)
    assert all(uses <= set(FILTER_PARAMS) for uses in FILTER_METHOD_USES.values())


def test_defaults_lie_inside_their_ranges() -> None:
    specs = [spec for group in PEAK_PARAMS.values() for spec in group]
    specs += [spec for group in REFINEMENT_PARAMS.values() for spec in group]
    specs += list(FILTER_PARAMS.values())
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


def test_default_peak_step_holds_every_parameter() -> None:
    assert default_peak_step(PeakDetectionAlgorithm.ECG_Hamilton_2002) == PeakStep(
        PeakDetectionAlgorithm.ECG_Hamilton_2002, None
    )
    assert default_peak_step(PeakRefinementMethod.MergeClosePeaks) == PeakStep(
        PeakRefinementMethod.MergeClosePeaks, {"min_distance": 111}
    )
    threshold = default_peak_step(PeakRefinementMethod.AmplitudeThreshold, PeakDirection.Down)
    assert threshold.params == {
        "direction": PeakDirection.Down,
        "method": PeakThresholdMethod.PercentOfTypicalPeak,
        "value": 35.0,
        "fixed_minimum": 0.0,
        "reference_window": 0.0,
        "prominence_window": 2.0,
    }
    # A step without a direction ignores the one passed in.
    assert default_peak_step(PeakDetectionAlgorithm.LocalMinima, PeakDirection.Down).params == {"search_radius": 111}


def test_the_local_extrema_detectors_start_with_a_merge_step() -> None:
    assert direction_of(PeakDetectionAlgorithm.LocalMinima) == PeakDirection.Down
    assert direction_of(PeakDetectionAlgorithm.LocalMaxima) == PeakDirection.Up
    assert direction_of(PeakDetectionAlgorithm.ECG_NeuroKit) == PeakDirection.Up

    detector = PeakStep(PeakDetectionAlgorithm.LocalMinima, {"search_radius": 60})
    assert merge_step_for(detector) == PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 60})
    assert merge_step_for(default_peak_step(PeakDetectionAlgorithm.PPG_Elgendi)) is None

    assert [step.method for step in default_detection(PeakDetectionAlgorithm.LocalMaxima).steps] == [
        PeakDetectionAlgorithm.LocalMaxima,
        PeakRefinementMethod.MergeClosePeaks,
    ]
    assert len(default_detection(PeakDetectionAlgorithm.ECG_NeuroKit).steps) == 1


def test_peak_step_uses_follows_the_sub_method() -> None:
    threshold = default_peak_step(PeakRefinementMethod.AmplitudeThreshold)
    assert peak_step_uses(threshold) == {"direction", "method", "value", "fixed_minimum", "reference_window"}
    fixed = PeakStep(threshold.method, {**(threshold.params or {}), "method": PeakThresholdMethod.FixedValue})
    assert peak_step_uses(fixed) == {"direction", "method", "value"}

    gate = default_peak_step(PeakRefinementMethod.SlopeGate)
    assert peak_step_uses(gate) == {
        "direction",
        "max_rise_time",
        "rise_method",
        "rise_value",
        "rise_fixed",
        "rise_window",
        "min_slope",
        "pair_distance",
    }
    paired = PeakStep(
        gate.method, {**(gate.params or {}), "rise_method": RiseThresholdMethod.Off, "pair_distance": 0.4}
    )
    assert peak_step_uses(paired) == {
        "direction",
        "max_rise_time",
        "rise_method",
        "min_slope",
        "pair_distance",
        "pair_ratio",
    }
    assert peak_step_uses(default_peak_step(PeakDetectionAlgorithm.ECG_XQRS)) == {
        "search_radius",
        "peak_dir",
        "min_peak_distance",
    }
    assert peak_step_uses(default_peak_step(PeakDetectionAlgorithm.ECG_Hamilton_2002)) == frozenset()


def test_the_step_request_names_its_detector_and_refinements() -> None:
    assert THREE_STEPS.detector.method == PeakDetectionAlgorithm.LocalMinima
    assert THREE_STEPS.detector.is_detector
    assert [step.method for step in THREE_STEPS.refinements] == [
        PeakRefinementMethod.SlopeGate,
        PeakRefinementMethod.AmplitudeThreshold,
        PeakRefinementMethod.MergeClosePeaks,
    ]
    assert not any(step.is_detector for step in THREE_STEPS.refinements)
    assert THREE_STEPS.steps[3].to_dict() == {"method": "merge_close_peaks", "parameters": {"min_distance": 25}}
    assert PeakStep(PeakDetectionAlgorithm.ECG_Hamilton_2002).to_dict() == {
        "method": "hamilton2002",
        "parameters": {},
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
        detection=PeakDetectionRequest.of(
            PeakStep(
                PeakDetectionAlgorithm.ECG_XQRS,
                {"search_radius": 40, "peak_dir": WFDBPeakDirection.Compare, "min_peak_distance": 25},
            ),
            PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 30}),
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


def test_a_detector_with_every_kind_of_refinement_step_round_trips() -> None:
    config = attrs.evolve(TEMPLATE_PPG_ELGENDI.derive("Valleys"), detection=THREE_STEPS)

    data = file_dict(config)
    result = config_from_dict(data)

    assert [step["method"] for step in data["peak_detection"]["steps"]] == [
        "local_minima",
        "slope_gate",
        "amplitude_threshold",
        "merge_close_peaks",
    ]
    assert data["peak_detection"]["steps"][1]["parameters"]["rise_method"] == "typical_rise"
    assert result.issues == ()
    assert result.config == config
    gate = result.config.detection.steps[1].params
    assert gate is not None
    assert isinstance(gate["direction"], PeakDirection)
    assert isinstance(gate["rise_method"], RiseThresholdMethod)


def test_file_holds_only_json_types() -> None:
    data = config_to_dict(TEMPLATE_ECG_NEUROKIT)

    assert data["format"] == CONFIG_FORMAT
    assert data["format_version"] == CONFIG_FORMAT_VERSION
    assert data["processing"]["filters"][0] == {"method": "butterworth", "lowcut": 0.5, "highcut": None, "order": 5}
    assert data["peak_detection"] == {
        "steps": [
            {
                "method": "neurokit",
                "parameters": {
                    "smoothwindow": 0.01,
                    "avgwindow": 0.75,
                    "gradthreshweight": 1.5,
                    "minlenweight": 0.3,
                    "mindelay": 0.3,
                },
            }
        ]
    }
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
        ("peak_detection.steps[0].method", lambda d: d["peak_detection"]["steps"][0].update(method="nonexistent")),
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
    data["peak_detection"]["steps"] = [
        {
            "method": "wfdb_xqrs",
            "parameters": {"search_radius": 90, "peak_dir": "sideways", "min_peak_distance": 10},
        }
    ]

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "peak_detection.steps[0].parameters.peak_dir") == ["error"]


@pytest.mark.parametrize("value", ["0.5", None, True, [1]])
def test_a_value_of_the_wrong_type_is_an_error(value: object) -> None:
    data = file_dict()
    detector_file_params(data)["avgwindow"] = value

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "peak_detection.steps[0].parameters.avgwindow") == ["error"]


def test_a_fraction_for_a_whole_number_is_an_error() -> None:
    data = file_dict()
    data["processing"]["filters"][0]["order"] = 2.5

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "processing.filters[0].order") == ["error"]


def test_missing_detection_method_is_an_error() -> None:
    data = file_dict()
    del data["peak_detection"]["steps"][0]["method"]
    assert severities(config_from_dict(data), "peak_detection.steps[0].method") == ["error"]

    data = file_dict()
    del data["peak_detection"]
    result = config_from_dict(data)
    assert result.config is None
    assert severities(result, "peak_detection") == ["error"]


@pytest.mark.parametrize("steps", [None, [], {"method": "neurokit"}, "neurokit"])
def test_detection_without_a_list_of_steps_is_an_error(steps: object) -> None:
    data = file_dict()
    if steps is None:
        del data["peak_detection"]["steps"]
    else:
        data["peak_detection"]["steps"] = steps

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "peak_detection.steps") == ["error"]


def test_a_refinement_as_the_first_step_is_an_error() -> None:
    data = file_dict(attrs.evolve(TEMPLATE_PPG_ELGENDI.derive("Valleys"), detection=THREE_STEPS))
    del data["peak_detection"]["steps"][0]

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "peak_detection.steps[0].method") == ["error"]
    assert "has to be a peak detector" in result.issues[0].message


def test_a_second_detector_is_an_error() -> None:
    data = file_dict()
    data["peak_detection"]["steps"].append({"method": "local_maxima", "parameters": {"search_radius": 50}})

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "peak_detection.steps[1].method") == ["error"]
    assert "Only the first detection step" in result.issues[0].message


def test_an_error_in_a_refinement_step_names_the_step() -> None:
    data = file_dict(attrs.evolve(TEMPLATE_PPG_ELGENDI.derive("Valleys"), detection=THREE_STEPS))
    data["peak_detection"]["steps"][2]["parameters"]["method"] = "percentile"
    data["peak_detection"]["steps"][3] = "merge_close_peaks"

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, "peak_detection.steps[2].parameters.method") == ["error"]
    assert severities(result, "peak_detection.steps[3]") == ["error"]


def test_every_error_is_reported_not_only_the_first() -> None:
    data = file_dict()
    data["processing"]["filters"][0]["method"] = "gone"
    data["peak_detection"]["steps"][0]["method"] = "gone_too"

    result = config_from_dict(data)

    assert [i.path for i in result.issues if i.severity == "error"] == [
        "processing.filters[0].method",
        "peak_detection.steps[0].method",
    ]


# --- Compatibility check: warnings -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "mutate"),
    [
        ("colour", lambda d: d.update(colour="red")),
        ("processing.resample", lambda d: d["processing"].update(resample=100)),
        ("processing.filters[0].ripple", lambda d: d["processing"]["filters"][0].update(ripple=0.5)),
        ("peak_detection.method", lambda d: d["peak_detection"].update(method="neurokit")),
        ("peak_detection.steps[0].enabled", lambda d: d["peak_detection"]["steps"][0].update(enabled=True)),
        ("peak_detection.steps[0].parameters.adaptive", lambda d: detector_file_params(d).update(adaptive=True)),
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
    del detector_file_params(data)["mindelay"]
    del data["processing"]["filters"][0]["order"]
    del data["rate"]["step"]

    result = config_from_dict(data)

    assert result.config is not None
    assert severities(result, "peak_detection.steps[0].parameters.mindelay") == ["warning"]
    assert severities(result, "processing.filters[0].order") == ["warning"]
    assert severities(result, "rate.step") == ["warning"]
    assert detector_params(result)["mindelay"] == 0.3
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
    detector_file_params(data)["avgwindow"] = 25
    data["processing"]["filters"][0]["order"] = 0
    data["rate"]["window_length"] = 99_999

    result = config_from_dict(data)

    assert result.config is not None
    assert detector_params(result)["avgwindow"] == 10.0
    assert result.config.filters[0]["order"] == 1
    assert result.config.rate.window_length == 10_000
    avgwindow = "peak_detection.steps[0].parameters.avgwindow"
    for path in (avgwindow, "processing.filters[0].order", "rate.window_length"):
        assert severities(result, path) == ["warning"]
    assert "25" in next(i.message for i in result.issues if i.path == avgwindow)


def test_a_refinement_step_gets_defaults_and_clamping_like_a_detector() -> None:
    data = file_dict(attrs.evolve(TEMPLATE_PPG_ELGENDI.derive("Valleys"), detection=THREE_STEPS))
    gate = data["peak_detection"]["steps"][1]["parameters"]
    del gate["pair_ratio"]
    gate["max_rise_time"] = 0.0
    gate["smoothing"] = 3

    result = config_from_dict(data)

    assert result.config is not None
    params = result.config.detection.steps[1].params
    assert params is not None
    assert params["pair_ratio"] == 0.8
    assert params["max_rise_time"] == 0.05
    for name in ("pair_ratio", "max_rise_time", "smoothing"):
        assert severities(result, f"peak_detection.steps[1].parameters.{name}") == ["warning"]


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


# --- Version 1 files -------------------------------------------------------------------------------------------------


def test_a_version_1_file_with_one_detector_reads_as_one_step() -> None:
    data = file_dict()
    parameters = detector_file_params(data)
    result = config_from_dict(version_1(data, "neurokit", parameters))

    assert result.issues == ()
    assert result.config is not None
    assert result.config.same_recipe(TEMPLATE_ECG_NEUROKIT)


@pytest.mark.parametrize("method", [PeakDetectionAlgorithm.LocalMaxima, PeakDetectionAlgorithm.LocalMinima])
def test_a_version_1_local_extrema_detector_gets_its_merge_step(method: PeakDetectionAlgorithm) -> None:
    result = config_from_dict(version_1(file_dict(), method.value, {"search_radius": 40}))

    assert result.config is not None
    assert result.config.detection == PeakDetectionRequest.of(
        PeakStep(method, {"search_radius": 40}),
        PeakStep(PeakRefinementMethod.MergeClosePeaks, {"min_distance": 40}),
    )
    assert severities(result, "peak_detection") == ["info"]
    assert not has_errors(result.issues)
    assert "MergeClosePeaks" in result.issues[0].message


def test_a_converted_version_1_file_is_written_as_version_2() -> None:
    result = config_from_dict(version_1(file_dict(), "local_maxima", {"search_radius": 40}))
    assert result.config is not None

    data = file_dict(result.config)

    assert data["format_version"] == CONFIG_FORMAT_VERSION == 2
    assert config_from_dict(data).issues == ()
    assert config_from_dict(data).config == result.config


def test_the_merge_step_of_a_version_1_file_keeps_flat_tops_as_one_peak() -> None:
    """Version 1 `LocalMaxima` gave one peak per flat top. The converted steps do too; the detector alone does not."""
    sig = np.minimum(np.sin(2 * np.pi * np.arange(400) / 100), 0.9)  # four beats, each clipped over 15 samples
    result = config_from_dict(version_1(file_dict(), "local_maxima", {"search_radius": 20}))
    assert result.config is not None

    converted = run_peak_steps(sig, SAMPLING_RATE, result.config.detection.steps)
    detector_only = run_peak_steps(sig, SAMPLING_RATE, result.config.detection.steps[:1])

    assert converted.tolist() == [18, 118, 218, 318]
    assert len(detector_only) == 4 * 15


@pytest.mark.parametrize(
    ("path", "mutate"),
    [
        ("peak_detection.method", lambda d: d["peak_detection"].update(method="nonexistent")),
        ("peak_detection.method", lambda d: d["peak_detection"].pop("method")),
        ("peak_detection.method", lambda d: d["peak_detection"].update(method="merge_close_peaks")),
        (
            "peak_detection.parameters.search_radius",
            lambda d: d["peak_detection"]["parameters"].update(search_radius="x"),
        ),
    ],
)
def test_version_1_errors_keep_their_paths(path: str, mutate: Any) -> None:
    data = version_1(file_dict(), "local_maxima", {"search_radius": 40})
    mutate(data)

    result = config_from_dict(data)

    assert result.config is None
    assert severities(result, path) == ["error"]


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
    detector_file_params(data)["avgwindow"] = 25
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


def test_describe_peak_step() -> None:
    assert [describe_peak_step(step) for step in THREE_STEPS.steps] == [
        "LocalMinima, radius 60 samples",
        "Slope gate: rise of 40 % of typical within 1.5 s, 120 s window, pairs within 0.4 s, valleys",
        "Amplitude threshold: 30 % of median prominence, valleys",
        "Merge peaks closer than 25 samples",
    ]
    assert describe_peak_step(default_peak_step(PeakDetectionAlgorithm.ECG_Hamilton_2002)) == "ECG_Hamilton_2002"
    assert (
        describe_peak_step(default_peak_step(PeakRefinementMethod.AmplitudeThreshold))
        == "Amplitude threshold: 35 % of typical peak"
    )


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({"method": PeakThresholdMethod.FixedValue, "value": 0.25}, "Amplitude threshold: fixed value 0.25"),
        (
            {"method": PeakThresholdMethod.MedianPlusMAD, "value": 5.0, "fixed_minimum": 0.1},
            "Amplitude threshold: median + 5 MAD, at least 0.1",
        ),
        (
            {"method": PeakThresholdMethod.PercentOfRange, "value": 30.0, "reference_window": 60.0},
            "Amplitude threshold: 30 % of range, 60 s window",
        ),
        # The fixed value reads neither the minimum nor the window, so they are not named.
        (
            {"method": PeakThresholdMethod.FixedValue, "value": 2.0, "fixed_minimum": 0.1, "reference_window": 60.0},
            "Amplitude threshold: fixed value 2",
        ),
    ],
)
def test_describe_amplitude_threshold(changes: dict[str, Any], text: str) -> None:
    step = default_peak_step(PeakRefinementMethod.AmplitudeThreshold)
    assert describe_peak_step(PeakStep(step.method, {**(step.params or {}), **changes})) == text


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({"rise_method": RiseThresholdMethod.Off}, "Slope gate: any rise within 2 s"),
        (
            {"rise_method": RiseThresholdMethod.FixedValue, "rise_value": 0.5, "min_slope": 1.5},
            "Slope gate: rise of 0.5 within 2 s, slope 1.5/s",
        ),
        ({"rise_fixed": 0.2}, "Slope gate: rise of 40 % of typical within 2 s, at least 0.2"),
    ],
)
def test_describe_slope_gate(changes: dict[str, Any], text: str) -> None:
    step = default_peak_step(PeakRefinementMethod.SlopeGate)
    assert describe_peak_step(PeakStep(step.method, {**(step.params or {}), **changes})) == text


def test_describe_config_names_steps_detector_and_rate() -> None:
    text = describe_config(TEMPLATE_ECG_NEUROKIT)

    assert "Butterworth high-pass 0.5 Hz, order 5; Powerline 50 Hz" in text
    assert "Detection: ECG_NeuroKit." in text
    assert "60 s window every 10 s" in text

    valleys = describe_config(attrs.evolve(TEMPLATE_PPG_ELGENDI.derive("Valleys"), detection=THREE_STEPS))
    assert "Detection: LocalMinima, radius 60 samples; Slope gate: " in valleys
    assert "; Merge peaks closer than 25 samples." in valleys


def test_issue_reads_as_a_sentence() -> None:
    assert str(Issue("warning", "rate.step", "Missing.")) == "Warning: rate.step: Missing."
    assert str(Issue("error", "", "Not a configuration.")) == "Error: Not a configuration."


def test_slugify() -> None:
    assert slugify("ECG NeuroKit, 60 Hz mains") == "ECG_NeuroKit_60_Hz_mains"
    assert slugify("///") == "configuration"
