"""Etapa 5b — recover_journals não engole falhas: relata `errors`, preserva o que não conseguiu ler e segue com os outros.
python -m tests.test_recover_errors"""
import json
import logging

from tests._helpers import isolate_appdata

tmp = isolate_appdata("curator_recover_")

from app import organizer  # noqa: E402
from app.orchestrator import FlowOrchestrator, RecordingObserver, RecordingRunner  # noqa: E402

logging.getLogger("app").addHandler(logging.NullHandler())
jdir = tmp / "diarios"; jdir.mkdir()
dest = tmp / "dest"; src = tmp / "src"; dest.mkdir(); src.mkdir()


def make_wal(name, files_moved=True):
    """.wal com 1 intenção; o par foi movido (dst existe, src não)."""
    s, d = src / f"{name}.JPG", dest / f"{name}.JPG"
    if files_moved:
        d.write_bytes(b"x")
    else:
        s.write_bytes(b"x")
    entry = {"key_old": f"old-{name}", "key_new": f"new-{name}", "stem": name,
             "new": {"analysis_path": str(d), "raw_path": None, "jpeg_path": str(d)},
             "files": [{"src": str(s), "dst": str(d)}]}
    lines = [{"t": "header", "created": "2026-12-19T10:00:00", "mode": "move", "dest_root": str(dest)},
             {"t": "intent", "entry": entry}]
    path = jdir / f"{name}.wal"
    path.write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
    return path


good = make_wal("a_ok")
unreadable = jdir / "b_ruim.wal"; unreadable.mkdir()                      # open() num diretório -> OSError (qualquer SO)
corrupt = make_wal("c_corrompido")
(jdir / "c_corrompido.json").write_text("{ isto não é json", encoding="utf-8")   # diário existente ilegível
corrupt_before = (jdir / "c_corrompido.json").read_text(encoding="utf-8")

res = organizer.recover_journals(journal_dir=jdir)
assert res["recovered"] == 1, res                                          # o bom foi recuperado apesar dos outros
assert not good.exists() and (jdir / "a_ok.json").exists()
assert len(res["errors"]) == 2, res["errors"]
assert any(e.startswith("b_ruim.wal:") for e in res["errors"]) and any(e.startswith("c_corrompido.wal:") for e in res["errors"])
assert unreadable.exists(), "o registro ilegível deve ser mantido"
assert corrupt.exists(), "o .wal do diário corrompido deve ser mantido (nada é apagado)"
assert (jdir / "c_corrompido.json").read_text(encoding="utf-8") == corrupt_before, "diário ilegível NÃO pode ser sobrescrito"
print("1. registros ruins viram `errors`, são preservados e não impedem os bons: OK")

# ---- 2. nova tentativa: o bom já foi consumido (idempotente); os ruins continuam sendo relatados
res2 = organizer.recover_journals(journal_dir=jdir)
assert res2["recovered"] == 0 and len(res2["errors"]) == 2
(jdir / "b_ruim.wal").rmdir()
(jdir / "c_corrompido.json").write_text(json.dumps({"created": "2026-12-19T09:00:00", "entries": []}), encoding="utf-8")
res3 = organizer.recover_journals(journal_dir=jdir)                         # corrigido: agora recupera
assert res3["errors"] == [] and res3["recovered"] == 1 and not corrupt.exists()
assert organizer.recover_journals(journal_dir=jdir) == {"recovered": 0, "healed": 0, "journals": [], "duplicates": [], "errors": []}
print("2. tenta de novo na próxima abertura e conclui quando o problema some: OK")

# ---- 3. o orquestrador mostra os erros (aviso adiado, log por registro) e continua tolerante a organizadores antigos
class Org:
    def __init__(self, res): self.res = res
    def recover_journals(self, db=None): return self.res


def run(res):
    obs = RecordingObserver()
    flow = FlowOrchestrator(type("S", (), {"current_folder": None, "scanned": [], "records_by_key": {},
                                           "pending": lambda self, r=False: []})(),
                            obs, RecordingRunner(), organizer_api=Org(res), journal_dir="J")
    return flow.recover_interrupted_runs(), obs


rep, obs = run({"recovered": 0, "duplicates": [], "errors": ["b.wal: OSError: x", "c.wal: ValueError: y"]})
level, title, text, defer = obs.of("notify")[-1]
assert level == "warning" and defer and "2 registro(s)" in text and "b.wal: OSError: x" in text and "J" in text
assert rep.errors == ("b.wal: OSError: x", "c.wal: ValueError: y") and "NÃO puderam" in obs.of("on_status")[-1][0]
rep, obs = run({"recovered": 2, "duplicates": [], "errors": []})              # sem erros: igual a antes (info)
assert obs.of("notify")[-1][0] == "info" and rep.recovered == 2 and rep.errors == ()
rep, obs = run({"recovered": 0, "duplicates": []})                             # organizador sem a chave errors
assert rep == type(rep)() and obs.of("notify") == []
print("3. orquestrador: aviso com os registros que falharam: OK")
print("RECOVER ERRORS OK")
