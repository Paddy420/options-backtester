import os
import sqlite3
import json
from datetime import datetime, date
from typing import Optional, List, Dict, Any
from backtester.strategy_classifier import classify_strategy, get_strategy_label
from backtester.portfolio import extract_trade_pnl, extract_trade_return_pct
from backtester.config import compute_config_hash

class _ClosingConnection(sqlite3.Connection):
    """sqlite3.Connection subclass that closes the connection when exiting a `with` block."""
    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


class ExperimentStore:
    """
    SQLite-based persistence store for agentic research sessions,
    hypotheses, strategy mutations, backtest KPIs, and stress test benchmarks.
    """

    def __init__(self, db_path: Optional[str] = None):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        default_db = os.path.join(repo_root, "data", "experiments.db")
        target_path = db_path or os.environ.get("DB_PATH", default_db)

        # If Docker mounted a non-existent file as a directory (e.g. /app/experiments.db)
        if os.path.isdir(target_path):
            self.db_path = os.path.join(target_path, "experiments.sqlite")
        else:
            self.db_path = target_path

        # Ensure parent directory exists
        parent_dir = os.path.dirname(os.path.abspath(self.db_path))
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)

        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        if os.path.isdir(self.db_path):
            self.db_path = os.path.join(self.db_path, "experiments.sqlite")

        parent_dir = os.path.dirname(os.path.abspath(self.db_path))
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)

        conn = sqlite3.connect(self.db_path, timeout=15.0, factory=_ClosingConnection)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA synchronous=NORMAL;")
        except Exception:
            pass
        return conn

    def _init_db(self):
        with self._get_connection() as conn:
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
            except Exception:
                pass
            cursor = conn.cursor()
            
            # Sessions / Campaigns
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                goal_prompt TEXT NOT NULL,
                model TEXT DEFAULT 'gemini-3.8-flash',
                status TEXT DEFAULT 'RUNNING'
            )
            """)

            # Hypotheses & Mutation Lineage
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS hypotheses (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                parent_id TEXT,
                hypothesis_text TEXT NOT NULL,
                economic_rationale TEXT,
                generation INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (session_id) REFERENCES sessions(id)
            )
            """)

            # Strategy Configurations & Synthesized Policies
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS strategy_configs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hypothesis_id TEXT NOT NULL,
                config_json TEXT NOT NULL,
                policy_code TEXT,
                FOREIGN KEY (hypothesis_id) REFERENCES hypotheses(id)
            )
            """)

            # Standardized Run Metrics / KPIs
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS run_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hypothesis_id TEXT NOT NULL,
                start_date TEXT,
                end_date TEXT,
                initial_capital REAL,
                ending_equity REAL,
                total_return_pct REAL,
                cagr REAL,
                max_drawdown_pct REAL,
                sharpe_ratio REAL,
                sortino_ratio REAL,
                win_rate REAL,
                total_trades INTEGER,
                profit_factor REAL,
                execution_time_seconds REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (hypothesis_id) REFERENCES hypotheses(id)
            )
            """)

            # Shock Period Stress Results
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS shock_stress_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                shock_name TEXT NOT NULL,
                start_date TEXT,
                end_date TEXT,
                max_drawdown_pct REAL,
                return_pct REAL,
                trades_count INTEGER,
                FOREIGN KEY (run_id) REFERENCES run_metrics(id)
            )
            """)

            # Trade Summaries (for Agent self-reflection & cluster criticism)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS trade_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                trade_id TEXT NOT NULL,
                entry_date TEXT,
                exit_date TEXT,
                pnl REAL,
                return_pct REAL,
                exit_reason TEXT,
                FOREIGN KEY (run_id) REFERENCES run_metrics(id)
            )
            """)

            # Cached Regime Breakdown & compact Daily Series per Run
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS run_regime_cache (
                run_id INTEGER PRIMARY KEY,
                regime_summary_json TEXT NOT NULL,
                daily_series_json TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (run_id) REFERENCES run_metrics(id)
            )
            """)

            # Latest manual Studio Backtester run (config + full result) for pre-filling UI on reload
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS latest_studio_backtest (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                config_json TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                daily_records_json TEXT NOT NULL,
                trades_json TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)

            # Self-healing migrations for existing stores:
            # 1. Add is_best_in_session, strategy_type, and kb_hypothesis_id columns if not present
            try:
                cursor.execute("ALTER TABLE run_metrics ADD COLUMN is_best_in_session INTEGER DEFAULT 0")
            except Exception:
                pass

            try:
                cursor.execute("ALTER TABLE strategy_configs ADD COLUMN strategy_type TEXT DEFAULT 'custom'")
            except Exception:
                pass

            try:
                cursor.execute("ALTER TABLE strategy_configs ADD COLUMN mutations_json TEXT")
            except Exception:
                pass

            try:
                cursor.execute("ALTER TABLE hypotheses ADD COLUMN kb_hypothesis_id TEXT")
            except Exception:
                pass

            try:
                cursor.execute("ALTER TABLE sessions ADD COLUMN verified_best_run_id INTEGER")
            except Exception:
                pass

            try:
                cursor.execute("ALTER TABLE sessions ADD COLUMN review_summary TEXT")
            except Exception:
                pass

            try:
                cursor.execute("ALTER TABLE sessions ADD COLUMN heuristic_overridden INTEGER DEFAULT 0")
            except Exception:
                pass


            # Backfill strategy_type from config_json for existing records
            try:
                rows = cursor.execute(
                    "SELECT id, config_json FROM strategy_configs WHERE strategy_type IS NULL OR strategy_type = 'custom' OR strategy_type = ''"
                ).fetchall()
                for row in rows:
                    try:
                        cfg_data = json.loads(row["config_json"])
                        slug, _ = classify_strategy(cfg_data)
                        if slug != "custom":
                            cursor.execute(
                                "UPDATE strategy_configs SET strategy_type = ? WHERE id = ?",
                                (slug, row["id"])
                            )
                    except Exception:
                        pass
            except Exception:
                pass

            # 2. Normalize any percentage-based win_rates (> 1.0) to ratio (0.0 - 1.0)
            # 3. Reconstruct win_rate from trade_summaries if run_metrics had 0.0/NULL but trades exist
            try:
                cursor.execute("UPDATE run_metrics SET win_rate = win_rate / 100.0 WHERE win_rate > 1.0")
                cursor.execute("""
                    UPDATE run_metrics
                    SET win_rate = (
                        SELECT CAST(COUNT(CASE WHEN pnl > 0 THEN 1 END) AS REAL) / COUNT(*)
                        FROM trade_summaries
                        WHERE trade_summaries.run_id = run_metrics.id
                    )
                    WHERE (win_rate IS NULL OR win_rate = 0.0)
                      AND EXISTS (SELECT 1 FROM trade_summaries WHERE trade_summaries.run_id = run_metrics.id);
                """)
            except Exception:
                pass

            # 4. Auto-tag highest Sharpe run per lab session if not yet marked
            try:
                cursor.execute("""
                    UPDATE run_metrics
                    SET is_best_in_session = 1
                    WHERE id IN (
                        SELECT r_id FROM (
                            SELECT r.id AS r_id, h.session_id, MAX(r.sharpe_ratio) AS max_sharpe
                            FROM run_metrics r
                            JOIN hypotheses h ON r.hypothesis_id = h.id
                            WHERE h.session_id != 'studio_manual'
                              AND h.session_id NOT IN (
                                  SELECT h2.session_id
                                  FROM hypotheses h2
                                  JOIN run_metrics r2 ON h2.id = r2.hypothesis_id
                                  WHERE COALESCE(r2.is_best_in_session, 0) = 1
                              )
                            GROUP BY h.session_id
                        )
                    )
                """)
            except Exception:
                pass

            # 5. Backfill start_date and end_date in run_metrics from strategy_configs.config_json if missing
            try:
                missing_rows = cursor.execute("""
                    SELECT r.id, sc.config_json
                    FROM run_metrics r
                    JOIN strategy_configs sc ON r.hypothesis_id = sc.hypothesis_id
                    WHERE (r.start_date IS NULL OR r.start_date = '' OR r.end_date IS NULL OR r.end_date = '')
                """).fetchall()
                for m_row in missing_rows:
                    try:
                        cfg_dict = json.loads(m_row["config_json"])
                        s_d = cfg_dict.get("start_date")
                        e_d = cfg_dict.get("end_date")
                        if s_d or e_d:
                            cursor.execute(
                                "UPDATE run_metrics SET start_date = COALESCE(NULLIF(start_date, ''), ?), end_date = COALESCE(NULLIF(end_date, ''), ?) WHERE id = ?",
                                (str(s_d) if s_d else None, str(e_d) if e_d else None, m_row["id"])
                            )
                    except Exception:
                        pass
            except Exception:
                pass

            # 6. Add config_hash column to strategy_configs and backfill
            try:
                cursor.execute("ALTER TABLE strategy_configs ADD COLUMN config_hash TEXT")
            except Exception:
                pass

            try:
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_strategy_configs_hash ON strategy_configs(config_hash)")
            except Exception:
                pass

            try:
                rows = cursor.execute(
                    "SELECT id, config_json FROM strategy_configs WHERE config_hash IS NULL OR config_hash = ''"
                ).fetchall()
                for row in rows:
                    try:
                        cfg_dict = json.loads(row["config_json"])
                        ch = compute_config_hash(cfg_dict)
                        cursor.execute("UPDATE strategy_configs SET config_hash = ? WHERE id = ?", (ch, row["id"]))
                    except Exception:
                        pass
            except Exception:
                pass

            # 7. Deduplicate existing runs with identical config_hash
            # Prefer keeping runs that actually have trade_summaries / regime cache over empty dedup rows
            try:
                dup_hashes = cursor.execute("""
                    SELECT config_hash, COUNT(*) as cnt
                    FROM strategy_configs
                    WHERE config_hash IS NOT NULL AND config_hash != ''
                    GROUP BY config_hash
                    HAVING cnt > 1
                """).fetchall()

                for dh in dup_hashes:
                    ch = dh["config_hash"]
                    sc_rows = cursor.execute(
                        """SELECT sc.id as sc_id, sc.hypothesis_id, r.id as run_id,
                                  (SELECT COUNT(*) FROM trade_summaries ts WHERE ts.run_id = r.id) as ts_cnt,
                                  (SELECT COUNT(*) FROM run_regime_cache rc WHERE rc.run_id = r.id) as rc_cnt
                           FROM strategy_configs sc
                           LEFT JOIN run_metrics r ON sc.hypothesis_id = r.hypothesis_id
                           WHERE sc.config_hash = ?
                           ORDER BY (CASE WHEN ts_cnt > 0 THEN 1 ELSE 0 END) DESC,
                                    (CASE WHEN rc_cnt > 0 THEN 1 ELSE 0 END) DESC,
                                    COALESCE(r.id, sc.id) DESC""",
                        (ch,)
                    ).fetchall()
                    if len(sc_rows) > 1:
                        # sc_rows[0] is the richest / newest run; delete redundant duplicates
                        for old in sc_rows[1:]:
                            del_run_id = old["run_id"]
                            del_hypo_id = old["hypothesis_id"]
                            del_sc_id = old["sc_id"]
                            if del_run_id:
                                cursor.execute("DELETE FROM trade_summaries WHERE run_id = ?", (del_run_id,))
                                cursor.execute("DELETE FROM shock_stress_results WHERE run_id = ?", (del_run_id,))
                                cursor.execute("DELETE FROM run_regime_cache WHERE run_id = ?", (del_run_id,))
                                cursor.execute("UPDATE sessions SET verified_best_run_id = NULL WHERE verified_best_run_id = ?", (del_run_id,))
                                cursor.execute("DELETE FROM run_metrics WHERE id = ?", (del_run_id,))
                            cursor.execute("DELETE FROM strategy_configs WHERE id = ?", (del_sc_id,))
                            cursor.execute(
                                "DELETE FROM hypotheses WHERE id = ? AND (session_id = 'studio_manual' OR id NOT IN (SELECT hypothesis_id FROM strategy_configs))",
                                (del_hypo_id,)
                            )
            except Exception:
                pass

            # 8. Lab Session Chat Messages table for post-run / mid-run agent discussions
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS lab_chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                suggested_follow_up TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (session_id) REFERENCES sessions(id)
            )
            """)
            try:
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_lab_chat_session ON lab_chat_messages(session_id)")
            except Exception:
                pass

            conn.commit()

    def create_session(self, goal_prompt: str, model: str = "gemini-3.8-flash", session_id: Optional[str] = None) -> str:
        s_id = session_id or f"sess_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        with self._get_connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO sessions (id, goal_prompt, model) VALUES (?, ?, ?)",
                (s_id, goal_prompt, model)
            )
            conn.commit()
        return s_id

    def update_session_status(self, session_id: str, status: str):
        with self._get_connection() as conn:
            conn.execute("UPDATE sessions SET status = ? WHERE id = ?", (status, session_id))
            conn.commit()

    def update_session_goal(self, session_id: str, goal_prompt: str):
        with self._get_connection() as conn:
            conn.execute("UPDATE sessions SET goal_prompt = ? WHERE id = ?", (goal_prompt, session_id))
            conn.commit()

    def get_lab_chat_messages(self, session_id: str) -> List[Dict[str, Any]]:
        """Retrieves persisted chat messages for a given Lab session."""
        if not session_id:
            return []
        with self._get_connection() as conn:
            rows = conn.execute(
                """SELECT id, session_id, role, content, suggested_follow_up, created_at
                   FROM lab_chat_messages
                   WHERE session_id = ?
                   ORDER BY id ASC""",
                (session_id,),
            ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "session_id": r["session_id"],
                    "role": r["role"],
                    "text": r["content"],
                    "content": r["content"],
                    "suggested_follow_up": r["suggested_follow_up"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def append_lab_chat_message(
        self,
        session_id: str,
        role: str,
        content: str,
        suggested_follow_up: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persists a chat message for a Lab session and returns the created record."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO lab_chat_messages (session_id, role, content, suggested_follow_up)
                   VALUES (?, ?, ?, ?)""",
                (session_id, role, content, suggested_follow_up),
            )
            msg_id = cursor.lastrowid
            row = cursor.execute(
                "SELECT id, session_id, role, content, suggested_follow_up, created_at FROM lab_chat_messages WHERE id = ?",
                (msg_id,),
            ).fetchone()
            conn.commit()
            if row:
                return {
                    "id": int(row["id"]),
                    "session_id": row["session_id"],
                    "role": row["role"],
                    "text": row["content"],
                    "content": row["content"],
                    "suggested_follow_up": row["suggested_follow_up"],
                    "created_at": row["created_at"],
                }
            return {
                "id": int(msg_id or 0),
                "session_id": session_id,
                "role": role,
                "text": content,
                "content": content,
                "suggested_follow_up": suggested_follow_up,
            }

    def update_session_review(
        self,
        session_id: str,
        verified_best_run_id: Optional[int],
        review_summary: str,
        heuristic_overridden: bool = False
    ):
        """Updates the session with the agent's verified best run and final review summary."""
        with self._get_connection() as conn:
            conn.execute(
                """UPDATE sessions 
                   SET verified_best_run_id = ?, review_summary = ?, heuristic_overridden = ?
                   WHERE id = ?""",
                (verified_best_run_id, review_summary, 1 if heuristic_overridden else 0, session_id)
            )
            conn.commit()

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves session metadata by ID."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            row = cursor.execute(
                """SELECT id, created_at, goal_prompt, model, status,
                          verified_best_run_id, review_summary, heuristic_overridden
                   FROM sessions WHERE id = ?""",
                (session_id,)
            ).fetchone()
            if row:
                return {
                    "id": row[0],
                    "created_at": row[1],
                    "goal_prompt": row[2],
                    "model": row[3],
                    "status": row[4],
                    "verified_best_run_id": row[5],
                    "review_summary": row[6],
                    "heuristic_overridden": bool(row[7]) if row[7] is not None else False
                }
            return None


    def save_hypothesis(
        self,
        session_id: str,
        hypothesis_text: str,
        rationale: str = "",
        parent_id: Optional[str] = None,
        generation: int = 0,
        hypo_id: Optional[str] = None,
        kb_hypothesis_id: Optional[str] = None
    ) -> str:
        h_id = hypo_id or f"hypo_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:21]}"
        with self._get_connection() as conn:
            conn.execute(
                """INSERT INTO hypotheses (id, session_id, parent_id, hypothesis_text, economic_rationale, generation, kb_hypothesis_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (h_id, session_id, parent_id, hypothesis_text, rationale, generation, kb_hypothesis_id)
            )
            conn.commit()
        return h_id

    def link_kb_hypothesis(self, hypothesis_id: str, kb_hypothesis_id: str):
        with self._get_connection() as conn:
            conn.execute(
                "UPDATE hypotheses SET kb_hypothesis_id = ? WHERE id = ?",
                (kb_hypothesis_id, hypothesis_id)
            )
            conn.commit()

    def save_run_result(
        self,
        hypothesis_id: str,
        config_dict: dict,
        policy_code: Optional[str],
        metrics: dict,
        closed_trades: List[Any],
        shock_results: Optional[List[dict]] = None,
        config_hash: Optional[str] = None,
        mutations: Optional[dict] = None
    ) -> int:
        strat_slug, _ = classify_strategy(config_dict)
        cfg_hash = config_hash or compute_config_hash(config_dict)
        mutations_json = json.dumps(mutations, default=str) if mutations else None
        with self._get_connection() as conn:
            cursor = conn.cursor()

            # 1. Save Strategy Config with run-exact strategy_type, config_hash, and mutations_json
            cursor.execute(
                "INSERT INTO strategy_configs (hypothesis_id, config_json, policy_code, strategy_type, config_hash, mutations_json) VALUES (?, ?, ?, ?, ?, ?)",
                (hypothesis_id, json.dumps(config_dict, default=str), policy_code, strat_slug, cfg_hash, mutations_json)
            )

            # 2. Save Metrics
            # Robust extraction of win_rate (expected as 0.0 - 1.0 ratio)
            win_rate = metrics.get("win_rate")
            if win_rate is None and "win_rate_pct" in metrics:
                win_rate = metrics["win_rate_pct"] / 100.0
            elif win_rate is not None and win_rate > 1.0:
                win_rate = win_rate / 100.0
            elif (win_rate is None or win_rate == 0.0) and closed_trades:
                trade_pnls = [extract_trade_pnl(t) for t in closed_trades]
                wins = sum(1 for p in trade_pnls if p > 0)
                win_rate = (wins / len(trade_pnls)) if trade_pnls else 0.0

            if win_rate is None:
                win_rate = 0.0

            total_trades = metrics.get("total_trades", len(closed_trades))
            profit_factor = metrics.get("profit_factor", 0.0)

            cursor.execute("""
                INSERT INTO run_metrics (
                    hypothesis_id, start_date, end_date, initial_capital, ending_equity,
                    total_return_pct, cagr, max_drawdown_pct, sharpe_ratio, sortino_ratio,
                    win_rate, total_trades, profit_factor, execution_time_seconds
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                hypothesis_id,
                metrics.get("start_date"),
                metrics.get("end_date"),
                metrics.get("initial_capital", 0.0),
                metrics.get("ending_equity", 0.0),
                metrics.get("total_return_pct", 0.0),
                metrics.get("cagr", 0.0),
                metrics.get("max_drawdown_pct", 0.0),
                metrics.get("sharpe_ratio", 0.0),
                metrics.get("sortino_ratio", 0.0),
                float(win_rate),
                int(total_trades),
                float(profit_factor),
                metrics.get("execution_time_seconds", 0.0)
            ))
            run_id = cursor.lastrowid

            # 3. Save Shock Stress Results
            if shock_results:
                self._write_shock_stress_results(cursor, run_id, shock_results)

            # 4. Save Trade Summaries
            for trade in closed_trades:
                trade_id = getattr(trade, "id", str(trade))
                entry_date = str(getattr(trade, "entry_date", ""))
                exit_date = str(getattr(trade, "exit_date", ""))
                pnl = extract_trade_pnl(trade)
                ret_pct = extract_trade_return_pct(trade)
                exit_reason = getattr(trade, "exit_reason", "")

                cursor.execute("""
                    INSERT INTO trade_summaries (
                        run_id, trade_id, entry_date, exit_date, pnl, return_pct, exit_reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (run_id, trade_id, entry_date, exit_date, round(pnl, 2), round(ret_pct, 2), exit_reason))

            conn.commit()
            return run_id

    def find_run_by_config_hash(self, config_hash: str) -> Optional[Dict[str, Any]]:
        """
        Looks up an existing run by its deterministic config_hash.
        Returns the hypothesis, run metrics, and shock_results dict if found, else None.
        """
        if not config_hash:
            return None
        with self._get_connection() as conn:
            row = conn.execute("""
                SELECT h.id as hypothesis_id, h.session_id, h.hypothesis_text, h.kb_hypothesis_id,
                       r.id as run_id, r.start_date, r.end_date, r.sharpe_ratio, r.sortino_ratio, r.cagr,
                       r.total_return_pct, r.max_drawdown_pct, r.win_rate, r.total_trades,
                       sc.strategy_type, sc.config_hash, sc.config_json
                FROM strategy_configs sc
                JOIN hypotheses h ON sc.hypothesis_id = h.id
                JOIN run_metrics r ON h.id = r.hypothesis_id
                WHERE sc.config_hash = ?
                ORDER BY r.id DESC
                LIMIT 1
            """, (config_hash,)).fetchone()
            if not row:
                return None
            res = dict(row)
            s_rows = conn.execute(
                """SELECT shock_name, start_date, end_date, max_drawdown_pct, return_pct, trades_count
                   FROM shock_stress_results
                   WHERE run_id = ?
                   ORDER BY id ASC""",
                (res["run_id"],),
            ).fetchall()
            res["shock_results"] = [dict(s) for s in s_rows]
            return res

    def get_run_details(self, run_id: int) -> Optional[Dict[str, Any]]:
        """
        Looks up a single run by its numeric run_metrics.id (`run_id`).
        Returns hypothesis, run metrics, config_json, and shock_results dict if found, else None.
        """
        if not run_id:
            return None
        with self._get_connection() as conn:
            row = conn.execute("""
                SELECT h.id as hypothesis_id, h.session_id, h.hypothesis_text, h.generation, h.kb_hypothesis_id,
                       r.id as run_id, r.start_date, r.end_date, r.sharpe_ratio, r.sortino_ratio, r.cagr,
                       r.total_return_pct, r.max_drawdown_pct, r.win_rate, r.total_trades,
                       sc.strategy_type, sc.config_hash, sc.config_json
                FROM run_metrics r
                JOIN hypotheses h ON r.hypothesis_id = h.id
                LEFT JOIN strategy_configs sc ON h.id = sc.hypothesis_id
                WHERE r.id = ?
                LIMIT 1
            """, (int(run_id),)).fetchone()
            if not row:
                return None
            res = dict(row)
            s_rows = conn.execute(
                """SELECT shock_name, start_date, end_date, max_drawdown_pct, return_pct, trades_count
                   FROM shock_stress_results WHERE run_id = ? ORDER BY id ASC""",
                (int(run_id),),
            ).fetchall()
            res["shock_results"] = [dict(s) for s in s_rows]
            return res

    def get_run_config_by_id(self, run_id: int) -> Optional[Dict[str, Any]]:
        """
        Looks up a run's parsed strategy configuration dictionary and metadata by `run_id` (or `hypothesis_id`).
        """
        if not run_id:
            return None
        with self._get_connection() as conn:
            row = conn.execute(
                """
                SELECT r.id as run_id, h.id as hypothesis_id, h.hypothesis_text,
                       sc.config_json, sc.policy_code, sc.strategy_type
                FROM run_metrics r
                JOIN hypotheses h ON r.hypothesis_id = h.id
                JOIN strategy_configs sc ON sc.hypothesis_id = h.id
                WHERE r.id = ? OR h.id = ?
                ORDER BY r.id DESC
                LIMIT 1
                """,
                (run_id, str(run_id)),
            ).fetchone()
            if not row or not row["config_json"]:
                return None
            try:
                cfg = json.loads(row["config_json"]) if isinstance(row["config_json"], str) else dict(row["config_json"])
            except Exception:
                return None
            if row["policy_code"] and not cfg.get("policy_code"):
                cfg["policy_code"] = row["policy_code"]
            if not cfg.get("strategy_name") and row["hypothesis_text"]:
                cfg["strategy_name"] = row["hypothesis_text"][:50]
            return cfg

    def get_prior_strategy_runs_for_sweep(
        self,
        strategy: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """
        Loads prior runs for a strategy (optionally matching the exact backtest window)
        to pre-populate cross-session config deduplication (`seen_config_hashes`) and
        cross-session parent branching (`run_id_to_record`).
        """
        where_clauses = ["r.id IS NOT NULL"]
        params: List[Any] = []
        if strategy and strategy != "all":
            where_clauses.append("COALESCE(sc.strategy_type, 'custom') = ?")
            params.append(strategy)
        if start_date:
            where_clauses.append("r.start_date = ?")
            params.append(str(start_date))
        if end_date:
            where_clauses.append("r.end_date = ?")
            params.append(str(end_date))
        params.append(limit)

        query = f"""
            SELECT h.id AS hypothesis_id, h.session_id, h.hypothesis_text, h.kb_hypothesis_id,
                   r.id AS run_id, r.start_date, r.end_date, r.sharpe_ratio, COALESCE(r.sortino_ratio, 0.0) AS sortino_ratio,
                   r.cagr, r.total_return_pct, r.max_drawdown_pct, r.win_rate, r.total_trades,
                   sc.config_json, sc.config_hash, sc.strategy_type
            FROM hypotheses h
            JOIN run_metrics r ON r.hypothesis_id = h.id
            JOIN strategy_configs sc ON sc.hypothesis_id = h.id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY r.id DESC
            LIMIT ?
        """
        with self._get_connection() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
            run_ids = [int(r["run_id"]) for r in rows if r["run_id"] is not None]
            shock_by_run: Dict[int, List[Dict[str, Any]]] = {}
            if run_ids:
                placeholders = ",".join("?" for _ in run_ids)
                s_rows = conn.execute(
                    f"""SELECT run_id, shock_name, start_date, end_date, max_drawdown_pct, return_pct, trades_count
                        FROM shock_stress_results
                        WHERE run_id IN ({placeholders})
                        ORDER BY id ASC""",
                    tuple(run_ids),
                ).fetchall()
                for sr in s_rows:
                    sr_d = dict(sr)
                    rid = int(sr_d.pop("run_id"))
                    shock_by_run.setdefault(rid, []).append(sr_d)

                regime_by_run: Dict[int, Dict[str, Any]] = {}
                r_rows = conn.execute(
                    f"""SELECT run_id, regime_summary_json
                        FROM run_regime_cache
                        WHERE run_id IN ({placeholders})""",
                    tuple(run_ids),
                ).fetchall()
                for rr in r_rows:
                    try:
                        regime_by_run[int(rr["run_id"])] = json.loads(rr["regime_summary_json"])
                    except Exception:
                        pass
            else:
                regime_by_run = {}

            results: List[Dict[str, Any]] = []
            for row in rows:
                d = dict(row)
                cfg_dict: Dict[str, Any] = {}
                if d.get("config_json"):
                    try:
                        cfg_dict = json.loads(d["config_json"])
                    except Exception:
                        cfg_dict = {}
                d["config"] = cfg_dict
                rid_int = int(d["run_id"])
                d["shock_results"] = shock_by_run.get(rid_int, [])
                reg_sum = regime_by_run.get(rid_int)
                d["regime_summary"] = reg_sum
                d["has_regime_cache"] = reg_sum is not None
                results.append(d)
            return results

    def save_run_regime_cache(
        self,
        run_id: int,
        regime_summary: Dict[str, Any],
        daily_series: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Persists regime breakdown summary and optional compact daily series for a run."""
        if not run_id:
            return
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO run_regime_cache (run_id, regime_summary_json, daily_series_json)
                VALUES (?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    regime_summary_json = excluded.regime_summary_json,
                    daily_series_json = COALESCE(excluded.daily_series_json, run_regime_cache.daily_series_json),
                    created_at = CURRENT_TIMESTAMP
                """,
                (
                    int(run_id),
                    json.dumps(regime_summary or {}),
                    json.dumps(daily_series) if daily_series is not None else None,
                ),
            )
            conn.commit()

    def get_run_regime_cache(self, run_id: int, include_series: bool = False) -> Optional[Dict[str, Any]]:
        """Loads cached regime_summary (and optionally daily_series) for a run_id."""
        with self._get_connection() as conn:
            cols = "run_id, regime_summary_json, daily_series_json" if include_series else "run_id, regime_summary_json"
            row = conn.execute(
                f"SELECT {cols} FROM run_regime_cache WHERE run_id = ?",
                (int(run_id),),
            ).fetchone()
            if not row:
                return None
            out: Dict[str, Any] = {"run_id": int(row["run_id"])}
            try:
                out["regime_summary"] = json.loads(row["regime_summary_json"])
            except Exception:
                out["regime_summary"] = {}
            if include_series:
                try:
                    out["daily_series"] = json.loads(row["daily_series_json"]) if row["daily_series_json"] else []
                except Exception:
                    out["daily_series"] = []
            return out

    def get_run_trade_summaries(self, run_id: int) -> List[Dict[str, Any]]:
        """Loads stored trade_summaries for a run_id."""
        with self._get_connection() as conn:
            rows = conn.execute(
                """SELECT trade_id, entry_date, exit_date, pnl, return_pct, exit_reason
                   FROM trade_summaries WHERE run_id = ? ORDER BY id ASC""",
                (int(run_id),),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_run_result(
        self,
        run_id: int,
        metrics: dict,
        closed_trades: Optional[List[Any]] = None,
        shock_results: Optional[List[dict]] = None
    ):
        """Updates the metrics and trades of an existing run without creating a duplicate row."""
        win_rate = metrics.get("win_rate")
        if win_rate is None and "win_rate_pct" in metrics:
            win_rate = metrics["win_rate_pct"] / 100.0
        elif win_rate is not None and win_rate > 1.0:
            win_rate = win_rate / 100.0
        elif (win_rate is None or win_rate == 0.0) and closed_trades:
            trade_pnls = [extract_trade_pnl(t) for t in closed_trades]
            wins = sum(1 for p in trade_pnls if p > 0)
            win_rate = (wins / len(trade_pnls)) if trade_pnls else 0.0

        if win_rate is None:
            win_rate = 0.0

        total_trades = metrics.get("total_trades", len(closed_trades) if closed_trades is not None else 0)
        profit_factor = metrics.get("profit_factor", 0.0)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE run_metrics SET
                    start_date = COALESCE(?, start_date),
                    end_date = COALESCE(?, end_date),
                    initial_capital = ?,
                    ending_equity = ?,
                    total_return_pct = ?,
                    cagr = ?,
                    max_drawdown_pct = ?,
                    sharpe_ratio = ?,
                    sortino_ratio = ?,
                    win_rate = ?,
                    total_trades = ?,
                    profit_factor = ?,
                    execution_time_seconds = ?,
                    created_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (
                metrics.get("start_date"),
                metrics.get("end_date"),
                metrics.get("initial_capital", 0.0),
                metrics.get("ending_equity", 0.0),
                metrics.get("total_return_pct", 0.0),
                metrics.get("cagr", 0.0),
                metrics.get("max_drawdown_pct", 0.0),
                metrics.get("sharpe_ratio", 0.0),
                metrics.get("sortino_ratio", 0.0),
                float(win_rate),
                int(total_trades),
                float(profit_factor),
                metrics.get("execution_time_seconds", 0.0),
                run_id
            ))

            if closed_trades is not None:
                cursor.execute("DELETE FROM trade_summaries WHERE run_id = ?", (run_id,))
                for trade in closed_trades:
                    trade_id = getattr(trade, "id", str(trade))
                    entry_date = str(getattr(trade, "entry_date", ""))
                    exit_date = str(getattr(trade, "exit_date", ""))
                    pnl = extract_trade_pnl(trade)
                    ret_pct = extract_trade_return_pct(trade)
                    exit_reason = getattr(trade, "exit_reason", "")
                    cursor.execute("""
                        INSERT INTO trade_summaries (
                            run_id, trade_id, entry_date, exit_date, pnl, return_pct, exit_reason
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (run_id, trade_id, entry_date, exit_date, round(pnl, 2), round(ret_pct, 2), exit_reason))

            if shock_results is not None:
                cursor.execute("DELETE FROM shock_stress_results WHERE run_id = ?", (run_id,))
                self._write_shock_stress_results(cursor, run_id, shock_results)

            conn.commit()

    def _write_shock_stress_results(self, cursor: sqlite3.Cursor, run_id: int, shock_results: List[dict]) -> None:
        """Inserts stress-test period rows for a persisted run."""
        for sr in shock_results:
            cursor.execute("""
                INSERT INTO shock_stress_results (
                    run_id, shock_name, start_date, end_date, max_drawdown_pct, return_pct, trades_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                run_id,
                sr.get("shock_name"),
                sr.get("start_date"),
                sr.get("end_date"),
                sr.get("max_drawdown_pct", 0.0),
                sr.get("return_pct", 0.0),
                sr.get("trades_count", 0),
            ))

    def save_shock_stress_results(self, run_id: int, shock_results: List[dict]) -> None:
        """Replaces stored shock stress-test rows for an existing run."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM shock_stress_results WHERE run_id = ?", (run_id,))
            self._write_shock_stress_results(cursor, run_id, shock_results)
            conn.commit()

    def mark_best_run(self, session_id: str, run_id: int):
        """Marks a specific run as the best run in its session."""
        with self._get_connection() as conn:
            conn.execute("""
                UPDATE run_metrics
                SET is_best_in_session = 0
                WHERE hypothesis_id IN (SELECT id FROM hypotheses WHERE session_id = ?)
            """, (session_id,))
            conn.execute("UPDATE run_metrics SET is_best_in_session = 1 WHERE id = ?", (run_id,))
            conn.commit()

    def get_top_hypotheses(
        self,
        metric: str = "sharpe_ratio",
        limit: int = 50,
        source: Optional[str] = "all",
        best_only: bool = False,
        strategy: Optional[str] = "all",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        min_days: Optional[int] = 0
    ) -> List[Dict[str, Any]]:
        valid_metrics = {"sharpe_ratio", "sortino_ratio", "cagr", "total_return_pct", "win_rate", "max_drawdown_pct", "created_at"}
        sort_col = metric if metric in valid_metrics else "sharpe_ratio"
        if sort_col == "max_drawdown_pct":
            order_clause = "CASE WHEN COALESCE(r.total_trades, 0) > 0 THEN 0 ELSE 1 END ASC, ABS(r.max_drawdown_pct) ASC NULLS LAST"
        elif sort_col == "created_at":
            order_clause = "r.id DESC"
        else:
            order_clause = f"r.{sort_col} DESC NULLS LAST"

        where_clauses = ["COALESCE(r.total_trades, 0) > 0"]
        params: List[Any] = []
        if source == "lab":
            where_clauses.append("h.session_id != 'studio_manual' AND h.session_id NOT LIKE 'ext_%'")
        elif source == "studio":
            where_clauses.append("h.session_id = 'studio_manual'")
        elif source == "external":
            where_clauses.append("h.session_id LIKE 'ext_%'")

        if best_only:
            where_clauses.append("(COALESCE(r.is_best_in_session, 0) = 1 OR h.session_id = 'studio_manual')")

        if strategy and strategy != "all":
            where_clauses.append("COALESCE(sc.strategy_type, 'custom') = ?")
            params.append(strategy)

        if start_date:
            where_clauses.append("r.start_date IS NOT NULL AND r.start_date >= ?")
            params.append(start_date)

        if end_date:
            where_clauses.append("r.end_date IS NOT NULL AND r.end_date <= ?")
            params.append(end_date)

        if min_days and min_days > 0:
            where_clauses.append(
                "r.start_date IS NOT NULL AND r.end_date IS NOT NULL AND (julianday(r.end_date) - julianday(r.start_date) + 1) >= ?"
            )
            params.append(min_days)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        params.append(limit)

        query = f"""
            SELECT h.id as hypothesis_id, h.id, h.session_id, h.parent_id, h.hypothesis_text, h.economic_rationale, h.generation, h.created_at,
                   h.kb_hypothesis_id,
                   s.goal_prompt as session_goal,
                   CASE
                       WHEN h.session_id = 'studio_manual' THEN 'STUDIO'
                       WHEN h.session_id LIKE 'ext_%' THEN 'EXTERNAL'
                       ELSE 'LAB'
                   END as source,
                   r.id as run_id, r.start_date, r.end_date, r.sharpe_ratio, COALESCE(r.sortino_ratio, 0.0) as sortino_ratio,
                   r.cagr, r.total_return_pct, r.max_drawdown_pct, r.win_rate, r.total_trades,
                   COALESCE(r.is_best_in_session, 0) as is_best_in_session,
                   COALESCE(sc.strategy_type, 'custom') as strategy_type,
                   sc.config_json, sc.policy_code, sc.config_hash
            FROM hypotheses h
            JOIN run_metrics r ON h.id = r.hypothesis_id
            LEFT JOIN sessions s ON h.session_id = s.id
            LEFT JOIN strategy_configs sc ON h.id = sc.hypothesis_id
            {where_sql}
            ORDER BY {order_clause}
            LIMIT ?
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            rows = cursor.execute(query, tuple(params)).fetchall()
            run_ids = [row["run_id"] for row in rows if row["run_id"] is not None]
            shock_by_run: Dict[int, List[Dict[str, Any]]] = {}
            if run_ids:
                placeholders = ",".join("?" for _ in run_ids)
                s_rows = cursor.execute(
                    f"""SELECT run_id, shock_name, start_date, end_date, max_drawdown_pct, return_pct, trades_count
                        FROM shock_stress_results
                        WHERE run_id IN ({placeholders})
                        ORDER BY id ASC""",
                    tuple(run_ids)
                ).fetchall()
                for sr in s_rows:
                    sr_dict = dict(sr)
                    rid = sr_dict.pop("run_id")
                    shock_by_run.setdefault(rid, []).append(sr_dict)

                regime_by_run: Dict[int, Dict[str, Any]] = {}
                r_rows = cursor.execute(
                    f"""SELECT run_id, regime_summary_json
                        FROM run_regime_cache
                        WHERE run_id IN ({placeholders})""",
                    tuple(run_ids),
                ).fetchall()
                for rr in r_rows:
                    try:
                        regime_by_run[int(rr["run_id"])] = json.loads(rr["regime_summary_json"])
                    except Exception:
                        pass
            else:
                regime_by_run = {}

            result = []
            for row in rows:
                d = dict(row)
                st = d.get("strategy_type") or "custom"
                d["strategy_label"] = get_strategy_label(st)
                rid_val = d.get("run_id")
                d["shock_results"] = shock_by_run.get(rid_val, [])
                reg_sum = regime_by_run.get(int(rid_val)) if rid_val is not None else None
                d["regime_summary"] = reg_sum
                d["has_regime_cache"] = reg_sum is not None
                result.append(d)
            return result

    def get_hypothesis_lineage(self, hypothesis_id: str) -> List[Dict[str, Any]]:
        """Traverses backwards up the parent chain to inspect mutation history."""
        lineage = []
        current_id = hypothesis_id
        visited = set()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            while current_id and current_id not in visited:
                visited.add(current_id)
                row = cursor.execute("""
                    SELECT h.id, h.parent_id, h.hypothesis_text, h.economic_rationale, h.generation,
                           r.id AS run_id, r.sharpe_ratio, r.cagr, r.max_drawdown_pct, r.win_rate
                    FROM hypotheses h
                    LEFT JOIN run_metrics r ON h.id = r.hypothesis_id
                    WHERE h.id = ?
                """, (current_id,)).fetchone()
                if not row:
                    break
                row_dict = dict(row)
                lineage.append(row_dict)
                current_id = row_dict.get("parent_id")
        lineage.reverse()
        return lineage

    def _delete_runs_by_ids(self, cursor: sqlite3.Cursor, run_ids: List[int]) -> List[int]:
        """Delete specific runs and clean up orphaned configs/hypotheses safely."""
        if not run_ids:
            return []

        placeholders = ",".join("?" for _ in run_ids)
        rows = cursor.execute(
            f"SELECT id, hypothesis_id FROM run_metrics WHERE id IN ({placeholders})",
            tuple(run_ids),
        ).fetchall()
        if not rows:
            return []

        found_run_ids = [int(r["id"]) for r in rows]
        candidate_hypo_ids = sorted({r["hypothesis_id"] for r in rows if r["hypothesis_id"]})
        found_placeholders = ",".join("?" for _ in found_run_ids)

        cursor.execute(
            f"DELETE FROM trade_summaries WHERE run_id IN ({found_placeholders})",
            tuple(found_run_ids),
        )
        cursor.execute(
            f"DELETE FROM shock_stress_results WHERE run_id IN ({found_placeholders})",
            tuple(found_run_ids),
        )
        cursor.execute(
            f"DELETE FROM run_regime_cache WHERE run_id IN ({found_placeholders})",
            tuple(found_run_ids),
        )
        cursor.execute(
            f"UPDATE sessions SET verified_best_run_id = NULL WHERE verified_best_run_id IN ({found_placeholders})",
            tuple(found_run_ids),
        )
        cursor.execute(
            f"DELETE FROM run_metrics WHERE id IN ({found_placeholders})",
            tuple(found_run_ids),
        )

        # Clean up hypotheses & configs only if no other runs or child hypotheses reference them
        for hypo_id in candidate_hypo_ids:
            has_runs = cursor.execute(
                "SELECT 1 FROM run_metrics WHERE hypothesis_id = ? LIMIT 1",
                (hypo_id,),
            ).fetchone()
            has_children = cursor.execute(
                "SELECT 1 FROM hypotheses WHERE parent_id = ? LIMIT 1",
                (hypo_id,),
            ).fetchone()
            if not has_runs and not has_children:
                cursor.execute("DELETE FROM strategy_configs WHERE hypothesis_id = ?", (hypo_id,))
                cursor.execute("DELETE FROM hypotheses WHERE id = ?", (hypo_id,))

        return found_run_ids

    def delete_run(self, run_id: int) -> bool:
        """Delete a single experiment run by run_id without touching unrelated runs."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            deleted = self._delete_runs_by_ids(cursor, [run_id])
            conn.commit()
            return len(deleted) > 0

    def prune_zero_trade_runs(self) -> Dict[str, Any]:
        """Delete only runs with 0 trades (COALESCE(total_trades, 0) = 0)."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            rows = cursor.execute(
                "SELECT id FROM run_metrics WHERE COALESCE(total_trades, 0) = 0 ORDER BY id ASC"
            ).fetchall()
            target_ids = [int(r["id"]) for r in rows]
            deleted_ids = self._delete_runs_by_ids(cursor, target_ids)
            conn.commit()
            return {
                "deleted_runs": len(deleted_ids),
                "deleted_run_ids": deleted_ids,
            }

    def find_corrupt_pricing_runs(self, min_return_pct: float = 1000.0) -> List[Dict[str, Any]]:
        """
        Identify stored runs that contain trades entered on 2024-12-24 (broken EOD quotes)
        or single trades with extreme anomalous returns (return_pct >= min_return_pct).
        """
        with self._get_connection() as conn:
            rows = conn.execute(
                """
                SELECT ts.run_id, ts.trade_id, ts.entry_date, ts.exit_date, ts.pnl, ts.return_pct,
                       r.cagr, r.total_return_pct, r.total_trades,
                       h.session_id, h.hypothesis_text,
                       sc.config_json
                FROM trade_summaries ts
                JOIN run_metrics r ON ts.run_id = r.id
                JOIN hypotheses h ON r.hypothesis_id = h.id
                LEFT JOIN strategy_configs sc ON h.id = sc.hypothesis_id
                WHERE ts.entry_date = '2024-12-24' OR ts.return_pct >= ?
                ORDER BY ts.run_id ASC, ts.pnl DESC
                """,
                (float(min_return_pct),),
            ).fetchall()

            grouped: Dict[int, Dict[str, Any]] = {}
            for row in rows:
                r_id = int(row["run_id"])
                if r_id not in grouped:
                    grouped[r_id] = {
                        "run_id": r_id,
                        "session_id": row["session_id"],
                        "hypothesis_text": row["hypothesis_text"],
                        "cagr": row["cagr"],
                        "total_return_pct": row["total_return_pct"],
                        "total_trades": row["total_trades"],
                        "config_json": row["config_json"],
                        "suspicious_trades": [],
                    }
                grouped[r_id]["suspicious_trades"].append({
                    "trade_id": row["trade_id"],
                    "entry_date": row["entry_date"],
                    "exit_date": row["exit_date"],
                    "pnl": row["pnl"],
                    "return_pct": row["return_pct"],
                })
            return list(grouped.values())

    def get_lab_session_snapshot(self, session_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Reconstruct a specific (or the latest) Lab session, its runs, and chat messages from SQLite."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if session_id:
                sess_row = cursor.execute(
                    """
                    SELECT id, created_at, goal_prompt, model, status,
                           verified_best_run_id, review_summary, heuristic_overridden
                    FROM sessions
                    WHERE id = ?
                    LIMIT 1
                    """,
                    (session_id,),
                ).fetchone()
            else:
                sess_row = cursor.execute(
                    """
                    SELECT id, created_at, goal_prompt, model, status,
                           verified_best_run_id, review_summary, heuristic_overridden
                    FROM sessions
                    WHERE id != 'studio_manual' AND id NOT LIKE 'ext_%'
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT 1
                    """
                ).fetchone()
            if not sess_row:
                return None

            s_id = sess_row["id"]
            session_review = None
            if sess_row["review_summary"]:
                try:
                    session_review = json.loads(sess_row["review_summary"])
                except Exception:
                    session_review = None

            run_rows = cursor.execute(
                """
                SELECT h.id AS hypothesis_id, h.parent_id, h.hypothesis_text, h.economic_rationale,
                       h.generation, h.kb_hypothesis_id,
                       sc.config_json, sc.policy_code, sc.strategy_type, sc.config_hash, sc.mutations_json,
                       r.id AS run_id, r.cagr, r.max_drawdown_pct, r.sharpe_ratio, r.sortino_ratio,
                       r.win_rate, r.total_trades, r.is_best_in_session
                FROM hypotheses h
                JOIN run_metrics r ON r.hypothesis_id = h.id
                LEFT JOIN strategy_configs sc ON sc.hypothesis_id = h.id
                WHERE h.session_id = ?
                ORDER BY h.generation ASC, r.id ASC
                """,
                (s_id,),
            ).fetchall()

            hypo_to_run_id: Dict[str, int] = {
                row["hypothesis_id"]: int(row["run_id"])
                for row in run_rows
                if row["hypothesis_id"] and row["run_id"] is not None
            }

            run_id_to_cfg: Dict[int, Dict[str, Any]] = {}
            results: List[Dict[str, Any]] = []
            for row in run_rows:
                cfg_dict: Dict[str, Any] = {}
                if row["config_json"]:
                    try:
                        cfg_dict = json.loads(row["config_json"])
                    except Exception:
                        cfg_dict = {}
                if row["run_id"] is not None:
                    run_id_to_cfg[int(row["run_id"])] = cfg_dict

                strat_slug, strat_label = classify_strategy(cfg_dict)
                if row["strategy_type"]:
                    strat_slug = row["strategy_type"]

                shock_rows = cursor.execute(
                    """
                    SELECT shock_name, start_date, end_date, max_drawdown_pct, return_pct, trades_count
                    FROM shock_stress_results
                    WHERE run_id = ?
                    ORDER BY id ASC
                    """,
                    (row["run_id"],),
                ).fetchall()
                shock_results = [
                    {
                        "shock_name": s["shock_name"],
                        "start_date": s["start_date"],
                        "end_date": s["end_date"],
                        "max_drawdown_pct": s["max_drawdown_pct"],
                        "return_pct": s["return_pct"],
                        "trades_count": s["trades_count"],
                    }
                    for s in shock_rows
                ]

                parent_hypo_id = row["parent_id"]
                parent_run_id = hypo_to_run_id.get(parent_hypo_id) if parent_hypo_id else None
                if parent_run_id is None and parent_hypo_id:
                    p_row = cursor.execute(
                        "SELECT id FROM run_metrics WHERE hypothesis_id = ? ORDER BY id DESC LIMIT 1",
                        (parent_hypo_id,),
                    ).fetchone()
                    if p_row:
                        parent_run_id = int(p_row["id"])

                is_baseline = int(row["generation"] or 0) == 0
                is_best = bool(row["is_best_in_session"]) or (
                    sess_row["verified_best_run_id"] is not None
                    and int(row["run_id"]) == int(sess_row["verified_best_run_id"])
                )

                mutations_dict: Dict[str, Any] = {}
                if row["mutations_json"]:
                    try:
                        parsed_mut = json.loads(row["mutations_json"])
                        if isinstance(parsed_mut, dict):
                            mutations_dict = parsed_mut
                    except Exception:
                        mutations_dict = {}
                elif not is_baseline and parent_run_id is not None:
                    parent_cfg = run_id_to_cfg.get(parent_run_id)
                    if parent_cfg is None and parent_hypo_id:
                        p_cfg_row = cursor.execute(
                            "SELECT config_json FROM strategy_configs WHERE hypothesis_id = ? ORDER BY id DESC LIMIT 1",
                            (parent_hypo_id,),
                        ).fetchone()
                        if p_cfg_row and p_cfg_row["config_json"]:
                            try:
                                parent_cfg = json.loads(p_cfg_row["config_json"])
                                run_id_to_cfg[parent_run_id] = parent_cfg
                            except Exception:
                                parent_cfg = None
                    if isinstance(parent_cfg, dict):
                        def _compute_nested_diff(old_v: Any, new_v: Any) -> Any:
                            if isinstance(old_v, dict) and isinstance(new_v, dict):
                                diff_obj: Dict[str, Any] = {}
                                for k, v in new_v.items():
                                    if k not in old_v:
                                        if v is not None:
                                            diff_obj[k] = v
                                    elif old_v[k] != v:
                                        sub = _compute_nested_diff(old_v[k], v)
                                        if sub != {}:
                                            diff_obj[k] = sub
                                return diff_obj
                            if isinstance(old_v, list) and isinstance(new_v, list) and len(old_v) == len(new_v):
                                diff_list: Dict[str, Any] = {}
                                for idx, (ov, nv) in enumerate(zip(old_v, new_v)):
                                    if ov != nv:
                                        diff_list[f"[{idx}]"] = _compute_nested_diff(ov, nv)
                                return diff_list
                            return new_v

                        mutations_dict = {
                            k: _compute_nested_diff(parent_cfg.get(k), v)
                            for k, v in cfg_dict.items()
                            if parent_cfg.get(k) != v
                        }

                item: Dict[str, Any] = {
                    "iteration": int(row["generation"] or 0),
                    "hypothesis_id": row["hypothesis_id"],
                    "kb_hypothesis_id": row["kb_hypothesis_id"],
                    "run_id": int(row["run_id"]),
                    "parent_run_id": parent_run_id,
                    "strategy_type": strat_slug,
                    "strategy_label": strat_label,
                    "hypothesis": row["hypothesis_text"],
                    "rationale": row["economic_rationale"] or "",
                    "sharpe_ratio": row["sharpe_ratio"] or 0.0,
                    "sortino_ratio": row["sortino_ratio"] or 0.0,
                    "cagr": row["cagr"] or 0.0,
                    "max_drawdown_pct": row["max_drawdown_pct"] or 0.0,
                    "win_rate": row["win_rate"] or 0.0,
                    "total_trades": int(row["total_trades"] or 0),
                    "config": cfg_dict,
                    "config_hash": row["config_hash"],
                    "mutations": mutations_dict,
                    "policy_code": row["policy_code"],
                    "policy_synthesized": row["policy_code"] is not None,
                    "shock_results": shock_results,
                    "is_baseline": is_baseline,
                    "is_best_in_session": is_best,
                }
                if is_best and session_review is not None:
                    item["session_review"] = session_review
                results.append(item)

        chat_messages = self.get_lab_chat_messages(s_id)
        return {
            "session_id": s_id,
            "status": sess_row["status"] or "COMPLETED",
            "goal_prompt": sess_row["goal_prompt"],
            "started_at": sess_row["created_at"],
            "finished_at": sess_row["created_at"] if (sess_row["status"] or "") != "RUNNING" else None,
            "results": results,
            "chat_messages": chat_messages,
            "logs": [],
            "error": None,
        }

    def get_latest_lab_session_snapshot(self) -> Optional[Dict[str, Any]]:
        """Reconstruct the latest Lab session and its runs from SQLite."""
        return self.get_lab_session_snapshot(None)

    def save_latest_studio_backtest(
        self,
        config_dict: Dict[str, Any],
        metrics: Dict[str, Any],
        daily_records: List[Dict[str, Any]],
        trades: List[Dict[str, Any]],
    ) -> None:
        """Persist the most recent manual Studio backtest config and full result."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT OR REPLACE INTO latest_studio_backtest (
                    id, config_json, metrics_json, daily_records_json, trades_json, updated_at
                ) VALUES (1, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (
                    json.dumps(config_dict, default=str),
                    json.dumps(metrics, default=str),
                    json.dumps(daily_records, default=str),
                    json.dumps(trades, default=str),
                ),
            )
            conn.commit()

    def get_latest_studio_backtest(self) -> Optional[Dict[str, Any]]:
        """Return the most recent manual Studio backtest config and full result, if any."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT config_json, metrics_json, daily_records_json, trades_json, updated_at
                FROM latest_studio_backtest
                WHERE id = 1
                """
            )
            row = cursor.fetchone()
            if not row:
                return None
            return {
                "status": "SUCCESS",
                "config": json.loads(row["config_json"]),
                "metrics": json.loads(row["metrics_json"]),
                "daily_records": json.loads(row["daily_records_json"]),
                "trades": json.loads(row["trades_json"]),
                "updated_at": row["updated_at"],
            }
