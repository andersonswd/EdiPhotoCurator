"""Proteção do banco SQLite (SEM Qt): verificação de integridade, cópias de segurança e restauração.

Antes da 0.12 o banco só tinha cópia antes de "Limpar avaliações" (e a falha dessa cópia era engolida). Agora:

    startup_check()         na partida: `PRAGMA quick_check`; se falhar, o banco ruim é PRESERVADO (.corrupt-<data>),
                            a cópia mais recente que passa na verificação é restaurada e a usuária é avisada;
                            sem cópia boa, o programa recomeça com um banco novo (e diz onde está o antigo).
    backup_database()       cópia consistente (API de backup do SQLite) com rotação POR ETIQUETA: as cópias
                            "antes_de_limpar" não são empurradas para fora pelas "inicio" do dia a dia.
    daily_backup()          uma cópia "inicio" por dia, na partida (só se o banco passou na verificação).

Banco, cache e diários são dados da usuária: nada aqui apaga um arquivo ruim, só o renomeia.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import DB_BACKUP_DIR, DB_PATH
from .fsutil import fsync_file, quarantine
from .timing import log_event

log = logging.getLogger(__name__)

KEEP_PER_TAG = 10
_TAG_RE = re.compile(r"^curator_\d{8}_\d{6}_(?P<tag>.+)\.sqlite3$")


# ------------------------------------------------------------------ verificação
def check_file(path) -> tuple:
    """(ok, detalhe). Abre SÓ para leitura e roda `PRAGMA quick_check`. Arquivo inexistente = (False, ...)."""
    p = Path(path)
    if not p.is_file():
        return False, "arquivo não existe"
    try:
        uri = f"file:{p.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=30)
        try:
            rows = [str(r[0]) for r in conn.execute("PRAGMA quick_check")]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return False, f"{type(exc).__name__}: {exc}"
    return rows == ["ok"], "; ".join(rows[:3])


# ------------------------------------------------------------------ cópias
def _tag_of(name: str) -> Optional[str]:
    m = _TAG_RE.match(name)
    return m.group("tag") if m else None


def list_backups(backup_dir=DB_BACKUP_DIR, tag: Optional[str] = None) -> list:
    """Cópias existentes, da mais NOVA para a mais antiga (o nome começa pela data)."""
    d = Path(backup_dir)
    if not d.is_dir():
        return []
    found = [p for p in d.glob("curator_*.sqlite3") if (tag is None or _tag_of(p.name) == tag)]
    return sorted(found, key=lambda p: p.name, reverse=True)


def _rotate(backup_dir: Path, tag: str, keep: int):
    for old in list_backups(backup_dir, tag)[keep:]:
        try:
            old.unlink()
        except OSError as exc:
            log_event(log, "db.backup_rotate_failed", logging.WARNING, name=old.name, error=type(exc).__name__)


def backup_database(db, tag: str, backup_dir=DB_BACKUP_DIR, keep: int = KEEP_PER_TAG,
                    clock=datetime.now) -> Optional[Path]:
    """Cópia consistente do banco aberto em `db` (tem .backup_to). Devolve o caminho ou None; a FALHA é registrada
    (WARNING) — quem vai fazer algo destrutivo decide o que fazer sem cópia. Mantém `keep` cópias por etiqueta."""
    backup_dir = Path(backup_dir)
    path = backup_dir / f"curator_{clock():%Y%m%d_%H%M%S}_{tag}.sqlite3"
    n = 0
    while path.exists():                                   # duas cópias no mesmo segundo: nunca sobrescreve
        n += 1
        path = backup_dir / f"curator_{clock():%Y%m%d_%H%M%S}_{tag}_{n}.sqlite3"
    t0 = time.perf_counter()
    try:
        db.backup_to(path)
        ok, detail = check_file(path)                      # uma cópia que não abre não é cópia
        if not ok:
            raise sqlite3.DatabaseError(f"a cópia não passou na verificação ({detail})")
    except Exception as exc:
        log_event(log, "db.backup_failed", logging.WARNING, tag=tag, error=type(exc).__name__, detail=str(exc))
        try:
            path.unlink()
        except OSError:
            pass
        return None
    _rotate(backup_dir, tag, keep)
    log_event(log, "db.backup", tag=tag, name=path.name, elapsed_ms=int((time.perf_counter() - t0) * 1000))
    return path


def daily_backup(db_path=DB_PATH, backup_dir=DB_BACKUP_DIR, clock=datetime.now) -> Optional[Path]:
    """Uma cópia 'inicio' por dia, feita a partir do arquivo (conexão curta), na partida."""
    backup_dir = Path(backup_dir)
    today = f"curator_{clock():%Y%m%d}_"
    if any(p.name.startswith(today) for p in list_backups(backup_dir, "inicio")):
        return None
    src = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        class _Src:                                         # adapta a conexão curta à interface de backup_database
            @staticmethod
            def backup_to(dst_path):
                Path(dst_path).parent.mkdir(parents=True, exist_ok=True)
                dst = sqlite3.connect(dst_path)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
        return backup_database(_Src, "inicio", backup_dir, clock=clock)
    finally:
        src.close()


# ------------------------------------------------------------------ partida
@dataclass
class DbHealth:
    ok: bool = True                  # False = o banco original estava ruim (houve restauração ou recomeço)
    action: str = "none"             # none | created | restored | recreated
    message: str = ""                # texto para a usuária (vazio quando está tudo bem)
    quarantined: str = ""            # onde ficou o banco ruim
    restored_from: str = ""          # cópia usada na restauração
    detail: str = ""


def _sidecars(db_path: Path):
    return [db_path.with_name(db_path.name + suf) for suf in ("-wal", "-shm")]


def startup_check(db_path=DB_PATH, backup_dir=DB_BACKUP_DIR, clock=datetime.now) -> DbHealth:
    """Roda uma vez, antes de abrir a janela e com o app sozinho no ar. Nunca levanta exceção."""
    db_path, backup_dir = Path(db_path), Path(backup_dir)
    try:
        if not db_path.exists():
            return DbHealth(True, "created")
        ok, detail = check_file(db_path)
        if ok:
            try:
                daily_backup(db_path, backup_dir, clock)
            except Exception as exc:                          # cópia diária é bônus: nunca impede o uso
                log_event(log, "db.daily_backup_failed", logging.WARNING, error=type(exc).__name__)
            return DbHealth(True, "none", detail=detail)
        log_event(log, "db.integrity_failed", logging.ERROR, detail=detail)
        return _recover(db_path, backup_dir, detail)
    except Exception as exc:
        log_event(log, "db.startup_check_failed", logging.ERROR, error=type(exc).__name__, detail=str(exc))
        return DbHealth(True, "none", message="", detail=f"verificação não concluída: {exc}")


def _recover(db_path: Path, backup_dir: Path, detail: str) -> DbHealth:
    kept = quarantine(db_path, "integridade")
    for side in _sidecars(db_path):                          # -wal/-shm do banco ruim não podem contaminar o novo
        if side.exists():
            quarantine(side, "integridade")
    where = f"\nO banco original foi guardado em:\n{kept}" if kept else ""
    for cand in list_backups(backup_dir):
        ok, _ = check_file(cand)
        if not ok:
            continue
        tmp = db_path.with_name(db_path.name + ".restore.tmp")
        try:
            shutil.copy2(cand, tmp)
            fsync_file(tmp)
            os.replace(tmp, db_path)
        except OSError as exc:
            log_event(log, "db.restore_failed", logging.ERROR, name=cand.name, error=type(exc).__name__)
            try:
                tmp.unlink()
            except OSError:
                pass
            continue
        log_event(log, "db.restored", logging.WARNING, name=cand.name)
        return DbHealth(False, "restored",
                        "O banco de dados do programa estava danificado. Restaurei a cópia de segurança mais "
                        f"recente ({cand.name}). Decisões feitas DEPOIS dessa cópia podem ter se perdido; as fotos "
                        f"em si não foram tocadas.{where}",
                        str(kept or ""), str(cand), detail)
    log_event(log, "db.recreated", logging.ERROR)
    return DbHealth(False, "recreated",
                    "O banco de dados do programa estava danificado e não havia cópia de segurança utilizável. "
                    "Comecei um banco novo: as fotos serão reanalisadas e as decisões (aprovada/reprovada) de "
                    "ensaios anteriores precisam ser refeitas. As fotos em si não foram tocadas. Se você já gravou "
                    f".xmp no Lightroom, as notas e etiquetas continuam lá.{where}",
                    str(kept or ""), "", detail)
