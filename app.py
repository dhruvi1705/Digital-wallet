import os
import sqlite3
import tempfile
import time
import uuid
import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from flask import Flask, jsonify, request, render_template, Response

from database import DEFAULT_DB, init_database, get_connection
from wallet_service import WalletError, ConflictError, topup, transfer, rupees_to_paise

app = Flask(__name__)
DB_PATH = os.environ.get("VAULT_DB", DEFAULT_DB)
init_database(DB_PATH)


def error_response(exc):
    return jsonify(
        {
            "error": exc.message if isinstance(exc, WalletError) else "Request failed",
            "status": exc.status if isinstance(exc, WalletError) else 400,
        }
    ), (exc.status if isinstance(exc, WalletError) else 400)


@app.before_request
def initialize():
    # database is initialized explicitly at module startup
    pass


@app.route("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
def health():
    try:
        conn = get_connection(DB_PATH)
        conn.execute("SELECT 1").fetchone()
        conn.close()
        return jsonify(
            {"status": "healthy", "database": "SQLite WAL", "service": "Vault"}
        )
    except Exception:
        return jsonify({"status": "unhealthy"}), 503


@app.get("/api/users")
def users():
    conn = get_connection(DB_PATH)
    rows = conn.execute(
        "SELECT id,name,email,account_type,created_at FROM users ORDER BY CASE id WHEN 'alice' THEN 1 WHEN 'bob' THEN 2 ELSE 3 END"
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.get("/api/wallet/<user_id>")
def wallet(user_id):
    conn = get_connection(DB_PATH)
    row = conn.execute(
        """SELECT w.id,w.user_id,w.balance_paise,w.updated_at,u.name,u.account_type
                           FROM wallets w JOIN users u ON u.id=w.user_id WHERE w.user_id=?""",
        (user_id,),
    ).fetchone()
    conn.close()
    if not row:
        return jsonify({"error": "Invalid user ID", "status": 404}), 404
    return jsonify(dict(row))


@app.post("/api/wallet/topup")
def api_topup():
    data = request.get_json(silent=True) or {}
    try:
        tx = topup(
            DB_PATH,
            data.get("user_id"),
            data.get("amount"),
            request.headers.get("Idempotency-Key"),
        )
        conn = get_connection(DB_PATH)
        wallet_row = conn.execute(
            "SELECT balance_paise FROM wallets WHERE user_id=?", (data.get("user_id"),)
        ).fetchone()
        conn.close()
        response = dict(tx)
        response["balance_paise"] = wallet_row["balance_paise"] if wallet_row else 0
        return jsonify(response), 200
    except WalletError as exc:
        return error_response(exc)


@app.post("/api/wallet/transfer")
def api_transfer():
    data = request.get_json(silent=True) or {}
    operation = data.get("operation", "transfer")
    if operation not in ("transfer", "payment"):
        return jsonify({"error": "Invalid operation", "status": 400}), 400
    try:
        tx = transfer(
            DB_PATH,
            data.get("sender_id"),
            data.get("recipient_id"),
            data.get("amount"),
            request.headers.get("Idempotency-Key"),
            operation,
            data.get("note"),
        )
        conn = get_connection(DB_PATH)
        sender_row = conn.execute(
            "SELECT balance_paise FROM wallets WHERE user_id=?",
            (data.get("sender_id"),),
        ).fetchone()
        conn.close()
        response = dict(tx)
        response["balance_paise"] = sender_row["balance_paise"] if sender_row else 0
        return jsonify(response), 200
    except WalletError as exc:
        return error_response(exc)


def transaction_list(user_id, limit=50, offset=0, kind="all", search=""):
    conn = get_connection(DB_PATH)
    where = [
        "(t.sender_id=? OR t.receiver_id=? OR t.receiver_id=? AND t.transaction_type='topup')"
    ]
    params = [user_id, user_id, user_id]
    if kind == "incoming":
        where = ["t.receiver_id=?", "t.transaction_type != 'topup'"]
        params = [user_id]
    elif kind == "outgoing":
        where = ["t.sender_id=?"]
        params = [user_id]
    elif kind == "topup":
        where = ["t.transaction_type='topup'", "t.receiver_id=?"]
        params = [user_id]
    if search:
        where.append(
            "(lower(COALESCE(u1.name,'')) LIKE ? OR lower(COALESCE(u2.name,'')) LIKE ? OR lower(t.id) LIKE ?)"
        )
        like = f"%{search.lower()}%"
        params.extend([like, like, like])
    sql = (
        """SELECT t.*, s.name sender_name, r.name receiver_name
             FROM transactions t
             LEFT JOIN users s ON s.id=t.sender_id
             LEFT JOIN users r ON r.id=t.receiver_id
             LEFT JOIN users u1 ON u1.id=t.sender_id
             LEFT JOIN users u2 ON u2.id=t.receiver_id
             WHERE """
        + " AND ".join(where)
        + " ORDER BY t.created_at DESC, t.id DESC LIMIT ? OFFSET ?"
    )
    params.extend([limit, offset])
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.get("/api/transactions/<user_id>")
def transactions(user_id):
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 200)
        offset = max(int(request.args.get("offset", 0)), 0)
    except ValueError:
        return jsonify({"error": "Invalid pagination parameter", "status": 400}), 400
    kind = request.args.get("filter", "all")
    if kind not in ("all", "incoming", "outgoing", "topup"):
        return jsonify({"error": "Invalid transaction filter", "status": 400}), 400
    return jsonify(
        transaction_list(user_id, limit, offset, kind, request.args.get("search", ""))
    )


@app.get("/api/transactions/<user_id>/summary")
def summary(user_id):
    conn = get_connection(DB_PATH)
    received = conn.execute(
        "SELECT COALESCE(SUM(amount_paise),0) FROM transactions WHERE receiver_id=?",
        (user_id,),
    ).fetchone()[0]
    sent = conn.execute(
        "SELECT COALESCE(SUM(amount_paise),0) FROM transactions WHERE sender_id=?",
        (user_id,),
    ).fetchone()[0]
    count = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE sender_id=? OR receiver_id=?",
        (user_id, user_id),
    ).fetchone()[0]
    # seven daily buckets
    activity = conn.execute(
        """SELECT substr(created_at,1,10) day, SUM(CASE WHEN receiver_id=? THEN amount_paise ELSE 0 END) income,
                               SUM(CASE WHEN sender_id=? THEN amount_paise ELSE 0 END) expenditure
                               FROM transactions WHERE sender_id=? OR receiver_id=?
                               GROUP BY substr(created_at,1,10) ORDER BY day DESC LIMIT 7""",
        (user_id, user_id, user_id, user_id),
    ).fetchall()
    history_rows = conn.execute(
        "SELECT id,receiver_id,sender_id,amount_paise,created_at FROM transactions WHERE sender_id=? OR receiver_id=? ORDER BY created_at ASC, id ASC",
        (user_id, user_id),
    ).fetchall()
    running = 0
    balance_history = []
    for tx in history_rows:
        if tx["receiver_id"] == user_id:
            running += tx["amount_paise"]
        if tx["sender_id"] == user_id:
            running -= tx["amount_paise"]
        balance_history.append(
            {"timestamp": tx["created_at"], "balance_paise": running}
        )
    conn.close()
    return jsonify(
        {
            "received_paise": received,
            "sent_paise": sent,
            "transaction_count": count,
            "activity": [dict(r) for r in reversed(activity)],
            "balance_history": balance_history,
        }
    )


@app.get("/api/reconciliation")
def reconciliation():
    conn = get_connection(DB_PATH)
    debits = conn.execute(
        "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE entry_type='debit'"
    ).fetchone()[0]
    credits = conn.execute(
        "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE entry_type='credit'"
    ).fetchone()[0]
    wallet_total = conn.execute(
        "SELECT COALESCE(SUM(balance_paise),0) FROM wallets"
    ).fetchone()[0]
    external_debit = conn.execute(
        "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE account_id='external-bank' AND entry_type='debit'"
    ).fetchone()[0]
    ledger_wallet_total = conn.execute(
        """SELECT COALESCE(SUM(CASE WHEN entry_type='credit' THEN amount_paise ELSE -amount_paise END),0)
                                          FROM ledger_entries WHERE account_id LIKE 'wallet-%'"""
    ).fetchone()[0]
    unbalanced = conn.execute(
        """SELECT COUNT(*) FROM (
        SELECT transaction_id FROM ledger_entries GROUP BY transaction_id
        HAVING SUM(CASE WHEN entry_type='debit' THEN amount_paise ELSE -amount_paise END)!=0)"""
    ).fetchone()[0]
    conn.close()
    ledger_balanced = debits == credits and unbalanced == 0
    balance_verified = wallet_total == ledger_wallet_total
    total_funds_match = wallet_total == external_debit
    status = (
        "verified"
        if ledger_balanced and balance_verified and total_funds_match
        else "attention"
    )
    return jsonify(
        {
            "status": status,
            "ledger_balanced": ledger_balanced,
            "balance_verified": balance_verified,
            "total_funds_match": total_funds_match,
            "total_debits": debits,
            "total_credits": credits,
            "wallet_total_paise": wallet_total,
            "external_funding_paise": external_debit,
            "unbalanced_transactions": unbalanced,
        }
    )


def reconciliation_for(db_path):
    conn = get_connection(db_path)
    debits = conn.execute(
        "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE entry_type='debit'"
    ).fetchone()[0]
    credits = conn.execute(
        "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE entry_type='credit'"
    ).fetchone()[0]
    wallet_total = conn.execute(
        "SELECT COALESCE(SUM(balance_paise),0) FROM wallets"
    ).fetchone()[0]
    external_funding = conn.execute(
        "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE account_id='external-bank' AND entry_type='debit'"
    ).fetchone()[0]
    ledger_wallet_total = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN entry_type='credit' THEN amount_paise ELSE -amount_paise END),0) FROM ledger_entries WHERE account_id LIKE 'wallet-%'"
    ).fetchone()[0]
    unbalanced = conn.execute(
        "SELECT COUNT(*) FROM (SELECT transaction_id FROM ledger_entries GROUP BY transaction_id HAVING SUM(CASE WHEN entry_type='debit' THEN amount_paise ELSE -amount_paise END)!=0)"
    ).fetchone()[0]
    negative = conn.execute(
        "SELECT COUNT(*) FROM wallets WHERE balance_paise < 0"
    ).fetchone()[0]
    duplicates = conn.execute(
        "SELECT COUNT(*) FROM (SELECT requester_id,idempotency_key,COUNT(DISTINCT transaction_id) c FROM idempotency_keys GROUP BY requester_id,idempotency_key HAVING c>1)"
    ).fetchone()[0]
    conn.close()
    return {
        "status": (
            "verified"
            if debits == credits
            and wallet_total == ledger_wallet_total
            and wallet_total == external_funding
            and unbalanced == 0
            and negative == 0
            else "attention"
        ),
        "wallet_total_paise": wallet_total,
        "external_funding_paise": external_funding,
        "total_debits": debits,
        "total_credits": credits,
        "ledger_difference": debits - credits,
        "negative_balance_violations": negative,
        "duplicate_transaction_violations": duplicates,
        "wallet_ledger_mismatches": 1 if wallet_total != ledger_wallet_total else 0,
        "ledger_balanced": debits == credits and unbalanced == 0,
        "balance_verified": wallet_total == ledger_wallet_total,
        "total_funds_match": wallet_total == external_funding,
        "unbalanced_transactions": unbalanced,
        "last_reconciliation_time": datetime.now(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
    }


@app.post("/api/reliability/run")
def reliability_run():
    data = request.get_json(silent=True) or {}
    scenario = data.get("scenario")
    valid = {
        "duplicate",
        "concurrent",
        "network_retry",
        "insufficient",
        "reconciliation",
    }
    if scenario not in valid:
        return jsonify({"error": "Invalid reliability scenario", "status": 400}), 400
    try:
        initial_paise = rupees_to_paise(data.get("initial_balance", "1000"))
        payment_paise = rupees_to_paise(data.get("payment_amount", "100"))
        count = min(max(int(data.get("requests", 20)), 1), 50)
    except (WalletError, ValueError, TypeError) as exc:
        return (
            jsonify(
                {
                    "error": (
                        exc.message
                        if isinstance(exc, WalletError)
                        else "Invalid reliability configuration"
                    ),
                    "status": 400,
                }
            ),
            400,
        )

    temp = tempfile.TemporaryDirectory(prefix="vault-reliability-")
    db_path = os.path.join(temp.name, "lab.db")
    init_database(db_path)
    successful = rejected = duplicates = 0
    started = time.perf_counter()
    try:
        topup(db_path, "alice", paise_to_rupees_text(initial_paise), str(uuid.uuid4()))
        if scenario == "duplicate":
            key = str(uuid.uuid4())
            first = transfer(
                db_path, "alice", "bob", str(payment_paise / 100), key, "transfer"
            )
            second = transfer(
                db_path, "alice", "bob", str(payment_paise / 100), key, "transfer"
            )
            successful = 1
            duplicates = 1 if second.get("duplicate") else 0
        elif scenario == "network_retry":
            key = str(uuid.uuid4())
            transfer(db_path, "alice", "bob", str(payment_paise / 100), key, "transfer")
            retry = transfer(
                db_path, "alice", "bob", str(payment_paise / 100), key, "transfer"
            )
            successful = 1
            duplicates = 1 if retry.get("duplicate") else 0
        elif scenario in ("concurrent", "insufficient"):
            barrier = __import__("threading").Barrier(count)

            def execute(index):
                barrier.wait()
                try:
                    key = str(uuid.uuid4())
                    return (
                        "success",
                        transfer(
                            db_path,
                            "alice",
                            "bob",
                            str(payment_paise / 100),
                            key,
                            "transfer",
                        ),
                    )
                except Exception as exc:
                    if getattr(exc, "status", 422) == 422:
                        return ("rejected", None)
                    return ("rejected", None)

            with ThreadPoolExecutor(max_workers=count) as pool:
                results = list(pool.map(execute, range(count)))
            successful = sum(1 for result, _ in results if result == "success")
            rejected = sum(1 for result, _ in results if result == "rejected")
        else:
            transfer(
                db_path,
                "alice",
                "bob",
                str(payment_paise / 100),
                str(uuid.uuid4()),
                "transfer",
            )
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        conn = get_connection(db_path)
        alice = conn.execute(
            "SELECT balance_paise FROM wallets WHERE user_id='alice'"
        ).fetchone()[0]
        bob = conn.execute(
            "SELECT balance_paise FROM wallets WHERE user_id='bob'"
        ).fetchone()[0]
        shop = conn.execute(
            "SELECT balance_paise FROM wallets WHERE user_id='shop'"
        ).fetchone()[0]
        transaction_count = conn.execute(
            "SELECT COUNT(*) FROM transactions"
        ).fetchone()[0]
        conn.close()
        reconciliation = reconciliation_for(db_path)
        external = reconciliation["external_funding_paise"]
        wallet_total = reconciliation["wallet_total_paise"]
        return jsonify(
            {
                "scenario": scenario,
                "successful_requests": successful,
                "rejected_requests": rejected,
                "duplicate_requests": duplicates,
                "execution_duration_ms": duration_ms,
                "initial_balance_paise": initial_paise,
                "payment_amount_paise": payment_paise,
                "simulated_request_count": count,
                "transaction_count": transaction_count,
                "final_balances": {"alice": alice, "bob": bob, "shop": shop},
                "wallet_total_paise": wallet_total,
                "external_funding_paise": external,
                "missing_funds_paise": abs(external - wallet_total),
                "reconciliation": reconciliation,
                "database_isolated": True,
            }
        )
    except Exception as exc:
        return (
            jsonify(
                {
                    "error": (
                        str(exc)
                        if isinstance(exc, WalletError)
                        else "Reliability simulation failed"
                    ),
                    "status": 500,
                }
            ),
            500,
        )
    finally:
        temp.cleanup()


@app.get("/api/transactions/<user_id>/<transaction_id>/audit")
def transaction_audit(user_id, transaction_id):
    conn = get_connection(DB_PATH)
    tx = conn.execute(
        "SELECT t.*, s.name sender_name, r.name receiver_name FROM transactions t LEFT JOIN users s ON s.id=t.sender_id LEFT JOIN users r ON r.id=t.receiver_id WHERE t.id=? AND (t.sender_id=? OR t.receiver_id=? OR t.receiver_id=? AND t.transaction_type='topup')",
        (transaction_id, user_id, user_id, user_id),
    ).fetchone()
    if not tx:
        conn.close()
        return jsonify({"error": "Transaction not found", "status": 404}), 404
    ledger = conn.execute(
        "SELECT id,transaction_id,account_id,entry_type,amount_paise,created_at FROM ledger_entries WHERE transaction_id=? ORDER BY id",
        (transaction_id,),
    ).fetchall()
    audit = conn.execute(
        "SELECT id,transaction_id,event_type,details,created_at FROM audit_events WHERE transaction_id=? ORDER BY id",
        (transaction_id,),
    ).fetchall()
    conn.close()
    return jsonify(
        {
            "transaction": dict(tx),
            "ledger_entries": [dict(r) for r in ledger],
            "audit_events": [dict(r) for r in audit],
        }
    )


@app.get("/api/transactions/<user_id>/export")
def export_transactions(user_id):
    rows = transaction_list(user_id, 200, 0, "all", "")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Transaction ID",
            "Type",
            "Status",
            "Sender",
            "Recipient",
            "Amount Paise",
            "Timestamp",
            "Idempotency Key",
        ]
    )
    for tx in rows:
        writer.writerow(
            [
                tx["id"],
                tx["transaction_type"],
                tx["status"],
                tx.get("sender_name") or "Simulated Bank",
                tx.get("receiver_name") or "",
                tx["amount_paise"],
                tx["created_at"],
                tx.get("idempotency_key") or "",
            ]
        )
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=vault-{user_id}-transactions.csv"
        },
    )


@app.get("/api/integrity")
def integrity_dashboard():
    return jsonify(reconciliation_for(DB_PATH))


@app.errorhandler(Exception)
def unexpected_error(exc):
    app.logger.exception("Unhandled API error")
    if request.path.startswith("/api/"):
        return (
            jsonify({"error": "An unexpected server error occurred", "status": 500}),
            500,
        )
    return "Server error", 500


def paise_to_rupees_text(paise):
    return f"{paise // 100}.{paise % 100:02d}"


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
