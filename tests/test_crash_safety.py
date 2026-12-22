"""Segurança de arquivos (passo 3): queda no meio da organização, .part órfão, XMP alterado durante a gravação.
Sem Qt. python -m tests.test_crash_safety"""
import errno
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_crash_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

from app import organizer, xmp_writer
from app.database import Database

ROOT = Path(__file__).parent.parent


def mk(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def tree(name, n=4):
    base = tmp / name / "Ensaio" / "01 RAW"
    for i in range(1, n + 1):
        mk(base / f"P{i}.JPG", f"jpg{i}".encode() * 50)
        mk(base / f"P{i}.ARW", f"raw{i}".encode() * 80)
    return base


# ---- 1. queda REAL: o processo morre (os._exit, sem finally) depois do 5º arquivo movido
base = tree("crash")
jdir = tmp / "j_crash"
child = f"""
import os, sys
os.environ['LOCALAPPDATA'] = {str(tmp / 'appdata')!r}
sys.path.insert(0, {str(ROOT)!r})
from app import organizer
from app.scanner import scan_folder
sc = scan_folder({str(base)!r})
for r in sc: r['decision'] = 'Aprovada'
plan = organizer.build_plan(sc, {str(base.parent)!r})
def progress(done, total, name):
    if done == 5: os._exit(9)          # 2 fotos completas + 1ª metade da 3ª
organizer.execute(plan, progress=progress, journal_dir={str(jdir)!r})
"""
r = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True)
assert r.returncode == 9, (r.returncode, r.stderr)
assert list(jdir.glob("*.wal")) and not list(jdir.glob("*.json")), "queda deve deixar só o registro de intenção"
assert organizer.latest_journal(jdir) is None                     # sem recuperação, o desfazer NÃO enxergaria nada
print("1a. queda real deixa arquivos movidos sem diário (o problema da 0.10.8): confirmado")

rec = organizer.recover_journals(jdir)
assert rec["recovered"] == 3 and len(rec["journals"]) == 1 and not rec["duplicates"], rec
assert not list(jdir.glob("*.wal"))
jp = organizer.latest_journal(jdir)
data = json.loads(jp.read_text(encoding="utf-8"))
assert data["recovered"] is True and [bool(e.get("partial")) for e in data["entries"]] == [False, False, True]
moved_now = sorted(p.name for p in (base.parent / "01 RAW" / "Selecionadas").iterdir())
assert len(moved_now) == 5, moved_now
undo = organizer.undo(jp)
assert undo["failed"] == [] and undo["restored"] == 3, undo
assert sorted(p.name for p in base.glob("P*")) == sorted(f"P{i}.{e}" for i in range(1, 5) for e in ("JPG", "ARW"))
assert not list((base.parent / "01 RAW" / "Selecionadas").iterdir())
for i in range(1, 5):
    assert (base / f"P{i}.JPG").read_bytes() == f"jpg{i}".encode() * 50           # conteúdo intacto
print("1b. recuperação reconstrói o diário (incl. par pela metade) e o DESFAZER devolve tudo: OK")
assert organizer.recover_journals(jdir) == {"recovered": 0, "healed": 0, "journals": [], "duplicates": [], "errors": []}   # idempotente

# ---- 2. execução normal não deixa .wal e continua gerando o diário
base = tree("normal")
sc = [dict(r, decision="Aprovada") for r in __import__("app.scanner", fromlist=["x"]).scan_folder(str(base))]
res = organizer.execute(organizer.build_plan(sc, str(base.parent)), journal_dir=tmp / "j_ok")
assert res["done"] == 4 and not list((tmp / "j_ok").glob("*.wal")) and res["journal"]
print("2. execução normal: diário completo e sem .wal sobrando: OK")

# ---- 3. cópia que cai no meio (outro disco): nenhum .part órfão e a origem fica intacta
base = tree("part", n=1)
sc = [dict(r, decision="Aprovada") for r in __import__("app.scanner", fromlist=["x"]).scan_folder(str(base))]
plan = organizer.build_plan(sc, str(base.parent))
real_copy2, real_rename = shutil.copy2, os.rename


def broken_copy2(src, dst, **kw):
    real_copy2(src, dst, **kw)
    raise OSError(errno.ENOSPC, "disco cheio (simulado)")


def fake_rename(a, b):
    raise OSError(errno.EXDEV, "cross-device")


shutil.copy2, os.rename = broken_copy2, fake_rename
try:
    res = organizer.execute(plan, journal_dir=tmp / "j_part")
finally:
    shutil.copy2, os.rename = real_copy2, real_rename
assert res["done"] == 0 and len(res["failed"]) == 1
assert not list((base.parent / "01 RAW").rglob("*.part")), "sobrou .part"
assert (base / "P1.JPG").exists() and (base / "P1.ARW").exists()
print("3. falha no meio da cópia: sem .part órfão, originais intactos: OK")

# ---- 4. cópia não sobrescreve arquivo que apareceu no destino
src, dst = tmp / "x_src.bin", tmp / "x_dst.bin"
mk(src, b"novo")
mk(dst, b"existente")
tmpf = Path(str(dst) + ".part")
mk(tmpf, b"novo")
try:
    organizer._finalize_noreplace(str(tmpf), str(dst))
    raise AssertionError("sobrescreveu")
except FileExistsError:
    pass
assert dst.read_bytes() == b"existente"
print("4. finalização da cópia não sobrescreve: OK")

# ---- 5. banco: desfazer/recuperar não apaga o registro quando a origem não existe
db = Database(tmp / "t.sqlite3")
db.upsert_analysis({"key": "novo|a", "stem": "a", "analysis_path": "p", "file_mtime": 1.0, "file_size": 1,
                    "analysis_version": 6})
db.save_decision("novo|a", "Aprovada")
db.relocate("velho|a", "novo|a", "a", "p2", None, None)          # origem inexistente: no-op
assert db.get_many(["novo|a"])["novo|a"]["decision"] == "Aprovada"
db.relocate("novo|a", "outro|a", "a", "p3", None, None)          # caso normal continua funcionando
assert "outro|a" in db.get_many(["outro|a", "novo|a"]) and "novo|a" not in db.get_many(["novo|a"])
db.close()
print("5. relocate não destrói o registro do destino sem origem: OK")

# ---- 6. XMP: se o Lightroom mexer no sidecar entre a leitura e a gravação, NÃO grava
SIDE = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:CreatorTool="LR"/>'
        '</rdf:RDF></x:xmpmeta>')
raw = tmp / "xmp" / "IMG1.ARW"
mk(raw, b"raw")
side = raw.with_suffix(".xmp")
side.write_text(SIDE, encoding="utf-8")
record = {"raw_path": str(raw), "decision": "Aprovada", "display_name": "IMG1"}
plan1 = xmp_writer._plan_one(record, False, False)
assert plan1["status"] == "update" and plan1["sha_read"]
side.write_text(SIDE.replace("LR", "LR-editado"), encoding="utf-8")           # "Lightroom" salvou nesse intervalo
try:
    xmp_writer._write_atomic(side, plan1["text"], tmp / "xb", expect_sha=plan1["sha_read"])
    raise AssertionError("gravou sobre arquivo alterado")
except OSError as exc:
    assert "mudou durante a operação" in str(exc)
assert "LR-editado" in side.read_text(encoding="utf-8") and not list(side.parent.glob("*.curator-tmp"))
plan2 = xmp_writer._plan_one(record, False, False)                           # relendo, grava normalmente
entry = xmp_writer._write_atomic(side, plan2["text"], tmp / "xb", expect_sha=plan2["sha_read"])
assert entry["action"] == "updated" and 'xmpDM:pick="1"' in side.read_text(encoding="utf-8")
new_raw = tmp / "xmp" / "IMG2.ARW"
mk(new_raw, b"raw")
p3 = xmp_writer._plan_one({"raw_path": str(new_raw), "decision": "Rejeitada"}, False, False)
assert p3["status"] == "create" and p3["expect_absent"]
new_raw.with_suffix(".xmp").write_text(SIDE, encoding="utf-8")               # apareceu no meio
try:
    xmp_writer._write_atomic(new_raw.with_suffix(".xmp"), p3["text"], tmp / "xb", expect_absent=True)
    raise AssertionError("sobrescreveu sidecar que apareceu")
except OSError as exc:
    assert "apareceu" in str(exc)
print("6. XMP: arquivo alterado/criado durante a operação não é sobrescrito: OK")

# ---- 7. XML malicioso (expansão de entidades) é recusado, nunca expandido
bomb = ('<!DOCTYPE b [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">&b;</x:xmpmeta>')
try:
    xmp_writer._fromstring(bomb)
    raise AssertionError("aceitou DOCTYPE")
except ET.ParseError:
    pass
bad = SIDE.replace("</x:xmpmeta>", "&undefined;</x:xmpmeta>")
side2 = tmp / "xmp" / "IMG3.xmp"
side2.write_text("<!DOCTYPE x [<!ENTITY undefined 'x'>]>" + bad, encoding="utf-8")
res = xmp_writer._plan_one({"raw_path": str(tmp / "xmp" / "IMG3.ARW"), "decision": "Aprovada"}, False, False)
assert res["status"] == "unsupported"                              # pulado e listado; nunca substituído
print("7. XMP com DOCTYPE/ENTITY: recusado sem expandir: OK")
print("CRASH SAFETY OK")
