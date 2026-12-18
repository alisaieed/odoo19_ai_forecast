import json
from collections import defaultdict
from datetime import timedelta

from odoo import Command, api, fields, models, _
from odoo.exceptions import UserError, ValidationError

from ..ml import forecasting as ml_engine


ALGO_LABELS = {
    'gbr': 'Gradient Boosting Regressor',
    'rf': 'Random Forest Regressor',
    'ridge': 'Ridge Regression (Fourier)',
}


class AiForecastModel(models.Model):
    _name = 'ai.forecast.model'
    _description = 'AI Demand Forecast Model Registry'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc, id desc'

    name = fields.Char(
        string='Model Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
        tracking=True,
    )
    title = fields.Char(
        string='Model Name',
        required=True,
        default='Weekly Demand Forecaster',
        tracking=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    warehouse_id = fields.Many2one(
        'stock.warehouse',
        string='Target Warehouse',
        domain="[('company_id', '=', company_id)]",
        help="Leave empty to forecast across all company warehouses.",
    )
    algorithm = fields.Selection(
        selection=[
            ('auto', 'AutoML Arena (Benchmark All)'),
            ('gbr', 'Gradient Boosting Regressor'),
            ('rf', 'Random Forest Regressor'),
            ('ridge', 'Ridge Regression (Fourier)'),
        ],
        string='Algorithm Strategy',
        required=True,
        default='auto',
        tracking=True,
    )
    selected_algorithm = fields.Selection(
        selection=[
            ('gbr', 'Gradient Boosting Regressor'),
            ('rf', 'Random Forest Regressor'),
            ('ridge', 'Ridge Regression (Fourier)'),
        ],
        string='Winning Algorithm',
        readonly=True,
        tracking=True,
    )
    state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('trained', 'Trained'),
            ('active', 'Active Champion'),
            ('archived', 'Archived'),
        ],
        string='Status',
        required=True,
        default='draft',
        tracking=True,
        index=True,
    )
    lookback_weeks = fields.Integer(
        string='Lookback History (Weeks)',
        default=78,
        required=True,
        help="Number of historical weeks of sales orders used for training.",
    )
    horizon_weeks = fields.Integer(
        string='Forecast Horizon (Weeks)',
        default=8,
        required=True,
        help="Number of future weeks to forecast.",
    )
    service_level = fields.Selection(
        selection=[
            ('0.90', '90% (Standard)'),
            ('0.95', '95% (High - Recommended)'),
            ('0.98', '98% (Critical)'),
            ('0.99', '99% (Mission-Critical)'),
        ],
        string='Target Service Level',
        required=True,
        default='0.95',
    )

    # Evaluation Metrics
    mape = fields.Float(string='sMAPE (%)', digits=(6, 2), readonly=True)
    mae = fields.Float(string='MAE (Units)', digits=(10, 3), readonly=True)
    rmse = fields.Float(string='RMSE (Units)', digits=(10, 3), readonly=True)
    r2_score = fields.Float(string='R² Score', digits=(6, 4), readonly=True)
    training_samples = fields.Integer(string='Training Samples', readonly=True)
    product_count = fields.Integer(string='SKUs Trained', readonly=True)
    training_duration_sec = fields.Float(string='Train Time (s)', digits=(8, 3), readonly=True)
    trained_at = fields.Datetime(string='Last Trained At', readonly=True)

    # Explainability & Artifacts
    feature_importance_json = fields.Text(string='Feature Importances (JSON)', readonly=True)
    benchmark_json = fields.Text(string='AutoML Benchmark (JSON)', readonly=True)
    top_features_summary = fields.Char(
        string='Top Predictive Drivers',
        compute='_compute_top_features_summary',
        store=True,
    )
    model_binary = fields.Binary(string='Serialized ML Artifact', attachment=True, readonly=True)
    model_filename = fields.Char(string='Artifact Filename', readonly=True)

    # v2.0 Model Drift & Health Monitor
    psi_score = fields.Float(string='Drift PSI', digits=(6, 4), readonly=True)
    recent_rmse = fields.Float(string='Recent 4w RMSE', digits=(10, 3), readonly=True)
    drift_ratio = fields.Float(string='Error Drift Ratio', digits=(6, 2), readonly=True, default=1.0)
    drift_status = fields.Selection(
        selection=[
            ('healthy', 'Healthy'),
            ('warning', 'Moderate Shift'),
            ('drifted', 'Drift Detected'),
        ],
        string='Drift Health',
        default='healthy',
        readonly=True,
        tracking=True,
    )
    drift_summary = fields.Char(string='Drift Diagnostics', readonly=True)
    last_drift_check = fields.Datetime(string='Last Drift Check', readonly=True)

    # v2.0 Executive Supply-Chain AI Memo
    executive_memo = fields.Text(string='Executive AI Briefing', readonly=True)
    executive_memo_provider = fields.Char(string='Briefing Provider', readonly=True)
    executive_memo_at = fields.Datetime(string='Briefing Generated At', readonly=True)

    forecast_ids = fields.One2many('ai.demand.forecast', 'model_id', string='Product Forecasts')
    forecast_count = fields.Integer(string='Forecasts', compute='_compute_counts')
    critical_count = fields.Integer(string='Critical SKUs', compute='_compute_counts')
    suggested_rfq_count = fields.Integer(string='Suggested RFQs', compute='_compute_counts')
    rebalance_count = fields.Integer(string='Rebalance Opportunities', compute='_compute_counts')

    _lookback_positive = models.Constraint(
        'CHECK(lookback_weeks >= 8 AND lookback_weeks <= 260)',
        'Lookback history must be between 8 and 260 weeks.',
    )
    _horizon_positive = models.Constraint(
        'CHECK(horizon_weeks >= 1 AND horizon_weeks <= 52)',
        'Forecast horizon must be between 1 and 52 weeks.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ai.forecast.model') or _('New')
        return super().create(vals_list)

    @api.depends('feature_importance_json')
    def _compute_top_features_summary(self):
        for rec in self:
            if not rec.feature_importance_json:
                rec.top_features_summary = False
                continue
            try:
                items = json.loads(rec.feature_importance_json)[:3]
                rec.top_features_summary = ', '.join(
                    f"{item['label']} ({item['importance']:.1f}%)" for item in items
                )
            except (ValueError, KeyError, TypeError):
                rec.top_features_summary = False

    def _compute_counts(self):
        for rec in self:
            forecasts = rec.forecast_ids
            rec.forecast_count = len(forecasts)
            rec.critical_count = len(forecasts.filtered(lambda f: f.risk_level == 'critical'))
            rec.suggested_rfq_count = len(
                forecasts.filtered(lambda f: f.replenishment_state == 'suggested')
            )
            rec.rebalance_count = len(
                forecasts.filtered(lambda f: f.rebalance_available_qty > 0 and not f.transfer_picking_id)
            )

    @api.constrains('lookback_weeks', 'horizon_weeks')
    def _check_weeks_bounds(self):
        for rec in self:
            if rec.lookback_weeks < 8 or rec.lookback_weeks > 260:
                raise ValidationError(_('Lookback history must be between 8 and 260 weeks.'))
            if rec.horizon_weeks < 1 or rec.horizon_weeks > 52:
                raise ValidationError(_('Forecast horizon must be between 1 and 52 weeks.'))

    def _get_week_monday(self, dt_date):
        return dt_date - timedelta(days=dt_date.weekday())

    def _extract_weekly_sales_series(self):
        """Aggregate confirmed sales order lines into aligned weekly demand buckets per storable product."""
        self.ensure_one()
        today = fields.Date.context_today(self)
        end_monday = self._get_week_monday(today)
        start_monday = end_monday - timedelta(weeks=self.lookback_weeks - 1)
        all_weeks = [start_monday + timedelta(weeks=i) for i in range(self.lookback_weeks)]

        domain = [
            ('order_id.state', 'in', ('sale', 'done')),
            ('order_id.company_id', '=', self.company_id.id),
            ('order_id.date_order', '>=', fields.Datetime.to_datetime(start_monday)),
            ('product_id.is_storable', '=', True),
        ]
        if self.warehouse_id:
            domain.append(('order_id.warehouse_id', '=', self.warehouse_id.id))

        lines = self.env['sale.order.line'].search(domain)
        if not lines:
            raise UserError(
                _('No confirmed sales order history found for storable products in the last %s weeks.')
                % self.lookback_weeks
            )

        bucket_qty = defaultdict(lambda: defaultdict(float))
        product_revenue = defaultdict(float)
        for line in lines:
            if not line.product_id or not line.order_id.date_order:
                continue
            order_date = fields.Date.to_date(line.order_id.date_order)
            wk = self._get_week_monday(order_date)
            if wk < start_monday or wk > end_monday:
                continue
            pid = line.product_id.id
            bucket_qty[pid][wk] += max(0.0, line.product_uom_qty)
            product_revenue[pid] += max(0.0, line.price_subtotal)

        series_map = {}
        for pid, wk_map in bucket_qty.items():
            qtys = [wk_map.get(w, 0.0) for w in all_weeks]
            # Trim leading empty weeks only if product started selling later, keeping >= 12 weeks
            first_nonzero = next((i for i, q in enumerate(qtys) if q > 0), 0)
            if len(qtys) - first_nonzero >= 12:
                used_weeks = all_weeks[first_nonzero:]
                used_qtys = qtys[first_nonzero:]
            else:
                used_weeks = all_weeks
                used_qtys = qtys

            if sum(used_qtys) > 0:
                series_map[pid] = {
                    'weeks': used_weeks,
                    'qtys': used_qtys,
                    'revenue': product_revenue[pid],
                }

        if not series_map:
            raise UserError(_('No valid weekly sales series could be constructed for training.'))
        return series_map

    def action_train_model(self):
        """Train (and benchmark if AutoML) the scikit-learn demand forecasting model."""
        for rec in self:
            series_map = rec._extract_weekly_sales_series()
            try:
                result = ml_engine.train_demand_model(series_map, algorithm=rec.algorithm)
            except ValueError as err:
                raise UserError(str(err)) from err

            rec.write({
                'model_binary': result['model_binary'],
                'model_filename': f"{rec.name}_{result['selected_algorithm']}.joblib",
                'selected_algorithm': result['selected_algorithm'],
                'mape': result['mape'],
                'mae': result['mae'],
                'rmse': result['rmse'],
                'r2_score': result['r2_score'],
                'training_samples': result['training_samples'],
                'product_count': result['product_count'],
                'training_duration_sec': result['training_duration_sec'],
                'trained_at': fields.Datetime.now(),
                'benchmark_json': json.dumps(result['benchmark'], indent=2),
                'feature_importance_json': json.dumps(result['feature_importances'], indent=2),
                'state': 'trained' if rec.state == 'draft' else rec.state,
            })

            algo_name = ALGO_LABELS.get(result['selected_algorithm'], result['selected_algorithm'])
            rec.message_post(
                body=_(
                    "ML Model trained successfully using <b>%s</b> on <b>%s</b> samples (%s SKUs) in %.2fs.<br/>"
                    "Holdout Metrics — sMAPE: <b>%.2f%%</b> | RMSE: <b>%.3f</b> | R²: <b>%.4f</b>"
                )
                % (
                    algo_name,
                    result['training_samples'],
                    result['product_count'],
                    result['training_duration_sec'],
                    result['mape'],
                    result['rmse'],
                    result['r2_score'],
                )
            )
        return True

    def action_activate(self):
        """Promote this trained model to Active Champion for its company."""
        for rec in self:
            if not rec.model_binary:
                raise UserError(_('Please train the model before activating it as Champion.'))
            others = self.search([
                ('company_id', '=', rec.company_id.id),
                ('state', '=', 'active'),
                ('id', '!=', rec.id),
            ])
            if others:
                others.write({'state': 'trained'})
            rec.state = 'active'
            rec.message_post(body=_('Model promoted to <b>Active Champion</b>.'))
        return True

    def action_archive_model(self):
        self.write({'state': 'archived'})
        return True

    def action_run_forecasts(self):
        """Generate per-SKU demand forecasts, ABC/XYZ clusters, safety stock, and risk scores."""
        Forecast = self.env['ai.demand.forecast']
        today = fields.Date.context_today(self)

        for rec in self:
            if not rec.model_binary:
                raise UserError(_('Please train the model before running forecasts.'))

            artifact = ml_engine.load_artifact(rec.model_binary)
            series_map = rec._extract_weekly_sales_series()
            products = self.env['product.product'].browse(list(series_map.keys())).exists()

            # Compute forecasts for each SKU
            raw_results = {}
            summary_for_clustering = []
            for product in products:
                sdata = series_map[product.id]
                fres = ml_engine.forecast_product_series(
                    artifact,
                    product.id,
                    sdata['weeks'],
                    sdata['qtys'],
                    horizon_weeks=rec.horizon_weeks,
                )
                raw_results[product.id] = fres
                annual_rev = sdata['revenue'] * (52.0 / max(len(sdata['weeks']), 1))
                summary_for_clustering.append({
                    'product_id': product.id,
                    'annual_revenue': annual_rev,
                    'cv': fres['cv'],
                    'trend_pct': fres['demand_trend_pct'],
                    'seasonality_strength': fres['seasonality_strength'],
                })

            clusters = ml_engine.compute_abc_xyz_and_clusters(summary_for_clustering)

            # Remove previous forecasts for this model to keep clean snapshot
            rec.forecast_ids.unlink()

            # Discover company warehouses for Multi-Warehouse Rebalancing
            all_warehouses = self.env['stock.warehouse'].search(
                [('company_id', '=', rec.company_id.id)], order='id asc'
            )
            target_wh = rec.warehouse_id or all_warehouses[:1]
            other_warehouses = all_warehouses.filtered(lambda w: w.id != target_wh.id) if target_wh else self.env['stock.warehouse']

            top_drivers = artifact.get('feature_importances', [])[:3]
            top_driver_str = ', '.join(
                f"{d['label']} ({d['importance']:.0f}%)" for d in top_drivers
            )

            created_forecasts = Forecast
            for product in products:
                fres = raw_results[product.id]
                cls_info = clusters[product.id]

                # Warehouse-aware stock quantities (for target warehouse when multi-warehouse exists)
                prod_ctx = product.with_context(
                    warehouse_id=target_wh.id if target_wh else False
                )
                qty_on_hand = prod_ctx.qty_available
                qty_incoming = prod_ctx.incoming_qty

                # Supplier lead time
                seller = product.seller_ids[:1]
                lead_time_days = seller.delay if seller and seller.delay > 0 else 7

                risk = ml_engine.compute_inventory_risk(
                    qty_on_hand=qty_on_hand,
                    qty_incoming=qty_incoming,
                    lead_time_days=lead_time_days,
                    forecast_weekly_avg=fres['forecast_weekly_avg'],
                    forecast_total_qty=fres['forecast_total_qty'],
                    resid_std=fres['resid_std'],
                    horizon_weeks=rec.horizon_weeks,
                    service_level=rec.service_level,
                    today=today,
                )

                # Multi-Warehouse Excess Stock Rebalancing check
                unit_cost = product.standard_price or (seller.price if seller else 0.0)
                rebal_wh = False
                rebal_qty = 0.0
                if risk['recommended_order_qty'] > 0 and other_warehouses:
                    best_excess = 0.0
                    # Keep a small reserve at the donor warehouse
                    donor_reserve = max(10.0, round(fres['forecast_weekly_avg'] * 0.5, 0))
                    for owh in other_warehouses:
                        o_qty = product.with_context(warehouse_id=owh.id).qty_available
                        excess = max(0.0, float(int(o_qty - donor_reserve)))
                        if excess > best_excess:
                            best_excess = excess
                            rebal_wh = owh
                    if rebal_wh and best_excess >= 5.0:
                        rebal_qty = min(risk['recommended_order_qty'], best_excess)

                rebal_savings = round(rebal_qty * unit_cost, 2)

                trend_dir = 'growing' if fres['demand_trend_pct'] > 5 else (
                    'declining' if fres['demand_trend_pct'] < -5 else 'stable'
                )
                rebal_note = (
                    f" Multi-warehouse rebalancing found {rebal_qty:.0f} excess units in {rebal_wh.name} "
                    f"(potential transfer savings: {rebal_savings:,.0f})."
                    if rebal_wh and rebal_qty > 0
                    else ""
                )
                explanation = (
                    f"SKU classified as {cls_info['abc_class']}{cls_info['xyz_class']} "
                    f"({cls_info['behavior_cluster'].title()} profile, CV={fres['cv']:.2f}). "
                    f"Demand is {trend_dir} ({fres['demand_trend_pct']:+.1f}% vs prior baseline), "
                    f"averaging {fres['forecast_weekly_avg']:.1f} units/week over the next {rec.horizon_weeks} weeks. "
                    f"With {qty_on_hand:.0f} on hand (+{qty_incoming:.0f} incoming) and a {lead_time_days}-day lead time, "
                    f"AI recommends a safety stock of {risk['ai_safety_stock']:.0f} units "
                    f"and a reorder point of {risk['ai_reorder_point']:.0f} units.{rebal_note}"
                )

                line_commands = []
                for hrow in fres['historical_rows']:
                    iso = hrow['period_start'].isocalendar()
                    line_commands.append(Command.create({
                        'period_start': hrow['period_start'],
                        'period_label': f"{iso[0]}-W{iso[1]:02d}",
                        'line_type': 'historical',
                        'actual_qty': hrow['actual_qty'],
                        'predicted_qty': hrow['predicted_qty'],
                        'lower_bound': hrow['lower_bound'],
                        'upper_bound': hrow['upper_bound'],
                    }))
                for frow in fres['forecast_rows']:
                    iso = frow['period_start'].isocalendar()
                    line_commands.append(Command.create({
                        'period_start': frow['period_start'],
                        'period_label': f"{iso[0]}-W{iso[1]:02d}",
                        'line_type': 'forecast',
                        'actual_qty': 0.0,
                        'predicted_qty': frow['predicted_qty'],
                        'lower_bound': frow['lower_bound'],
                        'upper_bound': frow['upper_bound'],
                    }))

                repl_state = 'suggested' if risk['recommended_order_qty'] > 0 else 'not_needed'

                created_forecasts |= Forecast.create({
                    'model_id': rec.id,
                    'product_id': product.id,
                    'warehouse_id': target_wh.id if target_wh else False,
                    'company_id': rec.company_id.id,
                    'abc_class': cls_info['abc_class'],
                    'xyz_class': cls_info['xyz_class'],
                    'behavior_cluster': cls_info['behavior_cluster'],
                    'qty_on_hand': qty_on_hand,
                    'qty_incoming': qty_incoming,
                    'lead_time_days': lead_time_days,
                    'avg_weekly_demand': fres['avg_weekly_demand'],
                    'demand_trend_pct': fres['demand_trend_pct'],
                    'forecast_total_qty': fres['forecast_total_qty'],
                    'forecast_weekly_avg': fres['forecast_weekly_avg'],
                    'ai_safety_stock': risk['ai_safety_stock'],
                    'ai_reorder_point': risk['ai_reorder_point'],
                    'recommended_order_qty': risk['recommended_order_qty'],
                    'estimated_order_cost': round(risk['recommended_order_qty'] * unit_cost, 2),
                    'days_of_supply': risk['days_of_supply'],
                    'stockout_date': risk['stockout_date'],
                    'stockout_risk_score': risk['stockout_risk_score'],
                    'risk_level': risk['risk_level'],
                    'replenishment_state': repl_state,
                    'rebalance_source_warehouse_id': rebal_wh.id if rebal_wh and rebal_qty > 0 else False,
                    'rebalance_available_qty': rebal_qty,
                    'rebalance_savings_amount': rebal_savings,
                    'explanation_text': explanation,
                    'top_driver_summary': top_driver_str,
                    'line_ids': line_commands,
                })

            # Automatically run drift health check after forecast refresh
            rec.action_check_drift()

            rec.message_post(
                body=_(
                    "Generated <b>%s</b> SKU demand forecasts (%s critical alerts, %s rebalancing opportunities)."
                )
                % (
                    len(created_forecasts),
                    len(created_forecasts.filtered(lambda f: f.risk_level == 'critical')),
                    len(created_forecasts.filtered(lambda f: f.rebalance_available_qty > 0)),
                )
            )
        return True

    def action_check_drift(self):
        """Evaluate Population Stability Index (PSI) and rolling error drift ratio."""
        for rec in self:
            if not rec.model_binary:
                raise UserError(_('Please train the model before running a drift check.'))
            artifact = ml_engine.load_artifact(rec.model_binary)
            series_map = rec._extract_weekly_sales_series()
            drift = ml_engine.compute_population_drift(
                series_map, artifact, baseline_rmse=rec.rmse
            )
            rec.write({
                'psi_score': drift['psi_score'],
                'recent_rmse': drift['recent_rmse'],
                'drift_ratio': drift['drift_ratio'],
                'drift_status': drift['drift_status'],
                'drift_summary': drift['drift_summary'],
                'last_drift_check': fields.Datetime.now(),
            })
        return True

    def action_generate_executive_memo(self):
        """Generate an executive supply-chain briefing via pluggable LLM or deterministic engine."""
        ICP = self.env['ir.config_parameter'].sudo()
        provider = ICP.get_param('ai_inventory_forecast.llm_provider', default='auto')
        api_key = ICP.get_param('ai_inventory_forecast.gemini_api_key', default='')
        ollama_url = ICP.get_param('ai_inventory_forecast.ollama_url', default='')
        ollama_model = ICP.get_param('ai_inventory_forecast.ollama_model', default='llama3.2')

        for rec in self:
            forecasts = rec.forecast_ids
            critical = forecasts.filtered(lambda f: f.risk_level == 'critical')
            high = forecasts.filtered(lambda f: f.risk_level == 'high')
            suggested = forecasts.filtered(lambda f: f.replenishment_state == 'suggested')
            rebal = forecasts.filtered(lambda f: f.rebalance_available_qty > 0 and not f.transfer_picking_id)

            summary = {
                'currency_symbol': rec.company_id.currency_id.symbol or '$',
                'model_name': rec.name,
                'algorithm_label': ALGO_LABELS.get(rec.selected_algorithm, rec.selected_algorithm or 'AutoML'),
                'mape': round(rec.mape, 2),
                'r2_score': round(rec.r2_score, 3),
                'critical_count': len(critical),
                'high_count': len(high),
                'total_skus': len(forecasts),
                'suggested_cost': round(sum(suggested.mapped('estimated_order_cost')), 2),
                'rebalance_count': len(rebal),
                'rebalance_savings': round(sum(rebal.mapped('rebalance_savings_amount')), 2),
                'drift_status': rec.drift_status or 'healthy',
                'psi_score': round(rec.psi_score, 4),
                'top_critical_skus': [
                    {
                        'name': f.product_id.display_name,
                        'abc_xyz': f.abc_xyz,
                        'days_of_supply': round(f.days_of_supply, 1),
                        'order_qty': round(f.recommended_order_qty, 0),
                    }
                    for f in critical[:4]
                ],
            }
            res = ml_engine.generate_executive_briefing(
                summary,
                provider=provider,
                api_key=api_key,
                ollama_url=ollama_url,
                ollama_model=ollama_model,
            )
            rec.write({
                'executive_memo': res['memo'],
                'executive_memo_provider': res['provider'],
                'executive_memo_at': fields.Datetime.now(),
            })
        return True

    def action_view_forecasts(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('AI Demand Forecasts'),
            'res_model': 'ai.demand.forecast',
            'view_mode': 'list,kanban,form,pivot,graph',
            'domain': [('model_id', '=', self.id)],
            'context': {'default_model_id': self.id},
        }

    @api.model
    def _cron_retrain_and_forecast(self):
        """Scheduled weekly job: retrain active champion models and refresh all forecasts."""
        active_models = self.search([('state', '=', 'active')])
        for model_rec in active_models:
            try:
                model_rec.action_train_model()
                model_rec.action_run_forecasts()
            except Exception as exc:
                model_rec.message_post(
                    body=_("Scheduled AI retrain skipped/failed: %s") % str(exc)
                )
