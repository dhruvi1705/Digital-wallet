import os
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

TEST_DIR = tempfile.TemporaryDirectory()
TEST_DB = os.path.join(TEST_DIR.name, "test-vault.db")
os.environ["VAULT_DB"] = TEST_DB

from database import init_database, get_connection
from wallet_service import (
    topup,
    transfer,
    WalletError,
    InsufficientFundsError,
    rupees_to_paise,
)
from app import app


class VaultWalletTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_database(TEST_DB)

    def setUp(self):
        conn = get_connection(TEST_DB)
        conn.execute("DELETE FROM audit_events")
        conn.execute("DELETE FROM ledger_entries")
        conn.execute("DELETE FROM idempotency_keys")
        conn.execute("DELETE FROM transactions")
        conn.execute("UPDATE wallets SET balance_paise=0, updated_at=CURRENT_TIMESTAMP")
        conn.commit()
        conn.close()

    def key(self):
        return str(uuid.uuid4())

    def balance(self, user):
        conn = get_connection(TEST_DB)
        value = conn.execute(
            "SELECT balance_paise FROM wallets WHERE user_id=?", (user,)
        ).fetchone()[0]
        conn.close()
        return value

    def reconcile(self):
        conn = get_connection(TEST_DB)
        debits = conn.execute(
            "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE entry_type='debit'"
        ).fetchone()[0]
        credits = conn.execute(
            "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE entry_type='credit'"
        ).fetchone()[0]
        wallet = conn.execute(
            "SELECT COALESCE(SUM(balance_paise),0) FROM wallets"
        ).fetchone()[0]
        external = conn.execute(
            "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE account_id='external-bank'"
        ).fetchone()[0]
        conn.close()
        return debits, credits, wallet, external

    def test_01_successful_topup(self):
        topup(TEST_DB, "alice", "125.50", self.key())
        self.assertEqual(self.balance("alice"), 12550)

    def test_02_successful_user_transfer(self):
        topup(TEST_DB, "alice", "500", self.key())
        transfer(TEST_DB, "alice", "bob", "125.25", self.key())
        self.assertEqual(self.balance("alice"), 37475)
        self.assertEqual(self.balance("bob"), 12525)

    def test_03_merchant_payment(self):
        topup(TEST_DB, "alice", "300", self.key())
        transfer(TEST_DB, "alice", "shop", "75", self.key(), "payment")
        self.assertEqual(self.balance("alice"), 22500)
        self.assertEqual(self.balance("shop"), 7500)

    def test_04_duplicate_topup(self):
        key = self.key()
        first = topup(TEST_DB, "alice", "200", key)
        second = topup(TEST_DB, "alice", "200", key)
        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.balance("alice"), 20000)

    def test_05_duplicate_payment(self):
        topup(TEST_DB, "alice", "500", self.key())
        key = self.key()
        first = transfer(TEST_DB, "alice", "bob", "100", key, "payment")
        second = transfer(TEST_DB, "alice", "bob", "100", key, "payment")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.balance("alice"), 40000)

    def test_06_idempotency_different_payload_conflict(self):
        topup(TEST_DB, "alice", "100", "fixed-key")
        with self.assertRaises(WalletError) as ctx:
            topup(TEST_DB, "alice", "101", "fixed-key")
        self.assertEqual(ctx.exception.status, 409)

    def test_07_concurrent_duplicate_payment(self):
        topup(TEST_DB, "alice", "500", self.key())
        key = self.key()
        barrier = threading.Barrier(8)

        def run(_):
            barrier.wait()
            return transfer(TEST_DB, "alice", "bob", "100", key, "transfer")

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(run, range(8)))
        unique = {r["id"] for r in results}
        self.assertEqual(len(unique), 1)
        self.assertEqual(self.balance("alice"), 40000)

    def test_08_concurrent_sufficient_funds(self):
        topup(TEST_DB, "alice", "1000", self.key())
        barrier = threading.Barrier(20)

        def run(_):
            barrier.wait()
            try:
                transfer(TEST_DB, "alice", "bob", "100", self.key(), "transfer")
                return "success"
            except InsufficientFundsError:
                return "insufficient"

        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(run, range(20)))
        self.assertEqual(results.count("success"), 10)
        self.assertEqual(results.count("insufficient"), 10)
        self.assertEqual(self.balance("alice"), 0)
        self.assertEqual(self.balance("bob"), 100000)

    def test_09_concurrent_insufficient_funds(self):
        topup(TEST_DB, "alice", "50", self.key())
        barrier = threading.Barrier(6)

        def run(_):
            barrier.wait()
            try:
                transfer(TEST_DB, "alice", "bob", "20", self.key())
                return "success"
            except InsufficientFundsError:
                return "insufficient"

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(run, range(6)))
        self.assertEqual(results.count("success"), 2)
        self.assertEqual(results.count("insufficient"), 4)
        self.assertGreaterEqual(self.balance("alice"), 0)

    def test_10_insufficient_balance_rejection(self):
        with self.assertRaises(InsufficientFundsError):
            transfer(TEST_DB, "alice", "bob", "1", self.key())

    def test_11_negative_amount_rejection(self):
        with self.assertRaises(WalletError):
            rupees_to_paise("-1")

    def test_12_zero_amount_rejection(self):
        with self.assertRaises(WalletError):
            rupees_to_paise("0")

    def test_13_invalid_amount_rejection(self):
        with self.assertRaises(WalletError):
            rupees_to_paise("abc")

    def test_14_decimal_precision_rejection(self):
        with self.assertRaises(WalletError):
            rupees_to_paise("1.001")

    def test_15_self_transfer_rejection(self):
        topup(TEST_DB, "alice", "100", self.key())
        with self.assertRaises(WalletError):
            transfer(TEST_DB, "alice", "alice", "10", self.key())

    def test_16_invalid_recipient_rejection(self):
        topup(TEST_DB, "alice", "100", self.key())
        with self.assertRaises(WalletError):
            transfer(TEST_DB, "alice", "missing", "10", self.key())

    def test_17_atomic_rollback_on_transaction_failure(self):
        topup(TEST_DB, "alice", "100", self.key())
        conn = get_connection(TEST_DB)
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS fail_credit BEFORE INSERT ON ledger_entries WHEN NEW.entry_type='credit' BEGIN SELECT RAISE(ABORT, 'forced failure'); END"
        )
        conn.commit()
        conn.close()
        try:
            with self.assertRaises(Exception):
                transfer(TEST_DB, "alice", "bob", "25", self.key())
        finally:
            conn = get_connection(TEST_DB)
            conn.execute("DROP TRIGGER IF EXISTS fail_credit")
            conn.commit()
            conn.close()
        self.assertEqual(self.balance("alice"), 10000)
        self.assertEqual(self.balance("bob"), 0)

    def test_18_ledger_reconciliation(self):
        topup(TEST_DB, "alice", "100", self.key())
        transfer(TEST_DB, "alice", "bob", "40", self.key())
        debits, credits, wallet, external = self.reconcile()
        self.assertEqual(debits, credits)
        self.assertEqual(wallet, external)

    def test_19_conservation_of_total_funds(self):
        topup(TEST_DB, "alice", "100", self.key())
        topup(TEST_DB, "bob", "50", self.key())
        transfer(TEST_DB, "alice", "shop", "30", self.key(), "payment")
        _, _, wallet, external = self.reconcile()
        self.assertEqual(wallet, external)

    def test_20_transaction_history_correctness(self):
        topup(TEST_DB, "alice", "100", self.key())
        transfer(TEST_DB, "alice", "bob", "25", self.key())
        conn = get_connection(TEST_DB)
        alice_count = conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE sender_id='alice' OR receiver_id='alice'"
        ).fetchone()[0]
        bob_count = conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE sender_id='bob' OR receiver_id='bob'"
        ).fetchone()[0]
        conn.close()
        self.assertEqual(alice_count, 2)
        self.assertEqual(bob_count, 1)

    def test_21_duplicate_audit_event_is_recorded(self):
        topup(TEST_DB, "alice", "100", self.key())
        tx = transfer(TEST_DB, "alice", "bob", "25", self.key())
        conn = get_connection(TEST_DB)
        event = conn.execute(
            "SELECT event_type FROM audit_events WHERE transaction_id=?", (tx["id"],)
        ).fetchone()
        conn.close()
        self.assertEqual(event["event_type"], "transfer_committed")

    def test_22_reliability_lab_uses_isolated_database(self):
        client = app.test_client()
        before_alice = self.balance("alice")
        response = client.post(
            "/api/reliability/run",
            json={
                "scenario": "duplicate",
                "initial_balance": "1000",
                "payment_amount": "100",
                "requests": 4,
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["database_isolated"])
        self.assertEqual(payload["successful_requests"], 1)
        self.assertEqual(payload["duplicate_requests"], 1)
        self.assertEqual(payload["final_balances"]["alice"], 90000)
        self.assertEqual(payload["final_balances"]["bob"], 10000)
        self.assertEqual(self.balance("alice"), before_alice)

    def test_23_financial_integrity_api(self):
        topup(TEST_DB, "alice", "100", self.key())
        transfer(TEST_DB, "alice", "bob", "25", self.key())
        client = app.test_client()
        response = client.get("/api/integrity")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertIn("wallet_total_paise", payload)
        self.assertEqual(payload["negative_balance_violations"], 0)
        self.assertEqual(payload["duplicate_transaction_violations"], 0)


if __name__ == "__main__":
    unittest.main()
