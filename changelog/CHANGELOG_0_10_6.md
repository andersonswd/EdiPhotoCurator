# Edi Photo Curator 0.10.6 — refatoração, passo 3 de 5

**Comportamento preservado**, com duas correções pequenas e deliberadas (listadas abaixo). As 11 suítes
anteriores passam e há duas novas (`test_triage_controller`, `test_vlm_controller`) — 13 no total.

## O que foi extraído do `main.py`

| Módulo | Papel |
|---|---|
| `app/triage_controller.py` — `TriageController` | Fluxos de lote com seus diálogos de confirmação: auto-triagem, destaques de sequência, reset, limpar, desfazer. A regra continua no `BatchService` (sem Qt). Emite `stateChanged`, `message`, `filterRequested`, `showGridRequested`. |
| `app/triage_panel.py` — `TriagePanel` | Os quatro botões de "Triagem em lote". Só emite sinais. |
| `app/vlm_controller.py` — `VlmController` | Perguntar endereço/modelo e validar o endereço (local x externo), escolher as fotos, rodar o worker, gravar avaliações, montar o relatório. Emite `started`, `progressChanged`, `assessmentSaved`, `message`, `finished`. |
| `app/vlm_panel.py` — `VlmAssessmentPanel` | Painel da avaliação da IA; `format_assessment_html` é uma função pura e **escapa todo o texto vindo do modelo**. |
| `app/dialogs.py` | `ContentDialog`, `ClearEvaluationsDialog`, `TriagePlanDialog`, `TriageResultDialog` (saíram do `main.py`). |

Na `MainWindow` ficaram delegações de uma linha (`run_auto_triage`, `undo_auto_triage`, `reset_all_decisions`,
`clear_folder_evaluations`, `approve_all_sequence_bests`, `run_local_vlm`) para manter testes e atalhos; saem no passo 5.

## Duas correções deliberadas
1. **Fechar o app durante a IA Local** agora para o worker antes de fechar o banco (`VlmController.shutdown()`).
   Antes o `closeEvent` ignorava esse worker. (No pior caso, espera até ~50 s por uma requisição pendente.)
2. O texto do resultado da auto-triagem mandava usar "Desfazer auto-triagem", botão que se chama
   **"Desfazer último lote"** desde a 0.10.3. Texto corrigido.

## Cobertura nova (antes não havia teste do fluxo da IA Local)
- Servidor local simulado: execução completa, sinais, falha HTTP contada, diário da execução no banco,
  relatório coerente, **decisões/origem/marcas intactas**, endereço externo bloqueado sem enviar nada,
  HTML malicioso do modelo escapado.
- `TriageController` sem a janela principal: cancelar/aplicar/repetir/desfazer/destaques/reset/limpar.

## Métricas

| | 0.10.3 | 0.10.4 | 0.10.5 | 0.10.6 |
|---|---|---|---|---|
| `main.py` (linhas) | 1780 | 1694 | 1546 | 1111 |
| `MainWindow` (linhas) | 1515 | 1429 | 1298 | 989 |
| métodos | 63 | 68 | 71 | 69 |
| atributos `self.*` | 136 | 133 | 127 | 113 |
| `__init__` (linhas) | 392 | 392 | 370 | 362 |

O `__init__` ainda tem ~360 linhas: é a montagem do layout (barras, painéis, splitter). Isso é o passo 5,
depois do passo 4 (detalhes, lupa e comparação de sequências), que tira mais atributos e métodos da janela.

## Próximos passos
4. Detalhes, lupa e comparação de sequências (com testes de caracterização antes de mover).
5. Enxugar o `__init__` em funções de montagem e remover as delegações de compatibilidade.
