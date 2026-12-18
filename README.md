# Odoo 19 — AI Demand Forecasting & Smart Inventory Replenishment (v2.0)

A production-style **Odoo 19.0** module that embeds a real **scikit-learn** Machine Learning pipeline, an **AutoML Model Registry**, **K-Means + ABC/XYZ SKU Segmentation**, **PSI Model Drift Monitoring**, **Multi-Warehouse Stock Rebalancing**, an **Interactive What-If Supply-Chain Simulator**, and a **Pluggable Executive AI Briefing Engine** inside a custom **OWL 2 Command Center Dashboard**.

---

## Visual Showcase

### 1. Custom OWL Forecast Command Center (v2.0)
Executive KPI cards (Critical Stockouts, Multi-Warehouse Rebalancing Savings, Suggested RFQs, Horizon Demand, Model Accuracy & PSI Drift), pure-SVG **Actual vs. AI Forecast** chart with shaded **95% Prediction Interval**, **ABC/XYZ 3×3 Segmentation Heatmap**, **AutoML Arena Leaderboard**, and **Top ML Feature Drivers**.

![OWL Forecast Command Center v2.0](docs/screenshots/01_command_center.png)

### 2. Interactive What-If Simulator & Executive AI Briefing
Stress-test supplier lead-time delays, promo demand surges, and service-level targets live (overlaying an amber **What-If** forecast curve and calculating exact **Working Capital Delta**), alongside a one-click **Executive Supply-Chain AI Briefing** (pluggable Gemini / Ollama with deterministic offline fallback).

![What-If Simulator and Executive AI Briefing](docs/screenshots/02_whatif_and_memo.png)

### 3. Live SKU Risk & Multi-Warehouse Rebalancing Queue
Filterable SKU table highlighting excess stock in secondary company warehouses with one-click **Transfer** (zero-cost internal `stock.picking`), **RFQ** (`purchase.order`), and **Sync Reorder Rule** (`stock.warehouse.orderpoint`) actions.

![SKU Risk and Rebalancing Action Table](docs/screenshots/03_sku_action_table.png)

### 4. SKU Demand Forecast & AI Explainability Form
Per-product AI Explanation banner, top ML drivers, dynamic Safety Stock & Reorder Point, rebalancing savings, and weekly 95% confidence forecast series.

![SKU Demand Forecast Form](docs/screenshots/04_forecast_form.png)

### 5. Native ML Model Registry & PSI Drift Monitor
Versioned Champion/Challenger model registry with holdout backtest metrics (**sMAPE**, **MAE**, **RMSE**, **R²**), **Model Drift & Health Monitor (PSI & Error Drift Ratio)**, serialized `joblib` artifacts, and automated weekly retraining (`ir.cron`).

![ML Model Registry v2.0](docs/screenshots/05_model_registry.png)

---

## Key Features

- **Native ML Model Registry (`ai.forecast.model`)**:
  - **AutoML Arena** benchmarks **Gradient Boosting**, **Random Forest**, and **Fourier Ridge Regression** on a leakage-free temporal holdout split, automatically promoting the lowest-RMSE winner.
  - **PSI Model Drift Monitor** evaluates Population Stability Index and rolling 4-week error drift ratio (`healthy` / `warning` / `drifted`).
  - Persists compressed `joblib` model artifacts, holdout metrics, feature importances, and supports weekly scheduled retraining (`ir.cron`).
- **Interactive OWL 2 Command Center (`ai_inventory_forecast.dashboard`)**:
  - Pure-SVG **Actual vs. AI Forecast** time-series chart with shaded **95% Prediction Interval** ribbon, hover tooltips, and live **What-If Scenario** curve overlay.
  - **Interactive What-If Simulator** (lead time shift, promo demand lift %, service level) computing real-time Working Capital Delta.
  - **Executive AI Briefing Drawer** with pluggable LLM provider support (`ir.config_parameter`: Gemini / Ollama) and a built-in deterministic fallback engine.
  - **ABC/XYZ 3×3 Segmentation Heatmap**, **AutoML Arena Leaderboard**, and **Top ML Feature Drivers**.
- **Closed-Loop ERP Automation**:
  - **Multi-Warehouse Rebalancing**: Detects excess stock in other company warehouses and creates confirmed internal `stock.picking` transfers before spending cash on vendor RFQs.
  - Dynamic **AI Safety Stock**, **AI Reorder Point**, **Days of Supply**, **Projected Stockout Date**, and **Stockout Risk Score (0–100)**.
  - One-click draft **Purchase Order (RFQ)** generation per SKU or vendor-grouped **Batch RFQ Wizard** (`ai.replenishment.wizard`).
  - Syncs AI min/max quantities directly into native Odoo `stock.warehouse.orderpoint` rules and extends `product.template` with an **AI Forecasts** smart button.

---

## Project Structure

```text
odoo19-ai-inventory-forecast/
├── custom_addons/
│   └── ai_inventory_forecast/      # Core Odoo 19 module + ML engine + OWL v2.0 dashboard
├── scripts/
│   └── seed_demo_data.py           # 18-month (78-week) realistic sales & stock seeder
├── config/
│   └── odoo.conf.example           # Odoo 19 configuration template
├── docs/
│   └── screenshots/                # UI screenshots
├── run.ps1                         # One-command Odoo 19 dev server launcher
└── test.ps1                        # One-command automated test runner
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
3. **Initialize database & run automated tests**:
   ```powershell
   D:\MyProjects\Odoo\odoo19-core\.venv\Scripts\python.exe D:\MyProjects\Odoo\odoo19-core\odoo\odoo-bin `
     -c .\config\odoo.conf -d odoo19_ai_forecast -i ai_inventory_forecast `
     --without-demo=True --stop-after-init --test-tags /ai_inventory_forecast --log-level=test
   ```
4. **Seed 18 months of historical sales data & train the Champion AutoML model**:
   ```powershell
   Get-Content -Raw .\scripts\seed_demo_data.py | `
     & D:\MyProjects\Odoo\odoo19-core\.venv\Scripts\python.exe D:\MyProjects\Odoo\odoo19-core\odoo\odoo-bin `
     shell -c .\config\odoo.conf -d odoo19_ai_forecast --no-http
   ```
5. **Launch Odoo 19**:
   ```powershell
   .\run.ps1
   ```
   Open `http://localhost:8069/web/login?db=odoo19_ai_forecast` (`admin` / `admin`) and launch **AI Demand Forecast**.

---

## Running Automated Tests

```powershell
.\test.ps1
```

Covers AutoML training & benchmarking, champion promotion, recursive multi-step forecasting with 95% CI bounds, ABC/XYZ + K-Means clustering, multi-warehouse rebalancing transfers, PSI drift monitoring, What-If RPC simulation, Executive AI Memo generation, single & batch vendor RFQ creation, native reorder rule sync, and SQL/validation constraints.
