# Edi Photo Curator 0.10.1

## IA Local: avaliações separadas das decisões humanas

- A VLM grava sugestões e comentários em tabelas próprias (`vlm_runs` e `vlm_assessments`).
- A avaliação da IA não altera decisão de curadoria nem rótulo manual de olhos.
- Painel por fotografia com sugestão, estado dos olhos, nitidez, expressão, composição, problemas técnicos, justificativas, comentário geral, modelo e data.
- Relatório ao fim da execução com fila, tentativas, respostas válidas, sugestões de aprovação/rejeição/pendência, inconclusivos, falhas, itens não processados e decisões anteriores preservadas.
- A VLM pode avaliar fotos já aprovadas/rejeitadas por heurística ou com origem legada, pois sua sugestão é independente. Decisões humanas feitas nesta versão são excluídas da fila.
- Respostas JSON são validadas sem converter strings como `"false"` em booleanos verdadeiros.
- Histórico das avaliações acompanha a fotografia quando sua chave é atualizada durante uma movimentação.
- Correção do limite EAR: valor exatamente igual ao limiar fechado agora aparece como suspeita de olhos fechados, conforme o teste de regressão.

## Migração de dados

O banco continua em `%LOCALAPPDATA%\\EdiPhotoCurator\\curator_v2.sqlite3` e recebe as novas tabelas automaticamente. Não é necessário apagar o banco.

Decisões que a versão 0.10 gravou como `manual` são migradas para `legacy`, pois aquela versão podia registrar a resposta da VLM como manual. O valor da decisão é preservado, mas a interface passa a indicar que a origem histórica não pode ser verificada. Decisões antigas sem origem permanecem sem origem registrada.

As avaliações VLM feitas na versão 0.10 não podem ser reconstruídas: aquela versão não armazenava comentários nem histórico independente. A nova versão começa a registrar esses dados a partir de agora.

## Validação executada no ambiente de build

- `python -m compileall -q app tests` — OK
- `python -m tests.test_vlm_history` — OK
- `python -m tests.test_eye_v05` — OK
- `python -m tests.test_safety_091` — OK
- `python -m tests.test_organizer` — OK

Os testes de interface (`test_finalize_ui`, `test_triage_ui` e a parte Qt do `smoke_test`) não foram executados neste ambiente de build porque PySide6 não está instalado aqui. Eles devem ser executados no Windows com as dependências do `requirements.txt` instaladas.
