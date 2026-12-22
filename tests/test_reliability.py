"""0.12 — Reliability Release (sem Qt). python -m tests.test_reliability

Cada bloco prova UMA garantia, quase sempre com falha real (processo morto com os._exit, arquivo corrompido, disco
"cheio" simulado), e não só o caminho feliz."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

from tests._helpers import isolate_appdata

tmp = isolate_appdata("curator_rel_")
ROOT = Path(__file__).resolve().parent.parent
APPDATA = os.environ["LOCALAPPDATA"]

from app import config, database, dbguard, fsutil, ingest, organizer, startup, xmp_writer  # noqa: E402
from app.batch_service import BackupFailed, BatchService  # noqa: E402
from app.database import Database, DatabaseTooNew  # noqa: E402
from app.instance_lock import InstanceLock  # noqa: E402
from app.scanner import scan_folder  # noqa: E402
from app.store import PhotoStore  # noqa: E402


def mk(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def tree(name, n=4):
    base = tmp / name / "Ensaio" / "01 RAW"
    for i in range(1, n + 1):
        mk(base / f"P{i}.JPG", f"jpg{i}".encode() * 50)
        mk(base / f"P{i}.ARW", f"raw{i}".encode() * 80)
    return base


def approved_plan(base):
    sc = [dict(r, decision="Aprovada") for r in scan_folder(str(base))]
    return sc, organizer.build_plan(sc, str(base.parent))


# ============================================================ 1. fsutil: gravação atômica e durável
d = tmp / "fs"
target = d / "a.json"
fsutil.atomic_write_text(target, "antigo")
events, real_fsync, real_replace = [], os.fsync, os.replace
os.fsync = lambda fd: (events.append("fsync"), real_fsync(fd))[1]
os.replace = lambda a, b: (events.append("replace"), real_replace(a, b))[1]
try:
    fsutil.atomic_write_text(target, "novo")
finally:
    os.fsync, os.replace = real_fsync, real_replace
assert events.index("fsync") < events.index("replace"), events          # dados no disco ANTES da troca
assert target.read_text() == "novo"

os.fsync = lambda fd: (_ for _ in ()).throw(OSError(28, "disco cheio"))
try:
    fsutil.atomic_write_text(target, "NUNCA")
    raise SystemExit("deveria falhar")
except OSError:
    pass
finally:
    os.fsync = real_fsync
assert target.read_text() == "novo" and not list(d.glob("*.tmp")), "falha deve manter o arquivo antigo e não deixar .tmp"

mk(d / "x.tmp", b"1")
assert fsutil.sweep_orphans(d, "*.tmp") == [str(d / "x.tmp")] and not (d / "x.tmp").exists()
q = fsutil.quarantine(target, "teste")
assert q and q.exists() and not target.exists() and q.read_text() == "novo"      # preservado, nunca apagado
print("1. gravação atômica: fsync antes do rename; falha mantém o antigo; órfãos varridos; quarentena preserva: OK")

# ============================================================ 2. configurações
sp = config.SETTINGS_PATH
bak = sp.with_name(sp.name + ".bak")
for p in (sp, bak):
    if p.exists():
        p.unlink()
config.save_thresholds(low=5.0, medium=20.0)
config.save_vlm_settings("http://x/v1", "modelo-a", 30)                    # 2ª gravação cria o .bak da 1ª
assert bak.exists() and json.loads(bak.read_text())["sharpness_low"] == 5.0

sp.write_text('{"sharpness_low": 5.0, "sharp', encoding="utf-8")            # arquivo truncado (queda no meio)
data = config._read_settings()
assert data["sharpness_low"] == 5.0, data                                    # voltou da cópia boa
probs = config.settings_problems()
assert probs and "corrompido" in probs[0], probs
assert list(sp.parent.glob("settings.json.corrupt-*")), "original ruim deve ficar guardado"
assert config.settings_problems() == []                                      # avisa uma vez só
assert config.load_thresholds()[0] == 5.0
print("2a. settings corrompido: restaura .bak, preserva o original, avisa uma vez: OK")

for p in (sp, bak):
    if p.exists():
        p.unlink()
sp.write_text("isto não é json", encoding="utf-8")
assert config._read_settings() == {} and config.settings_problems()
assert list(sp.parent.glob("settings.json.corrupt-*"))
config.save_vlm_settings("http://y/v1", "m", 30)
assert json.loads(sp.read_text())["vlm_model"] == "m"
print("2b. settings corrompido sem cópia: padrões COM aviso e original guardado: OK")

config.save_thresholds(low=7.0, medium=30.0)
real_load = config._load_dict
config._load_dict = lambda path: (_ for _ in ()).throw(PermissionError("antivírus segurando o arquivo"))
try:
    assert config._read_settings() == {}                                     # leitura tolera (padrões)...
    try:
        config.save_vlm_settings("http://z", "z", 30)                       # ...mas gravar por cima é RECUSADO
        raise SystemExit("deveria recusar")
    except config.SettingsUnavailable:
        pass
finally:
    config._load_dict = real_load
assert json.loads(sp.read_text())["sharpness_low"] == 7.0, "calibração intacta"
print("2c. settings ilegível por E/S: não sobrescreve a calibração: OK")

errors = []


def hammer(i):
    try:
        for j in range(15):
            config.update_settings(lambda d, k=f"k{i}_{j}": d.__setitem__(k, 1))
    except Exception as exc:                                                 # pragma: no cover
        errors.append(exc)


threads = [threading.Thread(target=hammer, args=(i,)) for i in range(6)]
[t.start() for t in threads]
[t.join() for t in threads]
final = json.loads(sp.read_text())
assert not errors and sum(1 for k in final if k.startswith("k")) == 6 * 15 and final["sharpness_low"] == 7.0
print("2d. 6 threads salvando configurações: nenhuma atualização perdida: OK")

# ============================================================ 3. banco de dados
dbp = tmp / "db" / "curator.sqlite3"
db = Database(dbp)
assert db.conn.execute("PRAGMA synchronous").fetchone()[0] == 2             # FULL
assert db.conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
assert db.quick_check()[0]
db.upsert_analysis({"key": "k1", "stem": "A", "analysis_path": "/a.jpg", "file_mtime": 1.0, "file_size": 1}, commit=True)
db.close()

# 3a. banco novo -> cópia diária única; corrupção -> restaura a cópia boa e preserva o ruim
bdir = tmp / "db" / "bk"
h = dbguard.startup_check(dbp, bdir)
assert h.ok and h.action == "none" and len(dbguard.list_backups(bdir, "inicio")) == 1
assert dbguard.startup_check(dbp, bdir).ok and len(dbguard.list_backups(bdir, "inicio")) == 1    # 1 por dia
raw = dbp.read_bytes()
dbp.write_bytes(b"GARBAGE-" * 64 + raw[512:])                               # cabeçalho destruído
assert not dbguard.check_file(dbp)[0]
h = dbguard.startup_check(dbp, bdir)
assert not h.ok and h.action == "restored" and "danificado" in h.message and Path(h.quarantined).exists()
db = Database(dbp)
assert db.get_many(["k1"])["k1"]["stem"] == "A"
db.close()
print("3a. banco corrompido: restaura a cópia verificada, preserva o ruim, avisa: OK")

dbp.write_bytes(raw[:5000])                                                  # truncado
shutil.rmtree(bdir)
h = dbguard.startup_check(dbp, bdir)
assert h.action == "recreated" and "não havia cópia" in h.message and Path(h.quarantined).exists()
assert Database(dbp).count_photos() == 0
print("3b. banco corrompido sem cópia: recomeça com aviso claro e guarda o original: OK")

# 3c. migração: backup antes, atômica (falha = nada pela metade), concorrente, versão futura
old = tmp / "db" / "old.sqlite3"
conn = sqlite3.connect(old)
conn.execute(database.SCHEMA)
conn.execute("INSERT INTO photos (key, stem) VALUES ('a','A'), ('b','B')")
conn.commit()
conn.close()
real_mig = database.MIGRATIONS
database.MIGRATIONS = {**real_mig, "x;y": "TEXT"}                            # a última migração falha (SQL inválido)
try:
    Database(old)
    raise SystemExit("deveria falhar")
except sqlite3.Error:
    pass
finally:
    database.MIGRATIONS = real_mig
conn = sqlite3.connect(old)
cols = {r[1] for r in conn.execute("PRAGMA table_info(photos)")}
assert "eyes_flag" not in cols and conn.execute("PRAGMA user_version").fetchone()[0] == 0, cols
assert not {"vlm_runs", "app_meta"} & {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
conn.close()
bks = list((old.parent / "db_backups").glob("*_pre_migracao.sqlite3"))
assert bks, "cópia antes da migração"
errs = []


def opener():
    try:
        Database(old).close()
    except Exception as exc:                                                 # pragma: no cover
        errs.append(exc)


ts = [threading.Thread(target=opener) for _ in range(6)]
[t.start() for t in ts]
[t.join() for t in ts]
assert not errs, errs
db = Database(old)
assert db.count_photos() == 2 and db.quick_check()[0]
assert db.conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
db.conn.execute("PRAGMA user_version = 99")
db.close()
try:
    Database(old)
    raise SystemExit("deveria recusar versão futura")
except DatabaseTooNew:
    pass
print("3c. migração: cópia antes, tudo-ou-nada, 6 conexões simultâneas, recusa banco de versão futura: OK")

# ============================================================ 4. organizador
# 4a. falha ao gravar o diário NUNCA apaga o .wal; a recuperação refaz o diário e o desfazer funciona
base = tree("jfail", 3)
sc, plan = approved_plan(base)
jd = tmp / "j_fail"
real_wj = organizer._write_journal
organizer._write_journal = lambda *a, **k: (_ for _ in ()).throw(OSError(28, "disco cheio"))
try:
    res = organizer.execute(plan, journal_dir=jd)
finally:
    organizer._write_journal = real_wj
assert res["done"] == 3 and res["journal_error"] and res["journal"] is None
assert list(jd.glob("*.wal")) and not list(jd.glob("*.json")), "o .wal é a única prova: não pode sumir"
rec = organizer.recover_journals(jd)
assert rec["recovered"] == 3 and not rec["errors"]
jp = organizer.latest_journal(jd)
assert organizer.undo(jp)["restored"] == 3
assert sorted(p.name for p in base.glob("P*")) == sorted(f"P{i}.{e}" for i in range(1, 4) for e in ("JPG", "ARW"))
print("4a. diário não gravado: .wal mantido, erro informado, recuperação refaz e DESFAZER devolve tudo: OK")

# 4b. falha só no checkpoint periódico (25 fotos) não aborta nem some com nada
base = tree("ckpt", 30)
sc, plan = approved_plan(base)
jd = tmp / "j_ckpt"
calls = {"n": 0}


def flaky(path, journal):
    calls["n"] += 1
    if calls["n"] == 1:
        raise OSError(5, "erro de E/S passageiro")
    return real_wj(path, journal)


organizer._write_journal = flaky
try:
    res = organizer.execute(plan, journal_dir=jd)
finally:
    organizer._write_journal = real_wj
assert res["done"] == 30 and res["journal_error"] is None and res["journal"]
assert len(json.loads(Path(res["journal"]).read_text())["entries"]) == 30 and not list(jd.glob("*.wal"))
print("4b. falha passageira no checkpoint do diário: execução completa e diário final íntegro: OK")

# 4c. recuperação ACERTA o banco quando o diário diz 'movida' mas o commit se perdeu; remove .part órfão
base = tree("heal", 4)
sc, plan = approved_plan(base)
hdb = Database(tmp / "heal.sqlite3")
for r in sc:
    hdb.upsert_analysis(r, commit=True)
jd = tmp / "j_heal"
real_discard = organizer._Wal.discard
organizer._Wal.discard = lambda self: self.close()                           # queda entre diário e remoção do .wal
try:
    organizer.execute(plan, journal_dir=jd)                                  # sem db: banco continua nas chaves antigas
finally:
    organizer._Wal.discard = real_discard
assert list(jd.glob("*.wal")) and list(jd.glob("*.json"))
old_keys = [e["key_old"] for e in plan["entries"]]
new_keys = [e["key_new"] for e in plan["entries"]]
assert len(hdb.get_many(old_keys)) == 4 and not hdb.get_many(new_keys)
stray = Path(plan["entries"][0]["files"][0]["dst"] + ".part")
stray.write_bytes(b"meio arquivo")
(jd / "lixo.json.123-1.tmp").write_bytes(b"{")
rec = organizer.recover_journals(jd, db=hdb)
assert rec["healed"] == 4 and rec["recovered"] == 0 and not rec["errors"], rec
assert len(hdb.get_many(new_keys)) == 4 and not hdb.get_many(old_keys)
assert not stray.exists() and not list(jd.glob("*.tmp")) and not list(jd.glob("*.wal"))
assert organizer.recover_journals(jd, db=hdb)["healed"] == 0
print("4c. recuperação acerta banco (idempotente), remove .part e .tmp órfãos: OK")

# 4d. desfazer cancelado mantém o diário; repetir continua; arquivo que já voltou conta como restaurado
base = tree("undo", 4)
sc, plan = approved_plan(base)
jd = tmp / "j_undo"
res = organizer.execute(plan, journal_dir=jd)
jp = Path(res["journal"])
n = {"c": 0}


def cancel_after_two():
    n["c"] += 1
    return n["c"] > 2


r1 = organizer.undo(jp, cancelled=cancel_after_two)
assert r1["cancelled"] and r1["restored"] == 2 and jp.exists() and not jp.with_suffix(".undone.json").exists()
r2 = organizer.undo(jp)
assert r2["restored"] == 4 and r2["failed"] == [] and r2["already"] == 4, r2
assert jp.with_suffix(".undone.json").exists() and not jp.exists()
assert len(list(base.glob("P*"))) == 8
print("4d. desfazer: cancelar mantém o diário, repetir é seguro e idempotente: OK")

# ============================================================ 5. XMP: queda REAL no meio do lote
XMP = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n<x:xmpmeta xmlns:x="adobe:ns:meta/">'
       '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
       'xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:CreatorTool="Teste"/></rdf:RDF></x:xmpmeta>\n'
       '<?xpacket end="w"?>\n').encode("utf-8")


def xmp_setup(name):
    base = tmp / name / "01 RAW"
    recs, original = [], {}
    for i in range(1, 7):
        raw = base / f"P{i}.ARW"
        mk(raw, b"raw")
        sc = raw.with_suffix(".xmp")
        if i in (2, 4, 5):                                                   # estes já têm sidecar (serão ATUALIZADOS)
            mk(sc, XMP)
        recs.append({"key": f"k{i}", "stem": f"P{i}", "raw_path": str(raw), "jpeg_path": None,
                     "analysis_path": str(raw), "decision": "Aprovada"})
        original[sc] = sc.read_bytes() if sc.exists() else None
    return recs, original


def crash_xmp(name):
    recs, original = xmp_setup(name)
    jd, bd = tmp / f"{name}_j", tmp / f"{name}_b"
    child = f"""
import os, sys, json
os.environ['LOCALAPPDATA'] = {APPDATA!r}
sys.path.insert(0, {str(ROOT)!r})
from app import xmp_writer
n = [0]
real = os.replace
def rp(a, b, *k, **kw):
    if str(b).endswith('.xmp'):
        n[0] += 1
        if n[0] == 4: os._exit(9)      # a 4ª troca NUNCA acontece; a intenção dela já está no disco
    return real(a, b, *k, **kw)
os.replace = rp
xmp_writer.export_xmp_batch(json.loads({json.dumps(recs)!r}), journal_dir={str(jd)!r}, backup_root={str(bd)!r})
"""
    r = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True)
    assert r.returncode == 9, (r.returncode, r.stderr)
    return recs, original, jd


recs, original, jd = crash_xmp("xcrash")
assert list(jd.glob("*.xwal")) and not list(jd.glob("*.json")), "queda: só o registro de intenção"
assert organizer.latest_journal(jd) is None                                   # sem recuperação não haveria como desfazer
changed = [p for p, b in original.items() if p.read_bytes() != b] if all(p.exists() for p in original) else None
rec = xmp_writer.recover_wals(jd)
assert rec["recovered"] == 3 and not rec["errors"], rec                        # P1,P2,P3 aplicados; P4 não
jp = organizer.latest_journal(jd)
assert jp and jp.name.endswith("_xmp.json") and len(json.loads(jp.read_text())["entries"]) == 3
assert not list(jd.glob("*.xwal"))
u = xmp_writer.undo_xmp(jp)
assert u["restored"] == 3 and not u["failed"], u
for p, b in original.items():
    assert (p.read_bytes() == b) if b is not None else (not p.exists()), p      # tudo como antes da queda
assert xmp_writer.recover_wals(jd) == {"recovered": 0, "journals": [], "errors": []}
print("5a. queda real no meio do lote de .xmp: diário reconstruído e DESFAZER restaura tudo: OK")

recs, original, jd = crash_xmp("xcrash2")
victim = Path(recs[1]["raw_path"]).with_suffix(".xmp")                         # P2 (já gravado) alterado por outro programa
victim.write_bytes(victim.read_bytes().replace(b"Teste", b"Lightroom"))
rec = xmp_writer.recover_wals(jd)
assert rec["recovered"] == 2 and len(rec["errors"]) == 1 and "P2.xmp" in rec["errors"][0], rec
print("5b. sidecar alterado por terceiros depois da queda: não é tocado e é relatado: OK")

# 5c. diário do XMP não gravado -> .xwal mantido; undo cancelado mantém diário; undo repetido é idempotente
recs, original = xmp_setup("xjf")
jd, bd = tmp / "xjf_j", tmp / "xjf_b"
real_awj = fsutil.atomic_write_json
fsutil.atomic_write_json = lambda *a, **k: (_ for _ in ()).throw(OSError(28, "disco cheio"))
try:
    out = xmp_writer.export_xmp_batch(recs, journal_dir=jd, backup_root=bd)
finally:
    fsutil.atomic_write_json = real_awj
assert out["journal_error"] and not out["journal"] and list(jd.glob("*.xwal"))
assert xmp_writer.recover_wals(jd)["recovered"] == 6
jp = organizer.latest_journal(jd)
k = {"n": 0}
r1 = xmp_writer.undo_xmp(jp, cancelled=lambda: (k.__setitem__("n", k["n"] + 1) or k["n"] > 2))
assert r1["cancelled"] and r1["restored"] == 2 and jp.exists()
r2 = xmp_writer.undo_xmp(jp)
assert r2["restored"] == 6 and not r2["failed"] and r2["already"] == 2 and jp.with_suffix(".undone.json").exists()
for p, b in original.items():
    assert (p.read_bytes() == b) if b is not None else (not p.exists())
ok = xmp_writer.export_xmp_batch(xmp_setup("xok")[0], journal_dir=tmp / "xok_j", backup_root=tmp / "xok_b")
assert ok["journal"] and not list((tmp / "xok_j").glob("*.xwal")) and ok["journal_error"] is None
print("5c. diário XMP não gravado, desfazer cancelado/repetido, execução normal sem .xwal sobrando: OK")

# ============================================================ 6. limpeza sem cópia do banco NÃO acontece
sdb = Database(tmp / "clear.sqlite3")
store = PhotoStore(sdb, config.load_thresholds())
rec = {"key": "z1", "stem": "Z", "analysis_path": "/z.jpg", "file_mtime": 1.0, "file_size": 1, "decision": "Aprovada",
       "decision_source": "manual", "decision_reason": None, "eyes_flag": None}
sdb.upsert_analysis(rec, commit=True)
store.scanned = [dict(rec)]
store.records_by_key = {"z1": dict(rec)}
store.current_folder = "/x"
store.apply_states({"z1": ["Aprovada", "manual", None, None]})
svc = BatchService(store, journal_dir=tmp / "bj", backup_dir=tmp / "bb")
real_bt = sdb.backup_to
sdb.backup_to = lambda p: (_ for _ in ()).throw(OSError(28, "disco cheio"))
try:
    svc.clear({"auto": True, "human": True, "eyes": True, "vlm": True})
    raise SystemExit("deveria recusar")
except BackupFailed:
    pass
finally:
    sdb.backup_to = real_bt
assert store.state("z1")[0] == "Aprovada" and not (tmp / "bj").exists(), "nada pode ter sido alterado"
print("6. limpar avaliações sem conseguir fazer a cópia do banco: recusa e não altera nada: OK")

# ============================================================ 7. ingestão: marcador de ingestão incompleta
card = tmp / "card" / "DCIM"
for i in range(1, 4):
    mk(card / "100" / f"DSC{i:05d}.ARW", os.urandom(200_000))


def iplan(tag):
    return ingest.IngestPlan(source=str(card), roots=[str(tmp / tag / "ssd"), str(tmp / tag / "bk")],
                             project="2026-12-07 - Maria", ensaio="Ensaio 01 - 2026-12-07", require_distinct_disks=False)


p_ok = iplan("ing_ok")
r = ingest.run_ingest(p_ok, ingest.scan_source(str(card)))
assert r.ok and not any((Path(e) / ingest.INCOMPLETE_MARKER).exists() for e in p_ok.ensaio_dirs())
assert ingest.incomplete_marker_for(p_ok.raw_dirs()[0]) is None

p_cancel = iplan("ing_cancel")
r = ingest.run_ingest(p_cancel, ingest.scan_source(str(card)), cancelled=lambda: True)
assert r.cancelled
marker = ingest.incomplete_marker_for(p_cancel.raw_dirs()[0])
assert marker and Path(marker).parent == Path(p_cancel.ensaio_dirs()[0]), marker

child = f"""
import os, sys
os.environ['LOCALAPPDATA'] = {APPDATA!r}
sys.path.insert(0, {str(ROOT)!r})
from app import ingest
p = ingest.IngestPlan(source={str(card)!r}, roots=[{str(tmp / 'ing_crash' / 'ssd')!r}, {str(tmp / 'ing_crash' / 'bk')!r}],
                      project='2026-12-07 - Maria', ensaio='Ensaio 01 - 2026-12-07', require_distinct_disks=False)
real_copy, n = ingest.copy_file, [0]
def copy_then_die(*a, **k):
    n[0] += 1
    if n[0] == 2: os._exit(9)             # queda de energia depois do 1º arquivo, antes do 2º
    return real_copy(*a, **k)
ingest.copy_file = copy_then_die
ingest.run_ingest(p, ingest.scan_source({str(card)!r}))
"""
r = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True)
assert r.returncode == 9, (r.returncode, r.stderr)
crash_raw = tmp / "ing_crash" / "ssd" / "2026-12-07 - Maria" / "Ensaio 01 - 2026-12-07" / "01 RAW"
assert ingest.incomplete_marker_for(crash_raw), "queda real deixa o marcador"
assert not (crash_raw.parent / ingest.MANIFEST_NAME).exists()
only_marker = tmp / "only_marker"
(only_marker / "01 RAW").mkdir(parents=True)
(only_marker / ingest.INCOMPLETE_MARKER).write_text("x")
assert ingest.is_skeleton(only_marker), "marcador sozinho não bloqueia uma nova tentativa"
print("7. ingestão: marcador some só quando verificada; cancelamento e queda real o deixam: OK")

# 7b. o orquestrador avisa ao abrir uma pasta marcada
from app.orchestrator import FlowOrchestrator, RecordingObserver  # noqa: E402
from app.headless import HeadlessRunner  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

odb = Database(tmp / "orch.sqlite3")
ostore = PhotoStore(odb, config.load_thresholds())
obs = RecordingObserver()
runner = HeadlessRunner(workers=1, executor_factory=lambda n: ThreadPoolExecutor(max_workers=n))
flow = FlowOrchestrator(ostore, obs, runner, db=odb)
runner.bind(flow)
mk(crash_raw / "tmpfoto.JPG", b"x" * 100)
flow.open_folder(str(crash_raw))
warns = [e for e in obs.of("notify") if e[0] == "warning" and "Ingestão incompleta" in e[1]]
assert warns and "NÃO foi concluída" in warns[0][2], obs.of("notify")
clean = tmp / "limpa" / "01 RAW"
mk(clean / "a.JPG", b"y" * 100)
obs.events.clear()
flow.open_folder(str(clean))
assert not [e for e in obs.of("notify") if "Ingestão incompleta" in e[1]]
print("7b. abrir pasta de ingestão incompleta avisa; pasta normal não: OK")

# ============================================================ 8. travamento de instância única
lp = tmp / "app.lock"
a, b = InstanceLock(lp), InstanceLock(lp)
assert a.acquire() and not b.acquire(), "segunda instância deve ser recusada"
child_code = f"""
import sys
sys.path.insert(0, {str(ROOT)!r})
from app.instance_lock import InstanceLock
print('ACQ' if InstanceLock({str(lp)!r}).acquire() else 'BUSY', flush=True)
"""
assert subprocess.run([sys.executable, "-c", child_code], capture_output=True, text=True).stdout.strip() == "BUSY"
a.release()
assert b.acquire()
b.release()
holder = subprocess.Popen([sys.executable, "-c", f"""
import sys, time
sys.path.insert(0, {str(ROOT)!r})
from app.instance_lock import InstanceLock
l = InstanceLock({str(lp)!r}); assert l.acquire(); print('HELD', flush=True); time.sleep(60)
"""], stdout=subprocess.PIPE, text=True)
assert holder.stdout.readline().strip() == "HELD"
assert not InstanceLock(lp).acquire()
holder.kill()                                                                # morte brusca: sem "trava velha"
holder.wait()
c = InstanceLock(lp)
assert c.acquire()
c.release()
print("8. instância única: recusa a 2ª, e a trava some sozinha quando o dono morre à força: OK")

# ============================================================ 9. miniatura vazia não conta como análise válida
thumb_ok, thumb_empty = tmp / "t_ok.jpg", tmp / "t_empty.jpg"
thumb_ok.write_bytes(b"jpegdata")
thumb_empty.write_bytes(b"")
rec = {"analysis_path": "/a.jpg", "file_size": 10, "file_mtime": 5.0}
row = {"analysis_version": config.ANALYSIS_VERSION, "analysis_path": "/a.jpg", "file_size": 10, "file_mtime": 5.0,
       "sharpness_score": 1.0, "thumb_path": str(thumb_ok)}
assert PhotoStore.is_fresh(row, rec)
assert not PhotoStore.is_fresh({**row, "thumb_path": str(thumb_empty)}, rec)
assert not PhotoStore.is_fresh({**row, "thumb_path": str(tmp / "nao_existe.jpg")}, rec)
print("9. miniatura de 0 byte (queda de energia) obriga a reanálise em vez de ficar em branco para sempre: OK")

# ============================================================ 10. verificação de partida
pdb = tmp / "start" / "curator.sqlite3"
Database(pdb).close()
cache = tmp / "start" / "cache"
mk(cache / "abc.jpg.123-1.tmp", b"meia miniatura")
sp.write_text("{quebrado", encoding="utf-8")
if bak.exists():
    bak.unlink()
rep = startup.run_startup_checks(pdb, tmp / "start" / "bk", cache)
assert rep.orphans_removed == 1 and rep.messages and "configurações" in rep.messages[0], rep.messages
pdb.write_bytes(b"NOT A DATABASE" * 500)
rep = startup.run_startup_checks(pdb, tmp / "start" / "bk", cache)
assert rep.db.action in ("restored", "recreated") and any("banco de dados" in m for m in rep.messages)
print("10. partida: banco ruim tratado, configuração corrompida avisada, temporários removidos: OK")

print("RELIABILITY OK")
