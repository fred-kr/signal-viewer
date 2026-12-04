"""
Entry point: parses the command line, configures logging and Qt, and runs the GUI.

The console scripts `sv` and `signal-viewer` (see `pyproject.toml`) and `main.py` all call `gui`. Imports are
deferred into the function so that `--version` and argument errors do not pay for loading Qt and the scientific
stack. The flags are documented in `README.md` and in the user guide (`doc/reference/command_line.html`).
"""


def gui() -> None:
    """Runs the application until the main window closes. See `README.md` for the command line flags."""
    import multiprocessing

    multiprocessing.freeze_support()
    import argparse
    import os
    import sys
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("--debug", action="store_true", help="Enable debug mode")
    parser.add_argument("--no-opengl", dest="use_opengl", action="store_false", help="Don't use OpenGL for rendering")
    parser.add_argument(
        "--use-experimental",
        action="store_true",
        help="Enable some experimental optimizations in the plotting library (pyqtgraph)",
    )
    parser.add_argument("-c", "--console", action="store_true", help="Enable Jupyter console")
    parser.add_argument("--reset-settings", action="store_true", help="Cleans stored settings and resets to defaults")
    parser.add_argument("--version", action="store_true", help="Print the version and exit")
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Build the application off-screen, then exit. Used to smoke-test packaged builds.",
    )
    parser.add_argument(
        "--style",
        default="windows11",
        choices=["windows11", "windowsvista", "Windows", "Fusion"],
        help="Start the app with the selected style.",
    )
    args = parser.parse_args()
    print(args)
    if args.version:
        from importlib.metadata import PackageNotFoundError, version

        try:
            print(version("signal-viewer"))
        except PackageNotFoundError:
            print("unknown")
        return

    from loguru import logger

    logger.remove()

    app_name = "SignalViewer - Debug" if args.debug else "SignalViewer"
    org_name = "devduck"
    from PySide6 import QtCore, QtGui, QtWidgets

    # Set before anything that depends on QStandardPaths or QSettings. The static setters work without an
    # application instance.
    QtWidgets.QApplication.setOrganizationName(org_name)
    QtWidgets.QApplication.setApplicationName(app_name)

    if args.debug:
        logger.add(sys.stderr, colorize=True, backtrace=True, diagnose=True)
        # A frozen app may run from a read-only location (or "/" on macOS), so the log goes to the per-user app
        # data directory instead of the working directory.
        log_dir = Path(
            QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.StandardLocation.AppLocalDataLocation)
        )
        log_dir.mkdir(parents=True, exist_ok=True)
        logger.add(log_dir / "debug.log")
        logger.info(f"Debug log: {log_dir / 'debug.log'}")
        os.environ["QT_LOGGING_RULES"] = "qt.pyside.libpyside.warning=true"  # shows missing slot decorator warnings

    if args.reset_settings:
        log_id = logger.add(sys.stderr, colorize=True, backtrace=True, diagnose=True)
        logger.info(f"Removing stored settings for {org_name} - {app_name}...")
        try:
            import pyside_config

            pyside_config.clear_store()
            logger.success("Cleanup successful, app will use default settings.")
        except ImportError:
            logger.error("Error importing pyside_config module. Unable to reset settings.")
        logger.remove(log_id)

    use_opengl = args.use_opengl

    if args.console:
        os.environ["DEV"] = "1"

    if args.self_test:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        use_opengl = False

    import pyqtgraph as pg

    pg.setConfigOptions(
        useOpenGL=use_opengl,
        enableExperimental=args.use_experimental,
        segmentedLineMode="auto",
    )
    from signal_viewer.sv_app import SVApp

    app = QtWidgets.QApplication(sys.argv)
    # Must follow the QApplication constructor: the windows11 style reads platform state in its constructor and
    # crashes (access violation, no Python traceback) when created before the application exists.
    app.setStyle(args.style if sys.platform == "win32" else "Fusion")

    import signal_viewer.generated.rc_icon_themes  # noqa: F401  registers :/icon-themes

    def apply_icon_theme(scheme: QtCore.Qt.ColorScheme | None = None) -> None:
        """Selects the icon theme that contrasts with the current color scheme and repaints every widget."""
        if scheme is None:
            scheme = QtGui.QGuiApplication.styleHints().colorScheme()
        if scheme == QtCore.Qt.ColorScheme.Unknown:  # platform doesn't report one: judge by the palette
            dark = QtGui.QGuiApplication.palette().color(QtGui.QPalette.ColorRole.Window).lightness() < 128
        else:
            dark = scheme == QtCore.Qt.ColorScheme.Dark
        QtGui.QIcon.setThemeName("dark" if dark else "light")
        for widget in QtWidgets.QApplication.allWidgets():
            widget.update()

    QtGui.QIcon.setThemeSearchPaths([":/icon-themes", *QtGui.QIcon.themeSearchPaths()])
    apply_icon_theme()
    app.styleHints().colorSchemeChanged.connect(apply_icon_theme)

    sv_app = SVApp()
    sv_app.gui.show()

    if args.self_test:
        QtCore.QTimer.singleShot(0, app.quit)

    sys.exit(app.exec())


if __name__ == "__main__":
    gui()
