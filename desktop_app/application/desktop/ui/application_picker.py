"""Выбор запущенной или установленной программы."""

from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from application.desktop.ui.stage_dialog import StageDialog


class ApplicationPicker(StageDialog):
    def __init__(self, catalog, parent=None):
        super().__init__("application", "Выберите программу", (620, 460), parent,
                         installed=False, items=[])
        self.catalog = catalog
        self.selected = None

    def prepare(self):
        self._list(self.catalog.running(), installed=False)

    def _list(self, items, installed):
        self.items = items
        self.page.update(installed=installed, items=[
            dict(name=item.name, path=str(item.path), stem=item.path.stem) for item in items
        ])

    def choose(self):
        self.prepare()
        return self.selected if self.run() else None

    def handle_action(self, action, data):
        if action == "installed":
            self._list(self.catalog.installed(), installed=True)
        elif action == "select":
            index = data["index"]
            if 0 <= index < len(self.items):
                self.selected = self.items[index].path
                self.accept()
        elif action == "browse":
            filename, _ = QFileDialog.getOpenFileName(
                self, "Выберите программу", "", "Программы (*.exe)"
            )
            path = Path(filename)
            if filename and path.suffix.lower() == ".exe":
                self.selected = path
                self.accept()
        else:
            super().handle_action(action, data)
