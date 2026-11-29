from application.desktop.ui.stage_dialog import StageDialog
from panel.host.lighting import RgbColor


class ColorDialog(StageDialog):
    def __init__(self, initial, parent=None):
        super().__init__("color", "Цвет подсветки", (526, 464), parent, color=initial.to_hex())
        self.color = initial

    def handle_action(self, action, data):
        if action == "apply":
            self.color = RgbColor.parse(data["color"])
            self.accept()
        else:
            super().handle_action(action, data)
