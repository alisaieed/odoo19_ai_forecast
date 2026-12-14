# Odoo 19 — AI Demand Forecasting & Smart Inventory Replenishment

A production-style **Odoo 19.0** module that embeds a real **scikit-learn** Machine Learning pipeline, an **AutoML Model Registry**, **K-Means + ABC/XYZ SKU Segmentation**, **Stockout Risk Prediction**, and a custom **OWL Forecast Command Center Dashboard** natively into Odoo Inventory, Sales, and Purchase.

---

## Visual Showcase

### 1. Custom OWL Forecast Command Center
Executive KPI cards, pure-SVG **Actual vs. AI Forecast** chart with shaded **95% Prediction Interval**, **ABC/XYZ 3×3 Segmentation Heatmap**, **AutoML Arena Leaderboard**, and **Top ML Feature Drivers**.

![OWL Forecast Command Center](docs/screenshots/01_command_center.png)

### 2. Live SKU Risk & Replenishment Queue
Filterable SKU table with real-time Days of Supply, Stockout Risk Score, and one-click **Create RFQ** / **Sync Reorder Rule** actions.

![SKU Risk & Replenishment Action Table](docs/screenshots/02_sku_action_table.png)

### 3. SKU Demand Forecast & AI Explainability Form
Per-product AI Explanation banner, top ML drivers, dynamic Safety Stock & Reorder Point, and weekly 95% confidence forecast series.

![SKU Demand Forecast Form](docs/screenshots/03_forecast_form.png)

### 4. Native ML Model Registry & AutoML Arena
Versioned Champion/Challenger model registry with holdout backtest metrics (**sMAPE**, **MAE**, **RMSE**, **R²**), serialized `joblib` artifacts, and automated weekly retraining (`ir.cron`).

![ML Model Registry](docs/screenshots/04_model_registry.png)

### 5. Risk-Grouped SKU Forecast Kanban
Visual Kanban pipeline grouped by stockout risk level (`Critical`, `High`, `Medium`, `Low`) for rapid planner triage.

![SKU Forecast Kanban](docs/screenshots/05_forecast_kanban.png)

---

## Key Features

- **Native ML Model Registry (`ai.forecast.model`)**:
  - **AutoML Arena** benchmarks **Gradient Boosting**, **Random Forest**, and **Fourier Ridge Regression** on a leakage-free temporal holdout split, automatically promoting the lowest-RMSE winner.
  - Persists compressed `joblib` model artifacts, holdout metrics (**sMAPE**, **MAE**, **RMSE**, **R²**), and normalized **Feature Importances** right inside Odoo.
  - Supports Champion/Challenger promotion and weekly scheduled retraining (`ir.cron`).
- **Interactive OWL Forecast Command Center (`ai_inventory_forecast.dashboard`)**:
  - 5 clickable KPI cards (Critical Stockouts, High Risk SKUs, Suggested RFQs & Est. Spend, Horizon Demand, Champion Accuracy).
  - Pure-SVG **Actual vs. AI Forecast** time-series chart with shaded **95% Prediction Interval** ribbon and interactive hover tooltips.
  - **ABC/XYZ 3×3 Segmentation Heatmap**, **AutoML Arena Leaderboard**, and **Top ML Feature Drivers** bar chart.
  - Live filterable SKU Risk & Replenishment table with one-click **Create RFQ** and **Sync Reorder Rule**.
- **Closed-Loop ERP Automation**:
  - Dynamic **AI Safety Stock**, **AI Reorder Point**, **Days of Supply**, **Projected Stockout Date**, and **Stockout Risk Score (0–100)**.
  - One-click draft **Purchase Order (RFQ)** generation per SKU or vendor-grouped **Batch RFQ Wizard** (`ai.replenishment.wizard`).
  - Syncs AI min/max quantities directly into native Odoo `stock.warehouse.orderpoint` rules.
  - Extends `product.template` with an **AI Forecasts** smart button and **AI Demand Intelligence** tab.

---

## Project Structure

```text
odoo19-ai-inventory-forecast/
├── custom_addons/
│   └── ai_inventory_forecast/      # Core Odoo 19 module + ML engine + OWL dashboard
│       └── WALKTHROUGH.md          # Full architecture & ML deep dive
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
   D:\MyProjects\odoo19-core\.venv\Scripts\pip.exe install numpy scikit-learn
   ```
2. **Copy config template**:
   ```powershell
   Copy-Item config\odoo.conf.example config\odoo.conf
   ```
3. **Initialize database & run automated tests**:
   ```powershell
   D:\MyProjects\odoo19-core\.venv\Scripts\python.exe D:\MyProjects\odoo19-core\odoo\odoo-bin `
     -c .\config\odoo.conf -d odoo19_ai_forecast -i ai_inventory_forecast `
     --without-demo=True --stop-after-init --test-tags /ai_inventory_forecast --log-level=test
   ```
4. **Seed 18 months of historical sales data & train the Champion AutoML model**:
   ```powershell
   Get-Content -Raw .\scripts\seed_demo_data.py | `
     & D:\MyProjects\odoo19-core\.venv\Scripts\python.exe D:\MyProjects\odoo19-core\odoo\odoo-bin `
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

Covers AutoML training & benchmarking, champion promotion, recursive multi-step forecasting with 95% CI bounds, ABC/XYZ + K-Means clustering, single & batch vendor RFQ creation, native reorder rule sync, OWL dashboard RPC payload, and SQL/validation constraints.

---

## Architecture & Learning Guide

See [WALKTHROUGH.md](custom_addons/ai_inventory_forecast/WALKTHROUGH.md) for the full ML pipeline breakdown, file anatomy, and hands-on walkthrough.
