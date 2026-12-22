# Arquitetura (0.13.4)

## Camadas e regras

```
 interface (Qt)                    controle (Qt, sem regra)          regra e dados (SEM Qt)
 ─────────────────────────────     ──────────────────────────────    ───────────────────────────
 main.py  (orquestra)              triage_controller.py              store.py        PhotoStore
 top_bar · left_panel              vlm_controller.py                 batch_service.py BatchService
 gallery_view · filmstrip_bar      analyzer.py (adaptador)            triage.py · calibration.py
 details_panel · lupa_view         finalize.py (diálogo + worker)    organizer.py · xmp_writer.py · ingest.py
 sequence_compare · sequence_nav   viewer.py                         database.py · scanner.py
 triage_panel · vlm_panel · dialogs                                   core.py · eyes.py · sharpness.py
                                                                     eye_backends.py · eye_verdict.py
                                                                     eye_eval.py · timing.py
 theme.py · gallery.py (cartão)                                       presentation.py · config.py
```

1. **Regra não importa Qt.** `store`, `batch_service`, `organizer`, `xmp_writer`, `triage`, `database`…
   (um teste verifica isso para `store` e `batch_service`).
2. **Painéis emitem sinais; a `MainWindow` conecta.** Painéis não se conhecem nem conhecem a janela.
3. **Guardar chaves, não dicionários.** `load_folder` recria os registros; referências antigas ficariam velhas.
4. **Toda mudança de decisão/marca passa pelo `PhotoStore`** (banco + memória juntos). Lotes passam pelo
   `BatchService` (diário v2, desfazível).
5. **Nada escreve na pasta das fotos fora de `organizer`, `xmp_writer` e `ingest`**, e só depois de confirmação.
6. **Relatórios vão para o Histórico** (`history.py`, sem Qt; página `history_view.py`). Todo relatório novo que antes seria só um
   pop-up deve passar por `FlowOrchestrator._record(...)` (ou `TriageController._log_history`). Registrar nunca pode derrubar o fluxo.
7. **Gravação de dados** (config, diários, manifestos, histórico) usa `fsutil` (atômica e durável); veja `docs/RELIABILITY.md`.
   (`ingest` só ESCREVE em pastas novas de ensaio e só LÊ o cartão; `ingest_dialog.py` é a interface dele.)

## O que a `MainWindow` faz (e só isso)
Compor a tela (`_build_ui`), ligar sinais (`_connect_signals`), instalar atalhos (`_install_shortcuts`),
e orquestrar fluxos que cruzam componentes: abrir/analisar pasta, atualizar detalhes ao selecionar,
decisões individuais, finalizar/desfazer organização, calibrar, fechar.

## Mapa de testes
| Suíte | Cobre |
|---|---|
| `test_batch_service`, `test_store_load` | regra e estado, sem Qt |
| `test_safety_091`, `test_organizer` | XMP e mover/copiar/desfazer (segurança dos arquivos) |
| `test_vlm_controller`, `test_theme_vlm_103`, `test_vlm_history` | IA Local, endereço local, escape de HTML |
| `test_triage_controller`, `test_triage_ui` | triagem em lote (sem e com a janela) |
| `test_gallery_view`, `test_panels_step4`, `test_details_lupa_seq` | galeria, painéis, lupa, sequências |
| `test_window_paths` | barra superior, atalhos, arrastar-e-soltar, calibrar, finalizar, slots da IA, fechar |
| `test_finalize_ui`, `smoke_test`, `test_eye_v05` | fluxo de finalização, persistência, olhos |
| `test_eye_verdict`, `test_eye_versioning` | veredito de olhos, versão/backend de olhos, limiares por backend |
| `test_eye_eval`, `test_timing` | avaliação com fotos rotuladas e medição de tempo (`tools/`) |
| `test_analysis_runner`, `test_analysis_worker` | executor paralelo puro (cancelar, falhas por foto, processo morto), olhos que falham, cache de backends; adaptador Qt |
| `test_ingest`, `test_ingest_ui` | ingestão (cartão → SSD → backups, verificação, cancelamento) e fluxo completo com o curador |
| `test_regressions_0133` | sequência com rejeição manual, reversão que falha, Desfazer depois de cópia |
| `test_confiabilidade_0134` | duplicata entre discos, cancelar a IA, proxy |
| `test_triage_sequences` | regras de sequência da Auto-Triagem |
| `test_crash_safety` | queda no meio de mover, `.part` órfão, XMP alterado durante a gravação |

## Como adicionar algo
- Nova regra: módulo sem Qt + teste sem Qt; depois um controlador/painel fino.
- Novo botão: no painel que o contém (sinal novo); a `MainWindow` só conecta em `_connect_signals`.
- Novo atalho: uma linha em `_install_shortcuts`.

## O que ainda poderia sair da `MainWindow` (opcional, não feito)
Fluxo de análise (`start_analysis`, `add_result`, `analysis_finished`) e de organização/desfazer
(`finalize`, `undo_last`) poderiam virar `AnalysisController` e `OrganizationController`.

## Olhos: como trocar ou melhorar o método (0.10.9)
1. Criar a classe do backend (contrato em `app/eye_backends.py`: `analyze(rgb, gray)` devolve `face_count`, `ear_min`,
   `ear_main`, `eye_sharpness`, `faces_json`).
2. Registrar em `config.EYE_BACKENDS` (módulo, classe, **versão**, limiares padrão) e trocar `config.EYE_BACKEND`.
3. Abrir a pasta e analisar: só os olhos são refeitos (`analysis_mode="eyes"`).
4. Comparar com `python tools/eval_eyes.py` usando suas marcações C/V antes de confiar na triagem automática.
A decisão (aberto/semicerrado/fechado) fica em `app/eye_verdict.py`; triagem, filtros e rótulos só consomem esse veredito.

## Análise paralela (0.11.1)
`analysis_runner.py` (sem Qt) executa o lote e mescla resultados; `analyzer.AnalysisWorker` só liga isso a sinais.
`eye_backends.py` lê `config` na hora e guarda instâncias por assinatura (módulo, classe, versão).
