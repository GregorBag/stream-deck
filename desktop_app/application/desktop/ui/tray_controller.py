"""Значок приложения и команды системного трея."""

from collections.abc import Callable
from dataclasses import dataclass
from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QCursor, QIcon

from PySide6.QtWidgets import (
    QApplication,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from application.audio.routing_models import AudioRoutingStatus
from application.desktop.ui.theme import asset_path
from application.desktop.web_page import WebPanel


@dataclass(frozen=True)
class TrayCallbacks:
    open_main: Callable[[], None]
    open_simulator: Callable[[], None]
    open_settings: Callable[[], None]
    exit_application: Callable[[], None]


class TrayMenu(WebPanel):
    def __init__(self, callbacks: TrayCallbacks):
        window = QWidget(None, Qt.Popup | Qt.FramelessWindowHint)
        super().__init__("tray.html", "tray_menu", {}, window)
        self.window = window
        self._commands = {
            "open": callbacks.open_main, "simulator": callbacks.open_simulator,
            "settings": callbacks.open_settings, "exit": callbacks.exit_application,
        }
        window.setAttribute(Qt.WA_QuitOnClose, False)
        window.setFixedSize(220, 182)
        layout = QVBoxLayout(window)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.widget)

    def popup(self):
        point = QCursor.pos()
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        x = min(point.x(), area.right() + 1 - self.window.width())
        y = point.y()
        if y + self.window.height() > area.bottom() + 1:
            y -= self.window.height()
        self.window.move(max(area.left(), x), max(area.top(), y))
        self.window.show()
        self.window.activateWindow()
        self.widget.setFocus()

    @Slot(str)
    def select(self, command):
        if not self.widget.isVisible():
            return
        self.window.hide()
        callback = self._commands.get(command)
        if callback:
            QTimer.singleShot(0, self, callback)


class TrayController:
    def __init__(self, callbacks: TrayCallbacks):
        application = QApplication.instance()
        if application is None:
            raise RuntimeError("Перед созданием трея требуется QApplication")

        icon = QIcon(str(asset_path("avatar.png")))
        self._icon = QSystemTrayIcon(icon)
        self._icon.setToolTip("DJ Poltorashka")
        self._callbacks = callbacks
        self._menu = None
        self._icon.activated.connect(self._handle_activation)

    @property
    def icon(self) -> QSystemTrayIcon:
        return self._icon

    @property
    def menu(self) -> TrayMenu:
        if self._menu is None:
            self._menu = TrayMenu(self._callbacks)
        return self._menu

    def is_available(self) -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def show(self) -> None:
        self._icon.show()

    def hide(self) -> None:
        if self._menu is not None:
            self._menu.window.hide()
        self._icon.hide()

    def show_message(self, title: str, message: str) -> None:
        self._icon.showMessage(title, message)

    def set_virtual_microphone_status(self, state: AudioRoutingStatus) -> None:
        self._icon.setToolTip(f"DJ Poltorashka — {state.message}")

    def _handle_activation(
        self,
        reason: QSystemTrayIcon.ActivationReason,
    ) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Context:
            menu = self.menu
            QTimer.singleShot(0, menu, menu.popup)
        elif reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._callbacks.open_main()
