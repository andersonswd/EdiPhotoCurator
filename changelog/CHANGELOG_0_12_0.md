# 0.12.0 — Reliability Release

Foco exclusivo em confiabilidade operacional: nenhuma funcionalidade nova de curadoria. Mapa completo de falhas e
garantias em `docs/RELIABILITY.md`.

## Correções de risco real (achadas na revisão da 0.11.8)

- **Desfazer cancelado perdia o diário.** Cancelar (ou fechar o app) no meio do desfazer de uma organização ou de um lote
  de `.xmp` marcava o diário como `.undone.json` mesmo com fotos ainda fora do lugar. Agora o diário só é marcado quando
  tudo foi tratado; o desfazer pode ser repetido (arquivo que já voltou conta como restaurado).
- **Queda no meio de um lote de `.xmp` = sidecars alterados sem como desfazer.** O diário só era gravado no fim. Agora há
  registro de intenção (`*.xwal`, fsync) antes de cada troca e `xmp_writer.recover_wals` reconstrói o diário na partida
  conferindo o estado real de cada sidecar (o que foi mexido por terceiros não é tocado e é relatado).
- **`settings.json` corrompido virava "padrões" em silêncio e o próximo salvamento apagava a calibração.** Gravação atômica
  + durável, cópia `.bak`, original ruim guardado como `.corrupt-<data>`, aviso na partida; se o arquivo existe mas não pôde
  ser lido (antivírus), gravar é recusado em vez de sobrescrever. Salvamentos concorrentes são serializados.
- **"Limpar avaliações" seguia em frente sem cópia do banco** quando a cópia falhava (o erro era engolido). Agora recusa.
- **Banco e diários sem `fsync`.** Queda de energia podia deixar diário/configuração vazios após o rename e perder o commit
  de um `relocate` já registrado no diário. `synchronous=FULL`; todos os diários passam por `fsutil.atomic_write_*`.
- **Recuperação ganhou "cura" do banco**: entradas que o diário já dava como movidas, mas cujo banco ficou na chave antiga,
  são acertadas (idempotente). `.part` e `.tmp` órfãos são removidos.
- Falha ao gravar o diário de uma organização não apaga mais o `.wal` e é informada na tela (`journal_error`).

## Novo

- `app/fsutil.py` (gravação atômica/durável, `IntentLog`, varredura de órfãos, quarentena), `app/dbguard.py` (verificação
  de integridade, cópias verificadas com rodízio **por etiqueta**, restauração automática), `app/startup.py`,
  `app/instance_lock.py` (um programa por vez; o SO libera a trava se o app cair).
- Banco: esquema e migrações numa única transação (`BEGIN IMMEDIATE`), cópia `pre_migracao` antes de migrar,
  `PRAGMA user_version` (banco de versão futura é recusado), cópia diária `inicio`, `quick_check` na partida.
- Ingestão: `INGESTAO_INCOMPLETA.txt` em cada pasta de ensaio até ela ser copiada **e** verificada; o app avisa ao abrir a
  pasta. Manifestos, `projeto.txt` e log gravados de forma durável.
- Fechar a janela durante organização/ingestão/desfazer pede confirmação.
- Miniatura de 0 byte não vale como análise (a foto é reanalisada).

## Testes

`test_reliability` (novo, 10 blocos, com quedas reais via `os._exit`, disco cheio simulado, corrupção de banco/configuração,
6 threads concorrentes, trava entre processos) e `test_close_guard` (novo). Cada correção foi validada por mutação
(removida a correção, o teste falha). Ajustados por contrato novo: `test_crash_safety`, `test_recover_errors`,
`test_observability` (`healed` no resultado da recuperação) e `test_batch_service` (rodízio por etiqueta).

## Compatibilidade

Dados da 0.11.x abrem normalmente (migração automática, com cópia antes). O banco passa a ter `user_version=2`: a 0.11.x
ainda o abre, mas não o protege. Sem mudança no formato dos diários existentes (`.json`); `.wal`/`.xwal` são novos/ampliados.
