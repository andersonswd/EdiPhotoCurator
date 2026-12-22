"""Etapa 4 — camada de orquestração em Python puro. NÃO importa Qt (verificado no teste 0).
python -m tests.test_orchestrator"""
import logging
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ---- 0. o módulo (e tudo que ele importa) não carrega Qt
out = subprocess.run(
    [sys.executable, "-c",
     "import sys; import app.orchestrator; "
     "print(any(m == 'PySide6' or m.startswith('PySide6.') for m in sys.modules))"],
    cwd=ROOT, capture_output=True, text=True)
assert out.stdout.strip() == "False", out.stdout + out.stderr
print("0. app.orchestrator não carrega Qt: OK")

logging.getLogger("app").addHandler(logging.NullHandler())   # silencia o traceback esperado dos testes 3 e 8
from app.orchestrator import (FlowOrchestrator, FlowState, RecordingObserver, RecordingRunner)  # noqa: E402


class FakeStore:
    def __init__(self, scanned=()):
        self.current_folder = None
        self.scanned = []
        self.records_by_key = {}
        self._disk = list(scanned)

    def load(self, scanned):
        self.scanned = list(scanned)
        self.records_by_key = {}

    def pending(self, reanalyze_all=False):
        if reanalyze_all:
            return list(self.scanned)
        return [r for r in self.scanned if r["key"] not in self.records_by_key]

    def add_analysis(self, result):
        self.records_by_key[result["key"]] = result


def photos(n):
    return [{"key": f"k{i}"} for i in range(n)]


class FakeOrganizer:
    def __init__(self):
        self.journal = None
        self.data = {}
        self.recover = {"recovered": 0, "duplicates": []}
        self.undone = []

    def latest_journal(self): return self.journal
    def default_destination_root(self, folder): return f"{folder}/dest"
    def describe_journal(self, j): return self.data

    def recover_journals(self, db=None):
        if isinstance(self.recover, Exception):
            raise self.recover
        return self.recover

    def undo(self, journal, progress, cancelled, db):
        self.undone.append(journal)
        return {"restored": 1, "failed": []}


class FakeXmp:
    def undo_xmp(self, journal, progress, cancelled):
        return {"restored": 2, "failed": []}


def make(n=4, auto_confirm=True):
    store = FakeStore()
    obs, run, org = RecordingObserver(auto_confirm), RecordingRunner(), FakeOrganizer()
    flow = FlowOrchestrator(store, obs, run, db="db", scan=lambda folder: photos(n),
                            organizer_api=org, xmp_api=FakeXmp(), journal_dir="J")
    return flow, store, obs, run, org


# ---- 1. estado inicial e controles com nada carregado
flow, store, obs, run, org = make()
c = flow.controls()
assert flow.state is FlowState.IDLE and not flow.is_busy
assert c.ingest_enabled and c.choose_enabled and c.reanalyze_enabled and c.undo_enabled
assert not (c.analyze_enabled or c.auto_triage_enabled or c.vlm_enabled or c.finalize_enabled)
assert c.analyze_label == "Tudo analisado" and not c.progress_visible and not c.cancel_visible
print("1. estado inicial: OK")

# ---- 2. abrir pasta: LOADING -> IDLE, eventos na ordem, resumo e status
s = flow.open_folder("/tmp/ensaio")
assert s.scanned == 4 and s.analyzed == 0 and s.pending == 4 and store.current_folder == "/tmp/ensaio"
names = obs.names()
assert names.index("on_folder_opening") < names.index("on_folder_loaded"), names
states = [e[1].state for e in obs.events if e[0] == "on_state_changed"]
assert states == [FlowState.LOADING, FlowState.IDLE], states
assert obs.of("on_status")[-1][0].startswith("4 fotografias encontradas (0 já analisadas, 4 pendentes")
c = flow.controls()
assert c.analyze_enabled and c.analyze_label == "Analisar (4)" and c.finalize_enabled and not c.vlm_enabled
print("2. open_folder: transições, eventos e controles: OK")

# ---- 3. falha ao ler a pasta: volta a IDLE, restaura a pasta anterior, avisa (não engole)
flow2, store2, obs2, *_ = make()
flow2.open_folder("/ok")
flow2._scan = lambda folder: (_ for _ in ()).throw(PermissionError("sem acesso"))
assert flow2.open_folder("/ruim") is None
assert flow2.state is FlowState.IDLE and store2.current_folder == "/ok"
assert obs2.of("notify")[-1][0] == "warning" and "sem acesso" in obs2.of("notify")[-1][2]
print("3. open_folder com falha: estado e pasta preservados, aviso: OK")

# ---- 4. análise: início, travas, lotes de atualização, fim, triagem opcional, reanalisar volta a falso
flow.set_reanalyze(True)
assert flow.controls().analyze_label == "Reanalisar tudo (4)" and flow.controls().reanalyze_checked
flow.set_reanalyze(False)
obs.events.clear()
assert flow.start_analysis() is True
assert flow.state is FlowState.ANALYZING and run.analysis_jobs == [photos(4)]
assert obs.of("on_analysis_started") == [(4,)]
c = flow.controls()
assert not (c.ingest_enabled or c.choose_enabled or c.analyze_enabled or c.auto_triage_enabled
            or c.finalize_enabled or c.undo_enabled or c.vlm_enabled or c.reanalyze_enabled)
assert c.cancel_visible and c.cancel_enabled and c.progress_visible and c.analyze_label is None
# tudo que inicia outra tarefa é recusado
assert flow.start_analysis() is False and flow.open_folder("/x") is None
assert flow.request_ingest() is False and flow.request_undo() is False
assert flow.request_auto_triage() is False and flow.prepare_finalize() is None and not flow.can_toggle_vlm()
assert flow.request_triage_action() is False and "Espere" in obs.of("on_status")[-1][0] and flow.triage is None
flow.analysis_progress(1, 4, "a.jpg")
assert obs.of("on_progress")[-1] == ("analysis", 1, 4) and "Analisando 1/4: a.jpg" in obs.of("on_status")[-1][0]
flow.cancel_analysis(); flow.cancel_analysis()
assert run.cancel_calls == 1 and flow.cancel_requested and not flow.controls().cancel_enabled
refreshes = len(obs.of("refresh_results"))
for i in range(4):
    flow.analysis_result({"key": f"k{i}"})
assert len(obs.of("refresh_results")) == refreshes + 1, "só a primeira foto atualiza (lote de 8)"
flow.analysis_failed("k9: erro")
flow.analysis_finished(cancelled=False)
assert flow.state is FlowState.IDLE and not flow.cancel_requested and not flow.reanalyze_all
out = obs.of("on_analysis_finished")[-1][0]
assert out.total == 4 and not out.cancelled and out.errors == ("k9: erro",)
assert obs.of("schedule_auto_triage") == [], "sem pedido de triagem"
flow.analysis_finished(False)                       # idempotente: ignorada fora de ANALYZING
assert len(obs.of("on_analysis_finished")) == 1
assert flow.controls().analyze_label == "Tudo analisado" and flow.controls().auto_triage_enabled
print("4. análise: travas, lotes, cancelar, fim e idempotência: OK")

# ---- 5. ingestão: abre a pasta, analisa e agenda a Auto-Triagem só se concluiu sem cancelar
flow, store, obs, run, org = make()
assert flow.ingest_completed({"raw": "/ssd/ensaio/01 RAW", "ensaio": "/ssd/ensaio", "analyze": True, "triage": True})
assert flow.state is FlowState.ANALYZING and flow.triage_after_analysis and flow.in_ingest_session()
assert flow.prepare_finalize() is None
for i in range(4):
    flow.analysis_result({"key": f"k{i}"})
flow.analysis_finished(False)
assert obs.of("schedule_auto_triage") == [()] and not flow.triage_after_analysis
assert flow.prepare_finalize().default_mode == "move"
flow, store, obs, run, org = make()
flow.ingest_completed({"raw": "/r", "ensaio": "/e", "analyze": True, "triage": True})
flow.analysis_finished(cancelled=True)              # cancelada: não sugere triagem
assert obs.of("schedule_auto_triage") == [] and not flow.triage_after_analysis
flow, store, obs, run, org = make()
assert flow.ingest_completed({"raw": "/r", "ensaio": "/e", "analyze": False, "triage": True}) is False
assert flow.state is FlowState.IDLE and run.analysis_jobs == [] and not flow.triage_after_analysis
assert flow.prepare_finalize().default_mode == "move"
store.current_folder = "/outra"
assert flow.prepare_finalize().default_mode is None
print("5. pós-ingestão -> pasta -> análise -> triagem opcional; modo do Finalizar: OK")

# ---- 6. IA Local: fica ativa para parar, bloqueia o resto e libera no fim sem trocar nada
flow, store, obs, run, org = make()
flow.open_folder("/p")
for i in range(4):
    flow.analysis_result({"key": f"k{i}"})
assert flow.can_toggle_vlm()
flow.vlm_started(4)
c = flow.controls()
assert flow.state is FlowState.VLM and c.vlm_enabled and c.vlm_label == "Parar VLM" and c.progress_visible
assert not (c.analyze_enabled or c.auto_triage_enabled or c.finalize_enabled or c.choose_enabled)
assert flow.can_toggle_vlm() and flow.start_analysis() is False
flow.vlm_progress(2, 4)
assert obs.of("on_progress")[-1] == ("vlm", 2, 4)
flow.vlm_finished({"status_line": "IA concluída", "report": "R"})
assert flow.state is FlowState.IDLE and obs.of("show_report")[-1] == ("Relatório da IA Local", "R")
assert obs.of("on_status")[-1] == ("IA concluída",) and flow.controls().vlm_label == "IA Local (VLM)"
print("6. IA Local: estados e controles: OK")

# ---- 7. desfazer: sem diário, cópia, recusa, XMP e movimentação com confirmação
flow, store, obs, run, org = make(auto_confirm=False)
flow.open_folder("/p")
assert flow.request_undo() is False and obs.of("notify")[-1][2] == "Não há organização para desfazer."
org.journal = "j.json"
org.data = {"kind": "organize", "mode": "copy", "entries": [1], "created": "2026-12-07T10:00:00"}
assert flow.request_undo() is False and "CÓPIA" in obs.of("notify")[-1][2]
org.data = {"mode": "move", "entries": [1, 2], "created": "2026-12-07T10:00:00", "dest_root": "/dest"}
assert flow.request_undo() is False and run.undo_tasks == [] and flow.state is FlowState.IDLE   # recusou
assert "devolver 2 fotos" in obs.of("confirm")[-1][1] and "2026-12-07 10:00:00" in obs.of("confirm")[-1][1]
obs.auto_confirm = True
assert flow.request_undo() is True and flow.state is FlowState.UNDOING
c = flow.controls()
assert c.progress_visible and not (c.undo_enabled or c.finalize_enabled or c.vlm_enabled or c.choose_enabled)
assert run.undo_tasks[0](lambda *a: None, lambda: False, "db") == {"restored": 1, "failed": []} and org.undone == ["j.json"]
flow.undo_progress(1, 2, "f.jpg")
assert "Restaurando 1/2: f.jpg" in obs.of("on_status")[-1][0]
loads = len(obs.of("on_folder_loaded"))
flow.undo_finished({"restored": 2, "failed": ["x.jpg"]})
assert flow.state is FlowState.IDLE and "2 itens restaurados." in obs.of("notify")[-1][2]
assert "1 NÃO foram restaurados" in obs.of("notify")[-1][2] and len(obs.of("on_folder_loaded")) == loads + 1
org.data = {"kind": "xmp", "entries": [1], "created": "2026-12-07T10:00:00"}
assert flow.request_undo() is True and "sidecars .xmp" in obs.of("confirm")[-1][1]
assert run.undo_tasks[-1](None, None, None) == {"restored": 2, "failed": []}
flow.undo_finished(None)                            # terminou sem resultado: erro visível, não trava
assert flow.state is FlowState.IDLE and "sem devolver resultado" in obs.of("notify")[-1][2]
flow.undo_finished({"restored": 0, "failed": []})   # idempotente fora de UNDOING
print("7. desfazer: preparação, confirmação, execução e término: OK")

# ---- 8. diário ilegível e falha ao iniciar tarefas viram avisos, não exceções soltas
org.describe_journal = lambda j: (_ for _ in ()).throw(ValueError("json quebrado"))
assert flow.request_undo() is False and "json quebrado" in obs.of("notify")[-1][2] and flow.state is FlowState.IDLE
flow, store, obs, run, org = make()
flow.open_folder("/p")
run.run_analysis = lambda todo: (_ for _ in ()).throw(RuntimeError("pool não sobe"))
assert flow.start_analysis() is False and flow.state is FlowState.IDLE and "pool não sobe" in obs.of("notify")[-1][2]
print("8. falhas ao iniciar viram aviso e o estado volta a IDLE: OK")

# ---- 9. recuperação na partida: sucesso, duplicatas e falha visível (log + status + aviso adiado)
flow, store, obs, run, org = make()
assert flow.recover_interrupted_runs().recovered == 0 and obs.of("notify") == []
org.recover = {"recovered": 3, "duplicates": ["a", "b"]}
rep = flow.recover_interrupted_runs()
assert rep.recovered == 3 and rep.duplicates == ("a", "b")
level, title, text, defer = obs.of("notify")[-1]
assert (level, title, defer) == ("info", "Organização interrompida", True) and "3 foto(s)" in text and "2 arquivo(s)" in text
records = []
h = logging.Handler(); h.emit = records.append
logging.getLogger("app").addHandler(h)
org.recover = PermissionError("diário bloqueado")
rep = flow.recover_interrupted_runs()
assert rep.error == "PermissionError: diário bloqueado"
level, title, text, defer = obs.of("notify")[-1]
assert level == "warning" and defer and "diário bloqueado" in text and "J" in text
assert any(r.levelno >= logging.ERROR and r.exc_info for r in records)
assert "falhou" in obs.of("on_status")[-1][0]
print("9. recuperação: sucesso, duplicatas e falha visível: OK")

# ---- 10. snapshot serializável e fechamento
flow, store, obs, run, org = make()
flow.open_folder("/p")
d = flow.snapshot().to_dict()
assert d["state"] == "idle" and d["scanned"] == 4 and d["pending"] == 4 and d["controls"]["analyze_enabled"]
flow.start_analysis()
assert flow.snapshot().to_dict()["pending"] is None and flow.snapshot().to_dict()["state"] == "analyzing"
flow.close()
n = len(obs.events)
flow.analysis_finished(False); flow.undo_finished(None); flow.vlm_finished({"status_line": "x", "report": "y"})
assert len(obs.events) == n and flow.state is FlowState.ANALYZING, "eventos tardios são ignorados após close()"
print("10. snapshot (to_dict) e close(): OK")
# ---- 11. Finalizar: estado ORGANIZING, andamento, resumo, releitura da pasta e idempotência
from app import finalize_rules  # noqa: E402

flow, store, obs, run, org = make()
assert flow.prepare_finalize() is None                           # nada carregado
flow.open_folder("/p")
plan = flow.prepare_finalize()
assert plan.folder == "/p" and plan.default_dest == "/p/dest" and plan.default_mode is None


def proposal(task=lambda progress, cancelled, db: {"done": 2, "failed": []}, status="ready"):
    return finalize_rules.Proposal(status, "confirm" if status == "ready" else "info", "t", "x", kind="move",
                                   dest_root="/d", task=task if status == "ready" else None)


assert flow.start_finalize(proposal(status="nothing")) is False and flow.state is FlowState.IDLE   # só `ready` executa
assert flow.start_finalize(proposal()) is True and flow.state is FlowState.ORGANIZING
assert run.organize_tasks[0](None, None, None) == {"done": 2, "failed": []}
c = flow.controls()
assert not (c.ingest_enabled or c.choose_enabled or c.analyze_enabled or c.finalize_enabled or c.undo_enabled
            or c.vlm_enabled or c.auto_triage_enabled) and not c.progress_visible      # (o diálogo tem barra própria)
busy_msgs = (flow.start_analysis(), flow.open_folder("/x"), flow.request_undo(), flow.start_finalize(proposal()),
             flow.prepare_finalize(), flow.request_auto_triage())
assert busy_msgs == (False, None, False, False, None, False)
refused = flow.evaluate_finalize(finalize_rules.FinalizeOptions("move", "/d"))
assert refused.status == "busy" and not refused.ready
flow.organize_progress(1, 2, "a.jpg")
assert obs.of("on_organize_progress")[-1] == (1, 2, "a.jpg")
flow.cancel_organize(); assert run.organize_stops == 1
loads = len(obs.of("on_folder_loaded"))
flow.organize_finished({"done": 2, "failed": []})
assert flow.state is FlowState.IDLE and obs.of("on_organize_finished")[-1][0].organized
assert len(obs.of("on_folder_loaded")) == loads + 1, "arquivos organizados: a pasta é relida"
flow.organize_finished({"done": 9, "failed": []})                # idempotente fora de ORGANIZING
assert len(obs.of("on_organize_finished")) == 1
flow.cancel_organize(); assert run.organize_stops == 1
flow.start_finalize(proposal()); loads = len(obs.of("on_folder_loaded"))
flow.organize_finished({"error": "disco cheio"})                  # erro: resumo de erro, sem reler a pasta
sm = obs.of("on_organize_finished")[-1][0]
assert not sm.ok and "disco cheio" in sm.text and len(obs.of("on_folder_loaded")) == loads and flow.state is FlowState.IDLE
flow.start_finalize(proposal()); flow.organize_finished(None)     # terminou sem resultado: erro visível, não trava
assert not obs.of("on_organize_finished")[-1][0].ok and flow.state is FlowState.IDLE
run.run_organize = lambda task: (_ for _ in ()).throw(RuntimeError("sem thread"))
assert flow.start_finalize(proposal()) is False and flow.state is FlowState.IDLE and "sem thread" in obs.of("notify")[-1][2]
print("11. Finalizar no orquestrador: ORGANIZING, andamento, resumo, releitura, falhas: OK")
# ---- 12. Ingestão: estado INGESTING, travas, andamento, resumo, configurações e falhas
from app import ingest as real_ingest  # noqa: E402
from app import ingest_rules  # noqa: E402


class FakeIngest:
    def __init__(self):
        self.errors, self.ejected = [], []

    def __getattr__(self, name):
        return getattr(real_ingest, name)

    def scan_source(self, source): return [("a.ARW", 1024 ** 3, 1)]
    def check_plan(self, plan, files): return self.errors, []
    def eject(self, drive): self.ejected.append(drive); return True, "ejetado"


saved = []
fi = FakeIngest()
store12 = FakeStore(); obs12, run12 = RecordingObserver(), RecordingRunner()
flow = FlowOrchestrator(store12, obs12, run12, db="db", scan=lambda f: photos(2), organizer_api=FakeOrganizer(),
                        xmp_api=FakeXmp(), journal_dir="J", ingest_api=fi,
                        save_settings=lambda roots, analyze, triage: saved.append((roots, analyze, triage)))
form = ingest_rules.IngestForm(card_source="/cartao/DCIM", roots=("/ssd", "/bkp"), novo=True, name="Maria",
                               date="2026-12-07")
bad = flow.evaluate_ingest(ingest_rules.IngestForm(**{**form.__dict__, "name": ""}))
assert bad.status == "invalid" and not bad.ready
fi.errors = ["destino bloqueado"]
assert flow.evaluate_ingest(form).status == "blocked"
fi.errors = []
proposal = flow.evaluate_ingest(form)
assert proposal.ready and flow.state is FlowState.IDLE
assert flow.start_ingest(ingest_rules.IngestProposal("invalid", "x")) is False and not run12.ingest_jobs
assert flow.start_ingest(proposal, analyze=True, triage=False) is True and flow.state is FlowState.INGESTING
assert saved == [(["/ssd", "/bkp"], True, False)] and run12.ingest_jobs[0][0] is proposal.plan
c = flow.controls()
assert not (c.ingest_enabled or c.choose_enabled or c.analyze_enabled or c.finalize_enabled or c.undo_enabled
            or c.vlm_enabled) and not c.progress_visible                      # (o diálogo tem barra própria)
assert (flow.start_analysis(), flow.open_folder("/x"), flow.request_ingest(), flow.request_undo(),
        flow.start_ingest(proposal), flow.prepare_finalize()) == (False, None, False, False, False, None)
assert flow.evaluate_ingest(form).status == "busy"
flow.ingest_progress("Copiando", 5, 10, "a.ARW"); flow.ingest_log("linha")
assert obs12.of("on_ingest_progress")[-1] == ("Copiando", 5, 10, "a.ARW") and obs12.of("on_ingest_log")[-1] == ("linha",)
flow.cancel_ingest(); assert run12.ingest_stops == 1
flow.ingest_finished(real_ingest.IngestResult(ok=True, ssd_ok=True, message="OK", ssd_raw="/raw", ssd_ensaio="/e", seconds=65))
sm = obs12.of("on_ingest_finished")[-1][0]
assert flow.state is FlowState.IDLE and sm.ok and sm.ssd_raw == "/raw" and "Duração: 00:01:05" in sm.box_text
flow.ingest_finished(None); flow.ingest_progress("x", 1, 1, "y"); flow.cancel_ingest()      # idempotentes fora de INGESTING
assert len(obs12.of("on_ingest_finished")) == 1 and len(obs12.of("on_ingest_progress")) == 1 and run12.ingest_stops == 1
flow.start_ingest(proposal); flow.ingest_finished(None)                                       # sem resultado: erro visível
assert not obs12.of("on_ingest_finished")[-1][0].ok and "sem devolver resultado" in obs12.of("on_ingest_finished")[-1][0].message
assert flow.state is FlowState.IDLE
run12.run_ingest = lambda plan, files: (_ for _ in ()).throw(RuntimeError("sem thread"))
assert flow.start_ingest(proposal) is False and flow.state is FlowState.IDLE and "sem thread" in obs12.of("notify")[-1][2]
assert flow.eject_card(type("C", (), {"drive": "E:"})()) == (True, "ejetado") and fi.ejected == ["E:"]
flow2 = FlowOrchestrator(store12, RecordingObserver(), RecordingRunner(), ingest_api=fi,
                         save_settings=lambda *a: (_ for _ in ()).throw(OSError("somente leitura")))
assert flow2.start_ingest(proposal) is True            # preferência não salva não impede a cópia
print("12. Ingestão no orquestrador: INGESTING, travas, andamento, resumo, configurações, falhas: OK")
print("ORCHESTRATOR OK")
