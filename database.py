"""SQLite layer: schema, connections, settings, audit, notifications, backup."""
import hashlib, hmac, json, os, secrets, sqlite3, tempfile
from contextlib import contextmanager
from pathlib import Path

import config

DATA_DIR = Path(os.environ.get("FRAUD_DATA_DIR", Path(__file__).parent / "data"))
MAIN_DB = "fraud_system.db"
DEMO_DB = "demo_presentation.db"   # separate file: demo mode never touches real data

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards(
  card_id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL,
  total_balance REAL NOT NULL CHECK(total_balance>=0),
  remaining_balance REAL NOT NULL CHECK(remaining_balance>=0),
  normal_min REAL NOT NULL, normal_max REAL NOT NULL, avg_amount REAL NOT NULL,
  normal_daily REAL NOT NULL, daily_limit REAL NOT NULL,
  known_merchants TEXT NOT NULL, registered_on TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('ACTIVE','TEMPORARILY BLOCKED')));
CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
  salt TEXT NOT NULL, password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','customer')),
  card_id TEXT REFERENCES cards(card_id));
CREATE TABLE IF NOT EXISTS transactions(
  txn_id TEXT PRIMARY KEY, card_id TEXT NOT NULL REFERENCES cards(card_id),
  amount REAL NOT NULL CHECK(amount>0), txn_type TEXT NOT NULL,
  location TEXT NOT NULL, merchant TEXT NOT NULL, product TEXT,
  txn_time TEXT NOT NULL, created_at TEXT NOT NULL,
  risk_score INTEGER, risk_level TEXT, rules_json TEXT,
  suspicious INTEGER NOT NULL DEFAULT 0, duplicate INTEGER NOT NULL DEFAULT 0,
  limit_violation INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL, status_reason TEXT,
  source TEXT NOT NULL DEFAULT 'SIMULATED', request_token TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS txn_status_history(
  id INTEGER PRIMARY KEY, txn_id TEXT NOT NULL REFERENCES transactions(txn_id),
  status TEXT NOT NULL, reason TEXT, username TEXT, changed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS card_status_history(
  id INTEGER PRIMARY KEY, card_id TEXT NOT NULL REFERENCES cards(card_id),
  status TEXT NOT NULL, reason TEXT NOT NULL, username TEXT, changed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS investigations(
  case_id TEXT PRIMARY KEY, txn_id TEXT UNIQUE NOT NULL REFERENCES transactions(txn_id),
  card_id TEXT NOT NULL REFERENCES cards(card_id), opened_at TEXT NOT NULL,
  risk_score INTEGER, rules_json TEXT, status TEXT NOT NULL,
  decision TEXT, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS investigation_answers(
  case_id TEXT NOT NULL REFERENCES investigations(case_id),
  question TEXT NOT NULL, answer TEXT NOT NULL, PRIMARY KEY(case_id, question));
CREATE TABLE IF NOT EXISTS case_evidence(
  id INTEGER PRIMARY KEY, case_id TEXT NOT NULL REFERENCES investigations(case_id),
  kind TEXT NOT NULL, content TEXT NOT NULL, file_name TEXT, file_data BLOB,
  username TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customer_reports(
  report_id INTEGER PRIMARY KEY, card_id TEXT NOT NULL REFERENCES cards(card_id),
  txn_id TEXT REFERENCES transactions(txn_id), kind TEXT NOT NULL,
  explanation TEXT NOT NULL, status TEXT NOT NULL, admin_note TEXT,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY, card_id TEXT REFERENCES cards(card_id),
  audience TEXT NOT NULL, type TEXT NOT NULL, priority TEXT NOT NULL,
  message TEXT NOT NULL, txn_id TEXT, case_id TEXT,
  is_read INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_logs(
  event_id INTEGER PRIMARY KEY, username TEXT NOT NULL, action TEXT NOT NULL,
  record_id TEXT, created_at TEXT NOT NULL, description TEXT);
CREATE TABLE IF NOT EXISTS card_numbers(
  card_id TEXT PRIMARY KEY REFERENCES cards(card_id),
  number_hash TEXT UNIQUE NOT NULL, last4 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
TABLES = ["users", "cards", "transactions", "txn_status_history", "card_status_history",
          "investigations", "investigation_answers", "case_evidence", "customer_reports",
          "notifications", "audit_logs", "settings"]


def connect(name=MAIN_DB):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATA_DIR / name, timeout=15, isolation_level=None,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def tx(conn):
    """All-or-nothing database transaction. BEGIN IMMEDIATE locks out other writers."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args)]


def one(conn, sql, args=()):
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def init(name=MAIN_DB, seed_data=True):
    """Safe to run on every start: creates only what is missing."""
    conn = connect(name)
    conn.executescript(SCHEMA)
    if seed_data:
        import seed
        seed.seed(conn)
        seed.link_test_numbers(conn)
    return conn


# ---------- passwords ----------
def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 100_000)
    return salt, digest.hex()


def check_login(conn, username, password):
    u = one(conn, "SELECT * FROM users WHERE username=?", (username.strip().lower(),))
    if u and hmac.compare_digest(hash_password(password, u["salt"])[1], u["password_hash"]):
        return {"username": u["username"], "role": u["role"], "card_id": u["card_id"]}
    return None


# ---------- settings, audit, notifications ----------
def settings(conn):
    s = dict(config.DEFAULT_SETTINGS)
    for r in conn.execute("SELECT key, value FROM settings"):
        s[r["key"]] = json.loads(r["value"])
    return s


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value)))


def audit(conn, user, action, record_id="", description=""):
    conn.execute("INSERT INTO audit_logs(username,action,record_id,created_at,description) VALUES(?,?,?,?,?)",
                 (user, action, record_id, config.fmt(config.now()), description))


def notify(conn, card_id, ntype, priority, message, txn_id=None, case_id=None,
           audiences=("ADMIN", "CUSTOMER")):
    for a in audiences:
        conn.execute("""INSERT INTO notifications(card_id,audience,type,priority,message,txn_id,case_id,created_at)
                        VALUES(?,?,?,?,?,?,?,?)""",
                     (card_id, a, ntype, priority, message, txn_id, case_id, config.fmt(config.now())))


# ---------- backup and restore ----------
def backup_bytes(conn):
    """Consistent copy of the live database."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    target = sqlite3.connect(path)
    conn.backup(target)
    target.close()
    data = Path(path).read_bytes()
    os.remove(path)
    return data


def make_backup(conn, user):
    folder = DATA_DIR / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = config.now().strftime("%Y%m%d_%H%M%S")
    path = folder / f"backup_{stamp}_{secrets.token_hex(2)}.db"
    with tx(conn):
        set_setting(conn, "last_backup", config.fmt(config.now()))
        audit(conn, user, "DATABASE BACKUP", path.name)
    path.write_bytes(backup_bytes(conn))
    return path


def restore(conn, data, user):
    """Validate an uploaded backup, save a safety copy, then copy it over the live database."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    Path(path).write_bytes(data)
    src = sqlite3.connect(path)
    try:
        if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("The file is damaged.")
        if src.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')").fetchone():
            raise ValueError("Backup contains unexpected database objects.")
        for t in TABLES:
            want = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
            have = [r[1] for r in src.execute(f"PRAGMA table_info({t})")]
            if want != have:
                raise ValueError(f"Not a backup of this system (table '{t}' differs).")
        if src.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Backup has broken record links.")
        make_backup(conn, user)
        src.backup(conn)
        audit(conn, user, "DATABASE RESTORE", "", "Database restored from uploaded backup")
    except sqlite3.DatabaseError:
        raise ValueError("The file is not a valid SQLite database.")
    finally:
        src.close()
        os.remove(path)
