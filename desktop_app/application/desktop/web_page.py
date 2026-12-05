"""Общий контейнер локальных страниц «Сцены»."""

from pathlib import Path

from PySide6.QtCore import QObject, Property, Qt, QUrl, Signal
from PySide6.QtGui import QColor
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView

import user_interface


class StagePage(QWebEnginePage):
    def __init__(self, source, parent):
        super().__init__(parent)
        self._source = source

    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        return is_main_frame and url == self._source


def load_page(widget, filename, name, bridge):
    source = Path(user_interface.__file__).with_name(filename)
    if not source.is_file():
        raise FileNotFoundError(source)
    url = QUrl.fromLocalFile(str(source.resolve()))
    widget.setContextMenuPolicy(Qt.NoContextMenu)
    widget.setAcceptDrops(False)
    page = StagePage(url, widget)
    transparent = widget.window().testAttribute(Qt.WA_TranslucentBackground)
    page.setBackgroundColor(QColor(Qt.transparent) if transparent else QColor("#15181e"))
    widget.setPage(page)
    channel = QWebChannel(page)
    channel.registerObject(name, bridge)
    page.setWebChannel(channel)
    widget.load(url)
    return channel


class WebPanel(QObject):
    state_changed = Signal()

    def __init__(self, filename, object_name, state, parent=None):
        widget = QWebEngineView(parent)
        super().__init__(widget)
        self.widget = widget
        self.widget.setObjectName(object_name)
        self._state = state
        self._channel = load_page(widget, filename, "panel", self)

    @Property("QVariantMap", notify=state_changed)
    def state(self):
        return self._state

    def update(self, **changes):
        if any(self._state.get(key) != value for key, value in changes.items()):
            self._state.update(changes)
            self.state_changed.emit()
