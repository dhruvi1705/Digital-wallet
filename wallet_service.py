import hashlib
import json
import uuid
from decimal import Decimal, InvalidOperation

from database import get_connection

MAX_PAISA = 10_000_000_000  # ₹100,000,000


class WalletError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


class ConflictError(WalletError):
    def __init__(self, message):
        super().__init__(message, 409)


class InsufficientFundsError(WalletError):
    def __init__(self):
        super().__init__("Insufficient wallet balance", 422)


def rupees_to_paise(value):
    if value is None:
        raise WalletError("Amount is required")
    if isinstance(value, bool):
        raise WalletError("Invalid amount")
    text = str(value).strip()
    if not text:
        raise WalletError("Amount is required")
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError):
        raise WalletError("Invalid numeric amount")
    if not amount.is_finite():
        raise WalletError("Invalid numeric amount")
    if amount.as_tuple().exponent < -2:
        raise WalletError("Amount cannot have more than two decimal places")
    if amount <= 0:
        raise WalletError("Amount must be greater than zero")
    paise = amount * 100
    if paise != paise.to_integral_exact():
        raise WalletError("Amount cannot have more than two decimal places")
    result = int(paise)
    if result > MAX_PAISA:
        raise WalletError("Amount exceeds the transaction limit")
    return result


def fingerprint(operation, requester_id, amount_paise, recipient_id=None, note=None):
    normalized = {
        "operation": operation,
        "requester_id": requester_id,
        "amount_paise": amount_paise,
        "recipient_id": recipient_id or "",
        "note": (note or "").strip(),
    }
    raw = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _check_idempotency(conn, requester_id, idempotency_key, operation, fp):
    existing = conn.execute(
        "SELECT * FROM idempotency_keys WHERE requester_id=? AND idempotency_key=?",
        (requester_id, idempotency_key),
    ).fetchone()
    if existing:
        if existing["operation"] != operation or existing["request_fingerprint"] != fp:
            raise ConflictError(
                "Idempotency key was already used with a different request"
            )
        tx = conn.execute(
            "SELECT * FROM transactions WHERE id=?", (existing["transaction_id"],)
        ).fetchone()
        return dict(tx)
    return None


def _insert_idempotency(conn, requester_id, idempotency_key, operation, fp, tx_id):
    try:
        conn.execute(
            "INSERT INTO idempotency_keys(requester_id,idempotency_key,operation,request_fingerprint,transaction_id) VALUES(?,?,?,?,?)",
            (requester_id, idempotency_key, operation, fp, tx_id),
        )
    except Exception:
        raise


def topup(db_path, user_id, amount, idempotency_key):
    if not idempotency_key:
        raise WalletError("Missing Idempotency-Key header", 400)
    paise = rupees_to_paise(amount)
    fp = fingerprint("topup", user_id, paise)
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        duplicate = _check_idempotency(conn, user_id, idempotency_key, "topup", fp)
        if duplicate:
            conn.commit()
            return {"duplicate": True, **duplicate}
        user = conn.execute(
            "SELECT id,name FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not user:
            raise WalletError("Invalid user ID", 404)
        tx_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO transactions(id,receiver_id,amount_paise,transaction_type,status,idempotency_key,request_fingerprint) VALUES(?,?,?,?,?,?,?)",
            (tx_id, user_id, paise, "topup", "success", idempotency_key, fp),
        )
        conn.execute(
            "UPDATE wallets SET balance_paise=balance_paise+?, updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
            (paise, user_id),
        )
        conn.execute(
            "INSERT INTO ledger_entries(transaction_id,account_id,entry_type,amount_paise) VALUES(?,?,?,?)",
            (tx_id, "external-bank", "debit", paise),
        )
        conn.execute(
            "INSERT INTO ledger_entries(transaction_id,account_id,entry_type,amount_paise) VALUES(?,?,?,?)",
            (tx_id, f"wallet-{user_id}", "credit", paise),
        )
        _insert_idempotency(conn, user_id, idempotency_key, "topup", fp, tx_id)
        conn.execute(
            "INSERT INTO audit_events(transaction_id,event_type,details) VALUES(?,?,?)",
            (
                tx_id,
                "topup_committed",
                json.dumps(
                    {
                        "receiver_id": user_id,
                        "amount_paise": paise,
                        "source": "simulated_bank",
                    }
                ),
            ),
        )
        conn.commit()
        tx = conn.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
        return {"duplicate": False, **dict(tx)}
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def transfer(
    db_path,
    sender_id,
    recipient_id,
    amount,
    idempotency_key,
    operation="transfer",
    note=None,
):
    if not idempotency_key:
        raise WalletError("Missing Idempotency-Key header", 400)
    if not sender_id:
        raise WalletError("Missing sender user ID", 400)
    if not recipient_id:
        raise WalletError("Missing recipient user ID", 400)
    if sender_id == recipient_id:
        raise WalletError("Sender and recipient must be different", 400)
    paise = rupees_to_paise(amount)
    fp = fingerprint(operation, sender_id, paise, recipient_id, note)
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        duplicate = _check_idempotency(conn, sender_id, idempotency_key, operation, fp)
        if duplicate:
            conn.commit()
            return {"duplicate": True, **duplicate}
        sender = conn.execute(
            "SELECT id,name FROM users WHERE id=?", (sender_id,)
        ).fetchone()
        if not sender:
            raise WalletError("Invalid sender user ID", 404)
        recipient = conn.execute(
            "SELECT id,name FROM users WHERE id=?", (recipient_id,)
        ).fetchone()
        if not recipient:
            raise WalletError("Invalid recipient ID", 404)
        cur = conn.execute(
            "UPDATE wallets SET balance_paise=balance_paise-?, updated_at=CURRENT_TIMESTAMP WHERE user_id=? AND balance_paise>=?",
            (paise, sender_id, paise),
        )
        if cur.rowcount != 1:
            raise InsufficientFundsError()
        conn.execute(
            "UPDATE wallets SET balance_paise=balance_paise+?, updated_at=CURRENT_TIMESTAMP WHERE user_id=?",
            (paise, recipient_id),
        )
        tx_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO transactions(id,sender_id,receiver_id,amount_paise,transaction_type,status,idempotency_key,request_fingerprint,note) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                tx_id,
                sender_id,
                recipient_id,
                paise,
                operation,
                "success",
                idempotency_key,
                fp,
                (note or "").strip() or None,
            ),
        )
        conn.execute(
            "INSERT INTO ledger_entries(transaction_id,account_id,entry_type,amount_paise) VALUES(?,?,?,?)",
            (tx_id, f"wallet-{sender_id}", "debit", paise),
        )
        conn.execute(
            "INSERT INTO ledger_entries(transaction_id,account_id,entry_type,amount_paise) VALUES(?,?,?,?)",
            (tx_id, f"wallet-{recipient_id}", "credit", paise),
        )
        _insert_idempotency(conn, sender_id, idempotency_key, operation, fp, tx_id)
        conn.execute("INSERT INTO audit_events(transaction_id,event_type,details) VALUES(?,?,?)",
                     (tx_id, f"{operation}_committed", json.dumps({"sender_id": sender_id, "recipient_id": recipient_id, "amount_paise": paise})))
        conn.commit()
        tx = conn.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
        return {"duplicate": False, **dict(tx)}
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()
