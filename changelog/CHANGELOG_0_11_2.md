# 0.11.2 — Etapa 3: estabilidade da janela principal

- Estado único dos controles (`_is_busy` / `_refresh_controls` em app/main.py): análise, organização/desfazer e IA Local
  não destravam mais botões uns dos outros; atalho T e arrastar-e-soltar respeitam tarefas ativas.
- Resultados parciais da análise, fim da análise e fim da IA Local não trocam mais o modo de trabalho.
- Sem `.wait()` nos slots da interface: ciclo de vida via `QThread.finished` (análise, desfazer organização, IA Local).
  Os únicos `.wait()` restantes estão no `closeEvent`.
- `_recover_interrupted_runs`: falhas vão para o log, a barra de status e um aviso (antes eram engolidas).
- Progresso do desfazer mostra "Restaurando…"; barra de progresso só aparece durante tarefas.
- Novo teste: `python -m tests.test_window_state`.
