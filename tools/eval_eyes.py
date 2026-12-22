"""
Compara os métodos de olhos com as marcações humanas (C/V) guardadas no banco.

    python tools/eval_eyes.py                    # banco padrão do programa
    python tools/eval_eyes.py --folder "D:\\Ensaio\\01 RAW"   # só uma pasta
    python tools/eval_eyes.py --sweep            # também varre o limite de EAR "fechado"
    python tools/eval_eyes.py --db outro.sqlite3

Somente LEITURA: não altera banco, fotos nem decisões, e não chama a IA Local.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import eye_eval                     # noqa: E402
from app.config import DB_PATH, load_thresholds   # noqa: E402
from app.database import Database           # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(DB_PATH))
    ap.add_argument("--folder", default=None, help="considera só fotos desta pasta (e subpastas)")
    ap.add_argument("--sweep", action="store_true")
    args = ap.parse_args(argv)
    if not Path(args.db).exists():
        print(f"Banco não encontrado: {args.db}")
        return 2
    db = Database(Path(args.db))
    try:
        rows = db.eye_eval_rows(args.folder)
    finally:
        db.close()
    if not rows:
        print("Nenhuma foto com marcação C/V encontrada. Marque olhos fechados (C) e abertos (V) no programa.")
        return 1
    th = load_thresholds()
    print(eye_eval.format_report(rows, th))
    if args.sweep:
        print("\nVarredura do limite 'fechado' (EAR dos rostos relevantes):")
        print("  corte   acha fechada   reprova aberta")
        for v, rc, fr in eye_eval.sweep_ear(rows):
            print(f"  {v:.2f}    {eye_eval.fmt_pct(rc):>8s}       {eye_eval.fmt_pct(fr):>8s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
