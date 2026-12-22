# 0.13.3 — Três correções

1. **Auto-Triagem e sequências:** foto rejeitada manualmente não disputa mais a "campeã" da sequência. Antes, as
   demais podiam ser rejeitadas como suplentes dela. Sequência toda rejeitada à mão não recebe sugestões.
2. **Par RAW + JPEG separado:** se mover falhar e a devolução também, o arquivo que ficou no destino entra no diário
   (`partial`), a tela avisa e o Desfazer o devolve.
3. **Desfazer depois de copiar:** diários de cópia não escondem mais uma movimentação anterior.

Testes: `tests.test_regressions_0133`.

**Atenção:** sugestões automáticas já aplicadas não mudam sozinhas. Em ensaios em que houve rejeição manual dentro de
uma sequência, rode a Auto-Triagem de novo e confira as rejeitadas.

Sem mudança no esquema do banco.

Infraestrutura: versões travadas (`requirements.lock.txt`, usado pelo `run.bat`), `.gitignore` e testes no Windows pelo GitHub Actions.

Testes no Windows: lançador seguro para `spawn` e `run_all` que encerra testes travados junto com seus processos.
