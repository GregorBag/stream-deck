"""Модальное окно с локальной HTML-страницей и каналом действий."""

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QDialog, QVBoxLayout

from application.desktop.web_page import WebPanel


class DialogPage(WebPanel):
    requested = Signal(str, dict)

    @Slot(str, "QVariantMap")
    def act(self, action, data):
        QTimer.singleShot(0, self, lambda: self.requested.emit(action, data))


class StageDialog(QDialog):
    def __init__(self, mode, title, size, parent=None, **state):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setObjectName("stage_dialog")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle(title)
        self.resize(*size)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.page = DialogPage("dialog.html", "dialog_page", dict(mode=mode, title=title, **state), self)
        layout.addWidget(self.page.widget)
        self.page.requested.connect(self.handle_action)
        self.choice = None

    def handle_action(self, action, data):
        if action == "cancel":
            self.reject()
        elif action in {item["id"] for item in self.page.state.get("actions", [])}:
            self.choice = action
            self.accept()

    def run(self):
        try:
            return self.exec() == QDialog.Accepted
        finally:
            self.deleteLater()


def prompt(parent, title, message, actions, *, focus=None):
    buttons = [dict(id=key, text=text) for key, text in actions]
    dialog = StageDialog("prompt", title, (604, 218), parent, message=message,
                         actions=buttons, focus=focus or buttons[-1]["id"])
    return dialog.choice if dialog.run() else None
