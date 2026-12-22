"""
Operações em LOTE sobre decisões (SEM Qt): auto-triagem, destaques de sequência, reset, limpeza e
desfazer. Toda operação guarda um diário (v2) com o estado ANTERIOR de cada foto, então qualquer lote
pode ser desfeito, e o desfazer só mexe em fotos que continuam exatamente como o lote as deixou.

A interface (diálogos, status, refresh) fica na janela principal; aqui só há regra e persistência.
"""
import json
from datetime import datetime

from . import dbguard, fsutil
from .config import DATA_DIR, TRIAGE_JOURNAL_DIR
from .timing import traced
from .triage import evaluate_triage_plan


class BackupFailed(RuntimeError):
    """A cópia de segurança do banco falhou: a operação destrutiva NÃO deve prosseguir."""


def sequence_best_updates(ordered_records):
    """Fotos pendentes que são o destaque (mais nítido) da sua sequência -> {chave: 'Aprovada'}."""
    return {r["key"]: "Aprovada" for r in ordered_records
            if r.get("group_size", 1) > 1 and r.get("is_best") and r.get("decision") == "Pendente"}


class BatchService:
    def __init__(self, store, journal_dir=TRIAGE_JOURNAL_DIR, backup_dir=None, clock=datetime.now):
        self.store = store
        self.journal_dir = journal_dir
        self.backup_dir = backup_dir if backup_dir is not None else DATA_DIR / "db_backups"
        self.clock = clock

    # ------------------------------------------------------------- aplicar lotes
    @traced("triage.apply", args=lambda self, new_states, label: {"label": label, "photos": len(new_states)},
            result=lambda n: {"changed": n})
    def apply(self, new_states, label):
        """Aplica {key: [decisão, origem, motivo, marca]} com diário v2. Retorna nº de fotos alteradas."""
        store = self.store
        previous = {k: store.state(k) for k in new_states if k in store.records_by_key}
        new_states = {k: list(v) for k, v in new_states.items() if k in previous}
        if not new_states:
            return 0
        self.journal_dir.mkdir(parents=True, exist_ok=True)
        stem = self.clock().strftime('%Y%m%d_%H%M%S_%f')
        journal, n = self.journal_dir / f"{stem}.json", 0
        while journal.exists():                    # nunca sobrescreve o diário de outro lote
            n += 1
            journal = self.journal_dir / f"{stem}_{n}.json"
        # 0.12: diário atômico e durável ANTES de mudar o banco (queda no meio não deixa diário truncado).
        fsutil.atomic_write_text(journal, json.dumps({
            "version": 2, "label": label, "folder": store.current_folder,
            "created": self.clock().isoformat(timespec="seconds"),
            "previous": previous, "applied": new_states}, ensure_ascii=False))
        return store.apply_states(new_states)

    def apply_auto(self, key_to_dec, reasons, label):
        """Decisões AUTOMÁTICAS: origem 'auto' + motivo (nunca confundidas com as da usuária)."""
        records = self.store.records_by_key
        states = {k: [dec, "auto", reasons.get(k), records[k].get("eyes_flag")]
                  for k, dec in key_to_dec.items() if k in records}
        return self.apply(states, label)

    # ------------------------------------------------------------- planejamento
    @traced("triage.plan", result=lambda r: {"suggestions": len(r[0])})
    def plan_auto_triage(self):
        """-> (plan {key: (decisão, motivo)}, stats). Só entram mudanças reais; decisões manuais/legadas
        nunca são tocadas."""
        records = self.store.records_by_key
        res = evaluate_triage_plan(list(records.values()), self.store.thresholds, preserve_manual=True)
        plan = {k: v for k, v in res["plan"].items()
                if records[k].get("decision") != v[0] or records[k].get("decision_source") != "auto"}
        stats = {"Aprovada": 0, "Rejeitada": 0, "Pendente": 0}
        for dec, _reason in plan.values():
            stats[dec] += 1
        return plan, stats

    # ------------------------------------------------------------------ reset
    def plan_reset_autos(self):
        """-> (chaves com decisão automática, nº de decisões manuais/legadas protegidas)"""
        recs = self.store.records_by_key
        autos = [k for k, r in recs.items()
                 if r.get("decision_source") == "auto" and r.get("decision") in ("Aprovada", "Rejeitada")]
        protected = sum(1 for r in recs.values()
                        if r.get("decision") in ("Aprovada", "Rejeitada") and r.get("decision_source") != "auto")
        return autos, protected

    def reset_autos(self, keys):
        recs = self.store.records_by_key
        return self.apply({k: ["Pendente", None, None, recs[k].get("eyes_flag")] for k in keys if k in recs},
                          "reset das decisões automáticas")

    # ------------------------------------------------------------------ desfazer
    def find_last_journal(self):
        """Último lote não desfeito que mexeu em fotos desta pasta -> (caminho, dados) | (None, None).
        Compara as FOTOS, não o texto do caminho ('/' do seletor vs '\\' do arrastar-e-soltar)."""
        if not self.journal_dir.exists():
            return None, None
        known = set(self.store.records_by_key)
        for f in sorted((p for p in self.journal_dir.glob("*.json") if not p.name.endswith(".undone.json")),
                        reverse=True):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if set(data.get("applied", {})) & known:
                return f, data
        return None, None

    def plan_undo(self, data):
        """-> (restore {key: tuple}, kept). Só restaura fotos que seguem exatamente como o lote deixou."""
        records = self.store.records_by_key
        restore, kept = {}, 0
        if data.get("version") == 2:
            for k, applied in data["applied"].items():
                if k in records and self.store.state(k) == applied and k in data["previous"]:
                    restore[k] = tuple(data["previous"][k])
                else:
                    kept += 1
        else:                                  # diários antigos (0.9.x / 0.10.x)
            for k, (dec, _reason) in data["applied"].items():
                r, prev = records.get(k), data["previous"].get(k)
                if r and prev and r.get("decision_source") == "auto" and r.get("decision") == dec:
                    restore[k] = (prev[0], prev[1], prev[2], r.get("eyes_flag"))
                else:
                    kept += 1
        return restore, kept

    def undo(self, journal_path, restore):
        n = self.store.apply_states({k: list(v) for k, v in restore.items()})
        journal_path.rename(journal_path.with_suffix(".undone.json"))
        return n

    # ------------------------------------------------------------------ limpar
    def clear_counts(self):
        recs = self.store.records_by_key
        return {
            "auto": sum(1 for r in recs.values() if r.get("decision_source") == "auto"
                        and r.get("decision") in ("Aprovada", "Rejeitada")),
            "human": sum(1 for r in recs.values() if r.get("decision_source") in ("manual", "legacy")
                         and r.get("decision") in ("Aprovada", "Rejeitada")),
            "eyes": sum(1 for r in recs.values() if r.get("eyes_flag")),
            "vlm": self.store.db.count_vlm_assessments(list(recs)),
            "total": len(recs),
        }

    def clear(self, opts):
        """opts: {'auto','human','eyes','vlm'} (bool). Faz cópia do banco ANTES de qualquer mudança.
        -> {'changed', 'removed_vlm', 'backup'}"""
        recs = self.store.records_by_key
        backup = self.backup_database("antes_de_limpar")
        if backup is None:             # 0.12: limpar apaga decisões/avaliações: sem cópia de segurança, não limpa
            raise BackupFailed("não foi possível fazer a cópia de segurança do banco antes de limpar")
        states = {}
        for k, r in recs.items():
            dec, src, reason, eflag = self.store.state_of(r)
            is_auto = src == "auto"
            if opts.get("auto") and is_auto and dec in ("Aprovada", "Rejeitada"):
                dec, src, reason = "Pendente", None, None
            if opts.get("human") and (not is_auto) and dec in ("Aprovada", "Rejeitada"):
                dec, src, reason = "Pendente", None, None
            if opts.get("eyes"):
                eflag = None
            if [dec, src, reason, eflag] != self.store.state_of(r):
                states[k] = [dec, src, reason, eflag]
        changed = self.apply(states, "limpeza de avaliações da pasta") if states else 0
        removed = 0
        if opts.get("vlm"):
            removed = self.store.db.count_vlm_assessments(list(recs))
            self.store.db.delete_vlm_assessments(list(recs))
            for r in recs.values():
                r.pop("vlm_assessment", None)
        return {"changed": changed, "removed_vlm": removed, "backup": backup}

    def backup_database(self, tag):
        """Cópia VERIFICADA do banco (mantém as 10 mais recentes de cada etiqueta). Caminho ou None (a falha vai
        para o log: dbguard.backup_database)."""
        return dbguard.backup_database(self.store.db, tag, self.backup_dir, keep=10, clock=self.clock)
