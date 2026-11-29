"""Экран конфигурации Qt Quick с подключением к Python-контроллерам."""

from dataclasses import fields
from pathlib import Path
from urllib.parse import quote
from typing import TYPE_CHECKING

from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import QWidget

from application.audio.models import ChannelAudioUpdate
from application.audio.routing_models import AudioRoutingStatus
from application.configuration.defaults import create_default_stored_configuration
from application.configuration.models import StoredConfiguration
from application.desktop.ui.configuration_state import configuration_state, microphone_status
from application.desktop.ui.panel_layout import SOUND_BUTTON_ORDER
from application.desktop.ui.theme import asset_path, icon_svg

if TYPE_CHECKING:
    from application.desktop.ui.main_window import MainWindowCallbacks


class ConfigurationView:
    def __init__(self, callbacks: "MainWindowCallbacks", parent: QWidget | None = None, *, source_path: Path | None = None):
        self.widget_ = QQuickWidget(parent)
        self.widget_.setObjectName("configuration_page")
        self.widget_.setResizeMode(QQuickWidget.SizeRootObjectToView)
        self.widget_.setClearColor(QColor("#090d20"))
        source = source_path or Path(__file__).parent / "qml" / "ConfigurationPage.qml"
        self.widget_.setSource(QUrl.fromLocalFile(str(source)))
        if self.widget_.status() != QQuickWidget.Ready or self.widget_.rootObject() is None:
            message = "; ".join(error.toString() for error in self.widget_.errors())
            self.widget_.deleteLater()
            raise RuntimeError(f"Не удалось загрузить QML: {message}")
        self.root_ = self.widget_.rootObject()
        self.root_.setProperty("sound_button_order", list(SOUND_BUTTON_ORDER))
        self.root_.setProperty("background_url", QUrl.fromLocalFile(str(asset_path("synthwave_grid.svg"))))
        icons = {
            name: self._icon_url(name)
            for name in ("speaker", "speaker_muted", "microphone", "microphone_muted", "app", "music", "download", "save", "edit", "plus", "close", "panel")
        }
        self.root_.setProperty("icons", icons)
        for field in fields(callbacks):
            if field.name == "sound_requested":
                continue
            getattr(self.root_, field.name).connect(getattr(callbacks, field.name))
        self.render(create_default_stored_configuration())

    @property
    def widget(self) -> QQuickWidget:
        return self.widget_

    def render(self, stored: StoredConfiguration, audio_states: tuple[ChannelAudioUpdate, ...] = ()) -> None:
        state = configuration_state(stored, audio_states)
        for key in ("channels", "sounds", "presets"):
            self.root_.setProperty(key, state[key])
        self.root_.setProperty("render_revision", self.root_.property("render_revision") + 1)

    def set_virtual_microphone_status(self, state: AudioRoutingStatus) -> None:
        self.root_.setProperty("microphone_status", microphone_status(state))

    def set_fader_pickup(self, statuses: tuple[str, ...]) -> None:
        self.root_.setProperty("pickup_statuses", list(statuses))

    @staticmethod
    def _icon_url(name: str) -> str:
        return "data:image/svg+xml;charset=utf-8," + quote(icon_svg(name, "#d5dcf6"))
