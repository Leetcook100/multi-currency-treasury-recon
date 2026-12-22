import csv
import sqlite3
from pathlib import Path

DB_PATH = Path("tms_ledger.db")
BANK_CSV_PATH = Path("bank_statement.csv")


def create_mock_data() -> None:
    """Generate simulated TMS SQLite ledger and bank statement CSV with 4 break scenarios."""
    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE tms_cash_movements (
            txn_id TEXT PRIMARY KEY,
            reference TEXT NOT NULL,
            account_type TEXT NOT NULL,   -- HOUSE or CLIENT_SEG (SFC CMR)
            account_no TEXT NOT NULL,
            currency TEXT NOT NULL,
            amount REAL NOT NULL,
            value_date TEXT NOT NULL,
            rail TEXT NOT NULL,           -- CHATS / SWIFT
            created_at TEXT NOT NULL
        )
        """
    )

    tms_rows = [
        ("TXN001", "CHATS-HKD-1001", "CLIENT_SEG", "HK-SEG-8899001", "HKD", 500000.00, "2026-12-18", "CHATS", "2026-12-18 10:15:00"),
        ("TXN002", "SWIFT-USD-2001", "HOUSE",      "US-HSE-7766002", "USD", -120000.00, "2026-12-18", "SWIFT", "2026-12-18 11:30:00"),
        # Break 1: Duplicate TMS posting (same reference appears twice)
        ("TXN003",     "SWIFT-USD-2002", "CLIENT_SEG", "US-SEG-8899003", "USD", 85000.00, "2026-12-18", "SWIFT", "2026-12-18 14:05:00"),
        ("TXN003_DUP", "SWIFT-USD-2002", "CLIENT_SEG", "US-SEG-8899003", "USD", 85000.00, "2026-12-18", "SWIFT", "2026-12-18 14:05:02"),
        # Break 2: Bank deducted EUR 35 SWIFT fee causing amount variance
        ("TXN004", "SWIFT-EUR-3001", "HOUSE",      "EU-HSE-5544001", "EUR", -45000.00, "2026-12-18", "SWIFT", "2026-12-18 15:20:00"),
        # Break 3: Submitted at 17:45 (past HKD CHATS cutoff), not yet reflected on bank statement
        ("TXN005", "CHATS-HKD-1002", "CLIENT_SEG", "HK-SEG-8899001", "HKD", 1250000.00, "2026-12-18", "CHATS", "2026-12-18 17:45:00"),
    ]
    cur.executemany("INSERT INTO tms_cash_movements VALUES (?,?,?,?,?,?,?,?,?)", tms_rows)
    conn.commit()
    conn.close()

    bank_rows = [
        ["reference", "account_no", "currency", "bank_amount", "value_date", "rail", "bank_narrative"],
        ["CHATS-HKD-1001", "HK-SEG-8899001", "HKD", 500000.00, "2026-12-18", "CHATS", "CLIENT DEPOSIT MATCHED"],
        ["SWIFT-USD-2001", "US-HSE-7766002", "USD", -120000.00, "2026-12-18", "SWIFT", "OUTGOING SETTLEMENT"],
        ["SWIFT-USD-2002", "US-SEG-8899003", "USD", 85000.00, "2026-12-18", "SWIFT", "INCOMING CLIENT WIRE"],
        ["SWIFT-EUR-3001", "EU-HSE-5544001", "EUR", -45035.00, "2026-12-18", "SWIFT", "OUTGOING WIRE INCL EUR 35 FEE"],
        # Break 4: Unidentified USD 250k client receipt on bank statement (high-priority SFC CMR risk)
        ["SWIFT-USD-9999", "US-SEG-8899003", "USD", 250000.00, "2026-12-18", "SWIFT", "UNIDENTIFIED CLIENT RECEIPT"],
    ]
    with BANK_CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(bank_rows)

    print(f"Mock data ready: {DB_PATH} & {BANK_CSV_PATH}")


if __name__ == "__main__":
    create_mock_data()