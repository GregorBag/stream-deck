"""Навигация главного окна микшера."""

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QTabBar


def create_brand_header(navigation: QTabBar) -> QFrame:
    header = QFrame()
    header.setObjectName("brand_header")
    layout = QHBoxLayout(header)
    layout.setContentsMargins(16, 6, 16, 6)
    layout.setSpacing(14)
    layout.addWidget(navigation, 1)
    status = QLabel("Панель не подключена")
    status.setObjectName("panel_connection_status")
    light = QLabel()
    light.setObjectName("panel_connection_light")
    light.setFixedSize(8, 8)
    indicators = QHBoxLayout()
    indicators.setSpacing(6)
    indicators.addWidget(light)
    indicators.addWidget(status)
    layout.addLayout(indicators)
    return header
