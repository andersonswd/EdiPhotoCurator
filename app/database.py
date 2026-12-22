import logging
import sqlite3
import json
from pathlib import Path
from datetime import datetime, timezone
from . import dbguard
from .config import ANALYSIS_VERSION, DB_PATH, EYE_BACKEND, EYE_BACKENDS
from .eye_verdict import relevant_ear
from .timing import log_event

log = logging.getLogger(__name__)

# 0.12: versão do esquema em PRAGMA user_version. 1 = até a 0.11.x (sem número). 2 = 0.12 (migrações atômicas).
# Um banco com versão MAIOR que esta foi criado por um programa mais novo: recusamos abrir em vez de mexer às cegas.
SCHEMA_VERSION = 2

ANALYSIS_FIELDS = [
    "sharpness_score", "sharp_global", "bright_mean", "clip_high", "clip_low",
    "taken_at", "shutter_s", "aperture", "iso", "focal_mm", "camera", "lens",
    "phash", "thumb_path",
    "face_count", "ear_min", "ear_main", "eye_sharpness", "faces_json",
    "focus_x", "focus_y", "focus_w", "focus_h", "focus_sharpness", "focus_on_face", "focus_mode",
    "analysis_version", "eyes_version", "eye_backend", "timings_json",
]
BASE_FIELDS = ["stem", "analysis_path", "raw_path", "jpeg_path", "file_mtime", "file_size"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
    key TEXT PRIMARY KEY,
    stem TEXT, analysis_path TEXT, raw_path TEXT, jpeg_path TEXT,
    file_mtime REAL, file_size INTEGER,
    sharpness_score REAL, sharp_global REAL,
    bright_mean REAL, clip_high REAL, clip_low REAL,
    taken_at TEXT, shutter_s REAL, aperture REAL, iso INTEGER,
    focal_mm REAL, camera TEXT, lens TEXT,
    phash TEXT, thumb_path TEXT,
    decision TEXT DEFAULT 'Pendente',
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
)
"""

# Colunas acrescentadas depois da 0.2 (bancos antigos recebem ALTER TABLE).
MIGRATIONS = {
    "face_count": "INTEGER", "ear_min": "REAL", "ear_main": "REAL",
    "eye_sharpness": "REAL", "faces_json": "TEXT", "analysis_version": "INTEGER",
    "eyes_flag": "TEXT",
    "decision_source": "TEXT", "decision_reason": "TEXT",
    "focus_x": "REAL", "focus_y": "REAL", "focus_w": "REAL", "focus_h": "REAL",
    "focus_sharpness": "REAL", "focus_on_face": "INTEGER", "focus_mode": "TEXT",
    # 0.10.9: olhos têm versão/backend próprios; tempos por etapa (JSON, em ms) para diagnóstico.
    "eyes_version": "INTEGER", "eye_backend": "TEXT", "timings_json": "TEXT",
}


VLM_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS vlm_runs (
        run_id TEXT PRIMARY KEY,
        model TEXT NOT NULL,
        endpoint TEXT,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        total_candidates INTEGER NOT NULL DEFAULT 0,
        attempted INTEGER NOT NULL DEFAULT 0,
        succeeded INTEGER NOT NULL DEFAULT 0,
        failed INTEGER NOT NULL DEFAULT 0,
        cancelled INTEGER NOT NULL DEFAULT 0,
        preserved_manual INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS vlm_assessments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL,
        photo_key TEXT NOT NULL,
        model TEXT NOT NULL,
        suggestion TEXT NOT NULL DEFAULT 'Pendente',
        eyes_status TEXT NOT NULL DEFAULT 'inconclusive',
        eyes_reason TEXT,
        sharpness_status TEXT NOT NULL DEFAULT 'inconclusive',
        sharpness_reason TEXT,
        expression TEXT,
        composition TEXT,
        technical_issues_json TEXT NOT NULL DEFAULT '[]',
        reason TEXT,
        raw_response TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY(run_id) REFERENCES vlm_runs(run_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_vlm_assessments_photo ON vlm_assessments(photo_key, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_vlm_assessments_run ON vlm_assessments(run_id)",
    "CREATE TABLE IF NOT EXISTS app_meta (meta_key TEXT PRIMARY KEY, meta_value TEXT)",
)


class DatabaseTooNew(RuntimeError):
    """O banco foi criado por uma versão mais nova do programa."""


class Database:
    """Uma instancia por thread (cada uma abre a propria conexao).

    0.12: `synchronous=FULL` (o COMMIT só retorna com os dados no disco: uma queda de energia não "desfaz" um
    `relocate` que o diário de organização já considera gravado), criação/migração do esquema numa ÚNICA transação
    (tudo ou nada, serializada entre threads por BEGIN IMMEDIATE) e cópia do banco antes de qualquer migração."""

    def __init__(self, path=DB_PATH, synchronous="FULL", backup_dir=None):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.backup_dir = Path(backup_dir) if backup_dir is not None else path.parent / "db_backups"
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
            if synchronous not in ("FULL", "NORMAL", "EXTRA"):
                raise ValueError(f"synchronous inválido: {synchronous!r}")
            self.conn.execute(f"PRAGMA synchronous={synchronous}")
            self._init_schema()
        except BaseException:
            self.conn.close()
            raise

    # ------------------------------------------------------------ esquema e migrações
    def _tables(self):
        return {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def _columns(self, table):
        return {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}

    def _migration_pending(self):
        """Banco EXISTENTE (com tabela photos) que ainda precisa de colunas/tabelas novas ou da versão do esquema."""
        tables = self._tables()
        if "photos" not in tables:
            return False                                    # banco novo: nada a proteger
        if self.conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            return True
        if not {"vlm_runs", "vlm_assessments", "app_meta"} <= tables:
            return True
        if any(c not in self._columns("photos") for c in MIGRATIONS):
            return True
        return "elapsed_ms" not in self._columns("vlm_assessments")

    def _add_column(self, table, col, typ):
        try:
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        except sqlite3.OperationalError as exc:             # outra conexão acabou de criar a coluna
            if "duplicate column name" not in str(exc).lower():
                raise

    def _init_schema(self):
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise DatabaseTooNew(f"o banco {self.path.name} tem esquema v{version}, mas este programa conhece até "
                                 f"v{SCHEMA_VERSION}. Use a versão mais nova do programa (nada foi alterado).")
        if self._migration_pending():
            path = dbguard.backup_database(self, "pre_migracao", self.backup_dir)
            log_event(log, "db.migration_backup", path=path.name if path else None, ok=path is not None)
        c = self.conn
        c.execute("BEGIN IMMEDIATE")                        # uma conexão por vez migra; as outras esperam (timeout)
        try:
            c.execute(SCHEMA)
            for stmt in VLM_SCHEMA:                         # (executescript faria COMMIT no meio: não usar aqui)
                c.execute(stmt)
            have = self._columns("photos")
            for col, typ in MIGRATIONS.items():
                if col not in have:
                    self._add_column("photos", col, typ)
            # Uma única migração de proveniência: decisões antigas da 0.10 podem ter
            # sido escritas pela VLM como "manual". Não há como distinguir retroativamente
            # IA de pessoa; marcamos como legado não verificável sem perder a decisão.
            tagged = c.execute(
                "SELECT meta_value FROM app_meta WHERE meta_key='legacy_decision_source_migration'").fetchone()
            if not tagged:
                c.execute("UPDATE photos SET decision_source='legacy' "
                          "WHERE decision_source='manual' AND decision IN ('Aprovada','Rejeitada','Pendente')")
                c.execute("INSERT INTO app_meta (meta_key, meta_value) "
                          "VALUES ('legacy_decision_source_migration', 'done')")
            # 0.10.9: tempo de cada avaliação da IA Local (só observação; não muda o comportamento dela).
            if "elapsed_ms" not in self._columns("vlm_assessments"):
                self._add_column("vlm_assessments", "elapsed_ms", "INTEGER")
            # 0.10.9: análises feitas antes do versionamento próprio dos olhos usaram o backend original (v1).
            # Sem isto, todas as fotos já analisadas voltariam à fila só por causa da nova coluna.
            if not c.execute("SELECT 1 FROM app_meta WHERE meta_key='eyes_version_migration'").fetchone():
                c.execute("UPDATE photos SET eyes_version=?, eye_backend=? "
                          "WHERE eyes_version IS NULL AND analysis_version=? AND face_count IS NOT NULL",
                          (EYE_BACKENDS[EYE_BACKEND]["version"], EYE_BACKEND, ANALYSIS_VERSION))
                c.execute("INSERT INTO app_meta (meta_key, meta_value) VALUES ('eyes_version_migration', 'done')")
            if version < SCHEMA_VERSION:
                c.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
            c.commit()
        except BaseException:
            c.rollback()                                    # migração pela metade nunca fica gravada
            raise

    def quick_check(self):
        """(ok, [linhas]) de `PRAGMA quick_check` nesta conexão."""
        rows = [str(r[0]) for r in self.conn.execute("PRAGMA quick_check")]
        return rows == ["ok"], rows

    def close(self):
        self.conn.commit()
        self.conn.close()

    def commit(self):
        self.conn.commit()

    def get_many(self, keys):
        found = {}
        keys = list(keys)
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            marks = ",".join("?" * len(chunk))
            for row in self.conn.execute(
                    f"SELECT * FROM photos WHERE key IN ({marks})", chunk):
                found[row["key"]] = dict(row)
        return found

    def upsert_analysis(self, rec, commit=False):
        cols = ["key"] + BASE_FIELDS + ANALYSIS_FIELDS
        marks = ",".join("?" * len(cols))
        updates = ",".join(f"{c}=excluded.{c}" for c in cols[1:])
        self.conn.execute(
            f"INSERT INTO photos ({','.join(cols)}) VALUES ({marks}) "
            f"ON CONFLICT(key) DO UPDATE SET {updates}, updated_at=CURRENT_TIMESTAMP",
            [rec.get(c) for c in cols],
        )
        if commit:
            self.conn.commit()

    def save_decision(self, key, decision, source="manual", reason=None):
        """source: 'manual' (decisão humana) ou 'auto' (triagem heurística)."""
        self.conn.execute(
            "UPDATE photos SET decision=?, decision_source=?, decision_reason=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE key=?",
            (decision, source, reason, key))
        self.conn.commit()

    def save_decisions_batch(self, key_to_decision: dict, source="manual", reasons=None):
        if not key_to_decision:
            return
        reasons = reasons or {}
        self.conn.executemany(
            "UPDATE photos SET decision=?, decision_source=?, decision_reason=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE key=?",
            [(dec, source, reasons.get(k), k) for k, dec in key_to_decision.items()],
        )
        self.conn.commit()

    def restore_states(self, states: dict):
        """states: {key: (decision, source, reason, eyes_flag)} — usado por lotes e por 'desfazer'."""
        if not states:
            return
        self.conn.executemany(
            "UPDATE photos SET decision=?, decision_source=?, decision_reason=?, eyes_flag=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE key=?",
            [(d, s, r, e, k) for k, (d, s, r, e) in states.items()],
        )
        self.conn.commit()

    def backup_to(self, path):
        """Cópia consistente do banco inteiro (API de backup do SQLite)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        dst = sqlite3.connect(path)
        try:
            self.conn.backup(dst)
        finally:
            dst.close()
        return path

    def count_vlm_assessments(self, keys):
        keys = list(keys)
        total = 0
        for i in range(0, len(keys), 400):
            chunk = keys[i:i + 400]
            marks = ",".join("?" for _ in chunk)
            total += self.conn.execute(
                f"SELECT COUNT(*) FROM vlm_assessments WHERE photo_key IN ({marks})", chunk).fetchone()[0]
        return total

    def delete_vlm_assessments(self, keys):
        keys = list(keys)
        for i in range(0, len(keys), 400):
            chunk = keys[i:i + 400]
            marks = ",".join("?" for _ in chunk)
            self.conn.execute(f"DELETE FROM vlm_assessments WHERE photo_key IN ({marks})", chunk)
        self.conn.commit()

    def restore_decisions(self, snapshot: dict):
        """snapshot: {key: (decision, source, reason)} — usado para desfazer a auto-triagem."""
        if not snapshot:
            return
        self.conn.executemany(
            "UPDATE photos SET decision=?, decision_source=?, decision_reason=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE key=?",
            [(d, s, r, k) for k, (d, s, r) in snapshot.items()],
        )
        self.conn.commit()


    def create_vlm_run(self, run_id, model, endpoint, total_candidates, preserved_manual=0):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.conn.execute(
            "INSERT INTO vlm_runs (run_id, model, endpoint, started_at, total_candidates, preserved_manual) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, model, endpoint, now, int(total_candidates), int(preserved_manual)),
        )
        self.conn.commit()

    def save_vlm_assessment(self, run_id, key, model, verdict):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        issues = verdict.get("technical_issues") or []
        self.conn.execute(
            "INSERT INTO vlm_assessments (run_id, photo_key, model, suggestion, eyes_status, "
            "eyes_reason, sharpness_status, sharpness_reason, expression, composition, "
            "technical_issues_json, reason, raw_response, created_at, elapsed_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, key, model, verdict.get("decision", "Pendente"),
             verdict.get("eyes_status", "inconclusive"), verdict.get("eyes_reason"),
             verdict.get("sharpness_status", "inconclusive"), verdict.get("sharpness_reason"),
             verdict.get("expression"), verdict.get("composition"),
             json.dumps(issues, ensure_ascii=False), verdict.get("reason"),
             verdict.get("raw_response"), now,
             int(round(verdict["elapsed_s"] * 1000)) if isinstance(verdict.get("elapsed_s"), (int, float)) else None),
        )
        self.conn.commit()

    def finish_vlm_run(self, run_id, attempted, succeeded, failed, cancelled=False):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.conn.execute(
            "UPDATE vlm_runs SET finished_at=?, attempted=?, succeeded=?, failed=?, cancelled=? WHERE run_id=?",
            (now, int(attempted), int(succeeded), int(failed), int(bool(cancelled)), run_id),
        )
        self.conn.commit()

    def get_latest_vlm_assessments(self, keys):
        found = {}
        keys = list(keys)
        for offset in range(0, len(keys), 400):
            chunk = keys[offset:offset + 400]
            if not chunk:
                continue
            marks = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"SELECT a.* FROM vlm_assessments a JOIN ("
                f"SELECT photo_key, MAX(id) AS max_id FROM vlm_assessments "
                f"WHERE photo_key IN ({marks}) GROUP BY photo_key) latest "
                "ON a.id=latest.max_id", chunk
            )
            for row in rows:
                data = dict(row)
                try:
                    data["technical_issues"] = json.loads(data.pop("technical_issues_json") or "[]")
                except (TypeError, ValueError):
                    data["technical_issues"] = []
                found[data["photo_key"]] = data
        return found

    def get_latest_vlm_assessment(self, key):
        row = self.conn.execute(
            "SELECT * FROM vlm_assessments WHERE photo_key=? ORDER BY id DESC LIMIT 1", (key,)
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        try:
            data["technical_issues"] = json.loads(data.pop("technical_issues_json") or "[]")
        except (TypeError, ValueError):
            data["technical_issues"] = []
        return data

    def get_vlm_run(self, run_id):
        row = self.conn.execute("SELECT * FROM vlm_runs WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def relocate(self, old_key, new_key, stem, analysis_path, raw_path, jpeg_path):
        """Acompanha uma foto movida: mantém decisão, análise e miniatura. Devolve True se mudou a chave
        (idempotente: repetir a chamada devolve False e não altera nada)."""
        if old_key == new_key:
            return False
        # Sem registro de origem não há o que acompanhar: NÃO apaga o registro do destino (ex.: recuperação
        # depois de uma queda, quando o banco ainda não tinha gravado a mudança de chave).
        if not self.conn.execute("SELECT 1 FROM photos WHERE key=?", (old_key,)).fetchone():
            return False
        self.conn.execute("DELETE FROM photos WHERE key=?", (new_key,))
        self.conn.execute(
            "UPDATE photos SET key=?, stem=?, analysis_path=?, raw_path=?, jpeg_path=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE key=?",
            (new_key, stem, analysis_path, raw_path, jpeg_path, old_key))
        self.conn.execute("UPDATE vlm_assessments SET photo_key=? WHERE photo_key=?", (new_key, old_key))
        return True

    def save_eyes_flag(self, key, flag):
        self.conn.execute("UPDATE photos SET eyes_flag=? WHERE key=?", (flag or None, key))
        self.conn.commit()

    def eye_calibration_rows(self):
        """[(ear, marcada_como_fechada)] usando apenas rótulos manuais C/V. O EAR é o dos rostos
        relevantes (o mesmo que o veredito usa), para calibrar exatamente o que será comparado."""
        cur = self.conn.execute(
            "SELECT ear_min, eyes_flag, face_count, faces_json FROM photos "
            "WHERE ear_min IS NOT NULL AND eyes_flag IN ('closed','open')")
        out = []
        for r in cur:
            ear = relevant_ear({"ear_min": r[0], "faces_json": r[3]})
            if ear is not None:
                out.append((ear, r[1] == "closed"))
        return out

    def eye_eval_rows(self, folder_prefix=None):
        """Fotos com marcação humana C/V + última leitura da IA Local (só leitura)."""
        sql = ("SELECT p.key, p.stem, p.eyes_flag, p.face_count, p.ear_min, p.faces_json, "
               "a.eyes_status AS vlm_eyes, a.model AS vlm_model FROM photos p "
               "LEFT JOIN vlm_assessments a ON a.id = "
               "(SELECT MAX(id) FROM vlm_assessments WHERE photo_key = p.key) "
               "WHERE p.eyes_flag IN ('closed','open')")
        args = []
        if folder_prefix:
            # chave = "<pasta>|<nome>": casa a própria pasta e subpastas, sem confundir "01 raw" com "01 raw 2"
            norm = str(folder_prefix).lower().rstrip("\\/")
            esc = norm.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql += (" AND (lower(p.key) LIKE ? ESCAPE '\\' OR lower(p.key) LIKE ? ESCAPE '\\'"
                    " OR lower(p.key) LIKE ? ESCAPE '\\')")
            args += [esc + "|%", esc + "\\\\%", esc + "/%"]
        return [dict(r) for r in self.conn.execute(sql, args)]

    def timing_rows(self):
        return [r[0] for r in self.conn.execute(
            "SELECT timings_json FROM photos WHERE timings_json IS NOT NULL")]

    def vlm_elapsed_seconds(self):
        return [r[0] / 1000.0 for r in self.conn.execute(
            "SELECT elapsed_ms FROM vlm_assessments WHERE elapsed_ms IS NOT NULL")]

    def count_photos(self):
        return self.conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]

    def decided_scores(self):
        cur = self.conn.execute(
            "SELECT sharpness_score, decision FROM photos "
            "WHERE decision IN ('Aprovada','Rejeitada') AND sharpness_score IS NOT NULL")
        return [(r[0], r[1]) for r in cur]
