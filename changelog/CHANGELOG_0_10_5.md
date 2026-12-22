# Edi Photo Curator 0.10.5 — refatoração, passo 2 de 5

**Nenhuma mudança de comportamento.** As 9 suítes anteriores passam sem alterar a lógica; duas novas
cobrem o que foi extraído (`test_store_load` sem Qt, `test_gallery_view` em modo offscreen).

## O que foi extraído do `main.py`

| Módulo | Papel |
|---|---|
| `app/gallery_view.py` — `GalleryView` | Cria e possui a **grade** e a **faixa (filmstrip)**; reconstrói os itens na ordem de captura com sequências; filtro; seleção sincronizada entre as duas listas; navegação (`step_visible`). Lê o estado do `PhotoStore` e trabalha só com **chaves**. |
| `app/store.py` — `PhotoStore` (ampliado) | `load(scanned)` hidrata do banco (decisões, origem, marcas, última avaliação da IA e análises ainda válidas); `is_fresh`, `pending(reanalisar_tudo)`, `add_analysis`. |

`GalleryView` é um `QObject` (não um único widget) porque a grade e a faixa ficam em pontos diferentes
do layout; a janela principal só posiciona `gallery.grid` e `gallery.filmstrip`.

Sinais que a janela principal conecta: `keySelected(key)` → detalhes; `keyActivated(key)` → modo lupa
(duplo clique); `countsChanged(mostradas, total)` → contador.

A `MainWindow` manteve os nomes antigos (`list_widget`, `filmstrip`, `items_by_key`, `ordered_records`,
`visible_keys()`, `select_key()`, `refresh_view()`...) como propriedades/delegações de uma linha, então
testes e o resto do código continuam funcionando. Elas serão removidas no passo 5.

## Métricas

| | 0.10.3 | 0.10.4 | 0.10.5 |
|---|---|---|---|
| `main.py` (linhas) | 1780 | 1694 | 1546 |
| `MainWindow` (linhas) | 1515 | 1429 | 1298 |
| métodos | 63 | 68 | 71 |
| atributos `self.*` | 136 | 133 | 127 |
| `__init__` (linhas) | 392 | 392 | 370 |

## Próximos passos
3. `TriagePanel` + `VlmController`/`VlmPanel` (triagem e IA Local ~400 linhas).
4. Detalhes, lupa e comparação de sequências.
5. Enxugar o `__init__` e remover as delegações de compatibilidade.

Regras mantidas: painéis guardam chaves; sinais sobem, métodos descem; serviços não importam Qt;
uma entrega por passo com todas as suítes passando.
