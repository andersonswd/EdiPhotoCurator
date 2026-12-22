# 0.11.3 — Etapa 4: camada de orquestração

- Novo `app/orchestrator.py` (Python puro, sem Qt): estados do fluxo (IDLE/LOADING/ANALYZING/VLM/UNDOING), travas,
  `ControlsState`, `FlowSnapshot`, sequência pós-ingestão -> pasta -> análise -> Auto-Triagem opcional, preparação e
  conclusão do desfazer, recuperação de diários na partida. Portas: `FlowObserver` (saídas visuais) e `TaskRunner`.
- `MainWindow` virou adaptador: implementa `FlowObserver` (widgets, `QMessageBox`, `ContentDialog`) e `TaskRunner`
  (AnalysisWorker/OrganizeWorker). Atalhos, nomes públicos e comportamento da UI preservados.
- Novo `app/headless.py`: `HeadlessRunner` síncrono (fluxo completo sem Qt, para automações e testes).
- Melhorias de robustez: falha ao ler a pasta ou o diário de desfazer vira aviso (antes, exceção solta); falha ao
  iniciar uma tarefa devolve o fluxo a IDLE; desfazer recusado com tarefa ativa.
- Documentação: `docs/ORCHESTRATOR.md` (estados, entradas, saídas, exemplo, como estender).
- Testes novos: `tests.test_orchestrator`, `tests.test_headless_flow`; `tests.test_window_state` ajustado (o log
  de recuperação agora nasce em `app.orchestrator`).
