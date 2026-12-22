"""
Estado compartilhado da sessão (SEM Qt).

Antes, `records_by_key` (fotos analisadas) e `scanned` (fotos encontradas na pasta) eram dois conjuntos
de dicionários que a janela principal precisava manter sincronizados à mão, em ~30 métodos. Agora há UM
dono do estado, e toda mudança de decisão/marca passa por aqui: banco + memória atualizados juntos.

Regra para quem usa o estado: guarde CHAVES (str), não os dicionários. `load_folder` recria os
dicionários de registro; uma referência antiga ficaria desatualizada.
"""

from pathlib import Path

from .config import ANALYSIS_VERSION
from .database import ANALYSIS_FIELDS
from .eye_backends import eyes_current

STATE_FIELDS = ("decision", "decision_source", "decision_reason", "eyes_flag")


class PhotoStore:
    def __init__(self, db, thresholds=None):
        self.db = db
        self.thresholds = thresholds
        self.current_folder = None
        self.records_by_key = {}
        self._scanned = []
        self._scanned_by_key = {}

    # ----------------------------------------------------------- pasta/escaneamento
    @property
    def scanned(self):
        return self._scanned

    @scanned.setter
    def scanned(self, records):
        self._scanned = records
        self._scanned_by_key = {r["key"]: r for r in records}

    # ---------------------------------------------------------- carga da pasta
    @staticmethod
    def is_fresh(row, rec):
        """A análise guardada no banco ainda vale para este arquivo?"""
        return bool(
            row["analysis_version"] == ANALYSIS_VERSION
            and row["analysis_path"] == rec["analysis_path"]
            and row["file_size"] == rec["file_size"]
            and abs((row["file_mtime"] or 0) - rec["file_mtime"]) < 1.0
            and row["sharpness_score"] is not None
            and row["thumb_path"]
            and PhotoStore._thumb_ok(row["thumb_path"])
        )

    @staticmethod
    def _thumb_ok(path):
        """0.12: a miniatura existe E não está vazia (queda de energia logo após o rename pode deixar 0 byte; antes
        a foto ficava para sempre com miniatura em branco porque `exists()` basta para considerá-la boa)."""
        try:
            return Path(path).stat().st_size > 0
        except OSError:
            return False

    def load(self, scanned):
        """Define as fotos encontradas e hidrata do banco: decisões, origem, marcas de olhos, última
        avaliação da IA e, quando a análise ainda vale, as métricas (records_by_key)."""
        self.scanned = scanned
        keys = [r["key"] for r in scanned]
        cached = self.db.get_many(keys)
        latest_vlm = self.db.get_latest_vlm_assessments(keys)
        records = {}
        for rec in scanned:
            row = cached.get(rec["key"])
            rec["decision"] = row["decision"] if row else "Pendente"
            rec["decision_source"] = row.get("decision_source") if row else None
            rec["decision_reason"] = row.get("decision_reason") if row else None
            rec["eyes_flag"] = row["eyes_flag"] if row else None
            rec["vlm_assessment"] = latest_vlm.get(rec["key"])
            if row and self.is_fresh(row, rec):
                # Análise base válida. Se só os OLHOS são de outro backend/versão, a foto continua usável
                # e entra na fila apenas para refazer os olhos (eyes_stale).
                records[rec["key"]] = {**rec, **{f: row[f] for f in ANALYSIS_FIELDS},
                                       "eyes_stale": not eyes_current(row)}
        self.records_by_key = records

    def pending(self, reanalyze_all=False):
        """Fotos a analisar: todas (reanálise), as sem análise válida (completas) e as que só precisam
        refazer os olhos (analysis_mode='eyes', já com as métricas gravadas)."""
        if reanalyze_all:
            return list(self._scanned)
        todo = []
        for r in self._scanned:
            have = self.records_by_key.get(r["key"])
            if have is None:
                todo.append(r)
            elif have.get("eyes_stale"):
                todo.append({**have, "analysis_mode": "eyes"})
        return todo

    def add_analysis(self, result):
        self.records_by_key[result["key"]] = result

    # ------------------------------------------------------------------ estados
    @staticmethod
    def state_of(rec):
        """[decisão, origem ('manual'|'auto'|'legacy'|None), motivo, marca de olhos]"""
        return [rec.get("decision", "Pendente"), rec.get("decision_source"),
                rec.get("decision_reason"), rec.get("eyes_flag")]

    def state(self, key):
        rec = self.records_by_key.get(key)
        return self.state_of(rec) if rec is not None else None

    def _update_memory(self, key, state):
        dec, src, reason, eflag = state
        for target in (self.records_by_key.get(key), self._scanned_by_key.get(key)):
            if target is not None:
                target.update(decision=dec, decision_source=src, decision_reason=reason, eyes_flag=eflag)

    def apply_states(self, states):
        """Grava {key: [decisão, origem, motivo, marca]} no banco E na memória. Ignora chaves
        desconhecidas. Retorna quantas fotos foram alteradas."""
        states = {k: list(v) for k, v in states.items() if k in self.records_by_key}
        if not states:
            return 0
        self.db.restore_states({k: tuple(v) for k, v in states.items()})
        for k, v in states.items():
            self._update_memory(k, v)
        return len(states)

    def set_decision(self, key, decision, source="manual", reason=None):
        rec = self.records_by_key.get(key)
        if rec is None:
            return False
        self.db.save_decision(key, decision, source=source, reason=reason)
        self._update_memory(key, [decision, source, reason, rec.get("eyes_flag")])
        return True

    def set_eyes_flag(self, key, flag):
        rec = self.records_by_key.get(key)
        if rec is None:
            return False
        self.db.save_eyes_flag(key, flag)
        state = self.state_of(rec)
        state[3] = flag or None
        self._update_memory(key, state)
        return True
