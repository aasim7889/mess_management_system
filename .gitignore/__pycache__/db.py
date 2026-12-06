"""SQLite schema and connection helpers."""
import os
import secrets
import sqlite3
from werkzeug.security import generate_password_hash

DB_PATH = os.environ.get("MESS_DB", os.path.join(os.path.dirname(__file__), "mess.db"))
DEFAULT_MANAGER_PASS = os.environ.get("MESS_MANAGER_PASS", "mess@2026")
DEFAULT_MANAGERS = [
    ("sheikh aasim", "Sheikh Aasim"),
    ("subit afdal", "Subit Afdal"),
    ("sheikh musaib", "Sheikh Musaib"),
    ("adress choudry", "Adress Choudry"),
    ("zahid mukhtar", "Zahid Mukhtar"),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY,
    roll_no TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    room TEXT,
    phone TEXT,
    batch TEXT,
    dept TEXT,
    password_hash TEXT,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS managers (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    display_name TEXT,
    password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (          -- advances and later payments
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(id),
    date TEXT NOT NULL,                        -- YYYY-MM-DD
    amount REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT 'advance',      -- 'advance' | 'payment'
    for_month TEXT,                            -- bill month this money is for (YYYY-MM)
    txn_id TEXT, mode TEXT, reference TEXT, remarks TEXT
);
CREATE TABLE IF NOT EXISTS attendance (        -- one row per student per day
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(id),
    date TEXT NOT NULL,
    present INTEGER NOT NULL DEFAULT 0,        -- 1 = present that day (register is day-level)
    UNIQUE(student_id, date)
);
CREATE TABLE IF NOT EXISTS month_rates (       -- flat rate charged per day
    month TEXT PRIMARY KEY,
    rate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS billing (           -- billable days after the register's round-off
    student_id INTEGER NOT NULL REFERENCES students(id),
    month TEXT NOT NULL,
    days_present INTEGER NOT NULL DEFAULT 0,
    billable_days REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (student_id, month)
);
CREATE TABLE IF NOT EXISTS menu (
    day TEXT NOT NULL,                         -- Mon..Sun
    meal TEXT NOT NULL,                        -- breakfast | lunch | dinner
    items TEXT NOT NULL,
    PRIMARY KEY (day, meal)
);
CREATE TABLE IF NOT EXISTS vendors (
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    unit TEXT NOT NULL DEFAULT 'kg',
    min_stock REAL NOT NULL DEFAULT 0,
    opening_stock REAL NOT NULL DEFAULT 0,
    is_stock INTEGER NOT NULL DEFAULT 1,       -- 0 for non-stock spend such as gas/fare
    category TEXT
);
CREATE TABLE IF NOT EXISTS purchases (         -- supplier invoice lines
    id INTEGER PRIMARY KEY,
    date TEXT NOT NULL,
    vendor_id INTEGER NOT NULL REFERENCES vendors(id),
    item_id INTEGER NOT NULL REFERENCES items(id),
    qty REAL NOT NULL,
    rate REAL NOT NULL,
    amount REAL NOT NULL,
    purchase_id TEXT, invoice_no TEXT
);
CREATE TABLE IF NOT EXISTS vendor_payments (
    id INTEGER PRIMARY KEY,
    vendor_id INTEGER NOT NULL REFERENCES vendors(id),
    date TEXT NOT NULL,
    amount REAL NOT NULL,
    txn_id TEXT, mode TEXT, reference TEXT, remarks TEXT
);
CREATE TABLE IF NOT EXISTS usage (             -- daily kitchen consumption
    id INTEGER PRIMARY KEY,
    date TEXT NOT NULL,
    item_id INTEGER NOT NULL REFERENCES items(id),
    qty REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_att_date ON attendance(date);
CREATE INDEX IF NOT EXISTS ix_pur_date ON purchases(date);
CREATE INDEX IF NOT EXISTS ix_pay_month ON payments(for_month);
"""


def connect(path=None):
    """Open a SQLite connection with Row factory and foreign keys enabled."""
    conn = sqlite3.connect(path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def ensure_auth_schema(conn):
    """Idempotently migrate existing databases to support student/manager auth."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(students)").fetchall()}
    if "password_hash" not in cols:
        conn.execute("ALTER TABLE students ADD COLUMN password_hash TEXT")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS managers (
            id INTEGER PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            display_name TEXT,
            password_hash TEXT NOT NULL
        )
    """)
    mgr_cols = {r["name"] for r in conn.execute("PRAGMA table_info(managers)").fetchall()}
    if "display_name" not in mgr_cols:
        conn.execute("ALTER TABLE managers ADD COLUMN display_name TEXT")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)
    has_mgr = conn.execute("SELECT 1 FROM managers LIMIT 1").fetchone()
    if not has_mgr:
        pw_hash = generate_password_hash(DEFAULT_MANAGER_PASS)
        conn.executemany(
            "INSERT INTO managers(username, display_name, password_hash) VALUES(?, ?, ?)",
            [(u, d, pw_hash) for u, d in DEFAULT_MANAGERS],
        )
    has_secret = conn.execute("SELECT value FROM settings WHERE key='secret_key'").fetchone()
    if not has_secret:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES('secret_key', ?)",
            (secrets.token_hex(32),),
        )
    conn.commit()


def get_secret_key(conn):
    """Return a persistent secret key from env or the settings table."""
    env_key = os.environ.get("MESS_SECRET_KEY")
    if env_key:
        return env_key
    ensure_auth_schema(conn)
    row = conn.execute("SELECT value FROM settings WHERE key='secret_key'").fetchone()
    return row["value"]


def init_db(path=None, reset=False):
    """Initialize (or reset) the SQLite database schema."""
    p = path or DB_PATH
    if reset and os.path.exists(p):
        os.remove(p)
    conn = connect(p)
    conn.executescript(SCHEMA)
    ensure_auth_schema(conn)
    return conn
