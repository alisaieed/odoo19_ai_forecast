"""Seed 18 months (78 weeks) of realistic historical sales & inventory data for AI Demand Forecasting.

Run via:
    D:\MyProjects\odoo19-core\.venv\Scripts\python.exe D:\MyProjects\odoo19-core\odoo\odoo-bin `
        shell -c D:\MyProjects\odoo19-ai-inventory-forecast\config\odoo.conf `
        -d odoo19_ai_forecast --no-http < D:\MyProjects\odoo19-ai-inventory-forecast\scripts\seed_demo_data.py
"""
import math
import random
from datetime import timedelta

from odoo import Command, fields

rng = random.Random(2026)

company = env.company
warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
Partner = env['res.partner']
Product = env['product.product']
SaleOrder = env['sale.order']
StockQuant = env['stock.quant']
AiModel = env['ai.forecast.model']

# Skip if already seeded
if Product.search([('default_code', '=', 'PRO-ESP-900')], limit=1):
    print("Demo data already seeded. Skipping duplicate creation.")
else:
    print("Seeding vendors, customers, and 16 realistic SKUs...")
    v_apex = Partner.create({'name': 'Apex Electronics Supply', 'supplier_rank': 1})
    v_nordic = Partner.create({'name': 'Nordic Home & Lifestyle Co.', 'supplier_rank': 1})
    v_global = Partner.create({'name': 'Global Precision Components', 'supplier_rank': 1})

    customers = [
        Partner.create({'name': name, 'customer_rank': 1})
        for name in [
            'Metro Tech Retail Group',
            'Horizon Department Stores',
            'Summit Online Commerce',
            'Urban Living Concept',
            'Prime Corporate Procurement',
        ]
    ]

    # (code, name, list_price, cost, vendor, delay_days, base_wk, trend_per_wk, seas_amp, seas_phase, noise_cv, target_on_hand)
    sku_specs = [
        # Star Movers (High Revenue, Strong Velocity / Growth)
        ('PRO-ESP-900', 'Barista Pro Espresso Machine', 680.0, 340.0, v_nordic, 14, 22.0, 0.22, 5.0, 0.8, 0.12, 18.0),
        ('ANC-HEAD-X1', 'Studio ANC Wireless Headphones', 290.0, 130.0, v_apex, 10, 42.0, 0.18, 14.0, 0.9, 0.14, 32.0),
        ('SMRT-WTC-S4', 'Titanium Smart Fitness Watch', 340.0, 165.0, v_apex, 12, 30.0, 0.20, 8.0, 0.5, 0.15, 58.0),
        ('MECH-KEY-75', 'Wireless Mechanical Keyboard 75%', 145.0, 62.0, v_apex, 7, 48.0, 0.10, 6.0, 0.6, 0.10, 380.0),

        # Seasonal Spikers (Strong Annual Wave)
        ('PORT-AC-12K', 'Compact Smart Air Cooler', 220.0, 105.0, v_nordic, 14, 18.0, 0.05, 15.0, 0.25, 0.18, 12.0),
        ('THERM-FLK-1L', 'Insulated Titanium Travel Flask', 48.0, 18.0, v_nordic, 7, 55.0, 0.08, 28.0, 0.88, 0.16, 92.0),
        ('SOLAR-PWR-20K', '20,000mAh Solar Power Bank', 75.0, 31.0, v_apex, 10, 34.0, 0.06, 20.0, 0.30, 0.20, 115.0),
        ('HEATED-MUG-PRO', 'Temperature-Control Smart Mug', 110.0, 48.0, v_nordic, 10, 26.0, 0.04, 18.0, 0.92, 0.18, 240.0),

        # Steady Core (Low Volatility X-Class)
        ('GAN-CHRG-100W', '100W GaN Fast Charger', 65.0, 24.0, v_apex, 7, 68.0, 0.06, 4.0, 0.4, 0.08, 45.0),
        ('USB-C-HUB-9P', '9-in-1 Aluminum USB-C Hub', 58.0, 22.0, v_global, 10, 52.0, 0.04, 3.0, 0.5, 0.09, 78.0),
        ('ERGO-STAND-AL', 'CNC Aluminum Laptop Stand', 52.0, 20.0, v_global, 7, 40.0, 0.03, 2.5, 0.2, 0.09, 320.0),
        ('DESK-MAT-PRO', 'Merino Wool Desk Mat', 42.0, 15.0, v_nordic, 7, 36.0, 0.02, 3.0, 0.7, 0.11, 290.0),

        # Long-Tail / Lumpy (High CV Z-Class)
        ('MICRO-SOLDER-K', 'Micro-Soldering Station Kit', 185.0, 88.0, v_global, 14, 9.0, 0.02, 2.0, 0.3, 0.85, 8.0),
        ('CALIB-WT-SET', 'Precision Calibration Weight Kit', 95.0, 40.0, v_global, 10, 11.0, 0.01, 1.5, 0.6, 0.80, 34.0),
        ('VR-CABLE-5M', 'Fiber-Optic Link Cable 5m', 68.0, 26.0, v_apex, 7, 14.0, 0.00, 3.0, 0.8, 0.78, 140.0),
        ('GIMBAL-CASE-XL', 'Hard-Shell Gimbal Flight Case', 120.0, 52.0, v_global, 12, 7.0, -0.01, 1.5, 0.5, 0.90, 95.0),
    ]

    created_products = []
    for spec in sku_specs:
        code, name, price, cost, vendor, delay, *_rest = spec
        prod = Product.create({
            'name': name,
            'default_code': code,
            'type': 'consu',
            'is_storable': True,
            'list_price': price,
            'standard_price': cost,
            'seller_ids': [
                Command.create({
                    'partner_id': vendor.id,
                    'price': cost,
                    'delay': delay,
                })
            ],
        })
        created_products.append((prod, spec))

    # Generate 78 weeks of backdated confirmed sales orders
    print("Generating 78 weeks (18 months) of historical sales orders...")
    today = fields.Date.context_today(AiModel)
    end_monday = today - timedelta(days=today.weekday())
    start_monday = end_monday - timedelta(weeks=77)

    for wk in range(78):
        wk_date = start_monday + timedelta(weeks=wk)
        order_dt = fields.Datetime.to_datetime(wk_date) + timedelta(hours=11)
        woy_frac = (wk_date.isocalendar()[1] / 52.0)

        order_lines = []
        for prod, spec in created_products:
            _, _, price, _, _, _, base_wk, trend_pw, seas_amp, seas_phase, noise_cv, _ = spec
            seasonal = seas_amp * math.sin(2.0 * math.pi * (woy_frac - seas_phase))
            mean_demand = max(1.0, base_wk + (trend_pw * wk) + seasonal)

            if noise_cv >= 0.75:
                # Lumpy intermittent demand: occasional zero weeks + occasional bursts
                if rng.random() < 0.38:
                    qty = 0.0
                else:
                    qty = max(1.0, round(rng.gauss(mean_demand * 1.45, mean_demand * 0.55)))
            else:
                qty = max(1.0, round(rng.gauss(mean_demand, mean_demand * noise_cv)))

            if qty > 0:
                order_lines.append(Command.create({
                    'product_id': prod.id,
                    'product_uom_qty': qty,
                    'price_unit': price,
                }))

        if order_lines:
            so = SaleOrder.create({
                'partner_id': customers[wk % len(customers)].id,
                'warehouse_id': warehouse.id,
                'date_order': order_dt,
                'order_line': order_lines,
            })
            so.action_confirm()
            so.write({'date_order': order_dt})

    # Set clean current on-hand inventory levels so critical/high/healthy alerts shine
    print("Setting realistic on-hand inventory positions...")
    for prod, spec in created_products:
        target_on_hand = spec[-1]
        current = prod.with_context(warehouse_id=warehouse.id).qty_available
        delta = target_on_hand - current
        if abs(delta) > 0.01:
            StockQuant._update_available_quantity(prod, warehouse.lot_stock_id, delta)

    # Train Champion AutoML Model & Run Forecasts
    print("Training Champion AutoML Arena model (GBR vs RF vs Ridge)...")
    champion = AiModel.create({
        'title': 'Weekly Demand Forecaster (AutoML)',
        'algorithm': 'auto',
        'lookback_weeks': 78,
        'horizon_weeks': 8,
        'service_level': '0.95',
    })
    champion.action_train_model()
    champion.action_activate()
    champion.action_run_forecasts()

    # Sync 2 reorder rules & create 1 sample RFQ so the dashboard shows mixed states
    top_critical = champion.forecast_ids.filtered(lambda f: f.risk_level == 'critical')
    if len(top_critical) >= 1:
        top_critical[0].action_apply_reorder_rule()

    env.cr.commit()
    print(
        f"DONE! Champion {champion.name} ({champion.selected_algorithm}) trained: "
        f"sMAPE={champion.mape}%, RMSE={champion.rmse}, R2={champion.r2_score} | "
        f"Forecasts={len(champion.forecast_ids)}, Critical={champion.critical_count}"
    )
