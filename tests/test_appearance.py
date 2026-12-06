"""
The Appearance settings: style switching, the icon theme following the palette, and the style editor of the Settings
dialog.

The offscreen platform used by the tests ignores a forced color scheme (`colorScheme()` stays `Unknown`), so the
icon theme is driven through `QApplication.setPalette`, which sends the same `ApplicationPaletteChange` event.
"""

from collections.abc import Iterator

import pyside_config as qconfig
import pytest
from PySide6 import QtGui, QtWidgets

from signal_viewer import appearance
from signal_viewer.enum_defs import AppColorScheme
from signal_viewer.sv_config import Config


@pytest.fixture
def app(qapp: QtWidgets.QApplication) -> Iterator[QtWidgets.QApplication]:
    """The session application with `appearance` installed; style, palette and icon theme are restored afterwards."""
    style, palette, theme = qapp.style().name(), qapp.palette(), QtGui.QIcon.themeName()
    appearance.install(qapp, "Fusion", AppColorScheme.System)
    yield qapp
    qapp.setStyle(style)
    qapp.setPalette(palette)
    QtGui.QIcon.setThemeName(theme)


def dark_palette() -> QtGui.QPalette:
    palette = QtGui.QPalette()
    palette.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(30, 30, 30))
    return palette


def test_apply_style_ignores_case(app: QtWidgets.QApplication) -> None:
    appearance.apply_style("WINDOWS")
    assert app.style().name() == "windows"
    appearance.apply_style("fusion")
    assert app.style().name() == "fusion"


def test_unknown_style_falls_back_to_the_default(app: QtWidgets.QApplication) -> None:
    appearance.apply_style("Windows")
    appearance.apply_style("NoSuchStyle")
    available = [key.lower() for key in QtWidgets.QStyleFactory.keys()]  # noqa: SIM118  (a static method, not a dict)
    expected = appearance.DEFAULT_STYLE.lower() if appearance.DEFAULT_STYLE.lower() in available else "fusion"
    assert app.style().name() == expected


def test_icon_theme_follows_the_palette(app: QtWidgets.QApplication) -> None:
    light = app.palette()
    assert QtGui.QIcon.themeName() == "light"

    app.setPalette(dark_palette())
    assert QtGui.QIcon.themeName() == "dark", "light-on-dark icons on a dark window"

    app.setPalette(light)
    assert QtGui.QIcon.themeName() == "light"


def test_every_color_scheme_maps_to_qt() -> None:
    assert set(appearance._QT_COLOR_SCHEMES) == set(AppColorScheme)


def test_style_editor_lists_the_available_styles(qapp: QtWidgets.QApplication) -> None:
    page = qconfig.GroupPage("Appearance")
    combo = page.editor_widget("style")
    assert isinstance(combo, QtWidgets.QComboBox)
    items = [combo.itemData(i) for i in range(combo.count())]
    assert items == QtWidgets.QStyleFactory.keys()
    assert combo.currentData() == Config.appearance.style, "the stored style is preselected"
