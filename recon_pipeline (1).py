import json
import os
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

DB_PATH = Path("tms_ledger.db")
BANK_CSV_PATH = Path("bank_statement.csv")
AUDIT_LOG_PATH = Path("audit_trail.jsonl")
TOLERANCE = 0.01  # Floating-point tolerance threshold (1 cent)


def get_readonly_tms_connection(db_path: Path) -> sqlite3.Connection:
    """Governance Control: Enforce read-only URI mode so scripts cannot alter TMS ledger state."""
    return sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)


def detect_tms_duplicates(conn: sqlite3.Connection) -> pd.DataFrame:
    """Detect duplicate references in TMS via read-only SQL prior to reconciliation."""
    query = """
    SELECT
        reference,
        COUNT(*) AS dup_count,
        ROUND(SUM(amount), 2) AS total_amount
    FROM tms_cash_movements
    GROUP BY reference
    HAVING COUNT(*) > 1
    ORDER BY dup_count DESC, reference;
    """
    return pd.read_sql_query(query, conn)


def run_reconciliation(tms_df: pd.DataFrame, bank_df: pd.DataFrame) -> pd.DataFrame:
    """
    Aggregate TMS movements before outer-joining with bank statements to prevent
    one-to-many Cartesian product inflation while preserving one-sided breaks.
    """
    tms_agg = (
        tms_df.groupby(["reference", "account_type", "account_no", "currency", "rail"], as_index=False)
        .agg(tms_amount=("amount", "sum"), tms_count=("txn_id", "count"))
    )

    merged = pd.merge(
        tms_agg,
        bank_df,
        on=["reference", "currency"],
        how="outer",
        indicator=True,
        suffixes=("_tms", "_bank"),
    )

    merged["tms_amount"] = merged["tms_amount"].fillna(0.0)
    merged["bank_amount"] = merged["bank_amount"].fillna(0.0)
    merged["diff"] = (merged["tms_amount"] - merged["bank_amount"]).round(2)

    # Flag one-sided breaks, amount variances beyond tolerance, and duplicate postings
    breaks = merged[
        (merged["_merge"] != "both")
        | (merged["diff"].abs() > TOLERANCE)
        | (merged["tms_count"].fillna(0) > 1)
    ]
    return breaks


def mask_sensitive_fields(row: dict) -> dict:
    """Data-Handling Control: Mask account numbers (keep last 4 digits) before LLM inference."""
    acct_tms = row.get("account_no_tms")
    acct_bank = row.get("account_no_bank")
    raw_acct = str(acct_tms if pd.notna(acct_tms) else (acct_bank if pd.notna(acct_bank) else "UNKNOWN"))
    masked_acct = f"***{raw_acct[-4:]}" if len(raw_acct) >= 4 else "***"

    acct_type = row.get("account_type")
    return {
        "reference": row.get("reference"),
        "account_type": acct_type if pd.notna(acct_type) else "CHECK_ACCOUNT_MAPPING",
        "masked_account": masked_acct,
        "currency": row.get("currency"),
        "tms_amount": row.get("tms_amount"),
        "bank_amount": row.get("bank_amount"),
        "diff": row.get("diff"),
        "tms_count": int(row.get("tms_count")) if pd.notna(row.get("tms_count")) else 0,
        "merge_status": row.get("_merge"),
        "bank_narrative": row.get("bank_narrative") if pd.notna(row.get("bank_narrative")) else "",
    }


def classify_break_with_ai(masked_break: dict) -> dict:
    """
    AI assists with break classification and drafting recommended actions.
    Falls back to deterministic rules if GEMINI_API_KEY is unset or API fails.
    Governance: Never approves/releases payments; all outputs stay PENDING_MAKER_CHECKER_REVIEW.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        prompt = (
            "You are a Hong Kong brokerage Treasury Analyst assistant. "
            "Classify this reconciliation break into one of: "
            "[DUPLICATE_ENTRY, BANK_FEE_MISMATCH, CUTOFF_TIMING, UNIDENTIFIED_CLIENT_FUNDS_CMR, OTHER], "
            "assign priority [HIGH, MEDIUM, LOW], and write a 1-sentence recommended human action. "
            "Return strict JSON with keys: category, priority, suggested_action.\n"
            f"Break payload (masked): {json.dumps(masked_break)}"
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent?key={api_key}"
        req = urllib.request.Request(
            url,
            data=json.dumps({
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                ai_out = json.loads(body["candidates"][0]["content"]["parts"][0]["text"])
                ai_out["source"] = "LLM_ASSISTED"
                ai_out["governance_status"] = "PENDING_MAKER_CHECKER_REVIEW"
                return ai_out
        except Exception as exc:
            print(f"[WARN] LLM call failed ({exc}), falling back to deterministic triage.")

    # Deterministic rule fallback
    if masked_break["tms_count"] > 1:
        cat, prio, act = "DUPLICATE_ENTRY", "HIGH", "Escalate duplicate TMS ingestion to Tech/Ops; do not manually adjust ledger."
    elif masked_break["merge_status"] == "right_only":
        cat, prio, act = "UNIDENTIFIED_CLIENT_FUNDS_CMR", "HIGH", "Verify client source immediately for SFC CMR segregation compliance."
    elif masked_break["merge_status"] == "left_only":
        cat, prio, act = "CUTOFF_TIMING", "MEDIUM", "Confirm CHATS/SWIFT cutoff timestamp with bank; monitor T+1 settlement."
    else:
        cat, prio, act = "BANK_FEE_MISMATCH", "LOW", "Verify SWIFT correspondent fee deduction and book fee entry under maker-checker."

    return {
        "category": cat,
        "priority": prio,
        "suggested_action": act,
        "source": "RULE_FALLBACK",
        "governance_status": "PENDING_MAKER_CHECKER_REVIEW",
    }


def write_audit_log(entry: dict) -> None:
    """Append-only JSONL audit trail for EUC governance and handover traceability."""
    with AUDIT_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def main() -> None:
    conn = get_readonly_tms_connection(DB_PATH)
    try:
        dups = detect_tms_duplicates(conn)
        tms_df = pd.read_sql_query("SELECT * FROM tms_cash_movements", conn)
    finally:
        conn.close()

    bank_df = pd.read_csv(BANK_CSV_PATH)
    breaks_df = run_reconciliation(tms_df, bank_df)

    print(f"\n=== 1. TMS Duplicate Check (Read-Only SQL) ===\n{dups.to_string(index=False)}")
    print(f"\n=== 2. Reconciliation Breaks Found: {len(breaks_df)} ===")

    run_ts = datetime.now(timezone.utc).isoformat()
    for record in breaks_df.to_dict(orient="records"):
        masked = mask_sensitive_fields(record)
        triage = classify_break_with_ai(masked)
        summary = {"timestamp_utc": run_ts, "break": masked, "triage": triage}
        write_audit_log(summary)
        print(
            f"- [{triage['priority']}] {masked['reference']} ({masked['currency']} diff={masked['diff']}) "
            f"-> {triage['category']} | {triage['governance_status']}\n"
            f"  Action: {triage['suggested_action']}"
        )

    print(f"\nAudit trail appended to: {AUDIT_LOG_PATH}")


if __name__ == "__main__":
    main()