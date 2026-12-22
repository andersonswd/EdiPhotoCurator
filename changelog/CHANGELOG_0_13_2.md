# 0.13.2 — Janela que cabe na tela + saída segura

## 1. Janela maior que a tela

**Sintoma:** o programa abria ajustado ao monitor e, "do nada", ficava maior que a tela.

**Causa (medida):** o tamanho mínimo da janela era ditado por duas coisas:
- A **barra superior**, com 12 controles numa linha só, exigia **~1590 px de largura mínima** (1700 px a partir do botão
  Histórico, na 0.13.0) e crescia ainda mais quando o rótulo da pasta recebia um caminho longo (1800–1900 px). Qualquer tela
  de notebook (1366 px, ou 1920 px com escala de 125–150%) é menor que isso, então o Qt aumentava a janela além da tela. O
  mesmo valia para a mensagem de status do rodapé.
- Os **painéis esquerdo e direito** exigiam **~550 px de altura mínima**, e o total passava de 745 px, mais que a área útil de
  telas pequenas.

**Correção:**
- Barra superior em **duas linhas** (ações do fluxo / modos de visualização): largura mínima 822 px.
- Caminho da pasta e mensagem de status **abreviados com "…"** (`ElidedLabel`); o texto completo fica na dica ao passar o mouse.
- Painéis laterais dentro de **áreas rolantes**: se faltar altura, eles rolam.
- Tamanho inicial limitado a 96% da área útil da tela e centralizado; ao **trocar de monitor, mudar a escala do Windows ou a barra
  de tarefas**, a janela encolhe se passou da tela e volta para a área visível. Janela maximizada não é mexida.
- Resultado: tamanho mínimo **1067×542** (antes 1715×745) e não cresce com texto longo.

## 2. Botão X: confirmar e sair com segurança

- Ao fechar (X, Alt+F4), o programa **sempre pergunta "Deseja sair?" com Sim e Não** (padrão Não). "Não" não muda nada.
- Se houver tarefa em andamento (organização/.xmp, ingestão, desfazer, análise), o texto explica o que acontece. "Sim" faz a
  **saída ordenada**: pede a todas as tarefas que parem no próximo ponto seguro (a foto/arquivo em andamento termina, o diário é
  gravado), **espera todas terminarem**, grava o banco e só então fecha. Mostra "Encerrando com segurança..." e cursor de espera.
- Se uma tarefa foi interrompida, isso fica registrado no **Histórico**, com o que fazer (por exemplo, "Desfazer última
  organização"). A ingestão interrompida deixa a pasta marcada como INCOMPLETA (0.12).
- Não pergunta de novo se já está fechando, nem quando o Windows está encerrando a sessão (não dá para bloquear o desligamento).
- Os botões padrão do Qt agora aparecem **em português** ("Sim"/"Não") usando as traduções que acompanham o PySide6.

## Testes

`test_window_fit` (novo): regra de tamanho, mínimo cabe em 1280×680, texto longo não aumenta a janela, janela grande/fora da tela
volta, painéis rolam. `test_close_guard` (reescrito): pergunta no X, "Não" mantém tudo, "Sim" cancela todas as tarefas **antes** de
esperar, grava o banco, registra no Histórico, decisão gravada em disco. `test_dialog_buttons`: Sim/Não em português.
Todas validadas por mutação. Testes automáticos definem `EDI_CURATOR_NO_EXIT_PROMPT=1` (em `tests/_helpers.py`) para fechar
janelas por código sem a pergunta.

## Compatibilidade

Sem mudança em dados, banco ou diários. Layout: a barra superior ocupa uma linha a mais (≈36 px), compensada pelos painéis rolantes.
