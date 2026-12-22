"""Etapa 4 — fluxo COMPLETO sem Qt: ingestão -> pasta -> análise real -> Auto-Triagem sugerida.
Usa HeadlessRunner (síncrono) e RecordingObserver. Rode: python -m tests.test_headless_flow"""
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="curator_headless_"))
os.environ["LOCALAPPDATA"] = str(tmp / "appdata")

import cv2
import numpy as np
from PIL import Image

from app.config import load_thresholds
from app.database import Database
from app.batch_service import BatchService
from app.headless import HeadlessRunner
from app.scanner import scan_folder
from app.orchestrator import FlowOrchestrator, FlowState, RecordingObserver
from app.store import PhotoStore

folder = tmp / "ensaio" / "01 RAW"
folder.mkdir(parents=True)
for i in range(1, 7):
    img = cv2.resize(np.random.default_rng(i).integers(0, 255, (60, 90, 3), dtype=np.uint8), (900, 600),
                     interpolation=cv2.INTER_NEAREST)
    Image.fromarray(img).save(folder / f"DSC{i:05d}.JPG", quality=90)

db = Database()
store = PhotoStore(db, load_thresholds())
obs = RecordingObserver()
runner = HeadlessRunner(workers=2, executor_factory=lambda n: ThreadPoolExecutor(max_workers=n))
flow = FlowOrchestrator(store, obs, runner, db=db, batch=BatchService(store))
runner.bind(flow)

# 1. um único pedido faz o fluxo inteiro (a análise roda síncrona dentro de start_analysis)
started = flow.ingest_completed({"raw": str(folder), "ensaio": str(folder.parent), "analyze": True, "triage": True})
assert started and flow.state is FlowState.IDLE and not flow.errors, flow.errors
assert len(store.records_by_key) == 6 and flow.snapshot().analyzed == 6 and flow.snapshot().pending == 0
names = obs.names()
assert names.index("on_folder_loaded") < names.index("on_analysis_started") < names.index("on_analysis_finished")
assert names.index("on_analysis_finished") < names.index("schedule_auto_triage"), names
assert obs.of("on_status")[-1] == ("Análise concluída. Revise as sugestões antes de finalizar.",)
assert obs.of("on_progress")[-1] == ("analysis", 6, 6)
print("1. ingestão -> pasta -> análise real -> triagem sugerida, sem Qt: OK")

# 2. tudo analisado: reabrir não tem pendências; 'Reanalisar tudo' refaz e volta ao normal
s = flow.open_folder(str(folder))
assert s.analyzed == 6 and s.pending == 0 and flow.controls().analyze_label == "Tudo analisado"
flow.set_reanalyze(True)
assert flow.controls().analyze_label == "Reanalisar tudo (6)"
assert flow.start_analysis() and flow.state is FlowState.IDLE and not flow.reanalyze_all
assert len(store.records_by_key) == 6
print("2. reabrir e reanalisar tudo: OK")

# 3. Finalizar de ponta a ponta sem Qt: decidir -> avaliar -> confirmar -> mover -> relê a pasta -> desfazer
from app.finalize_rules import FinalizeOptions

for i, key in enumerate(list(store.records_by_key)):
    store.set_decision(key, "Aprovada" if i < 2 else "Rejeitada" if i < 4 else "Pendente")
store.load(scan_folder(str(folder)))                               # decisões persistidas voltam junto com as fotos
dest = tmp / "ensaio"
plan = flow.prepare_finalize()
assert plan.default_dest == str(dest) and plan.default_mode == "move"          # (pasta do ensaio ingerido)
proposal = flow.evaluate_finalize(FinalizeOptions(mode="move", dest=str(dest)))
assert proposal.ready and "MOVER" in proposal.text, proposal
obs.events.clear()
assert flow.start_finalize(proposal) is True and flow.state is FlowState.IDLE   # síncrono: já concluiu
summary = obs.of("on_organize_finished")[-1][0]
assert summary.ok and summary.organized and "4 fotos organizadas" in summary.text, summary
assert len(list((dest / "01 RAW" / "Selecionadas").glob("*.JPG"))) == 2
assert len(list((dest / "01 RAW" / "Reprovadas").glob("*.JPG"))) == 2
assert len(list(folder.glob("*.JPG"))) == 2                         # as 2 pendentes ficaram onde estavam
names = obs.names()
assert names.index("on_organize_finished") < names.index("on_folder_loaded"), names   # releu a pasta depois
obs.auto_confirm = True                                                       # a automação confirma sozinha
assert flow.request_undo() is True and flow.state is FlowState.IDLE
assert len(list(folder.glob("*.JPG"))) == 6 and not list((dest / "01 RAW" / "Selecionadas").glob("*"))
print("3. Finalizar -> mover -> relê -> desfazer, sem Qt: OK")

# 4. Ingestão de ponta a ponta sem Qt: avaliar -> confirmar -> copiar SSD+backup -> abrir o ensaio -> analisar
from app import ingest
from app.ingest_rules import IngestForm

_check = ingest.check_plan                                         # (mesmo disco no teste: relaxa só a regra de discos distintos)
ingest.check_plan = lambda plan, files: (setattr(plan, "require_distinct_disks", False), _check(plan, files))[1]
card = tmp / "cartao" / "DCIM"; card.mkdir(parents=True)
for i in range(1, 4):
    Image.fromarray(np.random.default_rng(10 + i).integers(0, 255, (60, 90, 3), dtype=np.uint8)).resize((900, 600)).save(card / f"DSC{i:05d}.JPG", quality=90)
    (card / f"DSC{i:05d}.ARW").write_bytes(bytes([i]) * 50_000)
ssd, bkp = str(tmp / "D" / "AA Fotos"), str(tmp / "F" / "AA Fotos")
iform = IngestForm(card_source=str(card), roots=(ssd, bkp), novo=True, name="Joana", date="2026-12-07", tipo="Externo")
iprop = flow.evaluate_ingest(iform)
assert iprop.ready and iprop.card_text.startswith("6 arquivos"), iprop
obs.events.clear()
assert flow.start_ingest(iprop, analyze=True, triage=False) is True and flow.state is FlowState.IDLE   # síncrono: já concluiu
isum = obs.of("on_ingest_finished")[-1][0]
assert isum.ok and isum.ssd_ok and "Duração:" in isum.box_text, isum
assert obs.of("on_ingest_progress") and obs.of("on_ingest_log")
for root in (ssd, bkp):
    assert len(list(Path(root).rglob("DSC*"))) == 6, root
assert flow.ingest_completed({"raw": isum.ssd_raw, "ensaio": isum.ssd_ensaio, "analyze": True, "triage": False})
assert flow.snapshot().scanned == 3 and flow.snapshot().analyzed == 3 and flow.snapshot().in_ingest_session
print("4. Ingestão -> cópia SSD+backup -> abrir -> analisar, sem Qt: OK")
ingest.check_plan = _check

# 5. Triagem em lote sem Qt (BatchService real): plano -> confirmação (a automação decide) -> aplicar -> desfazer
assert flow.request_triage_action() is True and flow.triage is not None
proposal = flow.triage.plan_auto()
assert proposal.ready and proposal.total == 3 and sum(proposal.stats.values()) == len(proposal.plan), proposal
outcome = flow.triage.apply_auto(proposal)
assert outcome.changed and outcome.show_grid and "Auto-Triagem aplicada" in outcome.message
assert sum(1 for r in store.records_by_key.values() if r.get("decision_source") == "auto") == len(proposal.plan)
assert flow.triage.plan_auto().status == "nothing"                           # idempotente: nada novo a sugerir
undo = flow.triage.plan_undo()
assert undo.ready and flow.triage.apply_undo(undo).changed
assert all(r.get("decision_source") != "auto" for r in store.records_by_key.values())
print("5. Triagem em lote (plano -> aplicar -> desfazer), sem Qt: OK")
# 6. nada disso carregou Qt (nem o orquestrador, nem o runner, nem a análise real)
assert not any(m == "PySide6" or m.startswith("PySide6.") for m in sys.modules), "o fluxo carregou Qt"
print("6. fluxo completo (ingestão, análise, triagem, Finalizar) sem carregar Qt: OK")
print("HEADLESS FLOW OK")
