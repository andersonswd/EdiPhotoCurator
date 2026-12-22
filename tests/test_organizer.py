"""Testes do motor de organização final. Rode:  python -m tests.test_organizer"""
import errno
import os
import shutil
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_org_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

from app import organizer
from app.database import Database
from app.scanner import scan_folder


def mk(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def fresh_tree(name):
    base = tmp / name / "Ensaio 01 - 2026-12-07" / "01 RAW"
    d1, d2 = base / "DCIM" / "100MSDCF", base / "DCIM" / "101MSDCF"
    for stem in ("A1", "A2", "A3"):
        mk(d1 / f"{stem}.JPG", f"jpg-{stem}".encode() * 100)
        mk(d1 / f"{stem}.ARW", f"raw-{stem}".encode() * 500)
    mk(d1 / "A1.xmp", b"<xmp/>")
    mk(d2 / "A1.JPG", b"outro-jpg" * 100)        # mesmo nome em outra subpasta
    mk(d2 / "A1.ARW", b"outro-raw" * 500)
    mk(d2 / "B1.JPG", b"so-jpg" * 100)           # sem RAW
    return base


def decide(scanned, mapping):
    for r in scanned:
        r["decision"] = mapping.get((Path(r["analysis_path"]).parent.name, r["stem"]), "Pendente")
    return scanned


DEC = {("100MSDCF", "A1"): "Aprovada", ("100MSDCF", "A2"): "Rejeitada",
       ("101MSDCF", "A1"): "Aprovada", ("101MSDCF", "B1"): "Rejeitada"}

# ---- destino padrão / validação
base = fresh_tree("t1")
ensaio = base.parent
assert organizer.default_destination_root(str(base)) == str(ensaio)
assert organizer.default_destination_root(str(base / "DCIM")) == str(ensaio)
assert organizer.default_destination_root(str(tmp)) == str(tmp)
assert organizer.validate_destination("") and organizer.validate_destination("relativo/pasta")
assert organizer.validate_destination(str(tmp / "ok")) is None
assert organizer.validate_destination(str(tmp / "ruim?")) is not None

# ---- plano
scanned = decide(scan_folder(str(base)), DEC)
db = Database(tmp / "t1.sqlite3")
for r in scanned:                                   # simula análise já feita
    r2 = dict(r); r2["sharpness_score"] = 50.0
    db.upsert_analysis(r2); db.save_decision(r["key"], r["decision"])
db.commit()
plan = organizer.build_plan(scanned, str(ensaio))
print("plano:", plan["n_selected"], "aprov,", plan["n_rejected"], "reprov,", plan["n_files"],
      "arquivos,", plan["pending"], "pendentes")
assert (plan["n_selected"], plan["n_rejected"], plan["pending"]) == (2, 2, 1)
assert plan["n_files"] == 8   # A1(3 c/ xmp) + A2(2) + A1_2(2) + B1(1)
stems = sorted(e["stem"] for e in plan["entries"])
print("stems:", stems)
assert "A1" in stems and "A1_2" in stems                   # colisão resolvida sem sobrescrever
assert not (ensaio / "01 RAW" / "Selecionadas").exists()   # plano não toca no disco

# ---- executa (mover, mesmo disco)
progress = []
res = organizer.execute(plan, progress=lambda *a: progress.append(a), db=db,
                        journal_dir=tmp / "journals")
print("resultado:", res)
sel, rej = ensaio / "01 RAW" / "Selecionadas", ensaio / "01 RAW" / "Reprovadas"
assert res["done"] == 4 and not res["failed"] and progress
assert sorted(p.name for p in sel.iterdir()) == ["A1.ARW", "A1.JPG", "A1.xmp", "A1_2.ARW", "A1_2.JPG"]
assert sorted(p.name for p in rej.iterdir()) == ["A2.ARW", "A2.JPG", "B1.JPG"]
assert (base / "DCIM" / "100MSDCF" / "A3.JPG").exists()              # pendente fica
assert not (base / "DCIM" / "100MSDCF" / "A1.JPG").exists()
assert (sel / "A1_2.JPG").read_bytes() == b"outro-jpg" * 100          # conteúdo certo no par certo
assert (ensaio / "curadoria_log.txt").exists()
row = db.get_many([plan["entries"][0]["key_new"]])
assert row and list(row.values())[0]["decision"] == "Aprovada"        # decisão acompanhou a foto
assert plan["entries"][0]["key_old"] not in db.get_many([plan["entries"][0]["key_old"]])

# reabrir: tudo já organizado -> sem trabalho; decisões vêm do banco
scan2 = scan_folder(str(base))
cached = db.get_many([r["key"] for r in scan2])
assert len(cached) == len(scan2) == 5 and sum(1 for r in cached.values() if r["decision"] == "Aprovada") == 2
decide_again = organizer.build_plan([{**r, "decision": cached[r["key"]]["decision"]} for r in scan2], str(ensaio))
print("2ª execução ->", len(decide_again["entries"]), "movimentos,", decide_again["already"], "já no lugar")
assert len(decide_again["entries"]) == 0 and decide_again["already"] == 4

# ---- desfazer
jr = organizer.latest_journal(tmp / "journals")
assert jr is not None
und = organizer.undo(jr, db=db)
print("desfazer:", und)
assert und["restored"] == 4 and not und["failed"]
assert (base / "DCIM" / "100MSDCF" / "A1.JPG").read_bytes() == b"jpg-A1" * 100
assert (base / "DCIM" / "101MSDCF" / "A1.ARW").read_bytes() == b"outro-raw" * 500
assert (base / "DCIM" / "100MSDCF" / "A1.xmp").exists()
assert not list(sel.iterdir()) and not list(rej.iterdir())
assert organizer.latest_journal(tmp / "journals") is None            # diário marcado como desfeito
assert plan["entries"][0]["key_old"] in db.get_many([plan["entries"][0]["key_old"]])
db.close()

# ---- entre discos: força o caminho copiar -> conferir SHA-256 -> apagar original
base = fresh_tree("t2")
scanned = decide(scan_folder(str(base)), DEC)
plan = organizer.build_plan(scanned, str(base.parent))
real_rename = os.rename
def fake_rename(src, dst):
    raise OSError(errno.EXDEV, "Invalid cross-device link")
os.rename = fake_rename
try:
    res = organizer.execute(plan, journal_dir=tmp / "j2")
finally:
    os.rename = real_rename
assert res["done"] == 4 and not res["failed"]
assert not list((base.parent / "01 RAW" / "Selecionadas").glob("*.part"))
assert not (base / "DCIM" / "100MSDCF" / "A1.JPG").exists()
assert (base.parent / "01 RAW" / "Selecionadas" / "A1.JPG").read_bytes() == b"jpg-A1" * 100
print("cópia verificada entre discos: OK")

# ---- cópia corrompida: original intacto, par revertido, nada fica pela metade
base = fresh_tree("t3")
scanned = decide(scan_folder(str(base)), {("100MSDCF", "A1"): "Aprovada"})
plan = organizer.build_plan(scanned, str(base.parent))
real_copy2 = shutil.copy2
calls = {"n": 0}
def bad_copy2(src, dst, **kw):
    calls["n"] += 1
    real_copy2(src, dst, **kw)
    if calls["n"] == 2:                                 # corrompe o 2º arquivo do par
        Path(dst).write_bytes(b"corrompido")
shutil.copy2 = bad_copy2
os.rename = fake_rename
try:
    res = organizer.execute(plan, journal_dir=tmp / "j3")
finally:
    shutil.copy2, os.rename = real_copy2, real_rename
print("falha simulada:", res["failed"])
assert res["done"] == 0 and len(res["failed"]) == 1
assert (base / "DCIM" / "100MSDCF" / "A1.JPG").exists() and (base / "DCIM" / "100MSDCF" / "A1.ARW").exists()
assert not list((base.parent / "01 RAW" / "Selecionadas").iterdir())   # nada pela metade

# ---- modo copiar: originais ficam
base = fresh_tree("t4")
scanned = decide(scan_folder(str(base)), DEC)
plan = organizer.build_plan(scanned, str(base.parent), mode="copy")
res = organizer.execute(plan, journal_dir=tmp / "j4")
assert res["done"] == 4 and (base / "DCIM" / "100MSDCF" / "A1.JPG").exists()
assert (base.parent / "01 RAW" / "Selecionadas" / "A1.JPG").exists()
assert "CÓPIA" in organizer.undo(organizer.latest_journal(tmp / "j4"))["error"]

# ---- estrutura criada mesmo sem fotos reprovadas
base = fresh_tree("t5")
scanned = decide(scan_folder(str(base)), {("100MSDCF", "A1"): "Aprovada"})
organizer.execute(organizer.build_plan(scanned, str(base.parent)), journal_dir=tmp / "j5")
assert (base.parent / "01 RAW" / "Reprovadas").is_dir()
print("ORGANIZER OK")
