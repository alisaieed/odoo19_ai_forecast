# AI Demand Forecasting & Smart Replenishment — Architecture Walkthrough

This guide explains how **`ai_inventory_forecast`** embeds a real `scikit-learn` Machine Learning pipeline, an AutoML Model Registry, and a custom **OWL Forecast Command Center** natively inside **Odoo 19.0**.

---

## 1. System Architecture

```mermaid
flowchart LR
    SO["sale.order.line (18-Month History)"] --> EXT["Weekly Bucket Aggregator"]
    EXT --> ML["ml/forecasting.py (AutoML Arena: GBR / RF / Ridge)"]
    ML --> REG["ai.forecast.model (Model Registry + Joblib Artifact)"]
    REG --> INF["Recursive 8-Week Inference + 95% CI"]
    INF --> SEG["K-Means + ABC/XYZ Clustering"]
    SEG --> RISK["Safety Stock & Stockout Risk Engine"]
    RISK --> FC["ai.demand.forecast & .line"]
    FC --> OWL["Custom OWL Command Center (SVG Chart + Heatmap)"]
    FC --> RFQ["purchase.order (Draft RFQs)"]
    FC --> OP["stock.warehouse.orderpoint (Native Reorder Rules)"]
```

---

## 2. Module File Anatomy

```text
custom_addons/ai_inventory_forecast/
├── __manifest__.py                         # Odoo 19 manifest + web.assets_backend OWL bundle
├── ml/
│   └── forecasting.py                      # Pure scikit-learn & numpy ML engine
├── models/
│   ├── ai_forecast_model.py                # ML Model Registry, AutoML training, champion promotion, cron
│   ├── ai_demand_forecast.py               # Per-SKU forecast, ABC/XYZ, risk score, RFQ & Orderpoint sync
│   ├── ai_demand_forecast_line.py          # Weekly historical (actual vs fitted) + future forecast lines
│   ├── product_inherit.py                  # Product form smart button & AI Demand Intelligence tab
│   └── ai_forecast_dashboard.py            # AbstractModel RPC service powering the OWL dashboard
├── wizard/
│   ├── ai_replenishment_wizard.py          # Consolidated vendor-grouped batch RFQ generator
│   └── ai_replenishment_wizard_views.xml
├── security/
│   ├── ai_forecast_security.xml            # Odoo 19 res.groups.privilege + multi-company ir.rules
│   └── ir.model.access.csv                 # Planner vs ML Administrator CRUD permissions
├── data/
│   ├── ir_sequence_data.xml                # AIM-0001 & AIF-00001 sequences
│   └── ir_cron_data.xml                    # Weekly scheduled retrain & forecast refresh
├── views/
│   ├── ai_forecast_model_views.xml         # Model Registry List & Form
│   ├── ai_demand_forecast_views.xml        # List, Form, Kanban (by Risk), Pivot, Graph, Search
│   ├── product_views.xml                   # Product Template smart button & AI tab
│   └── menus.xml                           # Top-level App + OWL Client Action menu
├── static/src/dashboard/
│   ├── ai_forecast_dashboard.js            # OWL 2 component + SVG chart geometry & RPC handlers
│   ├── ai_forecast_dashboard.xml           # KPI cards, SVG 95% CI chart, ABC/XYZ matrix, AutoML arena
│   └── ai_forecast_dashboard.scss          # Modern SaaS control-tower styling
└── tests/
    └── test_ai_inventory_forecast.py       # TransactionCase suite (training, forecasting, RFQ, RPC)
```

---

## 3. Machine Learning Pipeline (`ml/forecasting.py`)

### Feature Engineering (12 Lag, Rolling & Fourier Features)
Each SKU's confirmed `sale.order.line` history is aggregated into aligned Monday-start weekly demand buckets. For every week $t$, the engine builds a leakage-free feature vector using only past observations:
- **Autoregressive Lags**: `lag_1`, `lag_2`, `lag_4` (monthly), `lag_8` (bi-monthly)
- **Rolling Statistics**: `rolling_mean_4`, `rolling_std_4`, `rolling_mean_12`
- **Fourier Seasonality**: $\sin(2\pi w / 52)$ and $\cos(2\pi w / 52)$
- **Trend & Cross-SKU Scale Encoders**: `trend_idx`, `product_mean`, `product_cv`

### AutoML Arena & Holdout Backtesting
When `algorithm = 'auto'`, `train_demand_model()` holds out the most recent 8 weeks per SKU as a strict temporal validation set (no random shuffling leakage), benchmarks three models:
1. **Gradient Boosting Regressor (`gbr`)**
2. **Random Forest Regressor (`rf`)**
3. **Ridge Regression with StandardScaler (`ridge`)**

It evaluates **sMAPE**, **MAE**, **RMSE**, and **R²**, selects the lowest-RMSE champion, refits the champion on 100% of available history, extracts normalized **feature importances (%)**, and persists the compressed `joblib` artifact directly in `ai.forecast.model.model_binary`.

### Recursive Forecasting, 95% CI & Risk Scoring
- **Multi-Step Forecast**: Recursively predicts the next `horizon_weeks` (default 8) while computing widening 95% prediction intervals using per-SKU holdout residual standard deviation: $\hat{y}_{t+h} \pm 1.96 \cdot \sigma_{\text{resid}} \cdot \sqrt{0.65 + 0.35h}$.
- **ABC/XYZ & K-Means Clustering**: Combines Pareto revenue ranking (ABC), Coefficient of Variation (XYZ), and a 4-cluster `KMeans` model (*Star Mover*, *Seasonal Spiker*, *Steady Core*, *Long-Tail / Lumpy*).
- **Dynamic AI Safety Stock**: $\text{SS} = z_{\text{service}} \cdot \sigma_{\text{resid}} \cdot \sqrt{\text{LeadTimeWeeks}}$, plus smooth logistic **Stockout Risk Score (0–100)** and **Projected Stockout Date**.

---

## 4. Odoo 19 Patterns Demonstrated

- **`<list>`, `<chatter/>`, `<t t-name="card">`**: Modern Odoo 19 view architecture with direct Python visibility expressions.
- **`res.groups.privilege` & `models.Constraint`**: Native Odoo 19 privilege-based security groups and database-level check constraints.
- **Custom OWL 2 Client Action (`ir.actions.client`)**: Pure SVG actual-vs-forecast chart with 95% confidence ribbon and interactive tooltips — zero external JS chart CDN dependencies.
- **Native ERP Closed Loop**: One-click **Create RFQ** (`purchase.order`), vendor-grouped **Batch RFQ Wizard**, and **Sync Reorder Rule** (`stock.warehouse.orderpoint`).

---

## 5. Hands-On UI Walkthrough

1. Open **`http://localhost:8069/web/login?db=odoo19_ai_forecast`** and sign in (`admin` / `admin`).
2. Click **AI Demand Forecast** in the App Switcher to land on the **OWL Command Center**:
   - Inspect the **5 KPI cards** (Critical Stockouts, High Risk SKUs, Suggested RFQs & Est. Spend, 8-Week Forecast Volume, Champion sMAPE & R²).
   - Click any SKU row in the bottom table to dynamically update the **SVG Actual vs. AI Forecast chart** and hover over points to see 95% confidence bounds.

   ![OWL Forecast Command Center](../../docs/screenshots/01_command_center.png)

   - Use the **SKU Risk & Replenishment Queue** below the chart to filter by risk tier, click **Create RFQ** to generate a draft `purchase.order` for its preferred vendor, or click the sliders icon to sync AI min/max quantities directly into Odoo's native `stock.warehouse.orderpoint`.

   ![SKU Risk & Replenishment Action Table](../../docs/screenshots/02_sku_action_table.png)

3. Click **Open Full Forecast** on any SKU to review the **AI Explanation**, top predictive drivers, inventory buffers, and weekly 95% CI series:

   ![SKU Demand Forecast Form](../../docs/screenshots/03_forecast_form.png)

4. Open **ML Model Registry** to inspect the Champion model's holdout metrics, AutoML Arena benchmark JSON, and feature importances — or click **Retrain & Refresh AI** to re-run AutoML live:

   ![ML Model Registry](../../docs/screenshots/04_model_registry.png)

5. Switch to **SKU Forecasts → Kanban** for a risk-grouped triage board:

   ![SKU Forecast Kanban](../../docs/screenshots/05_forecast_kanban.png)

---

## 6. Running Automated Tests

```powershell
.\test.ps1
```

Expected output: `0 failed, 0 error(s) of 3 tests when loading database 'odoo19_ai_forecast'`.

---

## 7. Extension Ideas

- **Pluggable GenAI Explanation Layer**: Connect Gemini or local Ollama to generate natural-language executive supply-chain memos from the ML feature drivers.
- **Promotional & Holiday Exogenous Regressors**: Add marketing campaign flags and regional holiday calendars to `ml/forecasting.py`.
- **Multi-Warehouse Transfer Recommendations**: Suggest inter-warehouse internal transfers (`stock.picking`) when Warehouse A is critical and Warehouse B has excess stock.
