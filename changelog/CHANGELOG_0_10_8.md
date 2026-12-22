# Edi Photo Curator 0.10.8 — refatoração, passo 5 de 5 (final)

**Comportamento preservado.** Testes: 16 suítes, todas OK (a nova `test_window_paths` cobre os caminhos da
janela que nenhum outro teste exercitava).

## O que mudou
- **`__init__` virou uma composição de 10 linhas**: `_init_state()` (estado e serviços), `_build_ui()`
  (composição), `_connect_signals()` e `_install_shortcuts()`. O maior método da janela passou de 392 para 46 linhas.
- **Três widgets novos** tiram a construção da tela do `main.py`:
  `TopBar` (barra superior), `LeftPanel` (filtro, sequências, triagem, calibração) e `FilmstripBar`
  (faixa inferior). Todos só emitem sinais.
- **Estilo da janela** foi para `theme.py` (`MAIN_WINDOW_QSS`), junto do tema dos diálogos.
- **Camadas de compatibilidade removidas**: as propriedades `records_by_key`, `scanned`, `thresholds`,
  `current_folder`, `list_widget`, `detail_title`, `lupa_canvas`... e ~18 delegações de uma linha. Os testes
  foram migrados para os componentes (`win.store`, `win.gallery`, `win.details`, `win.top`, `win.left`...).

## Como garanti que nada quebrou (o `pyflakes` não vê atributos que sumiram)
1. Verificação estática do AST: todo `self.X` usado na `MainWindow` existe (único "ausente": `self.seq_nav`, que
   achei e corrigi para `self.left.seq_nav`).
2. Verificação em janela real: os 198 pares `self.<componente>.<atributo>` resolvem
   (`worker`/`org_worker` só existem durante uma execução, como antes).
3. `test_window_paths`: botões da barra superior, todos os 12 atalhos de teclado, setas do filmstrip,
   botões do painel de detalhes, calibrar (inclusive aplicar e gravar em disco), desfazer organização,
   finalizar, slots da IA Local, arrastar-e-soltar (pasta aceita, arquivo recusado) e `closeEvent`.

## Métricas do projeto todo

| | 0.10.3 | 0.10.5 | 0.10.7 | 0.10.8 |
|---|---|---|---|---|
| `main.py` (linhas) | 1780 | 1546 | 817 | 526 |
| `MainWindow` (linhas) | 1515 | 1298 | 741 | 467 |
| métodos | 63 | 71 | 66 | 38 |
| atributos `self.*` | 136 | 127 | 91 | 58 |
| `__init__` (linhas) | 392 | 370 | 260 | 10 |
| maior método | __init__ (392) | __init__ (370) | __init__ (260) | _connect_signals (46) |

`main.py` agora é um orquestrador de 526 linhas; a lógica vive em 38 módulos em `app/`.

## O que NÃO foi feito (de propósito)
- O fluxo de análise e o de organização/desfazer ainda estão na `MainWindow` (~150 linhas). Cabem em
  `AnalysisController`/`OrganizationController` se um dia incomodar; não vale arriscar sem necessidade.
- Testado só no Linux (PySide6 offscreen). Falta o teste no Windows real.
