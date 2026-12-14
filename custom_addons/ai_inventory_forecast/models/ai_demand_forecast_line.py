from odoo import fields, models


class AiDemandForecastLine(models.Model):
    _name = 'ai.demand.forecast.line'
    _description = 'AI Weekly Demand Forecast Line'
    _order = 'period_start asc, id asc'

    forecast_id = fields.Many2one(
        'ai.demand.forecast',
        string='Forecast',
        required=True,
        ondelete='cascade',
        index=True,
    )
    product_id = fields.Many2one(
        related='forecast_id.product_id',
        store=True,
        index=True,
    )
    model_id = fields.Many2one(
        related='forecast_id.model_id',
        store=True,
        index=True,
    )
    company_id = fields.Many2one(
        related='forecast_id.company_id',
        store=True,
        index=True,
    )
    period_start = fields.Date(string='Week Start', required=True, index=True)
    period_label = fields.Char(string='Week', required=True)
    line_type = fields.Selection(
        selection=[
            ('historical', 'Historical (Actual vs Fitted)'),
            ('forecast', 'AI Forecast'),
        ],
        string='Type',
        required=True,
        default='forecast',
    )
    actual_qty = fields.Float(string='Actual Demand', digits=(10, 2))
    predicted_qty = fields.Float(string='AI Predicted Demand', digits=(10, 2))
    lower_bound = fields.Float(string='95% Lower Bound', digits=(10, 2))
    upper_bound = fields.Float(string='95% Upper Bound', digits=(10, 2))
