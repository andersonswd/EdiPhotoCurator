# Edi Photo Curator 0.10.4 — refatoração, passo 1 de 5

**Nenhuma mudança de comportamento.** As 8 suítes que já existiam passam sem alteração de lógica
(só um import em um teste), e há uma nova suíte sem Qt (`tests/test_batch_service.py`).

## O que foi extraído do `main.py`

| Novo módulo | Papel | Regra |
|---|---|---|
| `app/store.py` — `PhotoStore` | Único dono do estado da sessão: fotos analisadas, fotos escaneadas, limiares, pasta atual. Toda mudança de decisão/marca de olhos grava **banco + memória juntos**. | Sem Qt |
| `app/batch_service.py` — `BatchService` | Operações em lote: auto-triagem (planejar/aplicar), destaques de sequência, reset das automáticas, limpar avaliações, desfazer, cópia do banco, diário v2. | Sem Qt |

A janela principal ficou só com diálogos, mensagens de status e `refresh_view()`. As propriedades
`records_by_key`, `scanned`, `thresholds` e `current_folder` continuam existindo na `MainWindow`,
mas apontam para o `PhotoStore` (compatível com testes e com o resto do código).

## Melhorias de segurança que vieram junto
- Os diários de desfazer nunca se sobrescrevem (se o nome existir, ganha sufixo).
- `records_by_key` e `scanned` não são mais sincronizados à mão em vários métodos.
- Teste automático garante que `store` e `batch_service` **não importam PySide6**.

## Métricas (honestas)
`main.py`: 1780 → 1694 linhas; `MainWindow`: 136 → 133 atributos `self.*`. O ganho deste passo não é
em linhas: é tirar a regra de segurança de dentro da interface e torná-la testável sem abrir janela.
O grosso da redução vem dos passos 2–5.

## Ainda fora do `PhotoStore` (passos seguintes)
- `load_folder` ainda monta os registros a partir do banco (passo 2: mover a hidratação para o store).
- Galeria/filtros (passo 2), painel de triagem e controlador da IA Local (passo 3), detalhes/lupa/sequências (passo 4) e o `__init__` de ~390 linhas (passo 5).

## Regras adotadas para os próximos passos
1. Painéis guardam **chaves**, não dicionários (o `load_folder` recria os dicionários).
2. Painéis emitem sinais; a `MainWindow` conecta. Serviços não importam Qt.
3. Cada passo é uma entrega com todas as suítes passando; sem mudar comportamento junto.
