import json

import pytest
from PySide6.QtCore import QPoint, Qt


class StageBrowser:
    def __init__(self, qtbot, view):
        self.qtbot = qtbot
        self.view = view
        qtbot.waitUntil(lambda: self.evaluate("document.body?.dataset.ready === 'true' || document.querySelector('#save')?.disabled === false"), timeout=15000)

    def evaluate(self, expression):
        results = []
        self.view.page().runJavaScript(f"JSON.stringify(({expression}) ?? null)", 0, results.append)
        self.qtbot.waitUntil(lambda: bool(results))
        return json.loads(results[0]) if results[0] else None

    def element(self, selector, expression):
        return self.evaluate(f"(el => {expression})(document.querySelector({json.dumps(selector)}))")

    def click(self, selector):
        self.element(selector, "el.scrollIntoView({block:'nearest'})")
        x, y, reachable = self.element(selector, """{
            const rect = el.getBoundingClientRect();
            const x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
            return [x, y, el.contains(document.elementFromPoint(x, y))];
        }""")
        assert reachable, f"Элемент перекрыт: {selector}"
        self.qtbot.mouseClick(self.view.focusProxy(), Qt.LeftButton, pos=QPoint(round(x), round(y)))

    def change(self, selector, value, event="change"):
        self.element(selector, f"{{el.value={json.dumps(value)}; el.dispatchEvent(new Event({json.dumps(event)}))}}")

    def expect(self, selector, expression, value):
        self.qtbot.waitUntil(lambda: self.element(selector, expression) == value)


@pytest.fixture
def stage_browser(qtbot):
    return lambda view: StageBrowser(qtbot, view)


@pytest.fixture
def dialog_browser(qtbot, stage_browser):
    def open_dialog(dialog):
        qtbot.addWidget(dialog)
        dialog.show()
        return stage_browser(dialog.page.widget)
    return open_dialog


@pytest.fixture
def in_next_dialog(qtbot, stage_browser):
    """Drive a real modal page inside its nested Qt event loop."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    def schedule(callback):
        def respond():
            dialog = QApplication.activeModalWidget()
            try:
                callback(stage_browser(dialog.page.widget))
            except BaseException:
                dialog.reject()
                raise
        QTimer.singleShot(0, respond)
    return schedule
