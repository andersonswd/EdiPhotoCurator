# Edi Photo Curator 0.13.4

Programa para Windows 11 (Python 3.11 ou 3.12) que cuida do caminho da foto, do cartão até a seleção final:
**ingere** o cartão com conferência SHA-256, **analisa** (nitidez, olhos, sequências), **sugere** aprovadas/reprovadas
e **organiza** o resultado. A decisão final é sempre da fotógrafa.

> **© 2026 Anderson. Todos os direitos reservados.** Software de uso pessoal e privado.
> **É proibida a cópia, distribuição, divulgação ou modificação, total ou parcial, sem autorização prévia e por escrito
> do autor.** Detalhes na seção [Direitos autorais](#direitos-autorais).

## Princípio de segurança

**O programa nunca apaga fotos.** Os únicos comandos que escrevem na pasta das fotos são os do botão **Finalizar...**
(mover/copiar para `Selecionadas`/`Reprovadas`, ou gravar sidecars `.xmp`), sempre depois de um resumo e de uma
confirmação cujo padrão é "Não", e sempre com **Desfazer**. A partir da 0.12, uma queda de energia ou o fechamento do
programa no meio de uma tarefa também termina em estado recuperável (veja `docs/RELIABILITY.md`).

## Como usar

1. Dê duplo clique em `run.bat` (cria o ambiente e instala as dependências na primeira vez e quando `requirements.lock.txt` muda).
2. **Ingerir cartão...** (botão, ou `ingest.bat`): copia o cartão para o SSD e para os backups, confere por SHA-256,
   abre o ensaio, analisa e sugere a Auto-Triagem. O cartão nunca é alterado.
3. Revise na galeria. Atalhos: **Enter/Espaço** ampliar, **A** aprovar, **R** rejeitar, **P** pendente,
   **C**/**V** marcar olhos fechados/abertos, **O** liga/desliga as caixas dos olhos, **H** abre o **Histórico**.
4. **Finalizar curadoria...** (botão verde): organiza em `01 RAW\Selecionadas` e `01 RAW\Reprovadas` (mover ou copiar), ou
   grava `.xmp` para o Lightroom. **Desfazer última organização** devolve tudo.

**Fechar o programa:** o botão X sempre pergunta "Deseja sair?" (Sim/Não). Com "Sim", o programa conclui com segurança o que
estiver em andamento, grava o banco e só então fecha; com "Não", nada muda.

Dados do usuário ficam em `%LOCALAPPDATA%\EdiPhotoCurator` (trocar a pasta do programa por uma versão nova não apaga nada).

## O que o programa faz

**Ingestão.** Copia cartão → SSD + backup(s) com SHA-256, nunca sobrescreve, confere espaço livre e grava
`transacao_log.txt` e `checksums_sha256.txt` em cada ensaio. Uma pasta de ensaio fica marcada com
`INGESTAO_INCOMPLETA.txt` até ser copiada **e** verificada; se algo interromper, o programa avisa ao abrir a pasta.

**Análise.** Pareia Sony ARW + JPEG; nitidez por regiões (não penaliza retrato com fundo desfocado); dados EXIF e aviso de
áreas estouradas; análise paralela em vários processos; miniaturas em cache (reabrir uma pasta é instantâneo); só fotos
novas ou alteradas são reanalisadas.

**Sequências.** Agrupa fotos seguidas parecidas (horário EXIF + pHash) e marca a mais nítida. Filtros "Melhor de cada
sequência" e "Somente sequências".

**Olhos.** Detecta rostos (passe global + tiles de 512 px e 320 px) e mede a abertura de cada olho (EAR) com modelos ONNX
do MediaPipe (`app/models/NOTICE.txt`), na CPU. Em grupo vale o pior rosto. Filtros: olhos fechados (suspeita), semicerrados
(revisar), sem rosto detectado. **Calibrar olhos** ajusta os limites a partir das marcações C/V (mínimo 5 fechados e 10
abertos); **Calibrar nitidez** usa suas decisões (mínimo 10 de cada).

**Auto-Triagem.** Decisões automáticas são marcadas como tal (com motivo), nunca sobrescrevem decisões manuais e podem ser
desfeitas ("Desfazer último lote"). "Resetar" só zera as automáticas, e também é desfazível. Há aviso quando os limiares
ainda não foram calibrados. Cores em volta da miniatura: verde = aprovada, vermelho = reprovada, amarelo = pendente.

**IA Local (VLM, opcional, via LM Studio).** Dá sugestões (estado dos olhos, nitidez, expressão, composição, problemas
técnicos, comentário), guardadas à parte (`vlm_assessments`). A IA **não** aprova/reprova, **não** altera decisões humanas e
não marca olhos. Ao terminar mostra um relatório. Decisões antigas da 0.10 marcadas como `manual` aparecem como "legado
(origem não verificável)": não há como saber retroativamente quais foram humanas.

**Histórico.** Botão **Histórico (H)** na barra superior: guarda, em disco, os relatórios de cada etapa (ingestão,
análise, Auto-Triagem e demais lotes, IA Local, Finalizar, Desfazer, recuperação e avisos de partida). O que antes sumia ao
fechar o pop-up fica consultável, por ensaio e por tipo, mesmo depois de fechar o programa. Na aba, os atalhos que decidem a
foto atual (A, R, P, C, V...) ficam desligados.

**Finalização.** RAW + JPEG (+ `.xmp`) andam sempre juntos; se um falhar, o outro volta. Nunca sobrescreve (nome repetido
vira `_2`, `_3`...). Mover no mesmo disco = renomear; para outro disco: copia, confere SHA-256 e só então remove o original.
Modo "Copiar" mantém tudo onde está. Grava `curadoria_log.txt`. As decisões acompanham as fotos.

**Sidecars `.xmp` (Lightroom).** Só edita nota/etiqueta/bandeira (`xmp:Rating`, `xmp:Label`, `xmpDM:pick`, `xmpDM:good`),
preservando o resto byte a byte; nunca substitui sidecar que não consiga ler com certeza; grava de forma atômica; guarda cópia
do original. Padrão: não grava pendentes e não sobrescreve nota/etiqueta existentes. No Lightroom, ao excluir rejeitadas
escolha **"Remover do catálogo"**, nunca "Excluir do disco".

## Confiabilidade (0.12)

Diários de desfazer e registros de intenção gravados com `fsync`; recuperação automática na partida (organização, lote de
`.xmp`, banco); banco com migração atômica, cópias verificadas e restauração se corromper; configurações com cópia `.bak`;
um programa por vez; confirmação ao fechar durante uma tarefa de disco. Matriz completa de falhas: `docs/RELIABILITY.md`.

## Limites conhecidos

- Os limites iniciais de olhos (fechado < 0,15; semicerrado < 0,20) **não** foram validados com fotos reais: calibre com as
  fotos da Edi antes de confiar. EAR é heurística sensível a perfil, óculos, oclusão, expressão, desfoque e pose.
- Sorriso largo, óculos e sol forte podem dar falso "semicerrado". Só rostos humanos (pets aparecem como "Sem rosto detectado").
  Rostos muito pequenos, de perfil ou ocluídos ainda podem não ser detectados; **ausência de rosto não prova que não há pessoas**.
- Os modelos ONNX não são um classificador treinado para olhos abertos/fechados.
- Usa só a CPU por padrão (GPU/DirectML: veja `EYE_PROVIDERS` em `app/config.py`, não testado).
- ARW sem JPEG usa a prévia embutida no RAW (menor que a foto real).
- A ingestão não é retomável: uma queda exige ingerir de novo (o cartão está intacto).

## Estrutura do projeto e documentação

| Onde | O que é |
|---|---|
| `app/` | código-fonte (camadas descritas em `ARQUITETURA.md`) |
| `ARQUITETURA.md` | camadas, regras e mapa de testes |
| `docs/MAINTENANCE.md` | checklist de manutenção, eventos de log, como entregar uma versão |
| `docs/ORCHESTRATOR.md` | camada de orquestração (fluxos, estados, recuperação) |
| `docs/RELIABILITY.md` | mecanismos e matriz de falhas da 0.12 |
| `changelog/` | histórico de versões, um arquivo por versão (índice em `changelog/README.md`) |
| `tests/` | testes (`tests/README.md`) |
| `tools/` | ferramentas somente leitura: `eval_eyes.py` (compara métodos de olhos com suas marcações C/V), `timing_report.py` (onde o tempo vai), `bench_load.py` |
| `run.bat` / `ingest.bat` | iniciar o programa / abrir direto a ingestão |

O roteiro de teste seguro no Lightroom está em `changelog/CHANGELOG_0_10_3.md`.

## Testes

Todos: `.venv\Scripts\python.exe -m tests.run_all` (use `--fast` para pular os lentos). Individuais, por exemplo:
`-m tests.test_reliability`, `-m tests.test_organizer`, `-m tests.test_safety_091`, `-m tests.smoke_test`. Usam imagens e
arquivos sintéticos; depois, teste com 30–50 fotos reais e compare com a seleção da Edi.

## Roadmap sugerido

1. Avaliar com dataset real e medir recall/precisão por tamanho de rosto; depois comparar um classificador dedicado de olhos.
2. Usar a nitidez dos olhos como critério principal em retratos.
3. "Aprovar a melhor da sequência" em lote (apenas marcação, reversível).
4. Exportar a lista de aprovadas (nomes RAW+JPEG) para o fluxo de ingestão/edição.

## Direitos autorais

**Copyright © 2026 Anderson. Todos os direitos reservados.**

Este software é de uso pessoal e privado do autor. **É proibida a cópia, a distribuição, a divulgação, a publicação e a
modificação, total ou parcial, do código, da documentação ou do programa, sem autorização prévia e por escrito do autor.**
Nenhuma licença de uso, expressa ou implícita, é concedida a terceiros.

Lembretes:

- **Antes de compartilhar** o zip, o repositório ou qualquer parte do código (com amigos, na internet, em fóruns, ao pedir
  ajuda), confirme que é autorizado. Se hospedar em GitHub ou similar, use repositório **privado**.
- O programa usa componentes de terceiros, cada um com a sua licença (por exemplo PySide6, ONNX Runtime e os modelos do
  MediaPipe, veja `app/models/NOTICE.txt`). O aviso acima vale para o código do autor, não para eles. Se um dia o programa
  for distribuído a outras pessoas, revise essas licenças primeiro.
- As fotos dos ensaios pertencem à fotógrafa e aos seus clientes, e não fazem parte deste aviso.
- Este texto é um lembrete, não aconselhamento jurídico; se o projeto virar comercial, consulte um profissional.
