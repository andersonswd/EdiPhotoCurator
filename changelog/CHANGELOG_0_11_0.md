# 0.11.0 — ingestão do cartão integrada (substitui o Ingestao_Fotos.ps1)

Um programa só: **cartão → SSD → backup(s) → curadoria → Selecionadas / Reprovadas**.

## Fluxo
1. **Ingerir cartão...** (botão na barra superior, ou `ingest.bat`): escolhe cartão, projeto/ensaio e destinos.
2. Copia **cartão → SSD** (hash SHA-256 calculado na leitura, depois SSD conferido e cartão relido), e só então
   **SSD → cada backup** (conferido contra o cartão). SSD reprovado = nenhum backup é feito.
3. Ao terminar, o ensaio do **SSD** abre no curador, é **analisado** e a **Auto-Triagem** é sugerida
   (você vê o plano e confirma; nada é aplicado sozinho).
4. Você revisa (A/R/P) e usa **Finalizar...**: neste ensaio ele já abre em **Mover** e propõe
   `<ensaio>\01 RAW\Selecionadas` e `\Reprovadas`. Dá para desfazer.
5. O(s) **backup(s) ficam com o ensaio original completo**, sem curadoria.

## O que veio do script (mantido)
Nomes `AAAA-MM-DD - Projeto` / `Ensaio NN - AAAA-MM-DD [- tipo]`; vários ensaios por projeto (número automático
olhando todos os discos); `01 RAW` + `02 Exportadas\Web|Alta`; `projeto.txt`; `transacao_log.txt` e
`checksums_sha256.txt` por ensaio; nunca sobrescreve; cartão somente leitura; confere espaço (+5%), discos distintos,
disco do Windows (aviso) e esqueleto vazio de tentativa anterior; ejetar cartão ao final.

## O que mudou
- Python puro (`app/ingest.py`, sem Qt) no lugar de robocopy: cada arquivo vai para `.part`, `fsync`, e só então
  recebe o nome final; até 3 tentativas por arquivo; cancelável sem deixar `.part`.
- A data do ensaio sugerida vem do dia em que a maioria das fotos foi feita.
- Vários backups podem ser adicionados/removidos na janela; a última escolha de destinos fica salva.
- `python -m app.main --ingest` (ou `ingest.bat`) abre direto na janela de ingestão.

## Arquivos
Novos: `app/ingest.py`, `app/ingest_dialog.py`, `ingest.bat`, `tests/test_ingest.py`, `tests/test_ingest_ui.py`.
Alterados: `app/main.py`, `app/top_bar.py`, `app/finalize.py` (parâmetro `default_mode`), `app/config.py`.

## Testes
`python -m tests.test_ingest` (motor: cópia, backups, corrupção, cancelamento, sobrescrita) e
`python -m tests.test_ingest_ui` (janela + curador + organização, de ponta a ponta). Suíte antiga: sem regressões.

## Limites conhecidos
- Detecção de cartão e ejeção usam APIs do Windows; testado aqui só em Linux (motor e interface). Valide com um
  cartão real, com poucas fotos, antes de confiar.
- Limiares da Auto-Triagem continuam sem calibração com as fotos da Edi (veja o aviso no próprio programa).
- Cartão com RAW de outros formatos além de ARW/JPEG é copiado normalmente, mas o curador só enxerga ARW/JPEG.
