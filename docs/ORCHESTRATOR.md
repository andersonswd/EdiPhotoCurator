# Orquestrador do fluxo (`app/orchestrator.py`)

Camada em **Python puro** (nenhum import de Qt) que decide *o que pode acontecer agora* e *em que ordem*.
A janela (`app/main.py`) é só um **adaptador visual**: traduz cliques em pedidos ao orquestrador e traduz as
saídas dele em widgets, diálogos e threads. Qualquer outro cliente (script, agente, teste) usa a mesma API.

```
 cliques / atalhos / script / agente                       widgets, diálogos, threads
            │                                                       ▲
            ▼                                                       │
   ┌─────────────────┐   FlowObserver  (mostra, pergunta, avisa)    │
   │ FlowOrchestrator│ ───────────────────────────────────────────► │  MainWindow (Qt)
   │  (estado + regras)   TaskRunner    (inicia/cancela tarefas)    │  ou HeadlessRunner /
   └─────────────────┘ ◄─── eventos dos workers (progress, result…) ┘  RecordingObserver
```

## Estados (`FlowState`)

Exatamente **um** ativo por vez. Só se sai de `IDLE` para iniciar uma tarefa; qualquer pedido que iniciaria
outra tarefa com o fluxo ocupado é **recusado** (devolve `False`/`None` e, quando faz sentido, avisa).

| Estado | Significado | Entra por | Sai por |
|---|---|---|---|
| `IDLE` | nada em andamento | — | — |
| `LOADING` | lendo a pasta (síncrono) | `open_folder` | fim da leitura (ou falha → `IDLE`) |
| `ANALYZING` | análise em lote ativa | `start_analysis` | `analysis_finished` |
| `VLM` | IA Local ativa | `vlm_started` | `vlm_finished` |
| `UNDOING` | desfazendo uma organização | `request_undo` (após confirmar) | `undo_finished` |
| `INGESTING` | copiando o cartão para os destinos (SSD + backup) | `start_ingest` (proposta confirmada) | `ingest_finished` |
| `ORGANIZING` | Finalizar: mover/copiar ou gravar .xmp | `start_finalize` (proposta confirmada) | `organize_finished` (e relê a pasta se organizou arquivos) |

A **triagem em lote** (auto-triagem, destaques, resetar, limpar, desfazer lote) é síncrona e não tem estado próprio: o
orquestrador só decide *quando* pode acontecer (`request_triage_action`, recusada com qualquer tarefa ativa) e expõe as regras
em `flow.triage` (`TriageFlows`, quando há um `BatchService`).

## Entradas (métodos de `FlowOrchestrator`)

**Pedidos** (de uma interface/automação) — devolvem se foram aceitos:

| Método | O que faz |
|---|---|
| `open_folder(pasta)` → `FolderSummary \| None` | lê a pasta e hidrata o store |
| `request_ingest()` → `bool` | libera (ou recusa e avisa) a abertura da janela de ingestão |
| `evaluate_ingest(IngestForm)` → `IngestProposal` | valida o formulário, relê o cartão e confere os destinos; **não copia nada**; ocupado → `status="busy"` |
| `start_ingest(proposal, analyze, triage)` → `bool` | copia o cartão (`INGESTING`) e lembra destinos/opções; `cancel_ingest()` cancela |
| `eject_card(card)` → `(ok, mensagem)` | ejeta o cartão (ação do sistema) |
| `ingest_completed(info)` → `bool` | `info = {raw, ensaio, analyze, triage}`: abre a pasta → analisa → sugere Auto-Triagem (opcional) |
| `set_reanalyze(bool)` | liga/desliga "Reanalisar tudo" |
| `start_analysis()` / `cancel_analysis()` | inicia / cancela a análise |
| `request_triage_action()` → `bool` | porta de entrada de QUALQUER ação de triagem em lote (recusa e avisa com tarefa ativa) |
| `request_auto_triage()` | pede a Auto-Triagem (usa a porta acima e chama `observer.run_auto_triage`) |
| `flow.triage.plan_auto()` / `apply_auto(p)` · `plan_undo()` / `apply_undo(p)` · `plan_bests(recs)` / `apply_bests(p)` · `plan_reset()` / `apply_reset(p)` · `plan_clear()` / `apply_clear(opts)` | duas fases, como no Finalizar: **planejar** (só lê, devolve a pergunta) e **aplicar** (depois da confirmação, devolve um `Outcome`) |
| `can_toggle_vlm()` | iniciar a IA exige tudo parado + fotos analisadas; **parar** é sempre permitido |
| `prepare_finalize()` → `FinalizePlan \| None` | destino sugerido + `default_mode="move"` só na pasta do último ensaio ingerido |
| `evaluate_finalize(FinalizeOptions)` → `Proposal` | valida, simula (XMP em dry-run) e monta a pergunta; **não grava nada**; ocupado → `status="busy"` |
| `start_finalize(proposal)` → `bool` | executa uma `Proposal` `ready` já confirmada (`ORGANIZING`) |
| `cancel_organize()` | pede cancelamento do Finalizar |
| `request_undo()` → `bool` | lê o diário, descreve, **pede confirmação** e inicia o desfazer |
| `recover_interrupted_runs()` → `RecoveryReport(recovered, duplicates, error, errors, healed, xmp_recovered)` (0.12: também reconstrói lotes de `.xmp` interrompidos e acerta o banco) | na partida; falha geral (`error`) ou registros que não puderam ser recuperados (`errors`, mantidos no disco) viram log + status + aviso |
| `close()` | a janela fecha: eventos tardios das threads passam a ser ignorados |

**Eventos dos workers** (quem executa as tarefas devolve o andamento):

| Método | Quando |
|---|---|
| `analysis_progress(cur, total, nome)` · `analysis_failed(msg)` · `analysis_result(registro)` | durante a análise |
| `analysis_finished(cancelled)` | a thread terminou (idempotente: ignorado fora de `ANALYZING`) |
| `vlm_started(total)` · `vlm_progress(cur, total)` · `vlm_finished(info)` | IA Local |
| `undo_progress(cur, total, nome)` · `undo_finished(resultado \| None)` | desfazer; `None` = terminou sem resultado (vira erro visível) |
| `organize_progress(cur, total, nome)` · `organize_finished(resultado \| None)` | Finalizar; `None` = terminou sem resultado (erro visível) |
| `ingest_progress(etapa, feito, total, nome)` · `ingest_log(linha)` · `ingest_finished(resultado \| None)` | ingestão; `None` = terminou sem resultado (erro visível) |
| `finalize_completed()` | relê a pasta (o orquestrador já chama após `organize_finished` com arquivos organizados) |

**Consultas** (sem efeitos): `state`, `is_busy`, `controls()`, `snapshot()`, `in_ingest_session()`.

## Saídas

### `FlowObserver` (o que o orquestrador pede à interface)

`on_state_changed(snapshot)` · `on_status(texto)` · `on_progress(task, atual, total)` (`task` = `analysis|vlm|undo`) ·
`on_folder_opening(pasta)` · `on_folder_loaded(resumo)` · `refresh_results(final=True)` · `on_analysis_started(total)` ·
`on_analysis_finished(outcome)` · `on_organize_progress(cur, total, nome)` · `on_organize_finished(summary)` · `on_ingest_progress(etapa, feito, total, nome)` · `on_ingest_log(linha)` ·
`on_ingest_finished(summary)` ·
`notify(level, title, text, defer=False)` (`info|warning`) ·
`confirm(title, text) -> bool` · `show_report(title, text)` · `run_auto_triage()` · `schedule_auto_triage()`.

`refresh_results(final=False)` é o redesenho em lote durante a análise (a cada 8 fotos): a interface pode adiar/agrupar (a janela usa `Throttle`, intervalo adaptativo ≥ 0,5 s e ≥ 4× a duração do redesenho). `final=True` (fim da análise/IA, pasta carregada) deve ser imediato. `FolderSummary` traz `scan_ms`/`load_ms`.

`confirm` é a **única** chamada que espera resposta: a janela abre um `QMessageBox`; uma automação responde sozinha
(`RecordingObserver(auto_confirm=True)`).

### `TaskRunner` (quem executa)

`run_analysis(todo)` · `stop_analysis()` · `run_undo(task)` · `run_organize(task)` · `stop_organize()` · `run_ingest(plan, files)` · `stop_ingest()` onde `task(progress, cancelled, db) -> dict`.
A janela cria `AnalysisWorker`/`OrganizeWorker` (QThread) e devolve os eventos acima; `HeadlessRunner`
(`app/headless.py`) executa tudo de forma síncrona e sem Qt.

### Dados

* `ControlsState` — como a interface deve estar **agora** (função pura do estado): `*_enabled`, rótulos,
  `cancel_visible`, `progress_visible`… A janela só aplica (`_apply_controls`).
* `FlowSnapshot` — retrato serializável (`.to_dict()`): estado, pasta, contagens, flags, `controls`.
  `pending` é `None` com tarefa ativa (não é recalculado).
* `FolderSummary`, `AnalysisOutcome(total, cancelled, errors)`, `FinalizePlan`, `RecoveryReport`.
* `app/finalize_rules.py` (Qt-free): `FinalizeOptions`, `Proposal(status, level, title, text, kind, dest_root, task)`,
  `Summary(ok, text, organized, open_folder)`; `evaluate()` e `summarize()` são as regras do Finalizar.
* `app/triage_rules.py` (Qt-free): `TriageFlows`, `AutoProposal`, `Proposal(status, title, text, payload)`, `ClearProposal`,
  `Outcome(changed, message, show_grid, filter, result_text)`; o `TriageController` (Qt) só pergunta e traduz o `Outcome` em sinais.
* `app/ingest_rules.py` (Qt-free): `IngestForm`, `IngestProposal(status, text, warnings, summary, plan, files)`,
  `IngestSummary`; `evaluate()`, `names()`, `build_plan()`, `run_safely()` e `summarize()` são as regras da Ingestão.

## Regras que valem para todos os clientes

1. **Uma tarefa por vez.** Quem tenta iniciar outra é recusado; o estado nunca fica "meio ocupado".
2. **Eventos tardios são ignorados** (`analysis_finished` fora de `ANALYZING`, sinais depois de `close()`).
3. **O modo de trabalho (grade/lupa/sequência) não é do orquestrador.** Eventos automáticos nunca o trocam; só
   `on_analysis_started` (ação explícita da usuária) leva à grade, uma vez.
4. **Falha nunca é silenciosa**: leitura de pasta, diário ilegível, início de tarefa e recuperação viram
   `notify("warning", …)` + log, e o estado volta a `IDLE`.
5. Textos de status/avisos (em português) nascem aqui, para que automações vejam a mesma "voz" da interface.

## Exemplo: fluxo completo sem interface

```python
from concurrent.futures import ThreadPoolExecutor
from app.config import load_thresholds
from app.database import Database
from app.headless import HeadlessRunner
from app.orchestrator import FlowOrchestrator, RecordingObserver
from app.store import PhotoStore

db = Database()
store = PhotoStore(db, load_thresholds())
obs = RecordingObserver(auto_confirm=True)
runner = HeadlessRunner(workers=2, executor_factory=lambda n: ThreadPoolExecutor(max_workers=n))
flow = FlowOrchestrator(store, obs, runner, db=db)
runner.bind(flow)

flow.recover_interrupted_runs()
flow.ingest_completed({"raw": r"D:\Ensaios\2026-12-07\01 RAW", "ensaio": r"D:\Ensaios\2026-12-07",
                       "analyze": True, "triage": True})        # bloqueia até a análise terminar
print(flow.snapshot().to_dict())
print(obs.names())      # ... 'on_analysis_finished', 'schedule_auto_triage'
```

Para um agente externo, implemente `FlowObserver` (por exemplo, publicando cada evento numa fila) e um `TaskRunner`
assíncrono que chame os eventos dos workers quando as tarefas avançarem.

## Como estender

* **Novo estado/tarefa** (ex.: exportação): adicione o valor em `FlowState`, um par `request_*`/`*_finished`, a regra
  em `controls()` e o método em `TaskRunner`; a janela implementa o método novo e liga o sinal ao evento.
* **Novo controle**: adicione o campo em `ControlsState`; `_apply_controls` (janela) o aplica. Nenhum slot liga/desliga
  botões por conta própria.
* **Dívida de arquitetura**: zerada (`tests/test_architecture.py::DEBT`). Novas telas seguem o molde: `*_rules.py` Qt-free
  (planejar/aplicar/resumir) + diálogo só de apresentação + estado no orquestrador quando houver thread.
* **Testes**: `python -m tests.test_orchestrator` (fakes, sem Qt), `python -m tests.test_headless_flow` (análise real,
  sem Qt) e `python -m tests.test_window_state` (a janela como adaptador).

## Observabilidade

O orquestrador registra `folder.loaded|failed`, `analysis.started|finished`, `vlm.started|finished`, `undo.started|finished`, `ingest.completed` e `recovery.done|failed` em formato `event=area.acao chave=valor` (`app/timing.py`). Catálogo completo e como ler o log: `docs/MAINTENANCE.md`.
