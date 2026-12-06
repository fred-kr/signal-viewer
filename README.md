# Signal Viewer

A GUI for working with (biological) signal data.

## Download a prebuilt app

Prebuilt packages for Windows and macOS are attached to each release on the
[Releases page](https://github.com/fred-kr/signal-viewer/releases/latest). They contain everything the app needs;
no Python or uv installation is required.

| File | Platform |
|---|---|
| `SignalViewer-<version>-windows-x64.zip` | Windows 10/11, 64-bit |
| `SignalViewer-<version>-macos-arm64.zip` | macOS 12 or later on Apple Silicon (M1 and newer) |
| `SignalViewer-<version>-macos-x86_64.zip` | macOS 12 or later on Intel |

The packages are not code-signed. Both operating systems warn about this the first time you open the app.

**Windows**: extract the ZIP to a folder of your choice and double-click `SignalViewer.exe` inside the
`SignalViewer` folder. Keep the whole folder together; the executable needs the files next to it. When SmartScreen
shows "Windows protected your PC", click *More info*, then *Run anyway*.

**macOS**: extract the ZIP and move `SignalViewer.app` to your Applications folder. On first launch macOS reports
that the app "cannot be opened because the developer cannot be verified" or that it "is damaged". Open
*System Settings > Privacy & Security*, scroll to the Security section and click *Open Anyway*, then confirm. This
is needed once per download. Alternatively, remove the quarantine flag from a terminal:

```sh
xattr -dr com.apple.quarantine /Applications/SignalViewer.app
```

## Run from source

Download [the source ZIP](https://github.com/fred-kr/signal-viewer/archive/refs/heads/master.zip) and extract it
to a folder of your choice. Running from source requires [uv](https://docs.astral.sh/uv/getting-started/installation/).

**Windows**: double-click `run_sv_windows.cmd` inside the extracted `signal-viewer-master` folder and accept the
warning that pops up. The script installs uv if it is missing, installs the dependencies (a few minutes on the
first run) and starts the app. If nothing happens, open a command prompt in that folder and run `uv run sv`.

**macOS/Linux**: install uv following the instructions linked above, close the terminal, then open a new terminal
in the extracted folder and run:

```sh
uv run sv
```

## Documentation

The user guide is bundled with the app. Press **F1** (or Help > User guide) to open it at the page for the current
view, or **Shift+F1** and then click any control to read what it does. The guide is plain HTML in
[signal_viewer/doc/](signal_viewer/doc/) and opens in any web browser; start at
[index.html](signal_viewer/doc/index.html). Its table of contents and keyword index come from
[signalviewer.qhp](signal_viewer/doc/signalviewer.qhp); `tests/test_help.py` checks that every page and link exists.

## Command line flags

| Flag | Effect |
|---|---|
| `--debug` | Verbose logging to the terminal and to `debug.log` in the per-user app data folder (Windows: `%LOCALAPPDATA%\devduck\SignalViewer - Debug`, macOS: `~/Library/Application Support/devduck/SignalViewer - Debug`). |
| `--no-opengl` | Disable OpenGL rendering of plots. Try this if plots stay blank. |
| `--style NAME` | Use the Qt style `NAME` (e.g. `Fusion`) for this run without changing Settings > Appearance > Style. An unavailable name falls back to the default style. |
| `--reset-settings` | Delete stored settings and start with defaults. |
| `--version` | Print the version and exit. |
| `--self-test` | Build the whole GUI off-screen and exit. Used to smoke-test packaged builds. |

## Build the packaged app yourself

Requires the `dev` dependency group (`uv sync --group dev`). From the repo root:

```sh
uv run pyinstaller packaging/signal_viewer.spec --noconfirm --clean
```

On Windows, double-click `build_exe.cmd` instead (or run `packaging\build_exe.ps1`). It installs the dependencies
of `uv.lock`, runs the tests, builds with PyInstaller, runs the new executable with `--self-test` and zips it to
`dist\SignalViewer-<version>-windows-x64.zip`. It stops at the first failing step, so a failing test never yields a
new executable. `build_exe.cmd -SkipTests` skips the tests.

The tests (`uv run pytest`) stop a test that runs longer than 300 seconds, e.g. one that waits on a dialog nobody
closes, instead of hanging.

The result is `dist/SignalViewer/` (and `dist/SignalViewer.app` on macOS). The build definition lives in
[packaging/signal_viewer.spec](packaging/signal_viewer.spec). It takes the executable icon from
`signal_viewer/icons/app_icon/` (`windows/signal-viewer.ico`, `macos/SignalViewer.icns`). The Windows `.ico` is
also the window icon of the running app, compiled into `signal_viewer/generated/rc_resources.py`.

Release builds run in GitHub Actions ([.github/workflows/build.yml](.github/workflows/build.yml)) on every tag
that starts with `v`, and can be started manually from the Actions tab. Each job builds, runs the packaged
executable with `--self-test`, and uploads a ZIP; a tag build also attaches the ZIPs to the GitHub release.
