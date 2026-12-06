"""
Application style, color scheme and icon theme.

`start.gui` calls `install` once, right after creating the `QApplication`. `SVApp._on_setting_changed` calls
`apply_style` and `apply_color_scheme` when a setting of the "Appearance" group changes, so both take effect without
a restart.

The icon theme follows the application palette, not the color scheme Qt reports: the windowsvista style keeps its
light palette when the scheme is dark, and light-on-dark icons would then be drawn on a light window. An event filter
on the application re-checks the palette on every `ApplicationPaletteChange`, which a style change, a forced color
scheme and a change of the operating system's mode all send.
"""

import sys

from loguru import logger
from PySide6 import QtCore, QtGui, QtWidgets

from signal_viewer.enum_defs import AppColorScheme

DEFAULT_STYLE = "windows11" if sys.platform == "win32" else "Fusion"
"""Style used when none is stored, and when the stored one is not available on this platform."""

_QT_COLOR_SCHEMES = {
    AppColorScheme.System: QtCore.Qt.ColorScheme.Unknown,  # `Unknown` hands the choice back to the platform
    AppColorScheme.Light: QtCore.Qt.ColorScheme.Light,
    AppColorScheme.Dark: QtCore.Qt.ColorScheme.Dark,
}


def apply_style(name: str) -> None:
    """
    Sets the application style by its `QStyleFactory` name, compared without case. An unknown name logs a warning
    and falls back to `DEFAULT_STYLE`, or to Fusion where that is not available either.
    """
    style_names = QtWidgets.QStyleFactory.keys()
    available = {key.lower(): key for key in style_names}
    key = available.get(name.lower())
    if key is None:
        key = available.get(DEFAULT_STYLE.lower(), "Fusion")
        logger.warning(f"Style {name!r} is not available (available: {', '.join(available.values())}). Using {key}.")
    app = QtWidgets.QApplication.instance()
    if isinstance(app, QtWidgets.QApplication) and app.style().name() != key.lower():
        app.setStyle(key)


def apply_color_scheme(scheme: AppColorScheme) -> None:
    """Forces the application light or dark, or lets it follow the operating system."""
    QtGui.QGuiApplication.styleHints().setColorScheme(_QT_COLOR_SCHEMES[AppColorScheme(scheme)])


def _palette_is_dark() -> bool:
    return QtGui.QGuiApplication.palette().color(QtGui.QPalette.ColorRole.Window).lightness() < 128


def update_icon_theme() -> None:
    """Selects the icon theme that contrasts with the palette and repaints every widget if it changed."""
    theme = "dark" if _palette_is_dark() else "light"
    if QtGui.QIcon.themeName() == theme:
        return
    QtGui.QIcon.setThemeName(theme)
    for widget in QtWidgets.QApplication.allWidgets():
        widget.update()


class _IconThemeFollower(QtCore.QObject):
    """Calls `update_icon_theme` whenever the application palette changes."""

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if event.type() == QtCore.QEvent.Type.ApplicationPaletteChange and watched is QtWidgets.QApplication.instance():
            update_icon_theme()
        return False


def install(app: QtWidgets.QApplication, style: str, color_scheme: AppColorScheme) -> None:
    """
    Registers the icon themes, applies `style` and `color_scheme`, and keeps the icon theme in step with the palette
    from now on.
    """
    import signal_viewer.generated.rc_icon_themes  # noqa: F401  registers :/icon-themes

    QtGui.QIcon.setThemeSearchPaths([":/icon-themes", *QtGui.QIcon.themeSearchPaths()])
    app.installEventFilter(_IconThemeFollower(app))
    apply_style(style)
    apply_color_scheme(color_scheme)
    update_icon_theme()
