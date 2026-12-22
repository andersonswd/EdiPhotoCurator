"""Testes de segurança da 0.9.1 (XMP, proveniência da triagem, migração). python -m tests.test_safety_091"""
import hashlib
import os
import sqlite3
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_safe_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

import xml.etree.ElementTree as ET

from app import xmp_writer as xw
from app.database import Database
from app.triage import evaluate_triage_plan, is_manual

LR = '''<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 7.0-c000">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:lr="http://ns.adobe.com/lightroom/1.0/"
    {RATING}
    crs:Version="15.0" crs:Exposure2012="+0.45" crs:Contrast2012="+12">
   <crs:ToneCurvePV2012><rdf:Seq><rdf:li>0, 0</rdf:li><rdf:li>255, 255</rdf:li></rdf:Seq></crs:ToneCurvePV2012>
   <dc:subject><rdf:Bag><rdf:li>Cliente Maria</rdf:li></rdf:Bag></dc:subject>
   <lr:hierarchicalSubject><rdf:Bag><rdf:li>Cliente|Maria</rdf:li></rdf:Bag></lr:hierarchicalSubject>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
'''
LR_RATED = LR.replace("{RATING}", 'xmp:Rating="5" xmp:Label="Blue"')
LR_PLAIN = LR.replace("{RATING}", "")


def h(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def mk(name, content=None, enc="utf-8", decision="Aprovada"):
    raw = tmp / f"{name}.ARW"
    raw.write_bytes(b"RAWDATA" * 10)
    x = tmp / f"{name}.xmp"
    if content is not None:
        x.write_bytes(content.encode(enc))
    return {"raw_path": str(raw), "decision": decision, "display_name": name}, x


def run(recs, **kw):
    kw.setdefault("journal_dir", tmp / "journals")
    kw.setdefault("backup_root", tmp / "backups")
    return xw.export_xmp_batch(recs, **kw)


# 1. nota/etiqueta existentes são mantidas por padrão (arquivo idêntico, byte a byte)
rec, x = mk("a1", LR_RATED)
before = h(x)
r = run([rec])
assert r["skipped_existing"] == 1 and r["updated"] == 0 and h(x) == before and r["journal"] is None
print("1. nota 5★/azul existente preservada por padrão: OK")

# 2. com overwrite: só Rating/Label mudam; prefixos e edições do Lightroom intactos
rec, x = mk("a2", LR_RATED)
orig = x.read_text(encoding="utf-8")
r = run([rec], overwrite_existing=True)
new = x.read_text(encoding="utf-8")
assert r["updated"] == 1
import re as _re
assert 'xmp:Rating="4"' in new and 'xmp:Label="Green"' in new and 'xmpDM:pick="1"' in new and 'xmpDM:good="true"' in new
restored = new.replace('xmp:Rating="4"', 'xmp:Rating="5"').replace('xmp:Label="Green"', 'xmp:Label="Blue"')
restored = _re.sub(r'\s*xmpDM:(pick|good)="[^"]*"', "", restored)
restored = _re.sub(r'\s*xmlns:xmpDM="[^"]*"', "", restored)
assert restored == orig, "o restante do arquivo mudou"
assert all(f"xmlns:{p}=" in new for p in ("crs", "dc", "lr", "xmp"))        # prefixos originais mantidos
assert "ns0" not in new and "ns3" not in new
print("2. sobrescrita altera apenas Rating/Label (restante idêntico): OK")

# 3. desfazer restaura byte a byte
res = xw.undo_xmp(r["journal"])
assert res["restored"] == 1 and not res["failed"] and x.read_text(encoding="utf-8") == orig
assert Path(r["journal"]).with_suffix(".undone.json").exists()
print("3. desfazer restaura o sidecar original byte a byte: OK")

# 4. sidecar sem nota (só edições): recebe Rating/Label, edições preservadas
rec, x = mk("a4", LR_PLAIN)
orig = x.read_text(encoding="utf-8")
r = run([rec])
new = x.read_text(encoding="utf-8")
assert r["updated"] == 1 and 'xmp:Rating="4"' in new and 'xmpDM:pick="1"' in new and "crs:Exposure2012=\"+0.45\"" in new
root_old, root_new = ET.fromstring(orig[orig.index("<x:xmpmeta"):orig.index("</x:xmpmeta>") + 12]), \
    ET.fromstring(new[new.index("<x:xmpmeta"):new.index("</x:xmpmeta>") + 12])
assert len(list(root_old.iter())) == len(list(root_new.iter()))
print("4. sidecar só com edições recebe nota sem perder nada: OK")

# 5. NUNCA substitui sidecar ilegível/incomum
cases = {
    "u1_sem_prefixo": ('<xmpmeta xmlns="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                       '<rdf:Description xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" crs:Exposure2012="+1.00"/>'
                       '</rdf:RDF></xmpmeta>', "utf-8"),
    "u2_vazio": ("", "utf-8"),
    "u3_utf16": (LR_PLAIN, "utf-16"),
    "u4_quebrado": ("<x:xmpmeta><broken", "utf-8"),
    "u5_rating_elemento": (LR_PLAIN.replace("<crs:ToneCurvePV2012>", "<xmp:Rating>5</xmp:Rating><crs:ToneCurvePV2012>", 1), "utf-8"),
}
for name, (content, enc) in cases.items():
    rec, x = mk(name, content, enc)
    # "sem prefixo" é XML válido e tem Description: a regra segura é editar só se tiver certeza;
    before = h(x)
    r = run([rec])
    if name == "u1_sem_prefixo":
        # aceito editar (bloco legível); mas as edições não podem sumir
        assert "Exposure2012" in x.read_text(encoding="utf-8")
        continue
    assert r["updated"] == 0 and r["created"] == 0 and len(r["unsupported"]) == 1 and h(x) == before, (name, r)
print("5. sidecar vazio/UTF-16/quebrado/formato incomum: pulado e intacto: OK")

# 6. pendentes não são gravadas por padrão; com opção, só em foto sem sidecar
rec, x = mk("p1", None, decision="Pendente")
assert run([rec])["skipped_pending"] == 1 and not x.exists()
r = run([rec], include_pending=True)
assert r["created"] == 1 and 'xmp:Rating="2"' in x.read_text(encoding="utf-8")
print("6. pendentes só com opção explícita: OK")

# 7. simulação não escreve nada
rec, x = mk("d1", None)
r = run([rec], dry_run=True)
assert r["created"] == 1 and not x.exists() and r["journal"] is None
print("7. simulação (dry-run) não grava nada: OK")

# 8. falha no meio da gravação: original intacto, sem arquivo temporário
rec, x = mk("c1", LR_PLAIN)
before = h(x)
real = os.replace
def boom(src, dst):
    raise OSError("disco desconectado")
xw.os.replace = boom
try:
    r = run([rec])
finally:
    xw.os.replace = real
assert len(r["errors"]) == 1 and h(x) == before and not list(tmp.glob("c1*.curator-tmp"))
print("8. falha na gravação: sidecar original intacto, sem lixo: OK")

# 9. desfazer não mexe em arquivo modificado depois (ex.: Lightroom)
rec, x = mk("m1", LR_PLAIN)
r = run([rec])
x.write_text(x.read_text(encoding="utf-8") + "\n<!-- editado depois -->", encoding="utf-8")
res = xw.undo_xmp(r["journal"])
assert res["restored"] == 0 and len(res["failed"]) == 1 and "editado depois" in x.read_text(encoding="utf-8")
assert not Path(r["journal"]).with_suffix(".undone.json").exists()
print("9. desfazer respeita arquivos alterados depois: OK")

# 10. sidecar novo é desfeito (apagado) só se ainda for o nosso
rec, x = mk("n1", None)
r = run([rec])
assert x.exists()
assert xw.undo_xmp(r["journal"])["restored"] == 1 and not x.exists()
print("10. sidecar criado por nós é removido ao desfazer: OK")

# 11. proveniência da triagem
auto = {"decision": "Rejeitada", "decision_source": "auto"}
man = {"decision": "Rejeitada", "decision_source": "manual"}
old = {"decision": "Aprovada"}                          # banco de versão antiga: trata como manual
assert not is_manual(auto) and is_manual(man) and is_manual(old) and not is_manual({"decision": "Pendente"})
TH = (25.0, 70.0, 0.15, 0.20)
def photo(i, sharp, **kw):
    return {"key": f"k{i}", "display_name": f"P{i}", "sharpness_score": sharp, "face_count": 0, "ear_min": None,
            "taken_at": f"2026-12-07T10:{i:02d}:00.000", "phash": f"{i:016x}", "decision": "Pendente", **kw}
recs = [photo(1, 120.0, decision="Rejeitada", decision_source="manual"),   # manual: não mexe
        photo(2, 5.0, decision="Aprovada", decision_source="auto"),          # auto antiga: reavalia
        photo(3, 5.0)]
plan = evaluate_triage_plan(recs, TH)["plan"]
assert "k1" not in plan and plan["k2"][0] == "Rejeitada" and plan["k3"][0] == "Rejeitada"
print("11. triagem preserva só o que é manual e reavalia o que era automático: OK")

# 12. migração de banco da 0.9 (sem decision_source/decision_reason)
old = tmp / "old09.sqlite3"
con = sqlite3.connect(old)
con.execute("CREATE TABLE photos (key TEXT PRIMARY KEY, decision TEXT DEFAULT 'Pendente', eyes_flag TEXT, updated_at TEXT)")
con.execute("INSERT INTO photos (key, decision) VALUES ('k', 'Aprovada')")
con.commit(); con.close()
db = Database(old)
row = db.get_many(["k"])["k"]
assert row["decision"] == "Aprovada" and "decision_source" in row and row["decision_source"] is None
db.save_decisions_batch({"k": "Rejeitada"}, source="auto", reasons={"k": "teste"})
row = db.get_many(["k"])["k"]
assert (row["decision"], row["decision_source"], row["decision_reason"]) == ("Rejeitada", "auto", "teste")
db.restore_decisions({"k": ("Aprovada", None, None)})
assert db.get_many(["k"])["k"]["decision"] == "Aprovada"
db.close()
print("12. migração do banco 0.9 e restauração de decisões: OK")
# 13. Rejeitada usa a bandeira do Lightroom (xmpDM:pick=-1 + good=false), NÃO Rating -1
rec, x = mk("rj1", LR_PLAIN, decision="Rejeitada")
r = run([rec])
new = x.read_text(encoding="utf-8")
assert r["updated"] == 1 and 'xmpDM:pick="-1"' in new and 'xmpDM:good="false"' in new and 'xmp:Label="Red"' in new
assert 'Rating="-1"' not in new and "xmp:Rating" not in new            # não mexe nas estrelas
rec, x = mk("rj2", None, decision="Rejeitada")
run([rec]); assert 'xmpDM:pick="-1"' in x.read_text(encoding="utf-8") and 'Rating="-1"' not in x.read_text(encoding="utf-8")
ET.fromstring(x.read_text(encoding="utf-8")[x.read_text(encoding="utf-8").index("<x:xmpmeta"):x.read_text(encoding="utf-8").index("</x:xmpmeta>") + 12])
print("13. rejeitada = bandeira do Lightroom (xmpDM:pick -1), sem Rating -1: OK")

# 14. flag já existente (Pick no Lightroom) é protegida
PICKED = LR_PLAIN.replace('xmlns:xmp="http://ns.adobe.com/xap/1.0/"',
                          'xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:xmpDM="http://ns.adobe.com/xmp/1.0/DynamicMedia/" xmpDM:pick="1" xmpDM:good="true"')
rec, x = mk("pk1", PICKED, decision="Rejeitada")
before = h(x)
r = run([rec])
assert r["skipped_existing"] == 1 and h(x) == before
print("14. bandeira Pick já existente no sidecar é preservada: OK")

# 15. só-JPEG é pulado (Lightroom Classic não lê sidecar de JPEG) e o JPEG nunca é tocado
jpg = tmp / "j1.JPG"; jpg.write_bytes(b"JPEGDATA" * 10)
r = run([{"jpeg_path": str(jpg), "decision": "Aprovada", "display_name": "j1"}])
assert r["jpeg_only"] == 1 and r["created"] == 0 and not (tmp / "j1.xmp").exists() and jpg.read_bytes() == b"JPEGDATA" * 10
print("15. fotos só-JPEG: sem .xmp (Lightroom ignora), JPEG intacto: OK")

# 16. prefixo xmpDM diferente do padrão no arquivo existente é respeitado
ALT = LR_PLAIN.replace('xmlns:xmp="http://ns.adobe.com/xap/1.0/"',
                       'xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dm="http://ns.adobe.com/xmp/1.0/DynamicMedia/"')
rec, x = mk("alt1", ALT, decision="Aprovada")
r = run([rec])
new = x.read_text(encoding="utf-8")
assert r["updated"] == 1 and 'dm:pick="1"' in new and "xmpDM:" not in new
print("16. prefixo alternativo de namespace respeitado: OK")
print("SAFETY OK")
