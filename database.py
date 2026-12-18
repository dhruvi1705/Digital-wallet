import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(BASE_DIR, "vault.db")

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    account_type TEXT NOT NULL CHECK(account_type IN ('personal','merchant')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS wallets (
    id TEXT PRIMARY KEY,
    user_id TEXT UNIQUE NOT NULL,
    balance_paise INTEGER NOT NULL DEFAULT 0 CHECK(balance_paise >= 0),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS ledger_accounts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    account_type TEXT NOT NULL CHECK(account_type IN ('wallet','external','system'))
);
CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    sender_id TEXT,
    receiver_id TEXT,
    amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
    transaction_type TEXT NOT NULL CHECK(transaction_type IN ('topup','transfer','payment')),
    status TEXT NOT NULL DEFAULT 'success',
    idempotency_key TEXT,
    request_fingerprint TEXT,
    note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(sender_id) REFERENCES users(id),
    FOREIGN KEY(receiver_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    entry_type TEXT NOT NULL CHECK(entry_type IN ('debit','credit')),
    amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(transaction_id) REFERENCES transactions(id),
    FOREIGN KEY(account_id) REFERENCES ledger_accounts(id)
);
CREATE TABLE IF NOT EXISTS idempotency_keys (
    requester_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    operation TEXT NOT NULL,
    request_fingerprint TEXT NOT NULL,
    transaction_id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(requester_id, idempotency_key),
    FOREIGN KEY(requester_id) REFERENCES users(id),
    FOREIGN KEY(transaction_id) REFERENCES transactions(id)
);
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    details TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(transaction_id) REFERENCES transactions(id)
);
CREATE INDEX IF NOT EXISTS idx_wallet_user ON wallets(user_id);
CREATE INDEX IF NOT EXISTS idx_tx_sender ON transactions(sender_id, created_at);
CREATE INDEX IF NOT EXISTS idx_tx_receiver ON transactions(receiver_id, created_at);
CREATE INDEX IF NOT EXISTS idx_ledger_tx ON ledger_entries(transaction_id);
CREATE INDEX IF NOT EXISTS idx_ledger_account ON ledger_entries(account_id);
CREATE INDEX IF NOT EXISTS idx_audit_tx ON audit_events(transaction_id);
"""


def get_connection(db_path=None):
    path = db_path or DEFAULT_DB
    conn = sqlite3.connect(path, timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = FULL")
    return conn


def init_database(db_path=None):
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT OR IGNORE INTO users(id,name,email,account_type) VALUES(?,?,?,?)",
            ("alice", "Alice", "alice@vault.demo", "personal"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO users(id,name,email,account_type) VALUES(?,?,?,?)",
            ("bob", "Bob", "bob@vault.demo", "personal"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO users(id,name,email,account_type) VALUES(?,?,?,?)",
            ("shop", "Shop", "shop@vault.demo", "merchant"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO wallets(id,user_id,balance_paise) VALUES(?,?,0)",
            ("wallet-alice", "alice"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO wallets(id,user_id,balance_paise) VALUES(?,?,0)",
            ("wallet-bob", "bob"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO wallets(id,user_id,balance_paise) VALUES(?,?,0)",
            ("wallet-shop", "shop"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO ledger_accounts(id,name,account_type) VALUES(?,?,?)",
            ("external-bank", "Simulated External Bank", "external"),
        )
        for uid in ("alice", "bob", "shop"):
            conn.execute(
                "INSERT OR IGNORE INTO ledger_accounts(id,name,account_type) VALUES(?,?,?)",
                (f"wallet-{uid}", f"{uid.title()} Wallet", "wallet"),
            )
    finally:
        conn.close()
