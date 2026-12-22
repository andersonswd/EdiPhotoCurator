"""Histórico de relatórios (SEM Qt): tudo o que antes só aparecia num pop-up e sumia ao fechá-lo.

Cada relatório (ingestão, análise, Auto-Triagem, IA Local, Finalizar, Desfazer, recuperação, avisos de partida) vira uma
entrada gravada em disco, uma linha JSON por entrada (`historico.jsonl`), com `fsync`: sobrevive ao fechamento do programa
e a quedas. Registrar NUNCA derruba o fluxo: qualquer falha vira log e o programa segue (o histórico é conveniência,
não parte da segurança dos arquivos).

    history = HistoryStore()
    history.record("triagem", "Auto-Triagem", texto_completo, folder=pasta, summary="42 aprovadas, 18 reprovadas")
    for e in history.entries(folder=pasta): ...        # da mais nova para a mais antiga
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from . import fsutil
from .config import HISTORY_PATH, RAW_FOLDER_NAME
from .timing import log_event

log = logging.getLogger(__name__)

# tipo -> rótulo para a usuária (a ordem é a do filtro na tela)
KINDS = {
    "ingestao": "Ingestão do cartão",
    "analise": "Análise",
    "triagem": "Auto-Triagem",
    "ia": "IA Local",
    "finalizar": "Finalizar",
    "desfazer": "Desfazer",
    "recuperacao": "Recuperação",
    "aviso": "Avisos do programa",
}
LEVELS = ("info", "warning", "error")
SUMMARY_MAX = 140
MAX_ENTRIES = 2000           # acima disso (+ folga) as mais antigas saem do arquivo
_SLACK = 200


@dataclass(frozen=True)
class HistoryEntry:
    id: str
    when: str                # ISO local, segundos
    kind: str
    title: str
    summary: str             # uma linha para a lista
    text: str                # relatório completo
    folder: str = ""         # pasta do ensaio a que se refere ("" = geral)
    level: str = "info"

    @property
    def kind_label(self) -> str:
        return KINDS.get(self.kind, self.kind)

    @property
    def when_dt(self) -> datetime:
        try:
            return datetime.fromisoformat(self.when)
        except ValueError:
            return datetime.min


def ensaio_of(folder) -> str:
    """Chave do ensaio: a pasta acima de `01 RAW` (mesmo que se esteja em `01 RAW\\Selecionadas`). Sem `01 RAW` no
    caminho, a própria pasta. Assim a ingestão, a curadoria e o Finalizar do MESMO ensaio ficam juntos."""
    if not folder:
        return ""
    p = Path(str(folder))
    for i, part in enumerate(p.parts):
        if part.lower() == RAW_FOLDER_NAME.lower() and i > 0:
            return str(Path(*p.parts[:i]))
    return str(p)


def one_line(text: str, limit: int = SUMMARY_MAX) -> str:
    """Primeira linha útil do texto, sem quebras e limitada."""
    for line in str(text or "").splitlines():
        line = " ".join(line.split())
        if line:
            return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
    return ""


class HistoryStore:
    def __init__(self, path=None, max_entries: int = MAX_ENTRIES, clock: Callable[[], datetime] = datetime.now,
                 slack: int = _SLACK):
        self.path = Path(path) if path is not None else HISTORY_PATH
        self.max_entries = max_entries
        self.slack = slack
        self._clock = clock
        self._lock = threading.RLock()
        self._count: Optional[int] = None          # linhas no arquivo (contado na primeira necessidade)
        self._seq = 0
        self.listeners: list = []                  # callables(entry): a janela se atualiza quando algo é registrado

    # ------------------------------------------------------------------ gravação
    def record(self, kind: str, title: str, text: str, *, folder=None, summary: Optional[str] = None,
               level: str = "info") -> Optional[HistoryEntry]:
        """Grava uma entrada. Devolve-a, ou None se não foi possível gravar (já registrado no log; nunca levanta)."""
        try:
            now = self._clock()
            with self._lock:
                self._seq += 1
                entry = HistoryEntry(
                    id=f"{now:%Y%m%d%H%M%S%f}-{self._seq}", when=now.isoformat(timespec="seconds"),
                    kind=kind if kind else "aviso", title=str(title or KINDS.get(kind, "Relatório")),
                    summary=one_line(summary if summary else text), text=str(text or "").strip(),
                    folder=ensaio_of(folder), level=level if level in LEVELS else "info")
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fsutil.append_line_durable(self.path, self._lead() + json.dumps(asdict(entry), ensure_ascii=False) + "\n")
                if self._count is not None:
                    self._count += 1
                self._maybe_compact()
        except Exception as exc:
            log_event(log, "history.record_failed", logging.WARNING, error=type(exc).__name__, kind=kind)
            return None
        for cb in list(self.listeners):
            try:
                cb(entry)
            except Exception as exc:                 # um ouvinte ruim não pode atrapalhar quem registra
                log_event(log, "history.listener_failed", logging.WARNING, error=type(exc).__name__)
        return entry

    def _lead(self) -> str:
        """Se uma queda cortou a última linha (sem quebra), começa numa linha nova: senão a entrada nova se
        colaria no pedaço cortado e as DUAS se perderiam."""
        try:
            with open(self.path, "rb") as f:
                f.seek(0, 2)
                if f.tell() == 0:
                    return ""
                f.seek(-1, 2)
                return "" if f.read(1) == b"\n" else "\n"
        except OSError:
            return ""

    # ------------------------------------------------------------------ leitura
    def _read_all(self) -> list:
        out, bad = [], 0
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        d = json.loads(line)
                        out.append(HistoryEntry(**{k: d[k] for k in HistoryEntry.__dataclass_fields__ if k in d}))
                    except (ValueError, TypeError, KeyError):
                        bad += 1                       # linha cortada por uma queda ou de versão futura: ignora
        except FileNotFoundError:
            return []
        except OSError as exc:
            log_event(log, "history.read_failed", logging.WARNING, error=type(exc).__name__)
            return []
        if bad:
            log_event(log, "history.bad_lines", logging.WARNING, count=bad)
        with self._lock:
            self._count = len(out) + bad
        return out

    def entries(self, folder: Optional[str] = None, kind: Optional[str] = None, include_general: bool = True) -> list:
        """Da mais nova para a mais antiga. `folder` filtra por ensaio (e, por padrão, inclui as entradas gerais)."""
        with self._lock:
            items = self._read_all()
        if folder:
            key = ensaio_of(folder)
            items = [e for e in items if e.folder == key or (include_general and not e.folder)]
        if kind:
            items = [e for e in items if e.kind == kind]
        return sorted(items, key=lambda e: e.id, reverse=True)

    def folders(self) -> list:
        """Pastas que têm histórico, da mais recentemente usada para a mais antiga."""
        seen, out = set(), []
        for e in self.entries():
            if e.folder and e.folder not in seen:
                seen.add(e.folder)
                out.append(e.folder)
        return out

    def count(self) -> int:
        with self._lock:
            if self._count is None:
                self._read_all()
            return self._count or 0

    # ------------------------------------------------------------------ manutenção
    def _maybe_compact(self):
        if self._count is None:
            self._read_all()                          # conta uma vez; depois só incrementa
        if (self._count or 0) > self.max_entries + self.slack:
            self.compact()

    def compact(self) -> int:
        """Mantém só as `max_entries` mais recentes (gravação atômica). Devolve quantas removeu."""
        with self._lock:
            items = sorted(self._read_all(), key=lambda e: e.id)
            drop = max(0, len(items) - self.max_entries)
            if not drop:
                return 0
            keep = items[drop:]
            fsutil.atomic_write_text(self.path, "".join(json.dumps(asdict(e), ensure_ascii=False) + "\n" for e in keep))
            self._count = len(keep)
        log_event(log, "history.compacted", logging.INFO, removed=drop, kept=len(keep))
        return drop
