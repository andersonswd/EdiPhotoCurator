"""Configuração de log do app (sem Qt): arquivo rotativo em DATA_DIR/logs + console + exceções não tratadas.

    configure_logging()      # uma vez, em main(); idempotente
    log = logging.getLogger(__name__); log_event(log, "x.y", n=1)     # app/timing.py

Nível: variável de ambiente CURATOR_LOG_LEVEL (DEBUG, INFO, WARNING...; padrão INFO). Nunca levanta exceção:
sem permissão de escrita, o app segue só com o console.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from pathlib import Path
from typing import Optional

from .config import DATA_DIR

LOG_NAME = "curator.log"
_HANDLER_TAG = "_curator_handler"
FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def default_log_dir() -> Path:
    return DATA_DIR / "logs"


def configure_logging(log_dir: Optional[Path] = None, level: Optional[str] = None, console: bool = True) -> Optional[Path]:
    """Devolve o caminho do arquivo de log (ou None se não foi possível criá-lo)."""
    logger = logging.getLogger("app")
    for h in list(logger.handlers):                       # idempotente: troca os nossos, não duplica
        if getattr(h, _HANDLER_TAG, False):
            logger.removeHandler(h)
            h.close()
    name = (level or os.environ.get("CURATOR_LOG_LEVEL") or "INFO").upper()
    logger.setLevel(getattr(logging, name, logging.INFO))
    formatter = logging.Formatter(FORMAT)
    path = None
    try:
        directory = Path(log_dir) if log_dir else default_log_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / LOG_NAME
        fh = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(formatter)
        setattr(fh, _HANDLER_TAG, True)
        logger.addHandler(fh)
    except OSError:
        path = None
    if console:
        ch = logging.StreamHandler(sys.stderr)
        ch.setFormatter(formatter)
        setattr(ch, _HANDLER_TAG, True)
        logger.addHandler(ch)
    logger.propagate = False
    return path


def install_excepthook() -> None:
    """Exceção não tratada (inclusive em slots do Qt) vai para o log com traceback, depois ao comportamento padrão."""
    previous = sys.excepthook

    def hook(exc_type, exc, tb):
        logging.getLogger("app").critical("event=app.uncaught_exception error=%s", exc_type.__name__,
                                          exc_info=(exc_type, exc, tb))
        previous(exc_type, exc, tb)

    sys.excepthook = hook
