from odoo import api, fields, models, _


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    ai_forecast_count = fields.Integer(
        string='AI Forecasts',
        compute='_compute_ai_forecast_metrics',
    )
    ai_abc_xyz = fields.Char(
        string='AI ABC/XYZ',
        compute='_compute_ai_forecast_metrics',
    )
    ai_risk_level = fields.Selection(
        selection=[
            ('critical', 'Critical'),
            ('high', 'High'),
            ('medium', 'Medium'),
            ('low', 'Low'),
        ],
        string='AI Stockout Risk',
        compute='_compute_ai_forecast_metrics',
    )
    ai_stockout_risk_score = fields.Float(
        string='Risk Score',
        compute='_compute_ai_forecast_metrics',
    )
    ai_safety_stock = fields.Float(
        string='AI Safety Stock',
        compute='_compute_ai_forecast_metrics',
    )
    ai_days_of_supply = fields.Float(
        string='AI Days of Supply',
        compute='_compute_ai_forecast_metrics',
    )

    def _compute_ai_forecast_metrics(self):
        Forecast = self.env['ai.demand.forecast']
        active_model = self.env['ai.forecast.model'].search(
            [('company_id', '=', self.env.company.id), ('state', '=', 'active')],
            limit=1,
        )
        for tmpl in self:
            domain = [('product_tmpl_id', '=', tmpl.id)]
            all_forecasts = Forecast.search(domain)
            tmpl.ai_forecast_count = len(all_forecasts)

            latest = (
                all_forecasts.filtered(lambda f: f.model_id == active_model)[:1]
                if active_model
                else all_forecasts[:1]
            )
            if latest:
                tmpl.ai_abc_xyz = latest.abc_xyz
                tmpl.ai_risk_level = latest.risk_level
                tmpl.ai_stockout_risk_score = latest.stockout_risk_score
                tmpl.ai_safety_stock = latest.ai_safety_stock
                tmpl.ai_days_of_supply = latest.days_of_supply
            else:
                tmpl.ai_abc_xyz = False
                tmpl.ai_risk_level = False
                tmpl.ai_stockout_risk_score = 0.0
                tmpl.ai_safety_stock = 0.0
                tmpl.ai_days_of_supply = 0.0

    def action_view_ai_forecasts(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('AI Demand Forecasts'),
            'res_model': 'ai.demand.forecast',
            'view_mode': 'list,form,graph,pivot',
            'domain': [('product_tmpl_id', '=', self.id)],
        }
