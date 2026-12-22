# 0.11.7 — Etapa 6b: Ingestão sai do diálogo

- Novo `app/ingest_rules.py` (Python puro): `IngestForm`, `evaluate()` (validar o formulário, reler o cartão, conferir os
  destinos, montar avisos e a confirmação), `names()`, `build_plan()`, `run_safely()` (erro vira resultado com a mensagem
  "cartão intacto") e `summarize()`.
- Orquestrador: estado `INGESTING` e `evaluate_ingest` / `start_ingest` / `cancel_ingest` / `ingest_progress` / `ingest_log` /
  `ingest_finished` / `eject_card`; salva destinos e opções ao iniciar (falha ao salvar não impede a cópia); eventos
  `ingest.*` no log. `HeadlessRunner.run_ingest`: cartão -> SSD+backup -> abrir -> analisar rodando sem Qt.
- `IngestDialog` agora só apresenta (formulário, prévia, perguntas, andamento, log, resumo); recebe o orquestrador como
  `controller` e não importa mais `app.ingest`. `IngestWorker` foi para `app/ingest_worker.py` (adaptador Qt).
- Correção: ao adicionar um ensaio a um projeto existente, o número do ensaio só era calculado se o nome digitado coincidisse
  exatamente (maiúsculas/minúsculas) com a lista, enquanto o projeto era resolvido sem diferenciar maiúsculas: podia criar
  "Ensaio 01" no lugar do próximo. Agora os dois usam a mesma regra.
- `ask_confirm(default_yes=...)`; mensagens da ingestão (caminhos, nomes, erros) sempre em PlainText.
- A dívida de arquitetura (`DEBT` em `tests/test_architecture.py`) está **zerada**.
- Testes: `test_ingest_rules` (novo), `test_orchestrator` (+Ingestão), `test_headless_flow` (+Ingestão real),
  `test_ingest_ui`, `test_plaintext` e `test_architecture` ajustados.
