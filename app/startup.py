"""Verificações de partida (SEM Qt): rodam UMA vez, antes da janela, com o programa sozinho no ar.

    report = run_startup_checks()
    report.messages      # textos para mostrar à usuária (vazio = tudo certo)

O que faz: confere a integridade do banco (e restaura a cópia mais recente se estiver danificado), faz a cópia diária,
lê as configurações (corrompidas viram aviso, nunca padrões silenciosos) e remove temporários órfãos da miniatura.
Nada aqui mexe em fotos.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import config, dbguard, fsutil
from .timing import log_event

log = logging.getLogger(__name__)


@dataclass
class StartupReport:
    db: dbguard.DbHealth = field(default_factory=dbguard.DbHealth)
    messages: list = field(default_factory=list)
    orphans_removed: int = 0

    @property
    def text(self) -> str:
        return "\n\n".join(self.messages)


def run_startup_checks(db_path=None, backup_dir=None, cache_dir=None) -> StartupReport:
    rep = StartupReport()
    try:
        rep.db = dbguard.startup_check(db_path or config.DB_PATH, backup_dir or config.DB_BACKUP_DIR)
        if rep.db.message:
            rep.messages.append(rep.db.message)
        config._read_settings()                              # detecta corrupção agora, não no meio do trabalho
        rep.messages += config.settings_problems()
        rep.orphans_removed = len(fsutil.sweep_orphans(cache_dir or config.CACHE_DIR, "*.tmp"))
    except Exception as exc:                                 # a partida nunca falha por causa da verificação
        log_event(log, "startup.check_failed", logging.ERROR, error=type(exc).__name__, detail=str(exc))
    log_event(log, "startup.checked", logging.WARNING if rep.messages else logging.INFO,
              db_action=rep.db.action, problems=len(rep.messages), orphans=rep.orphans_removed)
    return rep
