from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def connect() -> sqlite3.Connection:
    # isolation_level=None => no implicit transactions; db() owns BEGIN/COMMIT.
    conn = sqlite3.connect(
        DB_PATH, check_same_thread=False, timeout=30, isolation_level=None
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db(immediate: bool = False):
    """Open one connection and one explicit transaction.

    ``immediate=True`` takes SQLite's write reservation up front
    (``BEGIN IMMEDIATE``).  Retirement and every write port use it so that a
    retire and a feed can never interleave inside the same debt window: one
    side always observes the other side's committed state.
    """
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _ensure_column(conn: sqlite3.Connection, table: str, name: str, ddl: str) -> None:
    if name not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS boards (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          timeout_sec INTEGER NOT NULL DEFAULT 8,
          latch_state TEXT NOT NULL DEFAULT '开闩',
          feed_generation INTEGER NOT NULL DEFAULT 1,
          last_feed_at TEXT,
          note TEXT
        );
        CREATE TABLE IF NOT EXISTS feed_ticks (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          generation INTEGER NOT NULL,
          at TEXT NOT NULL,
          source TEXT NOT NULL DEFAULT '人工',
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS latch_events (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          action TEXT NOT NULL,
          generation INTEGER NOT NULL,
          at TEXT NOT NULL,
          detail TEXT,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS reset_windows (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          status TEXT NOT NULL,
          opened_at TEXT NOT NULL,
          closes_at TEXT,
          forbid_write INTEGER NOT NULL DEFAULT 1,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS write_attempts (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          payload TEXT NOT NULL,
          result TEXT NOT NULL,
          at TEXT NOT NULL,
          note TEXT,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS miss_ledgers (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          status TEXT NOT NULL,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT NOT NULL,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref TEXT,
          detail TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS retirement_gaps (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          board_name TEXT NOT NULL,
          policy TEXT NOT NULL,
          outcome TEXT NOT NULL,
          open_miss_count INTEGER NOT NULL DEFAULT 0,
          open_window_count INTEGER NOT NULL DEFAULT 0,
          board_in_register INTEGER NOT NULL,
          detail TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS retire_closure_traces (
          id INTEGER PRIMARY KEY,
          retirement_id INTEGER NOT NULL,
          board_id INTEGER NOT NULL,
          target_kind TEXT NOT NULL,
          target_id INTEGER NOT NULL,
          from_status TEXT NOT NULL,
          to_status TEXT NOT NULL,
          reason TEXT NOT NULL,
          at TEXT NOT NULL,
          FOREIGN KEY(retirement_id) REFERENCES retirement_gaps(id)
        );
        """
    )
    # Soft-delete columns.  Retired boards stay as rows so ticks, ledgers,
    # windows, write attempts and latch events remain replayable; read-side
    # "在册" is derived from retired_at IS NULL.
    _ensure_column(conn, "boards", "retired_at", "TEXT")
    _ensure_column(conn, "boards", "retire_mode", "TEXT")
    _ensure_column(conn, "boards", "retire_ref", "INTEGER")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_miss_board_status ON miss_ledgers(board_id, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_window_board_status ON reset_windows(board_id, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_gap_board ON retirement_gaps(board_id)"
    )
