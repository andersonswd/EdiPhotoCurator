"""Travamento de instância única (SEM Qt).

Por que: dois programas abertos ao mesmo tempo disputariam o mesmo banco, os mesmos diários e, pior, a RECUPERAÇÃO da
partida de um trataria o registro de intenção (.wal/.xwal) da organização em andamento do outro como "interrompido".
Com um só programa no ar, tudo o que a partida encontra no disco é, de fato, sobra de uma interrupção.

Usa o travamento do próprio sistema operacional sobre um arquivo (msvcrt no Windows, fcntl no resto): se o programa
cair ou for encerrado à força, o sistema libera o travamento sozinho — não existe "trava velha" para limpar à mão.

    lock = InstanceLock(LOCK_PATH)
    if not lock.acquire():      # outro programa já está aberto
        ...
    ...                         # (ao encerrar) lock.release()
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from .timing import log_event

log = logging.getLogger(__name__)


class InstanceLock:
    def __init__(self, path):
        self.path = Path(path)
        self._fh = None

    @property
    def held(self) -> bool:
        return self._fh is not None

    def acquire(self) -> bool:
        """True se este processo passou a ser o único. False se outro processo já detém o travamento."""
        if self._fh is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            self._lock(fh)
        except OSError:
            fh.close()
            log_event(log, "instance.already_running", logging.WARNING)
            return False
        try:                                                # só diagnóstico: quem detém o travamento
            fh.seek(0)
            fh.truncate()
            fh.write(f"pid={os.getpid()}\n".encode())
            fh.flush()
        except OSError:
            pass
        self._fh = fh
        return True

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            self._unlock(fh)
        except OSError:
            pass
        finally:
            fh.close()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()

    # ------------------------------------------------------------------ SO
    @staticmethod
    def _lock(fh):
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _unlock(fh):
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
