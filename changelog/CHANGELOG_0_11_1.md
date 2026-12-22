# 0.11.1 — Etapa 2: motor de análise paralela e backends de olhos

Sem mudança de comportamento visível na análise em lote; mudam a organização do código e o que acontece quando
algo dá errado.

## 1. Executor paralelo separado da camada Qt
- **`app/analysis_runner.py` (novo, sem Qt):** `AnalysisBatch` cuida de submissão, coleta, cancelamento e devolve
  um `BatchOutcome` (total, processadas, sucessos, `ItemFailure` por foto com etapa `analysis`/`persist`,
  `cancelled`, `pool_broken`, `fatal_error`). `merge_result` e `preserve_previous_eyes` também ficam aqui.
  `executor_factory` aceita `ThreadPoolExecutor`, então dá para testar sem processos.
- **`app/analyzer.py`:** `AnalysisWorker` virou adaptador: cria o banco na própria thread, liga callbacks a
  sinais e **sempre emite `finished_all`** (antes, banco indisponível ou pool que não sobe deixava a interface
  travada em "analisando"). Reexporta `AnalysisBatch`, `BatchOutcome`, `ItemFailure`, `merge_result`.
- Cancelamento é notado em até 0,2 s (antes, só quando a próxima foto terminava) e cancelar antes de iniciar não
  submete nada. Continua valendo: o que está em andamento termina e seu resultado é descartado.
- Assinatura do `AnalysisWorker` preservada (`workers` é o único parâmetro com padrão: os testes ajustam
  `__defaults__`). `worker.cancelled` substitui o acesso a `_cancel`.

## 2. Falhas de olhos e backends
- **Não perde mais leitura boa:** em "Reanalisar tudo" (análise completa), se o backend de olhos falhar, a leitura
  anterior do mesmo arquivo (tamanho/data/caminho iguais) é mantida com a versão/backend que ela realmente tem;
  `focus_on_face` é recalculado com esses rostos. Antes, o banco era sobrescrito com olhos vazios.
- **`timings_json` honesto:** `eyes` só existe quando há leitura; a tentativa que falhou vai para `eyes_failed`
  (some quando um passe de olhos dá certo). Passe só de olhos que falha continua devolvendo só `eye_error` e não
  mexe nos tempos guardados. `timings_json` corrompido no banco não derruba mais o passe de olhos.
- **`eyes_stale`** é calculado depois da preservação, então reflete o que está gravado.
- **Contrato validado:** resultado de backend que não é `dict` ou sem as 5 chaves vira falha dos olhos, em vez de
  uma leitura "válida" cheia de vazios; só as chaves do contrato entram no resultado.
- **Registro lido na hora:** `config.EYE_BACKEND`, `EYE_BACKENDS` e `EYES_ENABLED` não são mais copiados na
  importação. O cache `_instances` guarda a assinatura (módulo, classe, versão): se o registro mudar, a instância
  antiga é descartada e fechada (`close()`, se existir). `clear_instances()` novo. Backend não registrado dá
  `KeyError` com mensagem clara e `eyes_current` devolve falso.
- Backend e versão são lidos uma vez por chamada: o que roda é o que é carimbado.

## Testes
Novos: `test_analysis_runner` (sem Qt; inclui processos reais e um processo que morre) e `test_analysis_worker`
(offscreen). Suíte anterior sem regressões.

## Limites conhecidos
- No Windows os processos são criados por *spawn* e releem `config` do disco: trocar o backend **em memória** no
  processo principal vale para ele, não para os trabalhadores. A troca "de verdade" (editar `config.py` e
  reiniciar) funciona normalmente; propagar o registro aos processos fica para uma etapa futura.
- `database.py` (migração única da 0.10.9) carimba análises antigas com a versão ATUAL do backend, não literalmente
  1. Só importa se alguém atualizar direto de uma versão antiga depois de subir a versão do backend.
