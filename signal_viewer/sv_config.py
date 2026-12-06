"""
Persistent settings, declared as `pyside_config` groups.

Each group is an `attrs` class decorated with `@qconfig.config`. A field's `editor` is a callable returning the widget
the Settings dialog edits it with; its `label` and `description` are shown next to the editor and repeated in the user
guide (`doc/reference/settings.html`).
Values are stored through `QSettings` under the organization/application name set in `start.py` and coerced back to
the declared types on load; `--reset-settings` clears them. The "Internal" group is declared `hidden=True`: it is
stored but has no tab in the dialog.

Read a setting through `Config.<group>.<field>`, e.g. `Config.plot.click_radius`. Assigning one writes it to
`QSettings` and emits `qconfig.signals().sig_value_changed`, which `SVApp._on_setting_changed` listens to.
"""

import functools
from typing import NamedTuple

import pyside_config as qconfig
from PySide6 import QtCore, QtWidgets
from pyside_config import config_field
from pyside_widgets import EnumComboBox

from signal_viewer.appearance import DEFAULT_STYLE
from signal_viewer.enum_defs import (
    AppColorScheme,
    DocumentedStrEnum,
    GraphLowerPanel,
    TextFileSeparator,
    TimeAxisMode,
)
from signal_viewer.help_texts import enum_tooltip
from signal_viewer.utils import get_app_dir

app_dir = get_app_dir()


def _enum_combo_box[T: DocumentedStrEnum](enum_class: type[T]) -> EnumComboBox[T]:
    """An `EnumComboBox` for a setting, with the member descriptions as item tooltips."""
    combo: EnumComboBox[T] = EnumComboBox()
    combo.set_enum_class(enum_class, doc_data=enum_tooltip)
    return combo


@qconfig.config(group="Plot")
class PlotConfig:
    """Settings of the editing plot on the Graph page."""

    line_click_width: int = config_field(
        default=70,
        label="Line click width",
        editor=lambda: QtWidgets.QSpinBox(minimum=3, maximum=1_000, suffix=" px"),
        description="The width in pixels orthogonal to the curve that will respond to a mouse click.",
    )
    click_radius: int = config_field(
        default=20,
        label="Click radius",
        editor=lambda: QtWidgets.QSpinBox(minimum=0, maximum=1_000, suffix=" px"),
        description=(
            "The radius in pixels around a click that will be searched for an extreme point when\n"
            "manually adding peaks / valleys."
        ),
    )
    time_axis_mode: TimeAxisMode = config_field(
        default=TimeAxisMode.TimeOfDay,
        label="Time axis",
        editor=functools.partial(_enum_combo_box, TimeAxisMode),
        description=(
            "What the time axes of the plots show: the time since the section start, the time elapsed since the\n"
            "file start, or the time of day from the file's date-time column. Also switchable in the plots'\n"
            "right-click menu."
        ),
    )
    graph_lower_panel: GraphLowerPanel = config_field(
        default=GraphLowerPanel.Rate,
        label="Lower plot",
        editor=functools.partial(_enum_combo_box, GraphLowerPanel),
        description=(
            "What the lower plot on the Graph page shows: the rate in beats per minute, or the spacing between\n"
            "peaks in seconds. Also switchable in that plot's right-click menu."
        ),
    )


plot = qconfig.get_config(PlotConfig)


@qconfig.config(group="Data")
class DataConfig:
    """Settings for reading files and displaying their values."""

    float_precision: int = config_field(
        default=3,
        label="Float precision",
        editor=lambda: QtWidgets.QSpinBox(minimum=0, maximum=10),
        description="Amount of decimal places to display when displaying data in tables.",
    )
    text_file_separator: TextFileSeparator = config_field(
        default=TextFileSeparator.Tab,
        label="Text file separator",
        editor=functools.partial(_enum_combo_box, TextFileSeparator),
        description="Character used to separate fields when reading from a text (.txt) file.",
    )


data = qconfig.get_config(DataConfig)


def _style_combo_box() -> QtWidgets.QComboBox:
    """A combo box listing the Qt styles available on this platform, with the style name as item data."""
    combo = QtWidgets.QComboBox()
    style_names = QtWidgets.QStyleFactory.keys()
    for name in style_names:
        combo.addItem(name, name)
    return combo


@qconfig.config(group="Appearance")
class AppearanceConfig:
    """How the application looks. Applied by `signal_viewer.appearance`."""

    style: str = config_field(
        default=DEFAULT_STYLE,
        label="Style",
        editor=_style_combo_box,
        description=(
            "The Qt style that draws buttons, menus and other controls. The list holds the styles available on\n"
            "this platform. The --style command line flag overrides it for one run."
        ),
    )
    color_scheme: AppColorScheme = config_field(
        default=AppColorScheme.System,
        label="Color scheme",
        editor=functools.partial(_enum_combo_box, AppColorScheme),
        description=(
            "Light, dark, or following the operating system. The windowsvista style has no dark palette and\n"
            "stays light."
        ),
    )


appearance = qconfig.get_config(AppearanceConfig)


@qconfig.config(group="Internal", hidden=True)
class InternalConfig:
    """State the application remembers between runs. Not shown in the Settings dialog."""

    last_input_dir: str = config_field(
        default=app_dir, description="The directory from which the last file was loaded."
    )
    last_output_dir: str = config_field(default=app_dir, description="The directory to which the last file was saved.")
    # last_sampling_rate: int = config_field(
    #     default=0, description="The sampling rate from which the last file was loaded."
    # )
    recent_files: list[str] = config_field(factory=list, description="List of recently opened files.")
    last_signal_column: str = config_field(default="", description="The name of the signal column in the last file.")
    last_info_column: str = config_field(default="", description="The name of the info column in the last file.")
    window_geometry: QtCore.QByteArray = config_field(
        factory=QtCore.QByteArray, description="Geometry of the main window."
    )
    window_state: QtCore.QByteArray = config_field(factory=QtCore.QByteArray, description="State of the main window.")
    help_window_geometry: QtCore.QByteArray = config_field(
        factory=QtCore.QByteArray, description="Geometry of the user guide window."
    )
    overview_expanded: bool = config_field(
        default=True, description="Whether the Overview under the plots of the Graph page is expanded."
    )
    last_configuration_id: str = config_field(
        default="template.ppg_elgendi",
        description="Id of the processing configuration that was selected in the Parameter Inputs dock.",
    )


internal = qconfig.get_config(InternalConfig)


class Config(NamedTuple):
    """
    Namespace giving access to every settings group: `Config.plot`, `Config.data`, `Config.appearance`,
    `Config.internal`.
    """

    plot = plot
    data = data
    appearance = appearance
    internal = internal
