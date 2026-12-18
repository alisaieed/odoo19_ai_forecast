# Odoo 19 — AI ERP Intelligence Suite (`ai_inventory_forecast` + `ai_audit_guard`)

A production-style **Odoo 19.0 AI/ML Suite** combining two end-to-end Machine Learning apps inside a single unified repository and database (`odoo19_ai_forecast`):

1. **AI Demand Forecasting & Smart Inventory Replenishment (v2.0)** (`custom_addons/ai_inventory_forecast`) — Supervised time-series AutoML, K-Means + ABC/XYZ clustering, PSI Drift Monitoring, Multi-Warehouse Rebalancing, Interactive What-If Simulator, and Pluggable Executive AI Briefing.
2. **AI Invoice Fraud & Accounting Anomaly Guard** (`custom_addons/ai_audit_guard`) — Unsupervised Isolation Forest, Human-in-the-Loop Active Learning (`RandomForestClassifier`), Benford's Law Leading-Digit Forensics, Fuzzy Near-Duplicate Detection, and a Pre-Posting Quarantine Gate on `account.move`.

---

## App 1: AI Demand Forecasting & Smart Replenishment (v2.0)

### OWL 2 Forecast Command Center (v2.0)
Executive KPI cards (Critical Stockouts, Multi-Warehouse Rebalancing Savings, Suggested RFQs, Horizon Demand, Model Accuracy & PSI Drift), pure-SVG **Actual vs. AI Forecast** chart with shaded **95% Prediction Interval**, **ABC/XYZ 3×3 Segmentation Heatmap**, **AutoML Arena Leaderboard**, and **Top ML Feature Drivers**.

![OWL Forecast Command Center v2.0](docs/screenshots/01_command_center.png)

### Interactive What-If Simulator & Executive AI Briefing
Stress-test supplier lead-time delays, promo demand surges, and service-level targets live (overlaying an amber **What-If** forecast curve and calculating exact **Working Capital Delta**), alongside a one-click **Executive Supply-Chain AI Briefing** (pluggable Gemini / Ollama with deterministic offline fallback).

![What-If Simulator and Executive AI Briefing](docs/screenshots/02_whatif_and_memo.png)

### Live SKU Risk & Multi-Warehouse Rebalancing Queue
Filterable SKU table highlighting excess stock in secondary company warehouses with one-click **Transfer** (zero-cost internal `stock.picking`), **RFQ** (`purchase.order`), and **Sync Reorder Rule** (`stock.warehouse.orderpoint`) actions.

![SKU Risk and Rebalancing Action Table](docs/screenshots/03_sku_action_table.png)

---

## App 2: AI Invoice Fraud & Accounting Anomaly Guard

### OWL 2 Audit Command Center & Benford's Law Forensics
Executive KPI cards (Quarantined Pending, Blocked Exposure, Confirmed Fraud Caught & Loss Prevented, Verified Legitimate, Benford's Law Conformity), pure-SVG **Benford's Law Leading-Digit Forensics (1–9)** chart, **Vendor Risk Heatmap**, **Top Forensic ML Drivers**, and **Forensic Evidence Inspector**.

![AI Audit Guard Command Center](docs/screenshots/01_audit_command_center.png)

### Interactive Forensic Evidence & Audit Quarantine Queue
Inspect every triggered forensic rule (Vendor Z-Score Spike, Fuzzy Near-Duplicate, Approval-Threshold Structuring, Brand-New Shell Vendor, Round-Dollar, Weekend Date) and execute one-click **Approve** / **Confirm Fraud** verdicts that feed directly into Active Learning retraining.

![Audit Quarantine Queue](docs/screenshots/02_quarantine_queue.png)

### Pre-Posting Quarantine Case & ML Audit Model Registry
Full forensic dossier with **Approve & Post Bill** / **Confirm Fraud & Block** workflow and versioned ML Model Registry tracking Active Learning F1 & Benford's Law MAD.

![Audit Case Form](docs/screenshots/03_audit_case_form.png)

---

## Project Structure

```text
odoo19-ai-inventory-forecast/
├── custom_addons/
│   ├── ai_inventory_forecast/      # Supply-Chain AutoML, What-If Simulator, Rebalancing & Drift
│   └── ai_audit_guard/             # AP Fraud Isolation Forest, Active Learning & Benford Forensics
├── scripts/
│   ├── seed_demo_data.py           # 18-month (78-week) sales & multi-warehouse seeder
│   └── seed_audit_guard_data.py    # 110+ historical AP bills & forensic fraud scenarios seeder
├── config/
│   └── odoo.conf.example           # Odoo 19 configuration template
├── docs/
│   └── screenshots/                # UI screenshots for both AI apps
├── run.ps1                         # One-command Odoo 19 dev server launcher
└── test.ps1                        # One-command combined test runner (both AI modules)
```

---

## Quick Start (Windows + Shared Odoo 19 Core)

1. **Install ML dependencies** into the shared Odoo 19 `.venv`:
   ```powershell
   D:\MyProjects\Odoo\odoo19-core\.venv\Scripts\pip.exe install numpy scikit-learn
   ```
2. **Copy config template**:
   ```powershell
   Copy-Item config\odoo.conf.example config\odoo.conf
   ```
3. **Initialize database & install both AI modules**:
   ```powershell
   D:\MyProjects\Odoo\odoo19-core\.venv\Scripts\python.exe D:\MyProjects\Odoo\odoo19-core\odoo\odoo-bin `
     -c .\config\odoo.conf -d odoo19_ai_forecast -i ai_inventory_forecast,ai_audit_guard `
     --without-demo=True --stop-after-init --test-tags /ai_inventory_forecast,/ai_audit_guard --log-level=test
   ```
4. **Seed demo data for both apps**:
   ```powershell
   Get-Content -Raw .\scripts\seed_demo_data.py | `
     & D:\MyProjects\Odoo\odoo19-core\.venv\Scripts\python.exe D:\MyProjects\Odoo\odoo19-core\odoo\odoo-bin `
     shell -c .\config\odoo.conf -d odoo19_ai_forecast --no-http

   Get-Content -Raw .\scripts\seed_audit_guard_data.py | `
     & D:\MyProjects\Odoo\odoo19-core\.venv\Scripts\python.exe D:\MyProjects\Odoo\odoo19-core\odoo\odoo-bin `
     shell -c .\config\odoo.conf -d odoo19_ai_forecast --no-http
   ```
5. **Launch Odoo 19**:
   ```powershell
   .\run.ps1
   ```
   Open `http://localhost:8069/web/login?db=odoo19_ai_forecast` (`admin` / `admin`) and switch between **AI Demand Forecast** and **AI Audit Guard** in the App Switcher.

---

## Running Combined Automated Tests

```powershell
.\test.ps1
```

Runs the full `TransactionCase` suites for **both** `ai_inventory_forecast` and `ai_audit_guard`.
