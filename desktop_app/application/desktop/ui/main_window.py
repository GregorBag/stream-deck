"""Главное окно редактора активной конфигурации."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from application.audio.models import ChannelAudioUpdate
from application.configuration.models import ButtonAssignmentKind, ChannelKind, StoredConfiguration
from application.desktop.stage_view import StageView
from application.desktop.ui.brand_header import create_brand_header
from application.desktop.ui.theme import apply_theme, make_icon
from panel.host.connection import PanelConnectionStatus
from panel.host.fader_pickup import FaderPickupStatus
from panel.host.lighting import RgbColor

if TYPE_CHECKING:
    from application.fl_studio import FlStudioMode

NAV_ICON_COLOR = "#a9e95a"

@dataclass(frozen=True)
class MainWindowCallbacks:
    channel_kind_changed: Callable[[int, ChannelKind], None]
    application_requested: Callable[[int], None]
    volume_changed: Callable[[int, float], None]
    mute_toggled: Callable[[int], None]
    sound_import_requested: Callable[[int, ButtonAssignmentKind], None]
    sound_clear_requested: Callable[[int], None]
    save_preset_requested: Callable[[], None]
    load_preset_requested: Callable[[int], None]
    edit_preset_requested: Callable[[int], None]
    sound_requested: Callable[[int], None]
    fl_studio_toggle_requested: Callable[[], None] | None = None
    fl_studio_control_changed: Callable[[str, int, int], None] | None = None


class MainWindow:
    def __init__(self, callbacks: MainWindowCallbacks):
        application = QApplication.instance()
        if application is None:
            raise RuntimeError("Перед созданием окна требуется QApplication")
        application.setQuitOnLastWindowClosed(False)
        apply_theme(application)

        self._widget = QMainWindow()
        self._widget.setObjectName("main_window")
        self._widget.setWindowTitle("DJ Poltorashka")
        self._widget.resize(1280, 820)
        self._widget.setMinimumSize(880, 570)
        shell = QWidget()
        shell.setObjectName("main_shell")
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        self._pages = QStackedWidget()
        self._pages.setObjectName("main_pages")
        self._navigation = QTabBar()
        self._navigation.setObjectName("main_navigation")
        self._navigation.setAccessibleName("Разделы приложения")
        self._navigation.setIconSize(QSize(18, 18))
        self._navigation.setExpanding(True)
        self._navigation.setDrawBase(False)
        self._navigation.setUsesScrollButtons(True)
        self._navigation.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._navigation.setMinimumWidth(240)
        self._navigation.currentChanged.connect(self._pages.setCurrentIndex)
        brand_header = create_brand_header(self._navigation)
        self._panel_light = brand_header.findChild(QLabel, "panel_connection_light")
        self._panel_status_label = brand_header.findChild(QLabel, "panel_connection_status")
        shell_layout.addWidget(brand_header)
        self._refresh_settings: Callable[[], None] | None = None
        self.configuration_view_ = StageView(callbacks, self._widget)
        self._pages.addWidget(self.configuration_view_.widget)
        self._navigation.addTab(make_icon("sliders", NAV_ICON_COLOR), "Конфигурация")
        shell_layout.addWidget(self._pages, 1)
        self._widget.setCentralWidget(shell)

    @property
    def widget(self) -> QMainWindow:
        return self._widget

    def add_settings_page(
        self,
        settings: QWidget,
        refresh_settings: Callable[[], None],
    ) -> None:
        self._pages.addWidget(settings)
        self._navigation.addTab(make_icon("settings", NAV_ICON_COLOR), "Настройки")
        self._refresh_settings = refresh_settings
        self._navigation.currentChanged.connect(self._refresh_page)

    def show_page(
        self,
        page: Literal["configuration", "settings"],
    ) -> None:
        index = ("configuration", "settings").index(page)
        self.activate()
        if self._navigation.currentIndex() == index:
            self._refresh_page(index)
        else:
            self._navigation.setCurrentIndex(index)

    def _refresh_page(self, index: int) -> None:
        if index == 1 and self._refresh_settings is not None:
            self._refresh_settings()

    def render(
        self,
        stored: StoredConfiguration,
        audio_states: tuple[ChannelAudioUpdate, ...] = (),
        pending_pickups: dict[int, FaderPickupStatus] | None = None,
    ) -> None:
        self.configuration_view_.render(stored, audio_states, pending_pickups)

    def show(self) -> None:
        self._widget.show()

    def set_playing_sounds(self, indices: set[int]) -> None:
        self.configuration_view_.set_playing_sounds(indices)

    def set_active_voice_effect(self, index: int | None) -> None:
        self.configuration_view_.set_active_voice_effect(index)

    def set_pickup_color(self, color: RgbColor) -> None:
        self.configuration_view_.set_pickup_color(color)

    def set_fl_studio_mode(self, mode: "FlStudioMode") -> None:
        self.configuration_view_.set_fl_studio_mode(mode)

    def set_panel_connection_status(self, status: PanelConnectionStatus) -> None:
        text = {
            "disconnected": "Панель не подключена",
            "connecting": "Подключение панели…",
            "connected": "Панель подключена",
            "reconnecting": "Восстановление связи…",
        }[status.code]
        if status.code == "connected" and status.port_name and status.port_name.startswith("emulator://"):
            text = "Имитатор подключён"
        self._panel_light.setProperty("connected", status.code == "connected")
        self._panel_light.style().unpolish(self._panel_light)
        self._panel_light.style().polish(self._panel_light)
        self._panel_status_label.setText(text)
        self._panel_status_label.setAccessibleDescription(status.message)

    def activate(self) -> None:
        if self._widget.isMinimized():
            state = self._widget.windowState() & ~Qt.WindowMinimized
            self._widget.setWindowState(state)
        self._widget.show()
        self._widget.raise_()
        self._widget.activateWindow()

    def hide(self) -> None:
        self._widget.hide()

    def is_visible(self) -> bool:
        return self._widget.isVisible()
