# 0.11.6 — Etapa 6a: Finalizar sai do diálogo

- Novo `app/finalize_rules.py` (Python puro): `evaluate()` (validar destino, montar plano, checar espaço, simular o XMP,
  compor a confirmação) e `summarize()` (texto final), com `FinalizeOptions`, `Proposal` e `Summary`.
- Orquestrador: estado `ORGANIZING` e `evaluate_finalize` / `start_finalize` / `cancel_organize` / `organize_progress` /
  `organize_finished`; relê a pasta sozinho quando arquivos foram organizados; eventos `finalize.*` no log.
- `FinalizeDialog` agora só apresenta (opções, prévia, pergunta, andamento, resumo): recebe o orquestrador como
  `controller`; não importa mais organizer/xmp_writer/database nem cria thread. Esc durante a execução pede cancelamento.
- `OrganizeWorker` foi para `app/organize_worker.py` (adaptador Qt, também usado no desfazer). `HeadlessRunner` ganhou
  `run_organize`, e o fluxo decidir -> mover -> reler -> desfazer roda de ponta a ponta sem Qt.
- Confirmações do Finalizar passam por `ask_confirm` (texto com caminhos sempre PlainText); `show_message` aceita "error".
- Testes: `test_finalize_rules` (novo), `test_orchestrator` (+Finalizar), `test_headless_flow` (+Finalizar/desfazer),
  `test_finalize_ui` e `test_architecture` ajustados (dívida de arquitetura agora só na Ingestão).
