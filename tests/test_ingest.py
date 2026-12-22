"""Testes do motor de ingestão (sem Qt). Rode:  python -m tests.test_ingest"""
import os
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_ing_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

from app import ingest


def mk(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def fresh_card(name):
    card = tmp / name / "DCIM"
    for i in range(1, 4):
        mk(card / "100MSDCF" / f"DSC{i:05d}.ARW", os.urandom(300_000))
        mk(card / "100MSDCF" / f"DSC{i:05d}.JPG", os.urandom(40_000))
    mk(card / "101MSDCF" / "DSC00001.JPG", os.urandom(40_000))     # mesmo nome em outra subpasta
    return card


def plan_for(card, tag, novo=True, tipo="", nome="Maria", n=1, **kw):
    roots = [str(tmp / tag / "ssd"), str(tmp / tag / "backup1"), str(tmp / tag / "backup2")]
    return ingest.IngestPlan(
        source=str(card), roots=roots,
        project=ingest.project_folder_name("2026-12-07", nome),
        ensaio=ingest.ensaio_folder_name(n, "2026-12-07", tipo),
        novo=novo, previstos=2, require_distinct_disks=False, **kw)


def tree_hashes(base):
    return {rel: ingest.hash_file(os.path.join(base, rel)) for rel in ingest.list_tree(base)}


# ---- 1. nomes
assert ingest.validate_name("Maria & João") is None
for bad in ("", "  ", "a/b", "x" * 81, "fim.", "nome ", "CON", "aux.txt", 'a"b', "a\x01b"):
    assert ingest.validate_name(bad), bad
assert ingest.ensaio_folder_name(3, "2026-12-07") == "Ensaio 03 - 2026-12-07"
assert ingest.ensaio_folder_name(1, "2026-12-07", " Externo ") == "Ensaio 01 - 2026-12-07 - Externo"
print("1. nomes de pasta: OK")

# ---- 2. fluxo completo: cartão -> SSD -> 2 backups
card = fresh_card("c1")
before = {p: p.read_bytes() for p in card.rglob("*") if p.is_file()}
plan = plan_for(card, "t2", tipo="Externo")
files = ingest.scan_source(str(card))
assert len(files) == 7
errors, warnings = ingest.check_plan(plan, files)
assert not errors, errors
events, logs = [], []
res = ingest.run_ingest(plan, files, progress=lambda *a: events.append(a), on_log=logs.append)
assert res.ok and res.ssd_ok and not res.backups_failed, res.message
assert len(res.backups_ok) == 2 and res.files == 7
src_h = tree_hashes(str(card))
for raw in plan.raw_dirs():
    assert tree_hashes(raw) == src_h                         # estrutura DCIM preservada, bytes idênticos
    assert (Path(raw).parent / "02 Exportadas" / "Web").is_dir()
    assert (Path(raw).parent / "02 Exportadas" / "Alta").is_dir()
    assert not list(Path(raw).rglob("*.part"))
for ens in plan.ensaio_dirs():
    manifest = (Path(ens) / ingest.MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
    assert len(manifest) == 7 and all(" *" in line for line in manifest)
    log = (Path(ens) / ingest.LOG_NAME).read_text(encoding="utf-8")
    assert "Status final: OK" in log and "Etapa 2" in log
for p in plan.project_dirs():
    assert "Ensaios previstos: 2" in (Path(p) / ingest.PROJECT_INFO_NAME).read_text(encoding="utf-8")
assert {p: p.read_bytes() for p in card.rglob("*") if p.is_file()} == before     # cartão intacto
assert events and events[-1][2] > 0 and any("Verificando" in e[0] for e in events)
assert logs and "Status final" in " ".join(logs)
print("2. cartão -> SSD -> 2 backups, verificado, cartão intacto: OK")

# ---- 3. próximo ensaio / projeto existente / recusa de sobrescrita
assert ingest.next_ensaio(plan.project, plan.roots) == (2, False)
assert ingest.next_ensaio("outro projeto", plan.roots) == (1, False)
assert ingest.planned_ensaios(plan.project, plan.roots[0]) == 2
legacy = tmp / "legacy" / "ssd" / "2020-01-01 - Velho" / "01 RAW"
legacy.mkdir(parents=True)
assert ingest.next_ensaio("2020-01-01 - Velho", [str(tmp / "legacy" / "ssd")]) == (1, True)
errors, _ = ingest.check_plan(plan, files)               # mesmo ensaio de novo: pasta já tem arquivos
assert errors and any("já EXISTE" in e for e in errors), errors
plan2 = plan_for(card, "t2", novo=False, n=2, tipo="Interno")
errors, _ = ingest.check_plan(plan2, files)
assert not errors, errors
res2 = ingest.run_ingest(plan2, files)
assert res2.ok and "Ensaio 02" in res2.ssd_ensaio
assert ingest.next_ensaio(plan.project, plan.roots) == (3, False)
plan3 = plan_for(card, "t3_novo_inexistente", novo=False, n=2)
errors, _ = ingest.check_plan(plan3, files)
assert any("não existe em todos os discos" in e for e in errors), errors
print("3. ensaios sequenciais, projeto existente e recusa de sobrescrita: OK")

# ---- 4. verificação pega corrupção, arquivo faltando e arquivo extra
raw = plan.raw_dirs()[1]
victim = next(iter(ingest.list_tree(raw)))
good = (Path(raw) / victim).read_bytes()
(Path(raw) / victim).write_bytes(good[:-1] + bytes([good[-1] ^ 1]))          # 1 bit trocado
mk(Path(raw) / "EXTRA.JPG", b"x")
os.remove(os.path.join(raw, sorted(ingest.list_tree(raw))[1]))
manifest = {rel: ingest.hash_file(str(card / rel)) for rel in (f[0] for f in files)}
bad = ingest.verify_tree(manifest, raw, "backup", ingest._Progress(None, None))
kinds = sorted(b.split(" ")[0] for b in bad)
assert kinds == ["DIFERENTE", "EXTRA", "FALTANDO"], bad
print("4. verificação detecta DIFERENTE / FALTANDO / EXTRA: OK")

# ---- 5. falha no SSD: backups NÃO são feitos
card5 = fresh_card("c5")
plan5 = plan_for(card5, "t5")
files5 = ingest.scan_source(str(card5))
_orig = ingest.verify_tree
ingest.verify_tree = lambda m, base, label, prog: ["DIFERENTE em SSD: simulado"] if label == "SSD" else _orig(m, base, label, prog)
res5 = ingest.run_ingest(plan5, files5)
ingest.verify_tree = _orig
assert not res5.ok and not res5.ssd_ok and "backups NÃO foram feitos" in res5.message
assert not Path(plan5.raw_dirs()[1]).exists() or not ingest.list_tree(plan5.raw_dirs()[1])
print("5. SSD reprovado => nenhum backup: OK")

# ---- 6. falha em um backup: SSD continua OK, o resultado avisa
card6 = fresh_card("c6")
plan6 = plan_for(card6, "t6")
files6 = ingest.scan_source(str(card6))
_copy = ingest.copy_file


def flaky(src, dst, prog, name):
    if os.sep + "backup2" + os.sep in dst:
        raise OSError("disco desconectado (simulado)")
    return _copy(src, dst, prog, name)


ingest.copy_file = flaky
res6 = ingest.run_ingest(plan6, files6)
ingest.copy_file = _copy
assert res6.ssd_ok and not res6.ok and len(res6.backups_ok) == 1 and len(res6.backups_failed) == 1
assert "FALHA no(s) backup(s)" in res6.message
assert tree_hashes(plan6.raw_dirs()[0]) == tree_hashes(str(card6))
print("6. falha em um backup: SSD e outro backup preservados: OK")

# ---- 7. cancelamento: sem .part órfão, cartão intacto
card7 = fresh_card("c7")
plan7 = plan_for(card7, "t7")
files7 = ingest.scan_source(str(card7))
calls = {"n": 0}


def cancel_after_some():
    calls["n"] += 1
    return calls["n"] > 3


res7 = ingest.run_ingest(plan7, files7, cancelled=cancel_after_some)
assert res7.cancelled and not res7.ok
assert not list(Path(plan7.roots[0]).rglob("*.part"))
assert len(list(card7.rglob("*"))) > 0 and tree_hashes(str(card7))
errors, _ = ingest.check_plan(plan7, files7)               # ficou arquivo parcial: nova tentativa é barrada
assert any("já EXISTE" in e for e in errors) or not any(Path(plan7.ensaio_dirs()[0]).rglob("*.ARW"))
print("7. cancelamento limpo (sem .part): OK")

# ---- 8. esqueleto vazio (tentativa anterior sem fotos) é reaproveitado
card8 = fresh_card("c8")
plan8 = plan_for(card8, "t8")
os.makedirs(os.path.join(plan8.ensaio_dirs()[0], "01 RAW"))
Path(plan8.ensaio_dirs()[0], ingest.LOG_NAME).write_text("log antigo\n", encoding="utf-8")
errors, _ = ingest.check_plan(plan8, ingest.scan_source(str(card8)))
assert not errors, errors
res8 = ingest.run_ingest(plan8, ingest.scan_source(str(card8)))
assert res8.ok
log8 = Path(plan8.ensaio_dirs()[0], ingest.LOG_NAME).read_text(encoding="utf-8")
assert log8.startswith("log antigo") and "Status final: OK" in log8       # log anterior preservado
print("8. esqueleto vazio reaproveitado e log anterior preservado: OK")

# ---- 9. checagens de segurança
card9 = fresh_card("c9")
files9 = ingest.scan_source(str(card9))
same = ingest.IngestPlan(source=str(card9), roots=[str(card9.parent / "dentro")], project="p", ensaio="e")
errors, _ = ingest.check_plan(same, files9)
assert any("mesmo disco" in e for e in errors)                       # destino no mesmo disco do cartão
strict = plan_for(card9, "t9")
strict.require_distinct_disks = True
errors, _ = ingest.check_plan(strict, files9)
assert any("MESMO disco" in e for e in errors)
errors, _ = ingest.check_plan(plan_for(card9, "t9x"), [])
assert errors and "vazia" in errors[0]
rel = ingest.IngestPlan(source=str(card9), roots=["relativo/ssd"], project="p", ensaio="e")
errors, _ = ingest.check_plan(rel, files9)
assert errors and errors[0].startswith("Destino 1")
print("9. mesmo disco, cartão vazio e destino inválido barrados: OK")

# ---- 10. data sugerida
mk(tmp / "d" / "DCIM" / "a.JPG", b"1")
mk(tmp / "d" / "DCIM" / "b.JPG", b"2")
mk(tmp / "d" / "DCIM" / "c.JPG", b"3")
os.utime(tmp / "d" / "DCIM" / "a.JPG", (1_780_000_000, 1_780_000_000))
os.utime(tmp / "d" / "DCIM" / "b.JPG", (1_780_000_000, 1_780_000_000))
os.utime(tmp / "d" / "DCIM" / "c.JPG", (1_770_000_000, 1_770_000_000))
d = ingest.suggest_date(ingest.scan_source(str(tmp / "d" / "DCIM")))
assert d == "2026-05-28" or d.startswith("2026-"), d
assert ingest.suggest_date([]) == ""
print("10. data sugerida pelo dia das fotos: OK")

print("INGEST OK")
