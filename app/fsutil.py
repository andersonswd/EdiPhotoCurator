"""Gravação durável de arquivos (SEM Qt) — a base de confiabilidade das 0.12.

Por que existe: `Path.write_text()` + `os.replace()` NÃO bastam. Sem `fsync` do arquivo temporário antes da troca, uma
queda de energia pode deixar o destino com o nome certo e o conteúdo vazio/truncado (o sistema de arquivos grava o
rename antes dos dados). Aqui há uma única implementação, usada por configurações, diários e manifestos:

    atomic_write_text(path, texto)   # tmp no mesmo diretório -> flush -> fsync -> os.replace -> fsync do diretório
    IntentLog(path, header)          # registro de intenção (JSON por linha, fsync a cada linha): o "WAL" do app
    read_intent_log(path)            # lê tolerando a última linha cortada pela queda
    sweep_orphans(pasta, "*.tmp")    # remove temporários órfãos de uma queda (só chamar com o app sozinho no ar)
    quarantine(path)                 # renomeia um arquivo ilegível preservando o conteúdo (nunca apaga)
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from .timing import log_event

log = logging.getLogger(__name__)


def fsync_dir(path) -> None:
    """Grava no disco a entrada de diretório (criação/rename). No Windows não há equivalente: não faz nada."""
    if os.name == "nt":
        return
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def fsync_file(path) -> None:
    with open(path, "rb+") as f:
        f.flush()
        os.fsync(f.fileno())


def _tmp_name(path: Path) -> Path:
    return path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")


def atomic_write_bytes(path, data: bytes) -> Path:
    """Troca atômica e durável: ou o arquivo antigo permanece inteiro, ou o novo está inteiro. Nunca meio-termo."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_name(path)
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    fsync_dir(path.parent)
    return path


def atomic_write_text(path, text: str, encoding: str = "utf-8") -> Path:
    return atomic_write_bytes(path, text.encode(encoding))


def atomic_write_json(path, obj, **kw) -> Path:
    kw.setdefault("ensure_ascii", False)
    return atomic_write_text(path, json.dumps(obj, **kw))


def append_line_durable(path, line: str) -> None:
    """Acrescenta uma linha e a envia ao disco (logs que precisam sobreviver à queda: poucas linhas por execução)."""
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


# ------------------------------------------------------------------ registro de intenção (WAL)
class IntentLog:
    """JSON por linha, `fsync` a cada linha. A intenção é gravada ANTES da ação: se tudo cair, o registro diz o que
    estava em andamento e a recuperação confere o estado real em disco antes de decidir."""

    def __init__(self, path, header: dict):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a", encoding="utf-8")
        self.append({"t": "header", **header})
        fsync_dir(self.path.parent)

    def append(self, obj: dict) -> None:
        self.f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())

    def intent(self, entry: dict) -> None:
        self.append({"t": "intent", "entry": entry})

    def close(self) -> None:
        try:
            self.f.close()
        except OSError:
            pass

    def discard(self) -> None:
        """O registro de intenção já não é necessário (o diário completo foi gravado)."""
        self.close()
        try:
            self.path.unlink()
        except OSError:
            pass


def read_intent_log(path):
    """-> (header | None, [entry]). A última linha pode estar cortada pela queda: é ignorada."""
    header, entries = None, []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                obj = json.loads(line)
            except ValueError:
                break
            if not isinstance(obj, dict):
                break
            if obj.get("t") == "header":
                header = obj
            elif obj.get("t") == "intent" and isinstance(obj.get("entry"), dict):
                entries.append(obj["entry"])
    return header, entries


# ------------------------------------------------------------------ limpeza e quarentena
def sweep_orphans(directory, pattern: str = "*.tmp", recursive: bool = False) -> list:
    """Remove temporários órfãos de uma queda. SÓ chamar quando nenhuma outra tarefa pode estar gravando (na partida,
    com o travamento de instância única). Devolve os caminhos removidos; falhas viram log, nunca exceção."""
    d = Path(directory)
    removed = []
    if not d.is_dir():
        return removed
    for p in (d.rglob(pattern) if recursive else d.glob(pattern)):
        try:
            if p.is_file():
                p.unlink()
                removed.append(str(p))
        except OSError as exc:
            log_event(log, "fs.orphan_not_removed", logging.WARNING, name=p.name, error=type(exc).__name__)
    if removed:
        log_event(log, "fs.orphans_removed", logging.INFO, folder=d.name, pattern=pattern, count=len(removed))
    return removed


def quarantine(path, reason: str = "") -> Optional[Path]:
    """Renomeia `path` para `<nome>.corrupt-<data>` (conteúdo preservado para análise/recuperação manual)."""
    p = Path(path)
    dest = p.with_name(f"{p.name}.corrupt-{datetime.now():%Y%m%d_%H%M%S_%f}")
    try:
        os.replace(p, dest)
    except OSError as exc:
        log_event(log, "fs.quarantine_failed", logging.ERROR, name=p.name, error=type(exc).__name__)
        return None
    log_event(log, "fs.quarantined", logging.WARNING, name=p.name, reason=reason or None)
    return dest
