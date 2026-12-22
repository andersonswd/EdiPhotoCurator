# 0.13.0 — Histórico de relatórios

Pedido da usuária: depois de fechar o pop-up da triagem (ou da ingestão, da IA Local...) a informação sumia. Agora há uma
aba para consultá-la, sem misturar mais controles na interface de curadoria.

## Novo

- **Aba "Histórico" (botão na barra superior, atalho H).** Lista à esquerda (mais novos primeiro, com ícone ⚠/✖ para
  avisos/erros), relatório completo à direita, filtros por **ensaio** ("Este ensaio" é o padrão ao abrir a aba) e por
  **tipo**, e **Copiar relatório**. Quando está vazia, explica o que vai aparecer.
- **O que fica registrado:** ingestão do cartão, análise, Auto-Triagem e demais lotes (destaques das sequências, desfazer lote,
  resetar automáticas, limpar avaliações), IA Local, Finalizar (mover/copiar/.xmp), Desfazer, recuperação de organização
  interrompida e avisos da verificação de partida.
- **Persistente:** `historico.jsonl` em `%LOCALAPPDATA%\EdiPhotoCurator` (uma linha por relatório, gravada com `fsync`).
  Sobrevive a fechar o programa e a quedas; uma linha cortada por queda é ignorada sem perder as demais. Mantém as 2000 mais
  recentes. Reaproveita o ensaio como chave: `01 RAW`, `01 RAW\Selecionadas` e a pasta do ensaio ficam juntos.
- Módulos: `app/history.py` (sem Qt) e `app/history_view.py` (página). O orquestrador recebe `history=` e registra nos pontos
  onde antes só havia pop-up; a `TriageController` recebe `record=`.

## Segurança

- Registrar **nunca** derruba o fluxo: falha de disco, ouvinte com erro ou histórico ausente viram log e o programa segue.
- Na aba Histórico os atalhos que agem sobre a **foto atual** (A, R, P, C, V, T, O, Espaço, setas) ficam desligados: não há
  foto à vista, e um toque distraído não deve decidir uma foto invisível. G, E e H continuam.
- Texto dos relatórios é exibido sempre como texto puro (nunca HTML).

## Testes

`test_history` (armazenamento, filtros, queda no meio da gravação, rodízio, e o orquestrador registrando cada etapa) e
`test_history_ui` (aba vazia, atualização na hora, filtros, persistência entre janelas, atalhos desligados, triagem registrada).

## Compatibilidade

Sem mudança no banco nem nos diários. Instalações anteriores simplesmente começam com o histórico vazio.
