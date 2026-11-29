"""Выбор локального файла по пути или из списка каталога."""

import os
from pathlib import Path

from application.desktop.ui.stage_dialog import StageDialog


class FileDialog(StageDialog):
    def __init__(self, title, extensions, parent=None):
        super().__init__("file", title, (680, 500), parent, extensions=extensions)
        self.extensions = extensions
        self.directory = Path.home()
        self.selected = None
        self._open(self.directory)

    def _open(self, path):
        try:
            if path.is_dir():
                entries = []
                for entry in path.iterdir():
                    directory = entry.is_dir()
                    if directory or entry.suffix.lower() in self.extensions:
                        entries.append(dict(name=entry.name, directory=directory))
                entries.sort(key=lambda item: (not item["directory"], item["name"].casefold()))
                self.directory = path.resolve()
                self.page.update(directory=str(self.directory), entries=entries, error="",
                                 drives=os.listdrives() if hasattr(os, "listdrives") else [])
            elif path.is_file() and path.suffix.lower() in self.extensions:
                self.selected = path.resolve()
                self.accept()
            else:
                self.page.update(error="Выберите существующий файл подходящего формата.")
        except (OSError, ValueError) as error:
            self.page.update(error=str(error))

    def handle_action(self, action, data):
        if action == "open":
            self._open(self.directory / Path(data["path"]).expanduser())
        else:
            super().handle_action(action, data)

    def choose(self):
        return self.selected if self.run() else None
