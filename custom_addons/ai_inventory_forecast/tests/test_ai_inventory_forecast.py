import json
import math
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestAiInventoryForecast(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.warehouse = cls.env['stock.warehouse'].search(
            [('company_id', '=', cls.company.id)], limit=1
        )
        cls.customer = cls.env['res.partner'].create({'name': 'Test Retail Customer'})
        cls.vendor = cls.env['res.partner'].create({
            'name': 'Test Global Supplier',
            'supplier_rank': 1,
        })

        # Create 5 storable products with distinct demand profiles
        cls.products = []
        profiles = [
            ('AI-SKU-01', 'Pro Espresso Machine', 450.0, 220.0, 14, 10.0),   # Low stock -> Critical
            ('AI-SKU-02', 'Smart Thermal Flask', 35.0, 14.0, 7, 15.0),       # Low stock -> Critical/High
            ('AI-SKU-03', 'Organic Matcha Tin', 28.0, 11.0, 10, 500.0),      # Healthy stock
            ('AI-SKU-04', 'Ceramic Pour-Over Kit', 65.0, 26.0, 10, 12.0),    # Low stock
            ('AI-SKU-05', 'Precision Coffee Scale', 80.0, 32.0, 7, 400.0),   # Healthy stock
        ]
        for code, name, list_price, cost, delay, init_qty in profiles:
            prod = cls.env['product.product'].create({
                'name': name,
                'default_code': code,
                'type': 'consu',
                'is_storable': True,
                'list_price': list_price,
                'standard_price': cost,
                'seller_ids': [
                    Command.create({
                        'partner_id': cls.vendor.id,
                        'price': cost,
                        'delay': delay,
                    })
                ],
            })
            # Set initial stock on hand
            cls.env['stock.quant']._update_available_quantity(
                prod, cls.warehouse.lot_stock_id, init_qty
            )
            cls.products.append(prod)

        # Generate 24 weeks of confirmed backdated sales orders
        today = fields.Date.context_today(cls.env['ai.forecast.model'])
        start_monday = today - timedelta(days=today.weekday()) - timedelta(weeks=23)
        SaleOrder = cls.env['sale.order']

        for wk in range(24):
            wk_date = start_monday + timedelta(weeks=wk)
            order_dt = fields.Datetime.to_datetime(wk_date) + timedelta(hours=10)
            order_lines = []
            for idx, prod in enumerate(cls.products):
                base = 24.0 - idx * 3.0
                season = 6.0 * math.sin(2.0 * math.pi * (wk / 12.0))
                trend = 0.4 * wk if idx == 0 else 0.1 * wk
                qty = max(2.0, round(base + season + trend))
                order_lines.append(Command.create({
                    'product_id': prod.id,
                    'product_uom_qty': qty,
                    'price_unit': prod.list_price,
                }))
            so = SaleOrder.create({
                'partner_id': cls.customer.id,
                'warehouse_id': cls.warehouse.id,
                'date_order': order_dt,
                'order_line': order_lines,
            })
            so.action_confirm()
            # Preserve historical date_order after confirmation
            so.write({'date_order': order_dt})

    def test_01_automl_train_and_champion_promotion(self):
        model = self.env['ai.forecast.model'].create({
            'title': 'Test AutoML Forecaster',
            'algorithm': 'auto',
            'lookback_weeks': 26,
            'horizon_weeks': 6,
            'service_level': '0.95',
        })
        self.assertTrue(model.name.startswith('AIM-'))

        model.action_train_model()
        self.assertEqual(model.state, 'trained')
        self.assertIn(model.selected_algorithm, ('gbr', 'rf', 'ridge'))
        self.assertTrue(model.model_binary)
        self.assertGreaterEqual(model.product_count, 5)
        self.assertGreater(model.training_samples, 40)

        benchmark = json.loads(model.benchmark_json)
        self.assertEqual(len(benchmark), 3)
        fi = json.loads(model.feature_importance_json)
        self.assertAlmostEqual(sum(x['importance'] for x in fi), 100.0, delta=0.5)

        model.action_activate()
        self.assertEqual(model.state, 'active')

        # Promoting a second model demotes the first
        model2 = self.env['ai.forecast.model'].create({
            'title': 'Challenger Ridge',
            'algorithm': 'ridge',
            'lookback_weeks': 26,
            'horizon_weeks': 6,
        })
        model2.action_train_model()
        model2.action_activate()
        self.assertEqual(model2.state, 'active')
        self.assertEqual(model.state, 'trained')

    def test_02_forecast_generation_rfq_and_reorder_sync(self):
        model = self.env['ai.forecast.model'].create({
            'title': 'Production GBR Forecaster',
            'algorithm': 'gbr',
            'lookback_weeks': 26,
            'horizon_weeks': 6,
            'service_level': '0.95',
        })
        model.action_train_model()
        model.action_activate()
        model.action_run_forecasts()

        self.assertGreaterEqual(len(model.forecast_ids), 5)

        # Verify SKU-01 (low stock = 10, high demand ~25/wk) is critical/high & suggested
        f1 = model.forecast_ids.filtered(lambda f: f.product_id == self.products[0])
        self.assertEqual(len(f1), 1)
        self.assertIn(f1.risk_level, ('critical', 'high'))
        self.assertGreater(f1.recommended_order_qty, 0)
        self.assertEqual(f1.replenishment_state, 'suggested')
        self.assertIn(f1.abc_class, ('A', 'B', 'C'))
        self.assertIn(f1.xyz_class, ('X', 'Y', 'Z'))
        self.assertIn(f1.behavior_cluster, ('star', 'seasonal', 'steady', 'lumpy'))

        # Verify forecast line bounds
        future_lines = f1.line_ids.filtered(lambda l: l.line_type == 'forecast')
        self.assertEqual(len(future_lines), 6)
        for ln in future_lines:
            self.assertLessEqual(ln.lower_bound, ln.predicted_qty + 0.01)
            self.assertGreaterEqual(ln.upper_bound + 0.01, ln.predicted_qty)

        # Verify Product Template computed AI fields
        tmpl = self.products[0].product_tmpl_id
        tmpl.invalidate_recordset()
        self.assertGreaterEqual(tmpl.ai_forecast_count, 1)
        self.assertEqual(tmpl.ai_abc_xyz, f1.abc_xyz)

        # Create single RFQ
        f1.action_create_rfq()
        self.assertEqual(f1.replenishment_state, 'ordered')
        self.assertTrue(f1.purchase_order_id)
        self.assertEqual(f1.purchase_order_id.partner_id, self.vendor)
        self.assertEqual(f1.purchase_order_id.order_line[0].product_qty, f1.recommended_order_qty)

        # Sync native Odoo reorder rule
        f1.action_apply_reorder_rule()
        self.assertTrue(f1.orderpoint_id)
        self.assertAlmostEqual(f1.orderpoint_id.product_min_qty, round(f1.ai_reorder_point, 0))

        # Batch wizard for remaining suggested SKUs
        wiz = self.env['ai.replenishment.wizard'].create({
            'model_id': model.id,
            'min_risk_level': 'all',
            'sync_reorder_rules': True,
        })
        if wiz.forecast_ids:
            action = wiz.action_generate_rfqs()
            self.assertEqual(action['res_model'], 'purchase.order')

    def test_03_dashboard_rpc_and_constraints(self):
        model = self.env['ai.forecast.model'].create({
            'title': 'Dashboard Model',
            'algorithm': 'ridge',
            'lookback_weeks': 26,
            'horizon_weeks': 6,
        })
        model.action_train_model()
        model.action_activate()
        model.action_run_forecasts()

        payload = self.env['ai.forecast.dashboard'].get_dashboard_data('all', False)
        self.assertTrue(payload['has_model'])
        self.assertEqual(payload['model']['id'], model.id)
        self.assertGreaterEqual(payload['kpis']['total_skus'], 5)
        self.assertTrue(payload['selected_forecast'])
        self.assertTrue(len(payload['selected_forecast']['series']) > 6)
        self.assertEqual(len(payload['abc_xyz_matrix']), 9)

        # SQL check constraint (lookback_weeks >= 8)
        with mute_logger('odoo.sql_db'), self.assertRaises(Exception), self.cr.savepoint():
            self.env['ai.forecast.model'].create({
                'title': 'Invalid Lookback',
                'lookback_weeks': 2,
            })

        with self.assertRaises(UserError):
            draft = self.env['ai.forecast.model'].create({'title': 'Untrained'})
            draft.action_activate()

    def test_04_v2_rebalancing_drift_whatif_and_memo(self):
        # Create a secondary warehouse with excess stock on SKU-01
        secondary_wh = self.env['stock.warehouse'].create({
            'name': 'Secondary Distribution Hub',
            'code': 'HUB2',
            'company_id': self.company.id,
        })
        self.env['stock.quant']._update_available_quantity(
            self.products[0], secondary_wh.lot_stock_id, 120.0
        )

        model = self.env['ai.forecast.model'].create({
            'title': 'v2.0 Champion Model',
            'algorithm': 'ridge',
            'warehouse_id': self.warehouse.id,
            'lookback_weeks': 26,
            'horizon_weeks': 6,
            'service_level': '0.95',
        })
        model.action_train_model()
        model.action_activate()
        model.action_run_forecasts()

        # 1. Verify Drift Health Monitor (PSI)
        self.assertIn(model.drift_status, ('healthy', 'warning', 'drifted'))
        self.assertGreaterEqual(model.psi_score, 0.0)
        self.assertTrue(model.drift_summary)

        # 2. Verify Multi-Warehouse Rebalancing Detection & Internal Transfer
        f1 = model.forecast_ids.filtered(lambda f: f.product_id == self.products[0])
        self.assertEqual(f1.rebalance_source_warehouse_id, secondary_wh)
        self.assertGreater(f1.rebalance_available_qty, 0)
        self.assertGreater(f1.rebalance_savings_amount, 0)
        orig_order_qty = f1.recommended_order_qty
        f1.action_create_internal_transfer()
        self.assertTrue(f1.transfer_picking_id)
        self.assertIn(f1.transfer_picking_id.state, ('confirmed', 'assigned'))
        self.assertLess(f1.recommended_order_qty, orig_order_qty)

        # 3. Verify Interactive What-If Scenario Simulator RPC
        sim = self.env['ai.forecast.dashboard'].action_run_what_if(
            lead_time_delta_days=7,
            service_level='0.99',
            demand_lift_pct=35.0,
        )
        self.assertIn('portfolio', sim)
        self.assertGreaterEqual(
            sim['portfolio']['sim_working_capital'],
            sim['portfolio']['base_working_capital'],
        )
        self.assertIn(f1.id, sim['per_sku'])

        # 4. Verify Executive AI Memo Generator RPC
        memo_res = self.env['ai.forecast.dashboard'].action_generate_memo()
        self.assertEqual(memo_res['status'], 'ok')
        self.assertEqual(memo_res['provider'], 'deterministic')
        self.assertIn('Executive Supply-Chain Briefing', memo_res['memo'])
