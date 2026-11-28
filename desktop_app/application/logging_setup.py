"""Настройка файлового журнала приложения."""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


_LOGGER_NAMES = ("application", "panel")
_HANDLER_NAME = "dj_poltorashka_file"


def configure_logging(logs_dir: Path) -> Path:
    """Настроить общий ротируемый журнал приложения и панели."""
    directory = Path(logs_dir)
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / "application.log"
    expected_path = log_path.resolve()
    loggers = tuple(logging.getLogger(name) for name in _LOGGER_NAMES)
    existing_handlers = {
        handler
        for logger in loggers
        for handler in logger.handlers
        if handler.get_name() == _HANDLER_NAME
    }
    handler = next(
        (
            existing for existing in existing_handlers
            if isinstance(existing, RotatingFileHandler)
            and Path(existing.baseFilename) == expected_path
        ),
        None,
    )
    if handler is None:
        handler = RotatingFileHandler(
            log_path,
            maxBytes=1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.set_name(_HANDLER_NAME)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )

    stale_handlers = existing_handlers - {handler}
    for logger in loggers:
        for stale_handler in stale_handlers:
            logger.removeHandler(stale_handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger.addHandler(handler)
    for stale_handler in stale_handlers:
        stale_handler.close()
    return log_path
