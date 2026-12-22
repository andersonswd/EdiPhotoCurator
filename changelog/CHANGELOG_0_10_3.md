# Edi Photo Curator 0.10.3

## Problemas relatados e causas

| Problema | Causa encontrada | Correção |
|---|---|---|
| Letras do pop-up quase da cor do fundo | O estilo do app definia só a **cor do texto** (clara); pop-ups e diálogos ficavam com o **fundo claro** padrão. Reproduzido com captura de tela. | Tema escuro completo (`app/theme.py`: paleta + estilo, aplicado ao aplicativo inteiro). Teste automático mede contraste do pop-up. |
| "Reanalisar tudo" não funcionava | O checkbox não estava ligado a nada: o botão continuava "Tudo analisado" e desativado. | Agora o botão vira "Reanalisar tudo (N)" e executa; as decisões são mantidas (testado). |
| "Desfazer auto-triagem" / "Resetar decisões automáticas" pareciam não funcionar | (1) as confirmações eram ilegíveis (item 1); (2) o desfazer procurava o diário pelo **texto do caminho**: o seletor de pastas usa `/` e o arrastar-e-soltar usa `\`, então o mesmo ensaio "não tinha triagem para desfazer". | O desfazer identifica as **fotos** do lote, não o texto do caminho. Reset também passou a ser um lote desfazível. Botão renomeado: **Desfazer último lote** (auto-triagem, destaques, reset ou limpeza). |
| Pastas de teste reabrem com avaliações antigas | É a persistência por foto (esperada), mas faltava um jeito confiável de limpar. | Novo **Limpar avaliações da pasta...**: você escolhe o que apagar (automáticas / suas / marcas de olhos / avaliações da IA), o app salva uma cópia do banco antes e as decisões/marcas podem ser desfeitas. |

## Segurança para enviar ao Lightroom

Verificado em fóruns e documentação da Adobe (incluindo respostas de funcionário da Adobe):

- O Lightroom Classic lê sidecar `.xmp` **só de RAW**. Em JPEG/TIFF/PNG ele lê apenas os metadados de dentro do arquivo. Por isso fotos só-JPEG agora são **puladas** (antes recebiam um `.xmp` sem efeito) e seus JPEG nunca são alterados.
- A bandeira **Rejeitada** do Lightroom (13.2+) é `xmpDM:pick="-1"` + `xmpDM:good="false"`. O app gravava `xmp:Rating=-1` (convenção do Bridge), que o Lightroom não usa como rejeição. Corrigido: Rejeitada = bandeira + etiqueta vermelha, **sem mexer nas estrelas**. Aprovada = bandeira Pick + 4 estrelas + etiqueta verde.
- O Lightroom só lê o sidecar na importação (ou com Metadata > Read Metadata from File). Em fotos **já no catálogo**, "Read Metadata from File" substitui as edições guardadas só no catálogo. O diálogo agora explica: **grave o XMP antes de importar** a pasta.
- Bandeiras/notas/etiquetas que já existem no sidecar são mantidas (a menos que você marque a opção de sobrescrever).
- O aviso de decisões não revisadas agora inclui as **legadas** (origem não verificável, que podem ter vindo da IA na 0.10).

## IA Local: fotos só saem para o computador/rede local

- Endereços fora do computador/rede privada exigem confirmação explícita (padrão "Não"), com aviso sobre fotos de clientes e crianças; endereço inválido é recusado.
- Redirecionamentos HTTP são bloqueados (um servidor local não consegue desviar as fotos).

## Validação (executada no ambiente de build, com PySide6)

`test_safety_091` (16 casos), `test_organizer`, `test_eye_v05`, `test_vlm_history`, `smoke_test`,
`test_finalize_ui`, `test_triage_ui` (inclui os 3 botões, limpar avaliações, reanalisar) e
`test_theme_vlm_103` — todos OK. Não testado: Windows real e Lightroom real.

## Teste seguro no Lightroom (faça antes do primeiro ensaio de verdade)

1. Copie **5 fotos RAW** (.ARW) para uma pasta de teste nova (nunca o ensaio real). Avalie: 2 aprovadas, 2 reprovadas, 1 pendente.
2. No app: Finalizar curadoria > Gravar .XMP. Confira o resumo e confirme.
3. No Lightroom Classic (13.2 ou mais novo): **importe essa pasta** (Add). Confira: aprovadas com bandeira Pick + 4★ + verde; reprovadas com bandeira Rejeitada (esmaecidas) + vermelho.
4. Só depois use em ensaios reais. Ao excluir rejeitadas no Lightroom, escolha **"Remover do catálogo"**, nunca "Excluir do disco".
5. Se algo sair diferente do esperado, o botão "Desfazer última organização" restaura os sidecars.
