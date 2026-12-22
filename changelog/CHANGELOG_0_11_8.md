# 0.11.8 — Etapa 6c: Triagem em lote sai do controlador

- Novo `app/triage_rules.py` (Python puro): `TriageFlows` com planejar/aplicar para auto-triagem, desfazer lote, destaques de
  sequência, resetar automáticas e limpar avaliações; devolve `Proposal`/`AutoProposal` (a pergunta) e `Outcome` (o que
  mudou e o que a interface faz depois). Textos e mensagens idênticos aos de antes.
- `TriageController` (131 linhas, antes 169) agora só pergunta (diálogos/`ask_confirm`) e traduz o `Outcome` em sinais, na
  mesma ordem de antes; não importa mais `batch_service`.
- Correção: as ações em lote do painel esquerdo (aprovar destaques, resetar, limpar, desfazer lote) e a Auto-Triagem pelo
  atalho não respeitavam tarefas em andamento; mudavam decisões enquanto a análise/IA/organização/ingestão lia ou gravava o
  mesmo estado. Agora todas passam por `FlowOrchestrator.request_triage_action()` (recusa e avisa).
- Orquestrador: `batch=` opcional e `flow.triage` (para automações); `HeadlessRunner` + `flow.triage` rodam
  plano -> aplicar -> desfazer sem Qt.
- Mensagens de triagem passam por `ask_confirm`/`show_message` (PlainText).
- Testes: `test_triage_rules` (novo), `test_window_state` (+ações de triagem recusadas, validado por mutação),
  `test_headless_flow` (+triagem real), `test_orchestrator` e `test_architecture` ajustados. `test_triage_controller` e
  `test_triage_ui` passaram sem alteração.
