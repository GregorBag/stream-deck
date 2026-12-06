"""Параметры интеграции с FL Studio для текущего пользователя."""

from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths


class FlStudioSettings:
    def __init__(self, path: Path) -> None:
        self._settings = QSettings(str(path), QSettings.IniFormat)

    def user_data(self) -> Path:
        saved = self._settings.value("user_data", "", type=str)
        if saved:
            return Path(saved)
        documents = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        return Path(documents) / "Image-Line" / "FL Studio"

    def set_user_data(self, directory: Path) -> None:
        if not (directory / "Settings").is_dir():
            directory = directory / "FL Studio"
        if not (directory / "Settings").is_dir():
            raise OSError("Выберите каталог данных FL Studio, содержащий папку Settings.")
        self._save("user_data", str(directory))

    def enabled(self) -> bool:
        return self._settings.value("enabled", False, type=bool)

    def set_enabled(self, enabled: bool) -> None:
        self._save("enabled", enabled)

    def _save(self, key: str, value: str | bool) -> None:
        self._settings.setValue(key, value)
        self._settings.sync()
        if self._settings.status() != QSettings.NoError:
            raise OSError("Не удалось сохранить настройки FL Studio.")
