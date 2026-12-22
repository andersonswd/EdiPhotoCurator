# 0.11.5 — Etapa 5b: recuperação de diários sem falhas silenciosas

- `organizer.recover_journals` agora devolve `errors` (um texto por registro `.wal` que não pôde ser recuperado).
  Antes, um `.wal` ilegível era pulado sem aviso e um diário `.json` ilegível era tratado como vazio e **sobrescrito**
  (perdendo o que já estava registrado para o desfazer). Agora o registro e o diário são mantidos intactos, os demais
  registros seguem e a recuperação tenta de novo na próxima abertura. O retorno ganhou a chave `errors` (aditivo).
- Orquestrador: `RecoveryReport.errors`, aviso (warning) com os registros e a pasta de diários, evento
  `recovery.entry_failed` por registro.
- Teste novo `tests.test_recover_errors`; `test_crash_safety` ajustado ao novo retorno.
