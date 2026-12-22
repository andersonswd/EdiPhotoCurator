"""
Mostra onde o tempo vai: etapas da análise local e tempo por foto da IA Local (VLM).

    python tools/timing_report.py
    python tools/timing_report.py --photos 3000 --workers 4

Somente LEITURA. Os tempos são gravados pelo programa a cada análise/avaliação (0.10.9+).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import timing                      # noqa: E402
from app.config import DB_PATH, WORKERS    # noqa: E402
from app.database import Database          # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(DB_PATH))
    ap.add_argument("--photos", type=int, default=None, help="tamanho do ensaio para a estimativa")
    ap.add_argument("--workers", type=int, default=WORKERS)
    args = ap.parse_args(argv)
    if not Path(args.db).exists():
        print(f"Banco não encontrado: {args.db}")
        return 2
    db = Database(Path(args.db))
    try:
        stage_ms = timing.parse_timings(db.timing_rows())
        vlm_s = db.vlm_elapsed_seconds()
        n = args.photos or db.count_photos()
    finally:
        db.close()
    print(timing.format_report(stage_ms, vlm_s, n, args.workers))
    return 0


if __name__ == "__main__":
    sys.exit(main())
