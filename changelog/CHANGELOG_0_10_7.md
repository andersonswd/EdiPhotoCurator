# Edi Photo Curator 0.10.7 — refatoração, passo 4 de 5

**Comportamento preservado.** Antes de mover qualquer código, escrevi um teste de caracterização
(`tests/test_details_lupa_seq.py`) que descreve o comportamento da 0.10.6; ele passa **idêntico** antes e
depois da extração. Total: 15 suítes, todas OK.

## O que foi extraído do `main.py`

| Módulo | Papel |
|---|---|
| `app/details_panel.py` — `DetailsPanel` | Painel direito: título, resumo técnico, origem da decisão, botões de decisão/olhos, painel da IA, EXIF. Só emite sinais (`decisionRequested`, `openRequested`, `eyeClosedRequested`, `eyeOpenRequested`). |
| `app/lupa_view.py` — `LupaView` | Foto grande com sobreposições (ponto AF e olhos), borda na cor da decisão, cache de 40 prévias, debounce de 45 ms. Guarda só a **chave** da foto e consulta o `PhotoStore` a cada redesenho. |
| `app/sequence_compare.py` — `SequenceCompareView` | Cartões da sequência; emite `approveRequested(key)`. Não guarda registros. |
| `app/sequence_nav_panel.py` — `SequenceNavPanel` | Botões ◀ Seq / Seq ▶ / Ir ★ destaque e o texto da sequência atual. |
| `app/gallery_view.py` (ampliado) | `jump_sequence()` e `jump_to_best_in_group()` agora vivem na galeria. |
| `app/presentation.py` (ampliado) | `summary_line()` e `decision_origin()` (funções puras, antes dentro do `main.py`). |

`_update_details_for_key` virou um orquestrador de 5 linhas (painel de detalhes → navegação de sequência →
lupa → modo atual). Nomes antigos (`detail_title`, `lupa_canvas`, `seq_cards_layout`...) continuam como
propriedades de compatibilidade (`_alias(...)`), removidas no passo 5.

## Duas diferenças de implementação (sem efeito visível)
- Pular entre sequências no modo "Sequência" reconstruía a comparação duas vezes; agora uma (o resultado é o mesmo).
- A lupa reencaixa a foto no próprio `resizeEvent` (antes era o da janela principal, só quando o modo lupa estava ativo).

## Cobertura nova
- Caracterização na janela real (cenário com 2 rajadas + 1 avulsa): detalhes, origem da decisão
  (manual/auto/IA/legado/antigo/sem), resumo técnico, lupa (borda, sobreposições, reencaixe), comparador
  (cartões, borda branca na selecionada, "Selecionar e Aprovar"), navegação entre sequências (laço, avulsa,
  melhor do grupo, modo sequência, filtro).
- `tests/test_panels_step4.py`: cada componente isolado, incluindo falhas (chave desconhecida, arquivo ausente),
  cache limitado e dicionários recriados (sem referências velhas).

## Métricas

| | 0.10.3 | 0.10.4 | 0.10.5 | 0.10.6 | 0.10.7 |
|---|---|---|---|---|---|
| `main.py` (linhas) | 1780 | 1694 | 1546 | 1111 | 817 |
| `MainWindow` (linhas) | 1515 | 1429 | 1298 | 989 | 741 |
| métodos | 63 | 68 | 71 | 69 | 66 |
| atributos `self.*` | 136 | 133 | 127 | 113 | 91 |
| `__init__` (linhas) | 392 | 392 | 370 | 362 | 260 |

O `__init__` caiu de 392 para 260 linhas: o que sobrou é, em grande parte, a barra superior, o painel
esquerdo, o rodapé, as conexões e os atalhos.

## Próximo passo (5 de 5)
Enxugar o `__init__` em funções/blocos de montagem (barra superior, painel esquerdo, centro, rodapé,
conexões, atalhos), remover as propriedades e delegações de compatibilidade migrando os testes para os
componentes, e rodar a suíte completa uma última vez.
