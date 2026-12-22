# Edi Photo Curator 0.10.2

## Correções de interface e relatórios

- A grade volta a ser a visualização principal ao iniciar e concluir a análise.
- A grade é atualizada progressivamente durante a análise, em pequenos lotes, mantendo o filmstrip sincronizado.
- O relatório da IA Local usa uma janela própria com conteúdo rolável, em vez de uma caixa de mensagem que pode apresentar somente os botões.
- O relatório mostra tentativas, respostas válidas, sugestões de aprovação/rejeição/pendência, inconclusivos, falhas e itens não processados.
- O relatório separa as sugestões da VLM das decisões manuais confirmadas pela Edi e das decisões legadas.
- A Auto-Triagem apresenta um diálogo próprio de revisão antes de aplicar as sugestões e um relatório após a aplicação.
- O relatório da Auto-Triagem deixa explícito que classificações automáticas não são confirmações humanas; a janela de resultado oferece atalhos para abrir na grade os filtros Aprovadas, Rejeitadas e Pendentes.
- A Auto-Triagem mantém a preservação das decisões manuais e a possibilidade de desfazer classificações automáticas.

## Validação

- `app/main.py` compilado com `py_compile`.
- `tests.test_vlm_history` executado com sucesso.
- Testes de interface Qt não executados neste ambiente porque PySide6 não está instalado. Devem ser executados no Windows com as dependências do projeto.
