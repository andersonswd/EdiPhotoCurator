# 0.13.1 — Correção: botão "Aplicar sugestões" da Auto-Triagem

## Problema

No diálogo "Revisar Auto-Triagem", o botão **Aplicar sugestões** não fazia nada: o clique não fechava o diálogo e a triagem
não era aplicada (só "Cancelar" e fechar a janela funcionavam).

## Causa

O botão era criado com o papel `ApplyRole` do `QDialogButtonBox`, que **não emite o sinal `accepted`** (só `AcceptRole` e
`YesRole` emitem). O diálogo ligava a aplicação a `accepted`, então ela nunca disparava. O código era o mesmo na 0.11.8; a
reprodução em Qt offscreen falha também lá. Os testes antigos chamavam `_apply()` direto e por isso não pegavam o defeito.

## Correção

- `TriagePlanDialog`: "Aplicar sugestões" passa a usar `AcceptRole` (como o diálogo "Limpar avaliações" já fazia) e é o botão padrão.
- Novo `tests/test_dialog_buttons.py`: abre o diálogo, **clica de verdade** no botão e confere que ele fecha e pede a aplicação;
  também cobre "Cancelar" e "Limpar selecionados". Validado por mutação (voltando para `ApplyRole`, o teste falha).

Nenhuma mudança em dados, banco ou diários.
