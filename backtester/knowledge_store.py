import os
import re
import json
import shutil
import sqlite3
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

from backtester.strategy_classifier import (
    KNOWLEDGE_DOMAINS,
    VALID_DOMAIN_SLUGS,
    DOMAIN_LABELS,
    STRATEGY_ARCHETYPES,
    get_strategy_label,
)

logger = logging.getLogger(__name__)


def _slugify(text: str, max_len: int = 40) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "_", text.lower()).strip("_")
    return clean[:max_len].strip("_") or "entry"


def serialize_frontmatter(meta: Dict[str, Any]) -> str:
    """
    Deterministically serializes frontmatter dictionary into clean YAML (subset).
    Lists of strings (like untested_blindspots, open_questions) are formatted as YAML block lists
    when non-empty, while short scalar/int lists use inline JSON-compatible YAML syntax.
    """
    lines = ["---"]
    block_list_keys = {"untested_blindspots", "open_questions"}

    for k, v in meta.items():
        if k in block_list_keys and isinstance(v, list) and len(v) > 0:
            lines.append(f"{k}:")
            for item in v:
                lines.append(f"  - {json.dumps(str(item), ensure_ascii=False)}")
        elif isinstance(v, (list, dict, str, int, float, bool)) or v is None:
            lines.append(f"{k}: {json.dumps(v, ensure_ascii=False)}")
        else:
            lines.append(f"{k}: {json.dumps(str(v), ensure_ascii=False)}")
    lines.append("---")
    return "\n".join(lines)


def parse_markdown_with_frontmatter(raw_text: str) -> Tuple[Dict[str, Any], str]:
    """
    Parses a Markdown file starting with YAML frontmatter delimited by `---`.
    Returns (frontmatter_dict, markdown_body).
    """
    text = raw_text.lstrip()
    if not text.startswith("---"):
        return {}, raw_text.strip()

    parts = re.split(r"^---\s*$", text, maxsplit=2, flags=re.MULTILINE)
    if len(parts) < 3:
        return {}, raw_text.strip()

    fm_raw = parts[1]
    body = parts[2].strip()

    meta: Dict[str, Any] = {}
    current_list_key: Optional[str] = None

    for line in fm_raw.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue

        # Check for indented block list item: `  - "value"`
        list_match = re.match(r"^\s+-\s+(.*)$", line)
        if list_match and current_list_key is not None:
            val_str = list_match.group(1).strip()
            try:
                parsed_item = json.loads(val_str)
            except Exception:
                parsed_item = val_str.strip("\"'")
            meta[current_list_key].append(parsed_item)
            continue

        # Standard `key: value` line
        kv_match = re.match(r"^([a-zA-Z0-9_]+)\s*:\s*(.*)$", line)
        if kv_match:
            key = kv_match.group(1).strip()
            val_str = kv_match.group(2).strip()
            if val_str == "":
                meta[key] = []
                current_list_key = key
            else:
                current_list_key = None
                try:
                    meta[key] = json.loads(val_str)
                except Exception:
                    if val_str.lower() in ("null", "none", "~"):
                        meta[key] = None
                    elif val_str.lower() == "true":
                        meta[key] = True
                    elif val_str.lower() == "false":
                        meta[key] = False
                    else:
                        meta[key] = val_str.strip("\"'")

    return meta, body


def classify_hypothesis_bucket(meta: Dict[str, Any]) -> str:
    """
    Deterministically assigns a hypothesis into one of the three priority buckets
    based purely on factual evidence fields (no subjective CONFIRMED/HIGH stamps):
    1. 'CONTRADICTED' (Dead Ends - failure_reason set OR contradicting_runs >= supporting_runs > 0)
    2. 'OPEN' (Open Explorations & Blindspots - open_questions present OR < 3 supporting runs OR mixed runs)
    3. 'SUPPORTED' (Supported in Tested Scope - >= 3 supporting runs, 0 contradicting, 0 open questions)
    """
    failure_reason = meta.get("failure_reason")
    supp = meta.get("supporting_runs") or []
    contra = meta.get("contradicting_runs") or []
    open_q = meta.get("open_questions") or []

    if failure_reason or (len(contra) > 0 and len(contra) >= len(supp)):
        return "CONTRADICTED"
    if len(supp) >= 3 and len(contra) == 0 and len(open_q) == 0:
        return "SUPPORTED"
    return "OPEN"


class _ClosingConnection(sqlite3.Connection):
    """sqlite3.Connection subclass that closes the connection when exiting a `with` block."""
    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


class KnowledgeStore:
    """
    Manages the Karpathy-style modular LLM-Wiki knowledge base:
    - 8 domains per strategy (`00_strategy_general` through `07_multi_factor`)
    - Deep leaf indexes (`<strategy>/<domain>/hypotheses/_index.md` & `insights/_index.md`)
    - Single Source of Truth in YAML frontmatter (no manual LLM edits of `_index.md`)
    - Dead-Ends & Open-Loops First ordering
    - SQLite metadata synchronization for fast querying and UI filtering
    """

    def __init__(self, base_dir: Optional[str] = None, db_path: Optional[str] = None):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        seed_dir = os.path.join(repo_root, "knowledge_base")

        is_default_dir = base_dir is None
        if base_dir is None:
            env_kb = os.environ.get("KNOWLEDGE_BASE_DIR")
            if env_kb:
                base_dir = env_kb
            elif os.path.exists("/app/data") and os.access("/app/data", os.W_OK):
                base_dir = "/app/data/knowledge_base"
            else:
                base_dir = seed_dir

        self.base_dir = os.path.abspath(base_dir)
        default_db = os.path.join(repo_root, "data", "experiments.db")
        target_db = db_path or os.environ.get("DB_PATH", default_db)
        if os.path.isdir(target_db):
            self.db_path = os.path.join(target_db, "experiments.sqlite")
        else:
            self.db_path = target_db
        self._entries_cache: Optional[List[Dict[str, Any]]] = None

        # Seed persistent volume from repo seed_dir only when using default production directory
        if is_default_dir and self.base_dir != os.path.abspath(seed_dir) and os.path.exists(seed_dir):
            if not os.path.exists(self.base_dir) or not os.listdir(self.base_dir):
                os.makedirs(os.path.dirname(self.base_dir), exist_ok=True)
                shutil.copytree(seed_dir, self.base_dir, dirs_exist_ok=True)

        os.makedirs(self.base_dir, exist_ok=True)
        self._init_sqlite_index()
        self.ensure_strategy_structure("_global")
        self.ensure_strategy_structure("naked_put")
        self.ensure_strategy_structure("put_credit_spread")
        self.sync_all_indexes()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0, factory=_ClosingConnection)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA synchronous=NORMAL;")
        except Exception:
            pass
        return conn

    def _init_sqlite_index(self):
        if not self.db_path:
            return
        try:
            db_dir = os.path.dirname(self.db_path)
            if db_dir:
                os.makedirs(db_dir, exist_ok=True)
            with self._get_conn() as conn:
                try:
                    conn.execute("PRAGMA journal_mode=WAL;")
                except Exception:
                    pass
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS knowledge_entries (
                        id TEXT PRIMARY KEY,
                        strategy TEXT NOT NULL,
                        category TEXT NOT NULL,
                        primary_domain TEXT NOT NULL,
                        secondary_domains_json TEXT DEFAULT '[]',
                        related_strategies_json TEXT DEFAULT '[]',
                        title TEXT NOT NULL,
                        bucket TEXT NOT NULL,
                        insight_type TEXT,
                        supporting_runs_json TEXT DEFAULT '[]',
                        contradicting_runs_json TEXT DEFAULT '[]',
                        derived_from_json TEXT DEFAULT '[]',
                        tested_scope TEXT DEFAULT '',
                        key_finding TEXT DEFAULT '',
                        failure_reason TEXT,
                        untested_blindspots_json TEXT DEFAULT '[]',
                        open_questions_json TEXT DEFAULT '[]',
                        boundary_conditions TEXT DEFAULT '',
                        file_path TEXT NOT NULL,
                        updated_at TEXT
                    )
                """)
                conn.commit()
        except Exception as e:
            logger.warning(f"Could not initialize knowledge_entries table in {self.db_path}: {e}")

    def ensure_strategy_structure(self, strategy: str):
        """
        Ensures the 8 domain subfolders (`00` to `07`) and their `hypotheses/` & `insights/`
        subdirectories exist for a strategy.
        """
        strat_dir = os.path.join(self.base_dir, strategy)
        os.makedirs(strat_dir, exist_ok=True)
        for domain_slug, _ in KNOWLEDGE_DOMAINS:
            for cat in ("hypotheses", "insights"):
                os.makedirs(os.path.join(strat_dir, domain_slug, cat), exist_ok=True)

    def _normalize_domain(self, domain: Optional[str]) -> str:
        if not domain:
            return "00_strategy_general"
        d = domain.strip().lower()
        if d in VALID_DOMAIN_SLUGS:
            return d
        # Fuzzy match helper
        for slug in VALID_DOMAIN_SLUGS:
            if d in slug or slug.startswith(d[:2]):
                return slug
        return "00_strategy_general"

    def _next_id(self, prefix: str) -> str:
        """Finds next sequential ID (`H001`, `I001`, etc.) across all markdown files."""
        max_num = 0
        pattern = re.compile(rf"^{prefix}(\d+)$", re.IGNORECASE)
        for entry in self._scan_all_files():
            eid = str(entry.get("id", ""))
            m = pattern.match(eid)
            if m:
                max_num = max(max_num, int(m.group(1)))
        return f"{prefix.upper()}{max_num + 1:03d}"

    def _scan_all_files(self, use_cache: bool = True) -> List[Dict[str, Any]]:
        """
        Scans all `.md` files (excluding `_index.md`, `index.md`, `README.md`) across `base_dir`
        and parses their YAML frontmatter + body.
        """
        if use_cache and self._entries_cache is not None:
            return [dict(e) for e in self._entries_cache]

        entries: List[Dict[str, Any]] = []
        if not os.path.exists(self.base_dir):
            return entries

        for root, _, files in os.walk(self.base_dir):
            for fname in sorted(files):
                if not fname.endswith(".md") or fname in ("_index.md", "index.md", "README.md"):
                    continue
                full_path = os.path.join(root, fname)
                rel_path = os.path.relpath(full_path, self.base_dir)
                parts = rel_path.split(os.sep)
                if len(parts) < 4:
                    continue
                folder_strategy, folder_domain, folder_cat = parts[0], parts[1], parts[2]
                if folder_cat not in ("hypotheses", "insights"):
                    continue

                try:
                    with open(full_path, "r", encoding="utf-8") as f:
                        raw = f.read()
                    meta, body = parse_markdown_with_frontmatter(raw)
                except Exception as e:
                    logger.warning(f"Failed to read knowledge file {full_path}: {e}")
                    continue

                # Ensure folder path and frontmatter stay consistent
                meta["strategy"] = meta.get("strategy") or folder_strategy
                meta["primary_domain"] = meta.get("primary_domain") or folder_domain
                meta["category"] = folder_cat
                if not meta.get("id"):
                    meta["id"] = fname.split("_")[0]
                if not meta.get("title"):
                    meta["title"] = fname.replace(".md", "")

                if folder_cat == "hypotheses":
                    bucket = classify_hypothesis_bucket(meta)
                else:
                    bucket = meta.get("insight_type") or "RULE"

                entries.append({
                    **meta,
                    "bucket": bucket,
                    "body": body,
                    "file_path": rel_path,
                    "abs_path": full_path,
                })
        self._entries_cache = [dict(e) for e in entries]
        return entries

    def upsert_hypothesis(
        self,
        strategy: str,
        title: str,
        primary_domain: str = "00_strategy_general",
        secondary_domains: Optional[List[str]] = None,
        related_strategies: Optional[List[str]] = None,
        supporting_runs: Optional[List[int]] = None,
        contradicting_runs: Optional[List[int]] = None,
        tested_scope: str = "",
        key_finding: str = "",
        failure_reason: Optional[str] = None,
        untested_blindspots: Optional[List[str]] = None,
        open_questions: Optional[List[str]] = None,
        body: str = "",
        entry_id: Optional[str] = None,
        append_body: bool = False,
        replace_fields: bool = False,
    ) -> Dict[str, Any]:
        """
        Creates or updates a session-spanning hypothesis (`Hxxx`) in
        `<strategy>/<primary_domain>/hypotheses/Hxxx_<slug>.md`.
        Automatically merges run IDs if updating an existing hypothesis and rebuilds all indexes.
        """
        self._entries_cache = None
        all_entries = self._scan_all_files(use_cache=False)
        existing = None
        if entry_id and entry_id.upper() != "NEW":
            for e in all_entries:
                if str(e.get("id", "")).upper() == entry_id.upper():
                    existing = e
                    break

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        norm_domain = self._normalize_domain(primary_domain or (existing.get("primary_domain") if existing else None))
        target_strategy = (strategy or (existing.get("strategy") if existing else "_global")).strip().lower()
        self.ensure_strategy_structure(target_strategy)

        if existing:
            hid = str(existing["id"]).upper()
            created_at = existing.get("created_at", now_str)
            prev_supp = [int(x) for x in (existing.get("supporting_runs") or []) if str(x).isdigit()]
            prev_contra = [int(x) for x in (existing.get("contradicting_runs") or []) if str(x).isdigit()]
            new_supp = [int(x) for x in (supporting_runs or []) if str(x).isdigit()]
            new_contra = [int(x) for x in (contradicting_runs or []) if str(x).isdigit()]

            if replace_fields:
                merged_supp = sorted(list(set(new_supp)))
                merged_contra = sorted(list(set(new_contra)))
                sec_doms = secondary_domains if secondary_domains is not None else []
                rel_strats = related_strategies if related_strategies is not None else []
                blindspots = untested_blindspots if untested_blindspots is not None else []
                questions = open_questions if open_questions is not None else []
                final_title = title or existing.get("title", hid)
                final_scope = tested_scope
                final_finding = key_finding
                final_failure = failure_reason if (failure_reason is not None and str(failure_reason).strip() != "") else None
            else:
                # Merge supporting and contradicting runs without duplicates
                merged_supp = sorted(list(set(prev_supp + new_supp)))
                merged_contra = sorted(list(set(prev_contra + new_contra)))

                prev_sec = existing.get("secondary_domains") or []
                sec_doms = list(set(prev_sec + (secondary_domains or []))) if secondary_domains is not None else prev_sec
                prev_rel = existing.get("related_strategies") or []
                rel_strats = list(set(prev_rel + (related_strategies or []))) if related_strategies is not None else prev_rel
                blindspots = untested_blindspots if untested_blindspots is not None else (existing.get("untested_blindspots") or [])
                questions = open_questions if open_questions is not None else (existing.get("open_questions") or [])
                final_title = title or existing.get("title", hid)

                prev_scope = existing.get("tested_scope", "")
                if tested_scope and prev_scope and append_body and tested_scope not in prev_scope:
                    final_scope = f"{prev_scope}; {tested_scope}"
                else:
                    final_scope = tested_scope or prev_scope

                final_finding = key_finding or existing.get("key_finding", "")
                final_failure = failure_reason if failure_reason is not None else existing.get("failure_reason")

            prev_body = (existing.get("body") or "").strip()
            new_body = body.strip()
            if append_body and prev_body and new_body:
                # Strip leading H1 header from the appended chunk if existing body already has a title
                lines_new = new_body.splitlines()
                if lines_new and lines_new[0].startswith("# "):
                    new_body = "\n".join(lines_new[1:]).strip()
                if new_body and new_body not in prev_body:
                    final_body = f"{prev_body}\n\n{new_body}"
                else:
                    final_body = prev_body
            else:
                final_body = new_body if new_body else prev_body
        else:
            hid = entry_id.upper() if (entry_id and entry_id.upper() != "NEW") else self._next_id("H")
            created_at = now_str
            merged_supp = sorted(list({int(x) for x in (supporting_runs or []) if str(x).isdigit()}))
            merged_contra = sorted(list({int(x) for x in (contradicting_runs or []) if str(x).isdigit()}))
            sec_doms = secondary_domains or []
            rel_strats = related_strategies or []
            blindspots = untested_blindspots or []
            questions = open_questions or []
            final_title = title
            final_scope = tested_scope
            final_finding = key_finding
            final_failure = failure_reason
            final_body = body.strip() or f"# {title}\n\n{key_finding}"

        clean_sec_doms = [
            self._normalize_domain(d)
            for d in sec_doms
            if self._normalize_domain(d) != norm_domain
        ]
        clean_sec_doms = sorted(list(set(clean_sec_doms)))
        clean_rel_strats = sorted(list({s.strip().lower() for s in rel_strats if s and s.strip().lower() != target_strategy}))

        frontmatter = {
            "id": hid,
            "title": final_title,
            "strategy": target_strategy,
            "related_strategies": clean_rel_strats,
            "category": "hypotheses",
            "primary_domain": norm_domain,
            "secondary_domains": clean_sec_doms,
            "supporting_runs": merged_supp,
            "contradicting_runs": merged_contra,
            "tested_scope": final_scope,
            "key_finding": final_finding,
            "failure_reason": final_failure,
            "untested_blindspots": blindspots,
            "open_questions": questions,
            "created_at": created_at,
            "updated_at": now_str,
        }

        fname = f"{hid}_{_slugify(final_title)}.md"
        target_path = os.path.join(self.base_dir, target_strategy, norm_domain, "hypotheses", fname)

        # If existing file had a different path (e.g. moved domain or renamed), remove old file
        if existing and existing.get("abs_path") and os.path.abspath(existing["abs_path"]) != os.path.abspath(target_path):
            if os.path.exists(existing["abs_path"]):
                os.remove(existing["abs_path"])

        if not final_body.startswith("#"):
            final_body = f"# {final_title}\n\n{final_body}"

        full_text = f"{serialize_frontmatter(frontmatter)}\n\n{final_body.strip()}\n"
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(full_text)

        self.sync_all_indexes()
        return {
            **frontmatter,
            "bucket": classify_hypothesis_bucket(frontmatter),
            "body": final_body,
            "file_path": os.path.relpath(target_path, self.base_dir),
        }

    def upsert_insight(
        self,
        strategy: str,
        title: str,
        derived_from: List[str],
        primary_domain: str = "00_strategy_general",
        secondary_domains: Optional[List[str]] = None,
        related_strategies: Optional[List[str]] = None,
        insight_type: str = "RULE",
        supporting_runs_count: int = 0,
        tested_scope: str = "",
        boundary_conditions: str = "",
        body: str = "",
        entry_id: Optional[str] = None,
        replace_fields: bool = False,
    ) -> Dict[str, Any]:
        """
        Creates or refines an insight (`Ixxx`) derived from one or more hypotheses (`derived_from`).
        If contradicting evidence arises later, updating an existing insight narrows its
        `boundary_conditions` and `tested_scope` rather than creating conflicting duplicates.
        """
        if not derived_from and not replace_fields:
            raise ValueError("Insights must reference at least one hypothesis ID in `derived_from` (e.g. ['H001']).")

        self._entries_cache = None
        all_entries = self._scan_all_files(use_cache=False)
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        norm_domain = self._normalize_domain(primary_domain)
        target_strategy = (strategy or "_global").strip().lower()
        target_derived = sorted(list({str(x).upper() for x in derived_from if x}))

        target_type = (insight_type or "RULE").upper()
        target_title_slug = _slugify(title or "")
        existing = None
        if entry_id and entry_id.upper() != "NEW":
            for e in all_entries:
                if str(e.get("id", "")).upper() == entry_id.upper():
                    existing = e
                    break
        else:
            # Fallback dedup without explicit entry_id: match same strategy, domain, type, derived_from, and normalized title
            for e in all_entries:
                if (
                    e.get("category") == "insights"
                    and e.get("strategy") == target_strategy
                    and e.get("primary_domain") == norm_domain
                    and str(e.get("insight_type") or e.get("bucket") or "RULE").upper() == target_type
                    and sorted(list({str(x).upper() for x in (e.get("derived_from") or []) if x})) == target_derived
                    and _slugify(str(e.get("title") or "")) == target_title_slug
                ):
                    existing = e
                    break

        norm_domain = self._normalize_domain(primary_domain or (existing.get("primary_domain") if existing else None))
        target_strategy = (strategy or (existing.get("strategy") if existing else "_global")).strip().lower()
        self.ensure_strategy_structure(target_strategy)

        if existing:
            iid = str(existing["id"]).upper()
            created_at = existing.get("created_at", now_str)
            if replace_fields:
                merged_derived = sorted(list({str(x).upper() for x in derived_from if x}))
                sec_doms = secondary_domains if secondary_domains is not None else []
                rel_strats = related_strategies if related_strategies is not None else []
                final_title = title or existing.get("title", iid)
                final_type = (insight_type or existing.get("insight_type") or "RULE").upper()
                final_count = int(supporting_runs_count or 0)
                final_scope = tested_scope
                final_bounds = boundary_conditions
                final_body = body.strip() or f"# {final_title}\n"
            else:
                prev_derived = existing.get("derived_from") or []
                merged_derived = sorted(list({str(x).upper() for x in (prev_derived + list(derived_from)) if x}))
                sec_doms = secondary_domains if secondary_domains is not None else (existing.get("secondary_domains") or [])
                rel_strats = related_strategies if related_strategies is not None else (existing.get("related_strategies") or [])
                final_title = title or existing.get("title", iid)
                final_type = (insight_type or existing.get("insight_type") or "RULE").upper()
                final_count = max(int(supporting_runs_count or 0), int(existing.get("supporting_runs_count") or 0))
                final_scope = tested_scope or existing.get("tested_scope", "")
                final_bounds = boundary_conditions or existing.get("boundary_conditions", "")
                final_body = body.strip() if body.strip() else existing.get("body", "")
        else:
            iid = entry_id.upper() if (entry_id and entry_id.upper() != "NEW") else self._next_id("I")
            created_at = now_str
            merged_derived = sorted(list({str(x).upper() for x in derived_from if x}))
            sec_doms = secondary_domains or []
            rel_strats = related_strategies or []
            final_title = title
            final_type = (insight_type or "RULE").upper()
            final_count = int(supporting_runs_count or 0)
            final_scope = tested_scope
            final_bounds = boundary_conditions
            final_body = body.strip() or f"# {title}\n\n{boundary_conditions}"

        clean_sec_doms = sorted(list({
            self._normalize_domain(d)
            for d in sec_doms
            if self._normalize_domain(d) != norm_domain
        }))
        clean_rel_strats = sorted(list({
            s.strip().lower()
            for s in rel_strats
            if s and s.strip().lower() != target_strategy
        }))

        frontmatter = {
            "id": iid,
            "title": final_title,
            "strategy": target_strategy,
            "related_strategies": clean_rel_strats,
            "category": "insights",
            "primary_domain": norm_domain,
            "secondary_domains": clean_sec_doms,
            "insight_type": final_type,
            "derived_from": merged_derived,
            "supporting_runs_count": final_count,
            "tested_scope": final_scope,
            "boundary_conditions": final_bounds,
            "created_at": created_at,
            "updated_at": now_str,
        }

        fname = f"{iid}_{_slugify(final_title)}.md"
        target_path = os.path.join(self.base_dir, target_strategy, norm_domain, "insights", fname)

        if existing and existing.get("abs_path") and os.path.abspath(existing["abs_path"]) != os.path.abspath(target_path):
            if os.path.exists(existing["abs_path"]):
                os.remove(existing["abs_path"])

        if not final_body.startswith("#"):
            final_body = f"# {final_title}\n\n{final_body}"

        full_text = f"{serialize_frontmatter(frontmatter)}\n\n{final_body.strip()}\n"
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(full_text)

        self.sync_all_indexes()
        return {
            **frontmatter,
            "bucket": final_type,
            "body": final_body,
            "file_path": os.path.relpath(target_path, self.base_dir),
        }

    def sync_all_indexes(self):
        """
        Deterministically regenerates:
        1. Every `<strategy>/<domain>/hypotheses/_index.md` (Dead-Ends & Open-Loops First, no emojis)
        2. Every `<strategy>/<domain>/insights/_index.md`
        3. Every `<strategy>/index.md` (8-domain compact directory map)
        4. Top-level `knowledge_base/README.md`
        5. SQLite `knowledge_entries` index table
        """
        self._entries_cache = None
        all_entries = self._scan_all_files(use_cache=False)

        # Discover all strategy directories
        strategies = set()
        for item in os.listdir(self.base_dir):
            full_p = os.path.join(self.base_dir, item)
            if os.path.isdir(full_p) and not item.startswith("."):
                strategies.add(item)
        for e in all_entries:
            strategies.add(e["strategy"])
            for rs in (e.get("related_strategies") or []):
                strategies.add(rs)

        for strat in sorted(strategies):
            self.ensure_strategy_structure(strat)
            strat_domain_counts: List[Tuple[str, int, int, int, int]] = []

            for domain_slug, domain_label in KNOWLEDGE_DOMAINS:
                # 1. Primary hypotheses in this (strat, domain_slug)
                prim_hypos = [
                    e for e in all_entries
                    if e["strategy"] == strat and e["primary_domain"] == domain_slug and e["category"] == "hypotheses"
                ]
                # Cross-referenced hypotheses (same strategy with secondary_domain == domain_slug, OR related_strategies contains strat and domain matches)
                xref_hypos = [
                    e for e in all_entries
                    if e["category"] == "hypotheses"
                    and not (e["strategy"] == strat and e["primary_domain"] == domain_slug)
                    and (
                        (e["strategy"] == strat and domain_slug in (e.get("secondary_domains") or []))
                        or (strat in (e.get("related_strategies") or []) and (e["primary_domain"] == domain_slug or domain_slug in (e.get("secondary_domains") or [])))
                    )
                ]

                dead_ends = [h for h in prim_hypos if h["bucket"] == "CONTRADICTED"]
                open_loops = [h for h in prim_hypos if h["bucket"] == "OPEN"]
                supported = [h for h in prim_hypos if h["bucket"] == "SUPPORTED"]

                hypo_index_dir = os.path.join(self.base_dir, strat, domain_slug, "hypotheses")
                hypo_lines = [
                    f"# Hypotheses Index: {strat} / {domain_slug}",
                    "Auto-generated from YAML frontmatter. Do not edit manually.",
                    "",
                    "## CONTRADICTED / DEAD ENDS (Do Not Repeat)",
                ]
                if dead_ends:
                    for h in dead_ends:
                        s_cnt = len(h.get("supporting_runs") or [])
                        c_cnt = len(h.get("contradicting_runs") or [])
                        scope = h.get("tested_scope") or "unspecified"
                        reason = h.get("failure_reason") or h.get("key_finding") or "Contradicted by empirical runs."
                        fname = os.path.basename(h["file_path"])
                        hypo_lines.append(
                            f"- [{h['id']}] {h['title']} (Supporting: {s_cnt} | Contradicting: {c_cnt} | Scope: {scope})"
                        )
                        hypo_lines.append(f"  Reason: {reason}")
                        hypo_lines.append(f"  File: `{fname}`")
                else:
                    hypo_lines.append("- None recorded in this domain.")

                hypo_lines.extend([
                    "",
                    "## OPEN EXPLORATIONS & BLINDSPOTS (Continue Research Here)",
                ])
                if open_loops:
                    for h in open_loops:
                        s_cnt = len(h.get("supporting_runs") or [])
                        c_cnt = len(h.get("contradicting_runs") or [])
                        scope = h.get("tested_scope") or "unspecified"
                        oq = "; ".join(h.get("open_questions") or []) or "Further parameter/regime verification needed"
                        bs = "; ".join(h.get("untested_blindspots") or []) or "None listed"
                        fname = os.path.basename(h["file_path"])
                        hypo_lines.append(
                            f"- [{h['id']}] {h['title']} (Supporting: {s_cnt} | Contradicting: {c_cnt} | Scope: {scope})"
                        )
                        hypo_lines.append(f"  Open Questions: {oq}")
                        hypo_lines.append(f"  Untested Blindspots: {bs}")
                        hypo_lines.append(f"  File: `{fname}`")
                else:
                    hypo_lines.append("- None open in this domain.")

                hypo_lines.extend([
                    "",
                    "## SUPPORTED IN TESTED SCOPE",
                ])
                if supported:
                    for h in supported:
                        s_cnt = len(h.get("supporting_runs") or [])
                        c_cnt = len(h.get("contradicting_runs") or [])
                        scope = h.get("tested_scope") or "unspecified"
                        finding = h.get("key_finding") or "Empirically supported within tested scope."
                        bs = "; ".join(h.get("untested_blindspots") or []) or "None listed"
                        fname = os.path.basename(h["file_path"])
                        hypo_lines.append(
                            f"- [{h['id']}] {h['title']} (Supporting: {s_cnt} | Contradicting: {c_cnt} | Scope: {scope})"
                        )
                        hypo_lines.append(f"  Key Finding: {finding}")
                        hypo_lines.append(f"  Untested Blindspots: {bs}")
                        hypo_lines.append(f"  File: `{fname}`")
                else:
                    hypo_lines.append("- None recorded in this domain.")

                hypo_lines.extend([
                    "",
                    "## CROSS-REFERENCES (Secondary Domain & Related Strategy Matches)",
                ])
                if xref_hypos:
                    for h in xref_hypos:
                        s_cnt = len(h.get("supporting_runs") or [])
                        c_cnt = len(h.get("contradicting_runs") or [])
                        rel_link = os.path.relpath(h["abs_path"], hypo_index_dir)
                        hypo_lines.append(
                            f"- [{h['id']}] {h['title']} (Primary: {h['strategy']}/{h['primary_domain']} | Bucket: {h['bucket']} | Supporting: {s_cnt} | Contradicting: {c_cnt})"
                        )
                        hypo_lines.append(f"  File: `{rel_link}`")
                else:
                    hypo_lines.append("- None.")

                with open(os.path.join(hypo_index_dir, "_index.md"), "w", encoding="utf-8") as f:
                    f.write("\n".join(hypo_lines) + "\n")

                # 2. Primary insights in this (strat, domain_slug)
                prim_insights = [
                    e for e in all_entries
                    if e["strategy"] == strat and e["primary_domain"] == domain_slug and e["category"] == "insights"
                ]
                xref_insights = [
                    e for e in all_entries
                    if e["category"] == "insights"
                    and not (e["strategy"] == strat and e["primary_domain"] == domain_slug)
                    and (
                        (e["strategy"] == strat and domain_slug in (e.get("secondary_domains") or []))
                        or (strat in (e.get("related_strategies") or []) and (e["primary_domain"] == domain_slug or domain_slug in (e.get("secondary_domains") or [])))
                    )
                ]

                insight_index_dir = os.path.join(self.base_dir, strat, domain_slug, "insights")
                ins_lines = [
                    f"# Insights Index: {strat} / {domain_slug}",
                    "Auto-generated from YAML frontmatter. Do not edit manually.",
                    "",
                    "## GUARDRAILS & WARNINGS (What to Avoid)",
                ]
                guardrails = [i for i in prim_insights if str(i.get("insight_type", "")).upper() == "GUARDRAIL"]
                rules_and_other = [i for i in prim_insights if str(i.get("insight_type", "")).upper() != "GUARDRAIL"]

                if guardrails:
                    for i in guardrails:
                        derived = ", ".join(i.get("derived_from") or [])
                        bounds = i.get("boundary_conditions") or "See document."
                        fname = os.path.basename(i["file_path"])
                        ins_lines.append(
                            f"- [{i['id']}] {i['title']} (Type: GUARDRAIL | Derived from: {derived} | Runs: {i.get('supporting_runs_count', 0)})"
                        )
                        ins_lines.append(f"  Boundary Conditions: {bounds}")
                        ins_lines.append(f"  File: `{fname}`")
                else:
                    ins_lines.append("- None recorded in this domain.")

                ins_lines.extend([
                    "",
                    "## DISTILLED RULES & PLAYBOOKS",
                ])
                if rules_and_other:
                    for i in rules_and_other:
                        derived = ", ".join(i.get("derived_from") or [])
                        scope = i.get("tested_scope") or "unspecified"
                        bounds = i.get("boundary_conditions") or "None specified"
                        fname = os.path.basename(i["file_path"])
                        ins_lines.append(
                            f"- [{i['id']}] {i['title']} (Type: {i.get('insight_type', 'RULE')} | Derived from: {derived} | Scope: {scope})"
                        )
                        ins_lines.append(f"  Boundary Conditions: {bounds}")
                        ins_lines.append(f"  File: `{fname}`")
                else:
                    ins_lines.append("- None recorded in this domain.")

                ins_lines.extend([
                    "",
                    "## CROSS-REFERENCES",
                ])
                if xref_insights:
                    for i in xref_insights:
                        rel_link = os.path.relpath(i["abs_path"], insight_index_dir)
                        ins_lines.append(
                            f"- [{i['id']}] {i['title']} (Primary: {i['strategy']}/{i['primary_domain']} | Type: {i.get('insight_type', 'RULE')})"
                        )
                        ins_lines.append(f"  File: `{rel_link}`")
                else:
                    ins_lines.append("- None.")

                with open(os.path.join(insight_index_dir, "_index.md"), "w", encoding="utf-8") as f:
                    f.write("\n".join(ins_lines) + "\n")

                strat_domain_counts.append(
                    (domain_slug, len(dead_ends), len(open_loops), len(supported), len(prim_insights))
                )

            # 3. Write compact strategy root `index.md`
            strat_label = get_strategy_label(strat)
            strat_index_lines = [
                f"# Strategy Knowledge Map: {strat_label} (`{strat}`)",
                "Auto-generated directory navigation map. Detailed indexes live inside each domain folder.",
                "",
                "| Domain | Dead Ends | Open Loops | Supported Hypotheses | Insights | Hypotheses Index | Insights Index |",
                "| :--- | :---: | :---: | :---: | :---: | :--- | :--- |",
            ]
            for d_slug, n_dead, n_open, n_supp, n_ins in strat_domain_counts:
                strat_index_lines.append(
                    f"| `{d_slug}` | {n_dead} | {n_open} | {n_supp} | {n_ins} | `{d_slug}/hypotheses/_index.md` | `{d_slug}/insights/_index.md` |"
                )

            with open(os.path.join(self.base_dir, strat, "index.md"), "w", encoding="utf-8") as f:
                f.write("\n".join(strat_index_lines) + "\n")

        # 4. Write top-level README.md
        readme_lines = [
            "# Options Research Knowledge Base (LLM-Wiki)",
            "Auto-generated overview. Each strategy contains 8 standardized domain folders (`00` through `07`).",
            "",
            "## Active Strategy Directories",
        ]
        for strat in sorted(strategies):
            s_entries = [e for e in all_entries if e["strategy"] == strat]
            n_h = sum(1 for e in s_entries if e["category"] == "hypotheses")
            n_i = sum(1 for e in s_entries if e["category"] == "insights")
            readme_lines.append(f"- `{strat}/index.md` ({get_strategy_label(strat)}): {n_h} Hypotheses, {n_i} Insights")

        with open(os.path.join(self.base_dir, "README.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(readme_lines) + "\n")

        # 5. Sync SQLite `knowledge_entries` table
        self._sync_sqlite_entries(all_entries)

    def _sync_sqlite_entries(self, entries: List[Dict[str, Any]]):
        if not self.db_path:
            return
        try:
            with self._get_conn() as conn:
                conn.execute("DELETE FROM knowledge_entries")
                for e in entries:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO knowledge_entries (
                            id, strategy, category, primary_domain,
                            secondary_domains_json, related_strategies_json,
                            title, bucket, insight_type,
                            supporting_runs_json, contradicting_runs_json, derived_from_json,
                            tested_scope, key_finding, failure_reason,
                            untested_blindspots_json, open_questions_json, boundary_conditions,
                            file_path, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(e.get("id", "")),
                            str(e.get("strategy", "")),
                            str(e.get("category", "")),
                            str(e.get("primary_domain", "")),
                            json.dumps(e.get("secondary_domains") or []),
                            json.dumps(e.get("related_strategies") or []),
                            str(e.get("title", "")),
                            str(e.get("bucket", "")),
                            e.get("insight_type"),
                            json.dumps(e.get("supporting_runs") or []),
                            json.dumps(e.get("contradicting_runs") or []),
                            json.dumps(e.get("derived_from") or []),
                            str(e.get("tested_scope") or ""),
                            str(e.get("key_finding") or ""),
                            e.get("failure_reason"),
                            json.dumps(e.get("untested_blindspots") or []),
                            json.dumps(e.get("open_questions") or []),
                            str(e.get("boundary_conditions") or ""),
                            str(e.get("file_path", "")),
                            str(e.get("updated_at") or ""),
                        ),
                    )
                conn.commit()
        except Exception as e:
            logger.warning(f"Failed to sync knowledge_entries to SQLite: {e}")

    def read_entry(
        self,
        entry_id: str,
        strategy: Optional[str] = None,
        include_global: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """
        Reads a specific hypothesis (`Hxxx`) or insight (`Ixxx`) by ID.
        When `strategy` is specified, matches entries belonging to that strategy,
        `_global` (if `include_global=True`), or cross-referenced `related_strategies`.
        """
        target = entry_id.strip().upper()
        norm_strat = strategy.strip().lower() if strategy else None
        for e in self._scan_all_files():
            if str(e.get("id", "")).upper() == target:
                if norm_strat is None or norm_strat == "all":
                    return e
                if (
                    e.get("strategy") == norm_strat
                    or (include_global and e.get("strategy") == "_global")
                    or (norm_strat in (e.get("related_strategies") or []))
                ):
                    return e
        return None

    def read_entry_bodies(
        self,
        entry_ids: List[str],
        strategy: Optional[str] = None,
        include_global: bool = True,
    ) -> List[Dict[str, Any]]:
        """Reads full entry dicts (including body, scope, failure reasons) for a list of entry IDs."""
        results: List[Dict[str, Any]] = []
        seen = set()
        for eid in entry_ids:
            if not eid:
                continue
            cleaned = str(eid).strip().upper()
            if cleaned in seen:
                continue
            seen.add(cleaned)
            entry = self.read_entry(cleaned, strategy=strategy, include_global=include_global)
            if entry:
                results.append(entry)
        return results


    def search_entries(
        self,
        strategy: Optional[str] = None,
        domain: Optional[str] = None,
        category: Optional[str] = None,
        bucket: Optional[str] = None,
        query: Optional[str] = None,
        include_global: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Searches knowledge base entries with support for secondary_domains, related_strategies, and _global.
        Orders results with CONTRADICTED (Dead Ends) and OPEN (Open Loops) first for hypotheses.
        """
        all_entries = self._scan_all_files()
        results: List[Dict[str, Any]] = []
        norm_dom = self._normalize_domain(domain) if domain else None
        q_lower = query.strip().lower() if query else None

        for e in all_entries:
            # Strategy filter
            if strategy and strategy != "all":
                s_match = (
                    e["strategy"] == strategy
                    or (include_global and e["strategy"] == "_global")
                    or (strategy in (e.get("related_strategies") or []))
                )
                if not s_match:
                    continue

            # Domain filter (matches primary_domain or secondary_domains)
            if norm_dom and domain != "all":
                d_match = (
                    e["primary_domain"] == norm_dom
                    or norm_dom in (e.get("secondary_domains") or [])
                )
                if not d_match:
                    continue

            if category and category != "all" and e["category"] != category:
                continue

            if bucket and bucket != "all" and str(e.get("bucket", "")).upper() != bucket.upper():
                continue

            if q_lower:
                haystack = " ".join([
                    str(e.get("id", "")),
                    str(e.get("title", "")),
                    str(e.get("key_finding", "")),
                    str(e.get("failure_reason", "")),
                    str(e.get("tested_scope", "")),
                    str(e.get("boundary_conditions", "")),
                    " ".join(e.get("open_questions") or []),
                    " ".join(e.get("untested_blindspots") or []),
                    str(e.get("body", "")),
                ]).lower()
                if q_lower not in haystack:
                    continue

            results.append(e)

        # Sort priority: CONTRADICTED -> OPEN -> GUARDRAIL -> RULE -> SUPPORTED
        priority_map = {
            "CONTRADICTED": 0,
            "GUARDRAIL": 1,
            "OPEN": 2,
            "RULE": 3,
            "PLAYBOOK": 4,
            "REGIME_CONDITION": 5,
            "SUPPORTED": 6,
        }
        results.sort(key=lambda x: (priority_map.get(str(x.get("bucket", "")), 9), str(x.get("id", ""))))
        return results

    def get_domain_index_markdown(self, strategy: str, domain: str, category: str = "hypotheses") -> str:
        norm_dom = self._normalize_domain(domain)
        cat = "insights" if category == "insights" else "hypotheses"
        idx_path = os.path.join(self.base_dir, strategy, norm_dom, cat, "_index.md")
        if not os.path.exists(idx_path):
            self.ensure_strategy_structure(strategy)
            self.sync_all_indexes()
        if os.path.exists(idx_path):
            with open(idx_path, "r", encoding="utf-8") as f:
                return f.read()
        return ""

    def map_focus_areas_to_domains(self, focus_areas: Optional[List[str]] = None) -> List[str]:
        """Maps UI focus areas or prompt keywords to the relevant subset of the 8 domains."""
        if not focus_areas or "all" in [f.lower() for f in focus_areas]:
            return [slug for slug, _ in KNOWLEDGE_DOMAINS]

        matched = {"00_strategy_general"}
        for f in focus_areas:
            fl = f.lower()
            if fl in VALID_DOMAIN_SLUGS:
                matched.add(fl)
            if any(k in fl for k in ("dte", "delta", "leg", "strike", "offset", "setup")):
                matched.add("01_setup_and_legs")
            if any(k in fl for k in ("entry", "filter", "weekday", "sma", "atr", "vix", "premium")):
                matched.add("02_entry_and_filters")
            if any(k in fl for k in ("exit", "roll", "profit", "stop", "loss", "tp", "sl")):
                matched.add("03_exit_and_rolling")
            if any(k in fl for k in ("size", "sizing", "risk", "margin", "capital", "slippage")):
                matched.add("04_sizing_and_risk")
            if any(k in fl for k in ("regime", "stress", "shock", "crash", "bear", "bull")):
                matched.add("05_regime_and_stress")
            if any(k in fl for k in ("policy", "code", "custom", "python")):
                matched.add("06_custom_policy")
            if any(k in fl for k in ("multi", "combo", "interaction", "playbook")):
                matched.add("07_multi_factor")
            if any(k in fl for k in ("composite", "allocation", "portfolio", "sub_strategies")):
                matched.add("04_sizing_and_risk")
                matched.add("05_regime_and_stress")
                matched.add("07_multi_factor")

        return sorted(list(matched))

    def get_relevant_context_for_sweep(
        self,
        strategy: str,
        focus_areas: Optional[List[str]] = None,
        max_detailed_files: int = 6,
        max_index_chars: int = 12000,
        constituent_strategies: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Phase 1 Retrieval for Agent Sweep:
        Reads only the deep `_index.md` files for the relevant domains of `strategy` (and `_global`,
        plus any `constituent_strategies` of a Composite), plus any cross-referenced `related_strategies`
        entries, and loads full markdown bodies of top priority open/contradicted hypotheses.
        """
        domains = self.map_focus_areas_to_domains(focus_areas)
        index_snippets: List[str] = []
        all_entries = self._scan_all_files()

        target_strats = [strategy]
        for cs in (constituent_strategies or []):
            if cs and cs not in target_strats and cs != "_global":
                target_strats.append(cs)
        if "_global" not in target_strats:
            target_strats.append("_global")

        for strat in target_strats:
            for dom in domains:
                for cat in ("hypotheses", "insights"):
                    entries = [
                        e for e in all_entries
                        if (e["strategy"] == strat and (e["primary_domain"] == dom or dom in (e.get("secondary_domains") or [])))
                        and e["category"] == cat
                    ]
                    if entries:
                        idx_md = self.get_domain_index_markdown(strat, dom, cat)
                        if idx_md:
                            index_snippets.append(idx_md.strip())

        # Include cross-strategy entries tagged via `related_strategies`
        cross_entries = [
            e for e in all_entries
            if e["strategy"] not in target_strats
            and any(ts in (e.get("related_strategies") or []) for ts in target_strats if ts != "_global")
            and (e["primary_domain"] in domains or any(sd in domains for sd in (e.get("secondary_domains") or [])))
        ]
        if cross_entries:
            cross_lines = [f"# Cross-Strategy Related Knowledge (applicable to {strategy})"]
            for ce in cross_entries:
                ce_id = ce.get("id", "?")
                ce_bucket = ce.get("bucket", "OPEN")
                ce_strat = ce.get("strategy", "")
                ce_dom = ce.get("primary_domain", "")
                ce_title = ce.get("title", "")
                ce_finding = ce.get("key_finding") or ce.get("failure_reason") or ce.get("boundary_conditions") or ""
                line = f"- **[{ce_id}]** ({ce_bucket} | from `{ce_strat}/{ce_dom}`): {ce_title}"
                if ce_finding:
                    line += f" — *{ce_finding}*"
                cross_lines.append(line)
            index_snippets.append("\n".join(cross_lines))

        # Automatically select top relevant entries (prioritizing Dead Ends & Open Explorations)
        matching_entries = self.search_entries(strategy=strategy, include_global=True)
        for cs in (constituent_strategies or []):
            if cs and cs not in (strategy, "_global"):
                seen_ids = {e["id"] for e in matching_entries}
                for ce in self.search_entries(strategy=cs, include_global=False):
                    if ce["id"] not in seen_ids:
                        matching_entries.append(ce)
                        seen_ids.add(ce["id"])
        filtered_entries = [
            e for e in matching_entries
            if e["primary_domain"] in domains or any(sd in domains for sd in (e.get("secondary_domains") or []))
        ]

        selected_details = filtered_entries[:max_detailed_files] if max_detailed_files > 0 else []
        deep_indexes_md = "\n\n---\n\n".join(index_snippets) if index_snippets else "No prior knowledge entries recorded for these domains yet."
        if max_index_chars > 0 and len(deep_indexes_md) > max_index_chars:
            cut = deep_indexes_md.rfind("\n", 0, max_index_chars)
            if cut <= 0:
                cut = max_index_chars
            deep_indexes_md = deep_indexes_md[:cut].rstrip() + "\n\n... [KB index truncated to fit context budget]"
        return {
            "strategy": strategy,
            "domains": domains,
            "deep_indexes_markdown": deep_indexes_md,
            "selected_entries": selected_details,
        }

    def delete_entry(self, entry_id: str) -> bool:
        """
        Deletes a hypothesis (`Hxxx`) or insight (`Ixxx`) markdown file by ID,
        cleans up structured `derived_from` references in remaining entry files,
        and regenerates all indexes and the SQLite knowledge cache.
        Returns True if an entry was deleted, False if not found.
        """
        target = (entry_id or "").strip().upper()
        if not target:
            return False

        self._entries_cache = None
        all_entries = self._scan_all_files(use_cache=False)
        matched = next((e for e in all_entries if str(e.get("id", "")).upper() == target), None)
        if not matched:
            return False

        abs_path = matched.get("abs_path")
        if abs_path and os.path.exists(abs_path):
            os.remove(abs_path)

        # Clean up structured `derived_from` references in remaining markdown dossiers
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for other in all_entries:
            if str(other.get("id", "")).upper() == target:
                continue
            other_path = other.get("abs_path")
            if not other_path or not os.path.exists(other_path):
                continue
            derived = other.get("derived_from") or []
            if not any(str(x).upper() == target for x in derived):
                continue
            try:
                with open(other_path, "r", encoding="utf-8") as f:
                    raw = f.read()
                meta, body = parse_markdown_with_frontmatter(raw)
                meta["derived_from"] = [
                    x for x in (meta.get("derived_from") or [])
                    if str(x).upper() != target
                ]
                meta["updated_at"] = now_str
                with open(other_path, "w", encoding="utf-8") as f:
                    f.write(f"{serialize_frontmatter(meta)}\n\n{body.strip()}\n")
            except Exception as e:
                logger.warning(f"Failed to clean reference {target} in {other_path}: {e}")

        self._entries_cache = None
        self.sync_all_indexes()
        return True
