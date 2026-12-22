# Histórico de versões

Um arquivo por versão, da mais nova para a mais antiga. Para saber **como o programa é hoje**, leia o `README.md`;
aqui fica a história: o que mudou, por quê e como foi testado.

| Versão | Resumo | Arquivo |
|---|---|---|
| 0.13.4 | Confiabilidade: sem duplicata entre discos, cancelar a IA na hora, rede local sem proxy | [CHANGELOG_0_13_4.md](CHANGELOG_0_13_4.md) |
| 0.13.3 | Correções: sequências, par RAW+JPEG separado, Desfazer depois de cópia | [CHANGELOG_0_13_3.md](CHANGELOG_0_13_3.md) |
| 0.13.2 | Janela que cabe na tela + saída segura (Sim/Não ao fechar) | [CHANGELOG_0_13_2.md](CHANGELOG_0_13_2.md) |
| 0.13.1 | Correção: botão "Aplicar sugestões" da Auto-Triagem | [CHANGELOG_0_13_1.md](CHANGELOG_0_13_1.md) |
| 0.13.0 | Histórico de relatórios | [CHANGELOG_0_13_0.md](CHANGELOG_0_13_0.md) |
| 0.12.0 | Reliability Release | [CHANGELOG_0_12_0.md](CHANGELOG_0_12_0.md) |
| 0.11.8 | Etapa 6c: Triagem em lote sai do controlador | [CHANGELOG_0_11_8.md](CHANGELOG_0_11_8.md) |
| 0.11.7 | Etapa 6b: Ingestão sai do diálogo | [CHANGELOG_0_11_7.md](CHANGELOG_0_11_7.md) |
| 0.11.6 | Etapa 6a: Finalizar sai do diálogo | [CHANGELOG_0_11_6.md](CHANGELOG_0_11_6.md) |
| 0.11.5 | Etapa 5b: recuperação de diários sem falhas silenciosas | [CHANGELOG_0_11_5.md](CHANGELOG_0_11_5.md) |
| 0.11.4 | Etapa 5: fechamento e hardening | [CHANGELOG_0_11_4.md](CHANGELOG_0_11_4.md) |
| 0.11.3 | Etapa 4: camada de orquestração | [CHANGELOG_0_11_3.md](CHANGELOG_0_11_3.md) |
| 0.11.2 | Etapa 3: estabilidade da janela principal | [CHANGELOG_0_11_2.md](CHANGELOG_0_11_2.md) |
| 0.11.1 | Etapa 2: motor de análise paralela e backends de olhos | [CHANGELOG_0_11_1.md](CHANGELOG_0_11_1.md) |
| 0.11.0 | ingestão do cartão integrada (substitui o Ingestao_Fotos.ps1) | [CHANGELOG_0_11_0.md](CHANGELOG_0_11_0.md) |
| 0.10.9 | base para evoluir a detecção de olhos, segurança dos arquivos e medição | [CHANGELOG_0_10_9.md](CHANGELOG_0_10_9.md) |
| 0.10.8 | refatoração, passo 5 de 5 (final) | [CHANGELOG_0_10_8.md](CHANGELOG_0_10_8.md) |
| 0.10.7 | refatoração, passo 4 de 5 | [CHANGELOG_0_10_7.md](CHANGELOG_0_10_7.md) |
| 0.10.6 | refatoração, passo 3 de 5 | [CHANGELOG_0_10_6.md](CHANGELOG_0_10_6.md) |
| 0.10.5 | refatoração, passo 2 de 5 | [CHANGELOG_0_10_5.md](CHANGELOG_0_10_5.md) |
| 0.10.4 | refatoração, passo 1 de 5 | [CHANGELOG_0_10_4.md](CHANGELOG_0_10_4.md) |
| 0.10.3 | — | [CHANGELOG_0_10_3.md](CHANGELOG_0_10_3.md) |
| 0.10.2 | — | [CHANGELOG_0_10_2.md](CHANGELOG_0_10_2.md) |
| 0.10.1 | — | [CHANGELOG_0_10_1.md](CHANGELOG_0_10_1.md) |

## Ao criar uma nova versão

1. Suba o número em `app/main.py` (título da janela).
2. Crie `CHANGELOG_x_y_z.md` nesta pasta (o que mudou, riscos, testes, compatibilidade).
3. Acrescente uma linha na tabela acima e atualize o README se algo do uso diário mudou.
