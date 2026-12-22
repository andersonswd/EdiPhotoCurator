# Confiabilidade (0.12)

Princípio: **a foto da usuária nunca é a primeira coisa a ser arriscada**, e toda interrupção (queda de energia, kill,
disco cheio, antivírus segurando arquivo, dois programas abertos) precisa terminar em um destes estados: *nada mudou*,
*tudo mudou e há diário para desfazer*, ou *um aviso claro diz o que conferir*. Nunca em silêncio.

## Mecanismos

| Mecanismo | Onde | Garante |
|---|---|---|
| Gravação atômica + `fsync` (arquivo e diretório) | `fsutil.atomic_write_*` | diário/config/manifesto inteiros ou ausentes, nunca vazios após queda |
| Registro de intenção (WAL JSON, fsync por linha) | organizador `.wal`, XMP `.xwal` (`fsutil.IntentLog`) | a intenção está no disco ANTES da ação; a partida reconstrói o diário conferindo o estado real |
| Diário de desfazer idempotente | `organizer.undo`, `xmp_writer.undo_xmp`, `BatchService` | repetir é seguro; cancelar mantém o diário |
| `synchronous=FULL` + migração em 1 transação | `database.Database` | commit durável; migração tudo-ou-nada |
| Cópias verificadas com rodízio por etiqueta | `dbguard.backup_database` | `inicio` (diária), `pre_migracao`, `antes_de_limpar` |
| `quick_check` + restauração | `dbguard.startup_check` | banco ruim é guardado (`.corrupt-*`) e a cópia boa mais nova volta |
| Marcador de ingestão incompleta | `ingest.INCOMPLETE_MARKER` | pasta pela metade nunca passa por final |
| Instância única | `instance_lock` | a recuperação da partida só vê sobras reais |

## Matriz de falhas

| Falha | Resultado |
|---|---|
| Queda durante *mover* | `.wal` → `recover_journals`: diário refeito, banco acertado (`healed`), `.part` removido; Desfazer funciona |
| Queda durante gravar `.xmp` | `.xwal` → `recover_wals`: aplicados entram no diário; não aplicados ignorados; alterados por terceiros relatados |
| Disco cheio ao gravar o diário | `.wal`/`.xwal` mantido, `journal_error` na tela, diário refeito na próxima abertura |
| Cartão → SSD interrompido | `INGESTAO_INCOMPLETA.txt` + aviso ao abrir; cartão nunca é alterado |
| `settings.json` corrompido | `.bak` restaurado, original guardado, aviso |
| Banco corrompido | restaurado da última cópia verificada (ou recriado) com aviso; original guardado |
| Dois programas abertos | o segundo recusa abrir |
| Fechar durante tarefa de disco | confirmação; cancelamento seguro; diário mantido |

## Limites conhecidos (não resolvidos de propósito)

* `fsync` em unidade externa/USB depende do firmware; a verificação SHA-256 continua sendo a prova final.
* O travamento de instância única usa `msvcrt.locking` no Windows (testado aqui só com `fcntl`): valide no PC real.
* `os.rename` no Windows não sobrescreve; em POSIX a checagem anterior tem janela de microssegundos (o app é Windows).
* Ingestão não é retomável: uma queda exige nova ingestão (o cartão está intacto).
* Cópia entre discos (`mover` cruzando volumes) verifica por SHA-256 relendo do cache do SO; não há releitura "a frio".
