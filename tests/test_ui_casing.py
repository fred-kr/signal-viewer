"""
UI text is in sentence case: only the first word of a sentence, proper nouns and acronyms start upper case.

The test walks the main window (menus, actions, toolbars, docks, tabs, group boxes, labels and buttons) and fails on
a word that breaks the rule, so Title Case does not come back with the next feature. Proper nouns the rule allows
are listed in `ALLOWED`; all-caps words (CSV, ECG) and words with digits pass on their own.
"""

import re
from collections.abc import Iterator

import pytest
from PySide6 import QtGui, QtWidgets

ALLOWED = {
    "SignalViewer", "Qt", "Excel", "Arrow", "Gaussian", "Butterworth", "Bessel", "Savitzky-Golay", "NeuroKit",
    "Elgendi", "Emrich", "What's", "This", "Ctrl", "Shift", "Esc", "Return", "Graph", "Import", "Results", "Settings",
    "Plot", "Data", "Appearance", "Section", "Run", "Lower", "Overview", "Z", "Hz",
}  # fmt: skip
"""Words that may start upper case after the first: proper nouns, key names, and page or menu names in references."""


@pytest.fixture(scope="module")
def gui(qapp: QtWidgets.QApplication) -> Iterator[QtWidgets.QMainWindow]:
    from signal_viewer.sv_app import SVApp

    app = SVApp()
    yield app.gui
    app.gui.close()


def visible_texts(window: QtWidgets.QMainWindow) -> Iterator[tuple[str, str]]:
    """`(where, text)` for every user-visible string of the window that is a label, not data."""
    for action in window.findChildren(QtGui.QAction):
        if action.text():
            yield f"action {action.objectName() or action.text()}", action.text()
    for menu in window.findChildren(QtWidgets.QMenu):
        yield f"menu {menu.objectName()}", menu.title()
    for dock in window.findChildren(QtWidgets.QDockWidget):
        yield f"dock {dock.objectName()}", dock.windowTitle()
    for tabs in window.findChildren(QtWidgets.QTabWidget):
        for i in range(tabs.count()):
            yield f"tab {tabs.objectName()}[{i}]", tabs.tabText(i)
    for box in window.findChildren(QtWidgets.QGroupBox):
        yield f"group {box.objectName()}", box.title()
    for widget in window.findChildren(QtWidgets.QLabel):
        yield f"label {widget.objectName()}", widget.text()
    for widget in window.findChildren(QtWidgets.QAbstractButton):
        yield f"button {widget.objectName()}", widget.text()


def title_case_words(text: str) -> list[str]:
    """Words after the first of each sentence that start upper case and are not allowed to."""
    plain = re.sub(r"<[^>]+>", " ", text).replace("&", "")  # rich text tags; mnemonic markers
    offending = []
    for sentence in re.split(r"(?<=[.:?!])\s+|\s+[-/>|]\s+|[()\[\]]", plain):
        words = re.findall(r"[A-Za-z][\w'.-]*", sentence)
        for word in words[1:]:
            if not word[0].isupper() or word in ALLOWED or word.rstrip(".") in ALLOWED:
                continue
            if word.isupper() or any(c.isdigit() for c in word):
                continue
            offending.append(word)
    return offending


def test_title_case_words_finds_title_case() -> None:
    assert title_case_words("Open Project...") == ["Project..."]
    assert title_case_words("Save to Excel") == []
    assert title_case_words("Export CSV. Then close the file.") == []
    assert title_case_words("<b>Recent files</b>") == []


def test_ui_text_is_sentence_case(gui: QtWidgets.QMainWindow) -> None:
    offenders = sorted({(where, text) for where, text in visible_texts(gui) if title_case_words(text)})
    assert not offenders, "\n".join(f"{where}: {text!r}" for where, text in offenders)
