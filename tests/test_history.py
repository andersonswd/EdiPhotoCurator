"""0.12 — Histórico de relatórios (sem Qt). python -m tests.test_history"""
import json
from datetime import datetime, timedelta
from pathlib import Path

from tests._helpers import isolate_appdata

tmp = isolate_appdata("curator_hist_")

from app import history as H  # noqa: E402
from app.history import HistoryStore, ensaio_of, one_line  # noqa: E402

t0 = datetime(2026, 12, 21, 10, 0, 0)
ticks = iter(t0 + timedelta(minutes=i) for i in range(10_000))
clock = lambda: next(ticks)  # noqa: E731
path = tmp / "h" / "historico.jsonl"

# 1. grava, ordena (mais nova primeiro) e SOBREVIVE a um novo objeto (= fechar e abrir o programa)
h = HistoryStore(path, clock=clock)
h.record("ingestao", "Ingestão", "Cartão copiado.\nDetalhes...", folder=r"/x/Ensaio A/01 RAW", level="info")
h.record("triagem", "Auto-Triagem", "42 aprovadas, 18 reprovadas", folder="/x/Ensaio A/01 RAW/Selecionadas")
h.record("ia", "Relatório da IA Local", "Relatório\ncompleto", folder="/x/Ensaio B", summary="12 sugestões", level="warning")
h.record("aviso", "Partida", "Banco restaurado", level="error")            # geral (sem pasta)
h2 = HistoryStore(path, clock=clock)
es = h2.entries()
assert [e.kind for e in es] == ["aviso", "ia", "triagem", "ingestao"], [e.kind for e in es]
assert es[0].level == "error" and es[1].level == "warning" and es[1].summary == "12 sugestões"
assert es[3].summary == "Cartão copiado." and es[3].text.startswith("Cartão copiado.\nDetalhes")
assert h2.count() == 4
print("1. relatórios gravados, ordenados e persistentes entre aberturas: OK")

# 2. ensaio é a chave: 01 RAW e 01 RAW\Selecionadas pertencem ao MESMO ensaio
assert ensaio_of("/x/Ensaio A/01 RAW/Selecionadas") == ensaio_of("/x/Ensaio A") == str(Path("/x/Ensaio A"))
assert ensaio_of("") == "" and ensaio_of(None) == ""
a = h2.entries(folder="/x/Ensaio A/01 RAW")
assert [e.kind for e in a] == ["aviso", "triagem", "ingestao"], "mesmo ensaio + gerais; sem o do ensaio B"
assert [e.kind for e in h2.entries(folder="/x/Ensaio A", include_general=False)] == ["triagem", "ingestao"]
assert [e.kind for e in h2.entries(kind="ia")] == ["ia"]
assert h2.folders() == [str(Path("/x/Ensaio B")), str(Path("/x/Ensaio A"))]
print("2. filtro por ensaio (RAW e Selecionadas juntos), por tipo e entradas gerais: OK")

# 3. queda no meio da gravação: linha cortada é ignorada e a PRÓXIMA entrada não se cola nela
with open(path, "ab") as f:
    f.write(b'{"id": "x", "when": "2026-12-2')                              # sem quebra de linha
assert len(HistoryStore(path).entries()) == 4
h3 = HistoryStore(path, clock=clock)
assert h3.record("desfazer", "Desfazer", "3 restauradas") is not None
assert [e.kind for e in HistoryStore(path).entries()][0] == "desfazer" and HistoryStore(path).count() >= 5
assert len(HistoryStore(path).entries()) == 5, "a entrada nova não pode se perder junto com a linha cortada"
print("3. linha cortada por queda: ignorada, e a próxima entrada fica íntegra: OK")

# 4. registrar nunca derruba o fluxo; ouvinte ruim não atrapalha
bad = HistoryStore(tmp / "h")                                                  # caminho é uma PASTA
assert bad.record("aviso", "x", "y") is None
seen = []
h3.listeners += [lambda e: (_ for _ in ()).throw(RuntimeError("ouvinte ruim")), seen.append]
assert h3.record("aviso", "ok", "texto") is not None and len(seen) == 1
print("4. falha ao gravar não levanta exceção; ouvinte com erro não impede os demais: OK")

# 5. limite: o arquivo não cresce para sempre
small = HistoryStore(tmp / "h2" / "h.jsonl", max_entries=10, clock=clock, slack=0)
for i in range(25):
    small.record("aviso", f"t{i}", f"texto {i}")
ids = [e.title for e in HistoryStore(tmp / "h2" / "h.jsonl").entries()]
assert len(ids) <= 11 and ids[0] == "t24", ids
assert one_line("\n\n  linha   com   espaços \nsegunda") == "linha com espaços" and len(one_line("x" * 500)) == 140
print("5. rodízio mantém só as mais recentes: OK")

# 6. o ORQUESTRADOR registra o que antes só era pop-up
from app.orchestrator import FlowOrchestrator, FlowState, RecordingObserver  # noqa: E402

hist = HistoryStore(tmp / "orq" / "h.jsonl", clock=clock)
raw = str(tmp / "orq" / "Ensaio Z" / "01 RAW")
store = type("S", (), {"current_folder": raw, "scanned": [], "records_by_key": {"k": {}, "k2": {}},
                       "pending": lambda self, all_=False: [], "load": lambda self, scanned: None})()
flow = FlowOrchestrator(store, RecordingObserver(), type("R", (), {})(), db=None, history=hist,
                        scan=lambda folder: [])

flow.state = FlowState.ANALYZING
flow.errors = ["IMG_1.ARW: arquivo ilegível"]
flow._analysis_total = 2
flow.analysis_finished(False)
flow.state = FlowState.VLM
flow.vlm_finished({"status_line": "IA concluída", "report": "Fila: 2\nSugestões: 1 aprovar"})
flow.state = FlowState.ORGANIZING
flow._organize_ctx = ("move", str(tmp / "orq" / "Ensaio Z"))
flow.organize_finished({"done": 2, "failed": [], "journal": None, "files": 4, "journal_error": None})
flow.state = FlowState.UNDOING
store.current_folder = None                                                      # evita reabrir a pasta no teste
flow.undo_finished({"restored": 2, "failed": [], "already": 0})
flow.state = FlowState.INGESTING
flow.ingest_finished(None)

got = {e.kind: e for e in hist.entries()}
assert set(got) == {"analise", "ia", "finalizar", "desfazer", "ingestao"}, set(got)
assert "ilegível" in got["analise"].text and got["analise"].level == "warning"
assert got["ia"].text.startswith("Fila: 2") and got["ia"].summary == "IA concluída"
assert got["finalizar"].title.startswith("Finalizar") and got["finalizar"].folder == str(tmp / "orq" / "Ensaio Z")
assert got["analise"].folder == str(tmp / "orq" / "Ensaio Z"), "pasta RAW vira o ensaio"
assert got["desfazer"].text.startswith("2 itens restaurados") and got["ingestao"].level == "error"

class Boom:
    def record(self, *a, **k):
        raise OSError("disco cheio")

flow.history = Boom()
flow.state = FlowState.VLM
flow.vlm_finished({"status_line": "ok", "report": "r"})                         # o fluxo segue normalmente
assert flow.state is FlowState.IDLE
flow.history = None
flow.state = FlowState.VLM
flow.vlm_finished({"status_line": "ok", "report": "r"})                         # sem histórico também funciona
print("6. orquestrador registra análise, IA, finalizar, desfazer e ingestão; falha do histórico não afeta o fluxo: OK")
print("HISTORY OK")
