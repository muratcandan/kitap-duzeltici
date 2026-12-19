from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Dict, Optional

from core.models import is_word_level


def compute_file_hash(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _context_hash(context: str) -> str:
    return hashlib.sha1(context.encode("utf-8")).hexdigest()[:16]


class JobStorage:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._init_tables()

    def _init_tables(self) -> None:
        cur = self.conn.cursor()
        try:
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.OperationalError:
            pass
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS word_cache (
                book_hash TEXT NOT NULL,
                original_word TEXT NOT NULL,
                ctx_key TEXT NOT NULL,
                fixed_word TEXT NOT NULL,
                PRIMARY KEY (book_hash, original_word, ctx_key)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS batch_checkpoints (
                book_hash TEXT NOT NULL,
                batch_key TEXT NOT NULL,
                response_json TEXT NOT NULL,
                PRIMARY KEY (book_hash, batch_key)
            )
            """
        )
        self.conn.commit()

    def get_cached_fix(
        self, book_hash: str, original_word: str, context: str, reason: str
    ) -> Optional[str]:
        cur = self.conn.cursor()
        # Non-dictionary OCR typos can be cached book-wide by word;
        # real-word confusions must be cached by exact context hash.
        ctx_key = "*" if is_word_level(reason) else _context_hash(context)
        cur.execute(
            "SELECT fixed_word FROM word_cache WHERE book_hash=? AND original_word=? AND ctx_key=?",
            (book_hash, original_word, ctx_key),
        )
        row = cur.fetchone()
        return row[0] if row else None

    def commit(self) -> None:
        self.conn.commit()

    def save_cached_fix(
        self,
        book_hash: str,
        original_word: str,
        context: str,
        reason: str,
        fixed_word: str,
        *,
        commit: bool = True,
    ) -> None:
        ctx_key = "*" if is_word_level(reason) else _context_hash(context)
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT OR REPLACE INTO word_cache (book_hash, original_word, ctx_key, fixed_word)
            VALUES (?, ?, ?, ?)
            """,
            (book_hash, original_word, ctx_key, fixed_word),
        )
        if commit:
            self.conn.commit()

    def get_batch_checkpoint(self, book_hash: str, batch_key: str) -> Optional[Dict[int, str]]:
        cur = self.conn.cursor()
        cur.execute(
            "SELECT response_json FROM batch_checkpoints WHERE book_hash=? AND batch_key=?",
            (book_hash, batch_key),
        )
        row = cur.fetchone()
        if not row:
            return None
        raw = json.loads(row[0])
        return {int(k): v for k, v in raw.items()}

    def save_batch_checkpoint(
        self,
        book_hash: str,
        batch_key: str,
        mapping: Dict[int, str],
        *,
        commit: bool = True,
    ) -> None:
        cur = self.conn.cursor()
        cur.execute(
            """
            INSERT OR REPLACE INTO batch_checkpoints (book_hash, batch_key, response_json)
            VALUES (?, ?, ?)
            """,
            (book_hash, batch_key, json.dumps({str(k): v for k, v in mapping.items()})),
        )
        if commit:
            self.conn.commit()

    def clear_book_checkpoints(self, book_hash: str) -> None:
        cur = self.conn.cursor()
        cur.execute("DELETE FROM batch_checkpoints WHERE book_hash=?", (book_hash,))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
