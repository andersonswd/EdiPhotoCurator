# 0.10.9 — base para evoluir a detecção de olhos, segurança dos arquivos e medição

A IA Local (VLM) **não foi alterada** (prompt, imagem, fluxo e decisões iguais). A única mudança nela é
registrar quanto tempo cada avaliação levou, para você medir o custo real.

## 1. Avaliação com fotos rotuladas — `tools/eval_eyes.py`
Compara, nas fotos que você marcou com **C** (fechados) e **V** (abertos): o EAR de todos os rostos (0.10.8),
o EAR dos rostos relevantes (0.10.9) e as leituras já salvas da IA Local. Mostra quantas fechadas cada método
acha, quantas abertas reprovaria por engano e a cobertura. `--sweep` varre o limite de EAR; `--folder` filtra.
Somente leitura. Poucos rótulos geram números instáveis (o relatório avisa).

## 2. Tempo por etapa — `tools/timing_report.py`
A análise grava (em ms) decodificação, nitidez, foco/EXIF, miniatura+pHash, olhos e total; a IA Local grava
segundos por foto. O relatório mostra média, mediana, p95, % do total e uma estimativa para N fotos.
Fotos já analisadas só terão tempo depois de reanalisadas.

## 3. Segurança dos arquivos
- **Queda no meio de "Mover"**: antes, o diário era gravado a cada 25 fotos; uma queda deixava fotos movidas sem
  registro e o Desfazer não as via (reproduzido no 0.10.8: 5 arquivos movidos, nenhum diário). Agora a intenção
  de cada foto é gravada (com fsync) **antes** de movê-la, e ao abrir o programa o diário é reconstruído.
- Cópia entre discos: `fsync` antes de conferir o SHA-256 e de apagar o original; `.part` removido em qualquer
  falha; não sobrescreve arquivo que tenha aparecido no destino.
- XMP: logo antes de substituir, o sidecar é relido; se o Lightroom o alterou (ou criou) nesse intervalo,
  **nada é gravado** e o arquivo é listado como erro.
- `relocate` do banco não apaga mais o registro do destino quando não há registro de origem.

## 4. Veredito de olhos separado da medição
`app/eye_verdict.py` decide aberto/semicerrado/fechado a partir do que o backend mediu. Rótulos, filtros, triagem
e calibração usam essa função. Regra nova: **rostos pequenos (< 20% da área do maior) ou com detecção pouco
confiável (< 0,60) não decidem sozinhos** (e o painel informa quantos foram ignorados). Antes, um rosto
minúsculo no fundo com landmarks ruins reprovava a foto inteira. Marcações C/V seguem vencendo. Os limites
(`EYE_MIN_REL_AREA`, `EYE_MIN_DET_SCORE`) são ponto de partida, **ainda não validados** com fotos reais.

## 5. Versão própria dos olhos e limiares por backend
- `app/eye_backends.py`: registro de backends (contrato documentado). Trocar o modelo = registrar em
  `config.EYE_BACKENDS` e mudar `EYE_BACKEND`; nada mais precisa mudar.
- Colunas `eyes_version` e `eye_backend`: uma nova versão do backend refaz **só os olhos** (a imagem é relida,
  mas nitidez, miniatura, pHash e foco não são recalculados). Se o backend falha, a análise base é mantida.
- Análises da 0.10.8 são migradas uma vez para `eyes_version=1`: **nenhuma foto volta à fila** por causa disso.
- Limiares de olhos ficam por backend (`settings.json` → `eye_thresholds`); o formato antigo continua sendo lido.

## 6. Ajustes menores
`WORKERS` agora usa até 8 processos (núcleos − 2; antes o teto era 4); XMP lido com `defusedxml` quando
instalado e sem aceitar DOCTYPE/ENTITY (`requirements.txt` ganhou `defusedxml`); rótulos que mostram EXIF e
nomes de arquivo passam a ser texto puro.

## Mudanças de comportamento a conhecer
- Triagem automática: foto com rosto grande aberto + rosto minúsculo "fechado" deixa de ser rejeitada.
- `eye_calibration_rows` calibra com o EAR dos rostos relevantes.
- Falha de olhos não zera mais `analysis_version`: a foto fica na fila apenas para os olhos.

## Testes novos
`python -m tests.test_eye_eval`, `test_timing`, `test_crash_safety` (mata um processo de verdade no meio da
organização), `test_eye_verdict`, `test_eye_versioning`. `test_store_load` foi ajustado para o novo estado
"olhos desatualizados".
