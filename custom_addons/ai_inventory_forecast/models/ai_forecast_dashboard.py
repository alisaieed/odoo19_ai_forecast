import json

from odoo import api, models, _


ALGO_LABELS = {
    'gbr': 'Gradient Boosting',
    'rf': 'Random Forest',
    'ridge': 'Ridge (Fourier)',
}

CLUSTER_LABELS = {
    'star': 'Star Mover',
    'seasonal': 'Seasonal Spiker',
    'steady': 'Steady Core',
    'lumpy': 'Lumpy / Long-Tail',
}


class AiForecastDashboard(models.AbstractModel):
    _name = 'ai.forecast.dashboard'
    _description = 'AI Demand Forecast Command Center RPC Service'

    @api.model
    def get_dashboard_data(self, risk_filter='all', selected_forecast_id=False):
        """Return complete JSON payload for the custom OWL Forecast Command Center."""
        company = self.env.company
        ModelReg = self.env['ai.forecast.model']
        Forecast = self.env['ai.demand.forecast']

        champion = ModelReg.search(
            [('company_id', '=', company.id), ('state', '=', 'active')],
            limit=1,
        ) or ModelReg.search(
            [('company_id', '=', company.id), ('state', '=', 'trained')],
            limit=1,
        )

        if not champion:
            return {
                'has_model': False,
                'currency_symbol': company.currency_id.symbol or '$',
                'kpis': {},
                'forecasts': [],
                'selected_forecast': False,
                'abc_xyz_matrix': {},
                'feature_importances': [],
                'benchmark': [],
                'cluster_distribution': [],
            }

        all_forecasts = Forecast.search(
            [('model_id', '=', champion.id)],
            order='stockout_risk_score desc, forecast_total_qty desc',
        )

        # KPI aggregation
        critical_recs = all_forecasts.filtered(lambda f: f.risk_level == 'critical')
        high_recs = all_forecasts.filtered(lambda f: f.risk_level == 'high')
        suggested_recs = all_forecasts.filtered(lambda f: f.replenishment_state == 'suggested')
        total_forecast_units = sum(all_forecasts.mapped('forecast_total_qty'))
        total_suggested_cost = sum(suggested_recs.mapped('estimated_order_cost'))
        avg_dos = (
            sum(min(f.days_of_supply, 180.0) for f in all_forecasts) / len(all_forecasts)
            if all_forecasts
            else 0.0
        )

        # ABC/XYZ 3x3 Matrix
        matrix = {}
        for abc in ('A', 'B', 'C'):
            for xyz in ('X', 'Y', 'Z'):
                key = f"{abc}{xyz}"
                recs = all_forecasts.filtered(lambda f, k=key: f.abc_xyz == k)
                matrix[key] = {
                    'count': len(recs),
                    'critical': len(recs.filtered(lambda f: f.risk_level in ('critical', 'high'))),
                    'forecast_qty': round(sum(recs.mapped('forecast_total_qty')), 0),
                }

        # Behavioral cluster breakdown
        cluster_dist = []
        for ckey, clabel in CLUSTER_LABELS.items():
            crecs = all_forecasts.filtered(lambda f, k=ckey: f.behavior_cluster == k)
            cluster_dist.append({
                'key': ckey,
                'label': clabel,
                'count': len(crecs),
                'pct': round((len(crecs) / len(all_forecasts)) * 100.0, 1) if all_forecasts else 0.0,
            })

        # Filtered list for table
        if risk_filter in ('critical', 'high', 'medium', 'low'):
            filtered = all_forecasts.filtered(lambda f: f.risk_level == risk_filter)
        elif risk_filter == 'suggested':
            filtered = suggested_recs
        else:
            filtered = all_forecasts

        forecast_rows = []
        for f in filtered:
            forecast_rows.append({
                'id': f.id,
                'name': f.name,
                'product_id': f.product_id.id,
                'product_name': f.product_id.display_name,
                'category': f.categ_id.name or '',
                'abc_xyz': f.abc_xyz,
                'cluster': CLUSTER_LABELS.get(f.behavior_cluster, f.behavior_cluster),
                'qty_on_hand': round(f.qty_on_hand, 1),
                'qty_incoming': round(f.qty_incoming, 1),
                'forecast_weekly_avg': round(f.forecast_weekly_avg, 1),
                'forecast_total_qty': round(f.forecast_total_qty, 0),
                'demand_trend_pct': round(f.demand_trend_pct, 1),
                'ai_safety_stock': round(f.ai_safety_stock, 0),
                'ai_reorder_point': round(f.ai_reorder_point, 0),
                'recommended_order_qty': round(f.recommended_order_qty, 0),
                'estimated_order_cost': round(f.estimated_order_cost, 2),
                'days_of_supply': round(f.days_of_supply, 1),
                'stockout_date': str(f.stockout_date) if f.stockout_date else '',
                'stockout_risk_score': round(f.stockout_risk_score, 1),
                'risk_level': f.risk_level,
                'replenishment_state': f.replenishment_state,
                'purchase_order_name': f.purchase_order_id.name or '',
                'purchase_order_id': f.purchase_order_id.id or False,
                'has_orderpoint': bool(f.orderpoint_id),
            })

        # Selected forecast detailed time-series for interactive SVG chart
        selected = False
        if selected_forecast_id:
            selected = all_forecasts.filtered(lambda f: f.id == int(selected_forecast_id))[:1]
        if not selected:
            selected = filtered[:1] or all_forecasts[:1]

        selected_payload = False
        if selected:
            series = []
            for ln in selected.line_ids:
                series.append({
                    'label': ln.period_label,
                    'date': str(ln.period_start),
                    'type': ln.line_type,
                    'actual': round(ln.actual_qty, 2) if ln.line_type == 'historical' else None,
                    'predicted': round(ln.predicted_qty, 2),
                    'lower': round(ln.lower_bound, 2),
                    'upper': round(ln.upper_bound, 2),
                })
            selected_payload = {
                'id': selected.id,
                'product_name': selected.product_id.display_name,
                'abc_xyz': selected.abc_xyz,
                'cluster': CLUSTER_LABELS.get(selected.behavior_cluster, selected.behavior_cluster),
                'risk_level': selected.risk_level,
                'stockout_risk_score': round(selected.stockout_risk_score, 1),
                'days_of_supply': round(selected.days_of_supply, 1),
                'demand_trend_pct': round(selected.demand_trend_pct, 1),
                'ai_safety_stock': round(selected.ai_safety_stock, 0),
                'ai_reorder_point': round(selected.ai_reorder_point, 0),
                'recommended_order_qty': round(selected.recommended_order_qty, 0),
                'explanation_text': selected.explanation_text or '',
                'top_driver_summary': selected.top_driver_summary or '',
                'series': series,
            }

        try:
            feature_importances = json.loads(champion.feature_importance_json or '[]')[:6]
        except ValueError:
            feature_importances = []

        try:
            benchmark_raw = json.loads(champion.benchmark_json or '[]')
            benchmark = [
                {
                    **row,
                    'label': ALGO_LABELS.get(row.get('algorithm'), row.get('algorithm')),
                    'is_winner': row.get('algorithm') == champion.selected_algorithm,
                }
                for row in benchmark_raw
            ]
        except ValueError:
            benchmark = []

        return {
            'has_model': True,
            'currency_symbol': company.currency_id.symbol or '$',
            'model': {
                'id': champion.id,
                'name': champion.name,
                'title': champion.title,
                'state': champion.state,
                'algorithm_label': ALGO_LABELS.get(champion.selected_algorithm, champion.selected_algorithm or ''),
                'mape': round(champion.mape, 2),
                'mae': round(champion.mae, 2),
                'rmse': round(champion.rmse, 2),
                'r2_score': round(champion.r2_score, 3),
                'training_samples': champion.training_samples,
                'product_count': champion.product_count,
                'horizon_weeks': champion.horizon_weeks,
                'service_level': f"{int(float(champion.service_level) * 100)}%",
                'trained_at': champion.trained_at.strftime('%Y-%m-%d %H:%M') if champion.trained_at else '',
            },
            'kpis': {
                'total_skus': len(all_forecasts),
                'critical_count': len(critical_recs),
                'high_count': len(high_recs),
                'suggested_count': len(suggested_recs),
                'suggested_cost': round(total_suggested_cost, 2),
                'total_forecast_units': round(total_forecast_units, 0),
                'avg_dos': round(avg_dos, 1),
            },
            'forecasts': forecast_rows,
            'selected_forecast': selected_payload,
            'abc_xyz_matrix': matrix,
            'feature_importances': feature_importances,
            'benchmark': benchmark,
            'cluster_distribution': cluster_dist,
        }

    @api.model
    def action_retrain_champion(self):
        company = self.env.company
        champion = self.env['ai.forecast.model'].search(
            [('company_id', '=', company.id), ('state', 'in', ('active', 'trained'))],
            order='state asc, id desc',
            limit=1,
        )
        if not champion:
            champion = self.env['ai.forecast.model'].create({
                'title': 'Weekly Demand Forecaster',
                'algorithm': 'auto',
            })
        champion.action_train_model()
        if champion.state != 'active':
            champion.action_activate()
        champion.action_run_forecasts()
        return {'status': 'ok', 'model_id': champion.id}

    @api.model
    def action_create_rfq_for_forecast(self, forecast_id):
        forecast = self.env['ai.demand.forecast'].browse(int(forecast_id)).exists()
        if not forecast:
            return {'status': 'error', 'message': _('Forecast record not found.')}
        forecast.action_create_rfq()
        return {
            'status': 'ok',
            'po_id': forecast.purchase_order_id.id,
            'po_name': forecast.purchase_order_id.name,
        }

    @api.model
    def action_sync_orderpoint_for_forecast(self, forecast_id):
        forecast = self.env['ai.demand.forecast'].browse(int(forecast_id)).exists()
        if not forecast:
            return {'status': 'error', 'message': _('Forecast record not found.')}
        forecast.action_apply_reorder_rule()
        return {'status': 'ok'}
