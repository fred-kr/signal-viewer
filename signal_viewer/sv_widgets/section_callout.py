"""
The panel with the Confirm and Cancel buttons that opens under "New section" while a section is being created.

The buttons used to sit at the end of the section toolbar, where they were easy to miss and pushed the other section
commands to the right. The panel floats over the window right under the button that opened it, with Confirm drawn in
the palette's highlight colour.
"""

from PySide6 import QtCore, QtGui, QtWidgets

_GAP_PX = 4
"""Space between the "New section" button and the panel."""

_CONFIRM_STYLE = """
QToolButton {
    background-color: palette(highlight);
    color: palette(highlighted-text);
    border: 1px solid palette(highlight);
    border-radius: 4px;
    padding: 4px 12px;
    font-weight: bold;
}
QToolButton:hover { border-color: palette(highlighted-text); }
QToolButton:disabled { background-color: palette(mid); border-color: palette(mid); }
"""


class SectionConfirmCallout(QtWidgets.QFrame):
    """
    Floating panel with a short hint and the buttons of `confirm_action` and `cancel_action`, placed under the
    button of `anchor_action` in `toolbar`.

    It is a child widget of `window`, not a popup: a popup would take the mouse and close on the first click into the
    plot, where the region is being dragged. An event filter on the window and the toolbar keeps it under the button
    when either is resized or moved. The buttons trigger the actions themselves, so the action's connections,
    tooltips and shortcuts apply unchanged.
    """

    def __init__(
        self,
        window: QtWidgets.QMainWindow,
        toolbar: QtWidgets.QToolBar,
        anchor_action: QtGui.QAction,
        confirm_action: QtGui.QAction,
        cancel_action: QtGui.QAction,
    ) -> None:
        super().__init__(window)
        self.setObjectName("section_confirm_callout")
        self._window = window
        self._toolbar = toolbar
        self._anchor_action = anchor_action

        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self.setFrameShadow(QtWidgets.QFrame.Shadow.Raised)
        self.setAutoFillBackground(True)
        shadow = QtWidgets.QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(16)
        shadow.setOffset(0, 3)
        shadow.setColor(QtGui.QColor(0, 0, 0, 90))
        self.setGraphicsEffect(shadow)

        self.label_hint = QtWidgets.QLabel("Drag the edges of the region in the plot, then confirm.")
        self.btn_confirm = self._make_button(confirm_action, "btn_confirm_section")
        self.btn_confirm.setStyleSheet(_CONFIRM_STYLE)
        self.btn_cancel = self._make_button(cancel_action, "btn_cancel_section")

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)
        layout.addWidget(self.label_hint)
        layout.addSpacing(8)
        layout.addWidget(self.btn_confirm)
        layout.addWidget(self.btn_cancel)

        self.hide()
        window.installEventFilter(self)
        toolbar.installEventFilter(self)

    @staticmethod
    def _make_button(action: QtGui.QAction, name: str) -> QtWidgets.QToolButton:
        button = QtWidgets.QToolButton()
        button.setObjectName(name)
        button.setDefaultAction(action)
        button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setAutoRaise(False)
        return button

    def set_shown(self, shown: bool) -> None:
        """Shows the panel under the anchor button, or hides it."""
        if not shown:
            self.hide()
            return
        self.place()
        self.show()
        self.raise_()

    def place(self) -> None:
        """
        Moves the panel under the anchor button, left edges aligned. Near the right edge of the window it moves left
        so it stays inside.
        """
        anchor = self._toolbar.widgetForAction(self._anchor_action)
        if anchor is None:
            return
        self.adjustSize()
        pos = anchor.mapTo(self._window, QtCore.QPoint(0, anchor.height() + _GAP_PX))
        x = max(0, min(pos.x(), self._window.width() - self.width()))
        self.move(x, pos.y())

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if self.isVisible() and event.type() in (
            QtCore.QEvent.Type.Resize,
            QtCore.QEvent.Type.Move,
            QtCore.QEvent.Type.LayoutRequest,
        ):
            self.place()
        return False
