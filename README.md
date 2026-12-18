# Multi-Currency Treasury Reconciliation & AI Break-Triage Prototype

A lightweight Python & SQL prototype demonstrating daily multi-currency treasury reconciliation, read-only data controls, and governed AI-assisted break classification aligned with Hong Kong brokerage treasury workflows.

## Key Controls & Design Principles
- **Read-Only Data Access**: Connects to the simulated internal TMS SQLite ledger strictly in `?mode=ro` URI mode so automation scripts cannot alter ledger state or bypass TMS controls.
- **Pre-Reconciliation Duplicate Detection**: Uses read-only SQL (`GROUP BY ... HAVING COUNT(*) > 1`) to catch duplicate postings before outer-join reconciliation.
- **Multi-Currency & SFC CMR Awareness**: Tracks HKD/USD/EUR cash movements across SWIFT/CHATS rails, flagging cutoff timing differences, bank fee variances, and unidentified inflows in client segregated accounts (`CLIENT_SEG`).
- **Governed AI Usage (Human-in-the-Loop)**: Sensitive account numbers are masked before LLM inference. AI only drafts break classifications and recommended next steps; every output is locked as `PENDING_MAKER_CHECKER_REVIEW` and never approves or releases payments.
- **Auditability**: Appends structured JSONL records to `audit_trail.jsonl` for EUC governance and handover traceability.

## Quick Start
```bash
pip install pandas
python generate_mock_data.py
python recon_pipeline.py
