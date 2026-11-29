"""Диалог выбора слота и имени пресета."""

from application.desktop.ui.stage_dialog import StageDialog


class PresetDialog(StageDialog):
    def __init__(self, parent=None):
        super().__init__("preset", "Сохранить в пресет", (500, 310), parent, names=[])
        self.selection = None

    def prepare(self, stored):
        self.page.update(names=[preset.name if preset else "" for preset in stored.presets])

    def choose(self, stored):
        self.prepare(stored)
        return self.selection if self.run() else None

    def handle_action(self, action, data):
        if action == "save":
            index = data["index"]
            name = data["name"].strip()
            if name and 0 <= index < len(self.page.state["names"]):
                self.selection = (index, name)
                self.accept()
        else:
            super().handle_action(action, data)
