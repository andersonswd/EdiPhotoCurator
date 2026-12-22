`python -m tests.test_eye_v05` verifica a cobertura dos tiles, os rótulos por olho
 e que a calibração usa somente exemplos de olhos marcados manualmente com C/V.

`python -m tests.smoke_test` gera fotos sintéticas (nítidas, borradas, sequência
com EXIF, RAW corrompido) e verifica análise, cache, decisões, agrupamento,
calibração, interface e visualizador em modo offscreen.
Depois valide com 30–50 fotos reais e compare com a seleção manual da Edi.

`python -m tests.test_vlm_history` verifica o armazenamento independente das sugestões
VLM, a preservação de decisões humanas, o parsing conservador e a migração de origem
legada da versão 0.10.

`python -m tests.test_orchestrator` verifica, SEM Qt, os estados, as travas, os controles, a pós-ingestão,
o desfazer, a recuperação de diários e o `snapshot()` do orquestrador (app/orchestrator.py; ver docs/ORCHESTRATOR.md).
`python -m tests.test_headless_flow` roda o fluxo completo (ingestão → pasta → análise real → triagem) sem carregar Qt.
`python -m tests.test_window_state` verifica a janela como adaptador (controles, modo de trabalho, threads).

`python -m tests.test_reliability` (0.12) prova, com quedas reais e falhas simuladas, a recuperação de organização/XMP/ingestão,
configurações e banco corrompidos, migração atômica e trava de instância única. `python -m tests.test_close_guard` cobre a
confirmação ao fechar durante uma tarefa de disco.

## Windows

Rode os testes pelo `run_all` (um só: `python -m tests.run_all nome_do_teste`). Testes sem
`if __name__ == "__main__":` travam no Windows se chamados direto com a análise paralela; o `run_all` os lança
por `tests/_runner.py`. Ao escrever um teste novo, coloque a proteção.
