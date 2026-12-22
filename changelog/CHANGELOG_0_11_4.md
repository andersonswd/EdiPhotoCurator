# 0.11.4 — Etapa 5: fechamento e hardening

**Desempenho (pastas grandes)**
- Galeria: miniaturas sob demanda (cache LRU `ThumbCache`, ≤ 1500) em vez de decodificar todas a cada redesenho.
  3000 fotos: `gallery.refresh` ≈ 1,7 s -> ≈ 0,06 s; memória limitada. A faixa inferior tinha o mesmo custo escondido
  no `sizeHint` (tamanho fixo agora).
- Durante a análise o redesenho em lote é limitado por `Throttle` adaptativo (nunca > ~25% do tempo da interface); o
  redesenho final é imediato.
- Varredura + hidratação medidas e registradas (`folder.loaded scan_ms load_ms`); `tools/bench_load.py`.

**Observabilidade**
- `app/timing.py`: `log_event`, `timed`, `traced`, `Stopwatch`, `Throttle`; `app/logsetup.py`: log rotativo em
  `%LOCALAPPDATA%\EdiPhotoCurator\logs`, `excepthook` com traceback.
- Eventos `area.acao` em ingestão, análise, IA Local, triagem, organização, XMP, desfazer e recuperação.

**Segurança de apresentação**
- PlainText em status, pasta, rótulos de ingestão/finalizar; `html.escape` na comparação de sequência (bug real:
  `display_name` entrava cru em HTML), na prévia de ingestão e de finalizar; `dialogs.show_message/ask_confirm`.
- Finalizar e Ingestão sem `.wait()` em slot (QThread.finished).

**Manutenibilidade**
- Testes novos: observability, gallery_perf, plaintext, architecture; `tests/run_all.py`, `tests/_helpers.py`.
- `smoke_test`: asserção vazia (`or True`) corrigida.
- `docs/MAINTENANCE.md`: checklist, catálogo de eventos, revisão dos testes e dívida técnica.
