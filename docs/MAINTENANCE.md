# Manutenção e evolução do EdiPhotoCurator

## Checklist curto para qualquer atualização

1. **Rode a suíte inteira** (cada teste em processo próprio, offscreen, com tempo limite):
   `python -m tests.run_all` (≈ 40 s num PC comum; `--fast` pula os mais lentos; `python -m tests.run_all orchestr` filtra).
2. **Mexeu em fluxo** (abrir pasta, analisar, IA, desfazer)? A regra vai em `app/orchestrator.py` (Qt-free) com teste em
   `tests/test_orchestrator.py`; a janela só mostra/executa. Novo controle → campo em `ControlsState`.
3. **Mexeu em análise/versão dos dados?** Suba `ANALYSIS_VERSION`/versão do olho em `app/config.py` e rode
   `tests.test_eye_versioning`, `tests.test_store_load`, `tests.smoke_test`.
4. **Mexeu em arquivos** (mover/copiar/XMP/ingestão)? Rode `tests.test_crash_safety`, `tests.test_recover_errors`, `tests.test_finalize_rules`, `tests.test_ingest_rules`, `tests.test_triage_rules`, `tests.test_organizer`,
   `tests.test_safety_091`, `tests.test_ingest`, **`tests.test_reliability`** (0.12). Nunca apague nem sobrescreva sem diário; o desfazer precisa continuar valendo.
   Gravou arquivo de dados (config, diário, manifesto)? Use `fsutil.atomic_write_*`, nunca `write_text`. Detalhes: `docs/RELIABILITY.md`.
5. **Texto vindo de fora** (nome de arquivo, EXIF, erro, caminho, saída da IA) → `QLabel.setTextFormat(PlainText)`,
   `dialogs.show_message/ask_confirm` ou `html.escape` quando o rótulo é HTML. `tests.test_plaintext` varre a janela.
6. **Camadas**: `dialogs.py`, `details_panel.py` e painéis só apresentam. `tests.test_architecture` falha se um módulo
   Qt-free importar Qt, se a apresentação importar regra de negócio, se a dívida abaixo crescer ou se aparecer `.wait()` num slot.
7. **Tarefa nova em thread**? Ciclo de vida por `QThread.finished` (guarde o resultado no `result_ready`, conclua no `finished`),
   `try/finally` fechando o banco do worker, e evento `x.y` no log (`app/timing.py`).
8. **Desempenho**: `python tools/bench_load.py 3000` (referência: refresh ≈ 60 ms) e, no PC real, procure no log
   `event=folder.loaded` (WARNING se > 1,5 s) e `event=gallery.refresh_slow` (> 0,5 s).
9. **Antes de entregar**: suba a versão (título em `app/main.py`), escreva `changelog/CHANGELOG_x_y_z.md` (e uma linha no `changelog/README.md`) e confira que o zip
   não leva `__pycache__`.

## Onde olhar quando algo der errado

Log: `%LOCALAPPDATA%\EdiPhotoCurator\logs\curator.log` (rotativo, 1 MB × 3; `CURATOR_LOG_LEVEL=DEBUG` para detalhar).
Uma linha por evento: `event=area.acao chave=valor ... elapsed_ms=...`.

| Evento | Quando | Campos úteis |
|---|---|---|
| `folder.loaded` / `folder.failed` | abrir pasta | `scanned analyzed pending scan_ms load_ms` (WARNING se lento) |
| `analysis.started` / `analysis.finished` | análise | `total errors cancelled elapsed_ms` |
| `vlm.started` / `vlm.finished` | IA Local | `total elapsed_ms` |
| `triage.plan` / `triage.apply` | auto-triagem e lotes (`BatchService`) | `suggestions` · `label photos changed` |
| `ingest.evaluated` / `ingest.started` / `ingest.finished` / `ingest.completed` / `ingest.run` | ingestão | `status warnings` · `files destinations` · `ok cancelled elapsed_ms` · `ok cancelled bytes backups_failed` |
| `organize.run` / `organize.undo` / `organize.recover` | organização | `mode files done failed` |
| `xmp.export` / `xmp.undo` | sidecars | `created updated errors unsupported` (prévia só em DEBUG) |
| `undo.started` / `undo.finished` | desfazer | `kind entries restored failed` |
| `finalize.evaluated` / `finalize.started` / `finalize.finished` | Finalizar | `status kind` · `ok organized elapsed_ms` |
| `recovery.done` / `recovery.failed` / `recovery.entry_failed` | partida | `recovered healed xmp_recovered duplicates errors` · `detail` (um por registro que não pôde ser recuperado) |
| `settings.problem` / `fs.quarantined` / `fs.orphans_removed` | configurações/arquivos ruins | `detail` · `name reason` · `count` |
| `db.integrity_failed` / `db.restored` / `db.recreated` / `db.backup` / `db.backup_failed` / `db.migration_backup` | banco | `detail` · `name` · `tag elapsed_ms` · `tag error` |
| `recovery.xmp` / `organize.journal_failed` / `xmp.journal_failed` / `organize.journal_checkpoint_failed` | queda/diário | `recovered errors` · `error entries` |
| `folder.incomplete_ingest` / `instance.already_running` / `startup.checked` | partida e ingestão | `marker` · — · `db_action problems orphans` |
| `history.record_failed` / `history.bad_lines` / `history.compacted` | Histórico | `error kind` · `count` · `removed kept` |
| `gallery.refresh_slow` | redesenho > 0,5 s | `ms items` |
| `app.uncaught_exception` | erro em slot | traceback completo |

`status=error` + traceback aparece em qualquer evento medido (`timed`/`traced`) que lançou exceção. Tempos por foto da
análise continuam em `python tools/timing_report.py`.

## Revisão dos testes (o que está bom, o que corrigimos, o que ainda pesa)

* **`smoke_test.py`**: cobre o caminho completo com imagens sintéticas. Corrigido: uma asserção terminava em `or True`
  (verificava nada); agora confere marca C sem entrar na calibração. Ainda usa `app.exec()` + timer e `os._exit(0)`;
  migrar para `wait_until` e sair normalmente deixaria vazamentos de thread visíveis.
* **`test_crash_safety.py`**: o melhor da suíte: mata o processo de verdade (`os._exit`) no meio da organização e prova
  recuperação, desfazer, `.part` órfão, XMP alterado por terceiros e XML malicioso. Qualquer mudança em `organizer.py`/`xmp_writer.py`
  deve manter estes 7 casos verdes.
* **`test_batch_service.py`**: isolado (banco por caso), com guarda "sem Qt" em subprocesso; modelo para testes de regra.
* **UI/controllers** (`test_window_*`, `test_triage_*`, `test_vlm_controller`): confiáveis, mas repetem a função `wait()` em ~7
  arquivos e dependem de `LOCALAPPDATA` definido **antes** de importar `app`. Os testes novos usam `tests/_helpers.py`
  (`isolate_appdata`, `wait_until`); migre os antigos quando tocar neles.
* **`test_recover_errors`** (Etapa 5b): registro ilegível, diário corrompido (não é sobrescrito) e nova tentativa; o aviso chega ao usuário.
* **Novos na Etapa 5**: `test_observability`, `test_gallery_perf` (com limite de tempo do refresh), `test_plaintext`
  (validado por mutação: remover o escape ou o `PlainText` faz o teste falhar), `test_architecture`, `run_all`.
* Lacunas conhecidas: nenhum teste em Windows real (caminhos longos, OneDrive, cartão SD, `Ctrl+C` do VLM); nenhum teste de
  carga acima de 8000 fotos; a UI não tem teste de captura de tela.

## Dívida técnica conhecida (a lista só pode encolher; `test_architecture` vigia)

1. Varredura da pasta ainda roda na thread da interface. Hoje custa ~70 ms por 3000 fotos em SSD; se `folder.loaded`
   mostrar `scan_ms` alto (disco de rede/nuvem), mover `scan_folder` para um worker (`TaskRunner.run_scan`).
2. `QMessageBox` de calibração (em `main.py`) ainda são estáticos (texto fixo/numérico; sem dado externo).

## Interface: tamanho da janela (0.13.2)

- **Nunca** use `QLabel` comum para texto de tamanho imprevisível (caminho de pasta, nome de arquivo, mensagem de erro): a largura
  mínima do QLabel é a do texto e empurra a janela para além da tela. Use `qtutils.ElidedLabel`.
- Controles novos na barra superior vão na linha que couber (`top_bar.py` tem duas). Depois de mexer na interface, rode
  `tests.test_window_fit`: o tamanho mínimo da janela precisa continuar cabendo em 1280×680.
- Painéis laterais ficam em `QScrollArea` (`MainWindow._scrollable`).
- Testes definem `EDI_CURATOR_NO_EXIT_PROMPT=1` (via `tests/_helpers.isolate_appdata`) para que `win.close()` não abra a pergunta de saída.

## Dependências e GitHub

- `requirements.txt` diz as faixas aceitas; `requirements.lock.txt` fixa as versões usadas por `run.bat` e pelo CI.
- Para atualizar: `uv pip compile requirements.txt --universal --python-version 3.11 --upgrade -o requirements.lock.txt`,
  rode a suíte inteira e só então envie. (No Linux, o PySide6 6.12.0 derrubou `test_triage_controller`; o 6.12.1 passou.)
- A cada envio, `.github/workflows/testes.yml` roda a suíte no Windows.
