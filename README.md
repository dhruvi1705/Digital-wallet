# Vault — Digital Wallet

Vault is a production-inspired digital wallet prototype for personal users and merchants. It supports simulated bank top-ups, transfers, merchant payments, transaction history, receipts, and auditable double-entry financial records. The interface is named **Vault — Your money, in control.**

## Problem statement

Mobile networks commonly deliver the same payment intent more than once. Vault preserves financial correctness by storing integer paise balances, database-level idempotency records, atomic SQLite transactions, conditional balance updates, and append-only double-entry ledger entries.

## Key features

- Simulated bank top-ups clearly marked as demo funding
- Alice, Bob, and Shop demonstration accounts with zero starting balances
- Wallet transfers and merchant payments
- Complete transaction history with search and filters
- Duplicate-safe API requests using `Idempotency-Key`
- Atomic debits, credits, transactions, and ledger entries
- Negative-balance prevention and insufficient-funds rejection
- Ledger reconciliation and conservation checks
- Premium responsive desktop/mobile interface
- Isolated Reliability Lab scenarios for duplicates, concurrency, retries and overdraft protection
- Financial Integrity Dashboard with actual wallet, external-funding and ledger checks
- Transaction audit details with corresponding ledger entries and recorded audit events
- CSV transaction export and actual balance-history analytics

## Technology stack

- Python Flask REST API
- SQLite with WAL mode, foreign keys, CHECK constraints, indexes, and `BEGIN IMMEDIATE`
- HTML5, CSS3, and vanilla JavaScript
- Lucide icons
- Native canvas transaction chart
- Python `unittest` and `ThreadPoolExecutor`

## Architecture

```mermaid
flowchart LR
    Browser[Responsive Web UI] --> API[Flask REST API]
    API --> Service[Wallet Service]
    Service --> DB[(SQLite WAL Database)]
    DB --> Users[Users & Wallets]
    DB --> Tx[Transactions & Idempotency]
    DB --> Ledger[Double-Entry Ledger]
```

## Project structure

```text
app.py
database.py
wallet_service.py
requirements.txt
README.md
.gitignore
templates/index.html
static/css/style.css
static/js/app.js
tests/__init__.py
tests/test_wallet.py
```

## Database schema

- `users`: unique demo or merchant identity
- `wallets`: one wallet per user, integer `balance_paise` and a non-negative CHECK constraint
- `ledger_accounts`: wallet accounts plus dedicated `external-bank` funding account
- `transactions`: immutable successful financial events and idempotency metadata
- `ledger_entries`: append-only debit or credit entries linked to a transaction
- `idempotency_keys`: unique `(requester_id, idempotency_key)` key with operation, fingerprint, and transaction reference
- `audit_events`: append-only application audit records linked to successful transactions

Entity relationships:

```mermaid
erDiagram
    USERS ||--|| WALLETS : owns
    USERS ||--o{ TRANSACTIONS : sends_or_receives
    TRANSACTIONS ||--o{ LEDGER_ENTRIES : contains
    LEDGER_ACCOUNTS ||--o{ LEDGER_ENTRIES : posts_to
    USERS ||--o{ IDEMPOTENCY_KEYS : owns
    TRANSACTIONS ||--o| IDEMPOTENCY_KEYS : protects
```

## Installation

```powershell
cd "c:\Users\riyap\Downloads\Digital wallet"
python -m pip install -r requirements.txt
```

## Run the application

```powershell
python app.py
```

Open `http://127.0.0.1:5000`.

To use a temporary database, set `VAULT_DB` before starting the process.

## API endpoints

| Method | Endpoint                                    | Purpose                                                    |
| ------ | ------------------------------------------- | ---------------------------------------------------------- |
| GET    | `/api/health`                               | Service and database health                                |
| GET    | `/api/users`                                | Demo account list                                          |
| GET    | `/api/wallet/{user_id}`                     | Wallet balance and account metadata                        |
| POST   | `/api/wallet/topup`                         | Simulated bank top-up                                      |
| POST   | `/api/wallet/transfer`                      | Transfer or merchant payment                               |
| GET    | `/api/transactions/{user_id}`               | History with `filter`, `search`, `limit`, and `offset`     |
| GET    | `/api/transactions/{user_id}/summary`       | Received, sent, count, activity and balance-history totals |
| GET    | `/api/reconciliation`                       | Legacy reconciliation report                               |
| GET    | `/api/integrity`                            | Complete financial integrity dashboard metrics             |
| POST   | `/api/reliability/run`                      | Run an isolated Reliability Lab scenario                   |
| GET    | `/api/transactions/{user_id}/{tx_id}/audit` | Transaction, ledger entries and recorded audit events      |
| GET    | `/api/transactions/{user_id}/export`        | Download transaction history as CSV                        |

Every top-up and transfer/payment request should include `Idempotency-Key: <UUID>`.

### Top-up example

```http
POST /api/wallet/topup
Idempotency-Key: 5e62ed68-183f-4f0e-94b6-f1fdcfe8bda1
Content-Type: application/json

{"user_id":"alice","amount":"500.00"}
```

Successful response:

```json
{
  "id": "...",
  "receiver_id": "alice",
  "amount_paise": 50000,
  "transaction_type": "topup",
  "status": "success",
  "balance_paise": 50000,
  "duplicate": false
}
```

### Transfer example

```http
POST /api/wallet/transfer
Idempotency-Key: b4d7e0bb-98e1-49a5-a4dd-5d57e1a3e1a8
Content-Type: application/json

{"sender_id":"alice","recipient_id":"bob","amount":"125.25","operation":"transfer","note":"Lunch"}
```

## Idempotency and retries

Each request receives a stable UUID key. The key is scoped to the requesting user in a primary key, and a canonical SHA-256 fingerprint covers operation, requester, recipient, amount in paise, and note. Retries with the same key and fingerprint return the original successful transaction. Reuse of a key with changed normalized fields returns HTTP 409. Concurrent retries are serialized through `BEGIN IMMEDIATE` and the database unique constraint. An uncertain automatic retry must preserve the original key rather than generate a replacement.

## Atomic transaction control

Every financial operation opens one WAL-backed connection, executes `BEGIN IMMEDIATE`, and performs validation and all balance/ledger writes before commit. SQLite serializes writers, and each request has a separate connection. Debit updates use a conditional balance update with `balance_paise >= amount_paise`; a zero row-count rejects insufficient funds. All branches roll back on failure. Balance checks, no-negative constraints, transfers, transaction creation, idempotency records, and ledger entries therefore commit as one unit.

## Double-entry ledger and reconciliation

Bank top-ups create an external-bank debit and a user-wallet credit. Transfers and payments create a sender-wallet debit and receiver-wallet credit. Ledger entries reference their transaction and use append-only application APIs. Reconciliation verifies that total debits equal credits, every transaction balances to zero, wallet balances equal wallet ledger net positions, and wallet funds equal net external funding.

## Automated testing

```powershell
python -m unittest discover -s tests -v
```

Tests use a temporary database and cover successful top-ups, transfers and merchant payments, duplicate requests, payload conflicts, concurrent duplicates, sufficient and insufficient concurrent balances, validation failures, self-transfers, invalid recipients, rollback, ledger reconciliation, conservation, and history correctness.

**Actual test result:** 23 tests executed successfully on 2026-12-18; 23 passed, 0 failed.

The suite includes isolated Reliability Lab and financial integrity API coverage. The browser duplicate-payment simulation uses a temporary database and reports one successful original payment, one duplicate retry, zero missing funds, and verified reconciliation.

## Six-point production scalability design

- **Scalable application architecture:** Deploy stateless Vault API services behind a load balancer and API gateway, with horizontal pod or container scaling and per-user/per-IP rate limiting. Use health checks, circuit breakers, and regional traffic management. SQLite is appropriate for this working prototype, but 10 million users and 2,000 payments per second are not achieved or benchmarked by the current prototype; PostgreSQL plus production infrastructure would be required.
- **Database and concurrency:** Use PostgreSQL with row-level locking, short indexed transactions, `BEGIN`/serializable isolation appropriate to each operation, deterministic account lock ordering, conditional balance updates, deadlock retries, prepared statements, and connection pooling. Partition hot wallet and ledger tables only after measured need and distribute capacity with carefully planned user or wallet sharding.
- **Idempotency and reliability:** Persist idempotency records and fingerprint hashes behind database unique constraints, retain successful and failed outcomes, and scope keys to authenticated principals. Safe retries return the original result; uncertain delivery uses the original key. A transactional outbox should publish settlement and notification events only after ledger commit, followed by retries and dead-letter handling.
- **Financial ledger and reconciliation:** Keep ledger records immutable and append-only, with cryptographically controlled audit trails and database constraints for transaction balance. Run continuous and end-of-day reconciliation, automated bank settlement verification, signed reconciliation reports, exception queues, and independent control-account monitoring.
- **Performance and data scaling:** Add indexes on principal, receiver, sender, created-time, ledger transaction, and account fields; use read replicas for dashboards and history; partition append-only ledgers by time or account; stream notifications asynchronously; cache public account metadata; and use load tests, synthetic peak traffic, latency SLOs, and capacity benchmarks before production. Carefully planned sharding could isolate the largest wallet or ledger partitions.
- **Security and operational reliability:** Add OAuth/OIDC authentication, role and scope authorization, field-level encryption, secrets management, MFA, fraud scoring, velocity limits, monitoring, structured audit logs, alerting, immutable backups, point-in-time recovery, disaster-recovery drills, and regulated bank integration with signed webhooks and settlement controls.

## Design decisions and trade-offs

- Integer paise avoids floating-point money errors.
- `Decimal` parsing rejects invalid formats and amounts beyond two decimal places.
- SQLite WAL is simple and reliable for a local assessment but serializes writes and has limited horizontal scale.
- Financial values are represented consistently in API responses in paise, with rupee formatting at the UI boundary.
- The UI avoids external chart dependencies and uses a native canvas chart.

## Known limitations

- Bank top-ups are fully simulated and do not move real money.
- Account switching is only for demonstration and does not implement authentication or authorization.
- Production authentication, encryption-at-rest, fraud controls, settlement systems, and real bank integration are not implemented.
- SQLite is not proposed as the production database for 10 million users or 2,000 peak payments/second.
- Production throughput has not been verified without benchmark evidence.

## Future improvements

- Add authenticated users, roles, authorization, MFA, and merchant onboarding
- Move to PostgreSQL with HA and partitioned ledgers
- Add PCI-safe payment initiation and real settlement adapters
- Implement signed audit trails, fraud detection, and alerting
- Build scheduled reconciliation and downloadable financial statements
- Add outbox-driven notifications and observability dashboards
