from pathlib import Path

from application.desktop.ui.application_picker import ApplicationPicker
from application.desktop.application_catalog import ApplicationCandidate


class Catalog:
    def running(self):
        return (
            ApplicationCandidate("Player — Music", Path("C:/Apps/Player.exe")),
            ApplicationCandidate("Browser", Path("C:/Apps/Browser.exe")),
        )

    def installed(self):
        return (
            ApplicationCandidate("Audacity", Path("C:/Apps/Audacity.exe")),
            ApplicationCandidate("Player", Path("C:/Apps/Player.exe")),
        )


def test_running_application_can_be_selected(in_next_dialog):
    def choose(page):
        page.change("#apps", 0)
        page.click("#select")
    in_next_dialog(choose)
    assert ApplicationPicker(Catalog()).choose() == Path("C:/Apps/Player.exe")


def test_other_application_search_filters_installed_names(in_next_dialog):
    def choose(page):
        page.click("#other")
        page.expect("#search", "el.hidden", False)
        page.change("#search", "Auda", "input")
        page.expect("#apps", "el.options.length", 1)
        assert "Audacity" in page.element("#apps", "el.options[0].text")
        page.change("#apps", 0)
        page.click("#select")
    in_next_dialog(choose)
    assert ApplicationPicker(Catalog()).choose() == Path("C:/Apps/Audacity.exe")


def test_cancel_keeps_selection_empty(in_next_dialog):
    in_next_dialog(lambda page: page.click("#cancel"))
    assert ApplicationPicker(Catalog()).choose() is None


def test_manual_executable_fallback(in_next_dialog, monkeypatch, tmp_path):
    from application.desktop.ui.file_dialog import FileDialog
    path = tmp_path / "Custom.exe"
    path.touch()
    original = FileDialog.choose
    def open_exe(dialog):
        def select_file(page):
            page.change("#path", str(path))
            page.click("#open")
        in_next_dialog(select_file)
        return original(dialog)
    monkeypatch.setattr(FileDialog, "choose", open_exe)
    def browse(page):
        page.click("#other")
        page.expect("#browse", "el.hidden", False)
        page.click("#browse")
    in_next_dialog(browse)
    assert ApplicationPicker(Catalog()).choose() == path
