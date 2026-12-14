from collections import defaultdict

from odoo import Command, api, fields, models, _
from odoo.exceptions import UserError


class AiReplenishmentWizard(models.TransientModel):
    _name = 'ai.replenishment.wizard'
    _description = 'Batch AI Replenishment RFQ Generator'

    model_id = fields.Many2one(
        'ai.forecast.model',
        string='ML Forecast Model',
        required=True,
        default=lambda self: self._default_model_id(),
    )
    min_risk_level = fields.Selection(
        selection=[
            ('critical', 'Critical Risk Only'),
            ('high', 'Critical & High Risk'),
            ('all', 'All Suggested Replenishments'),
        ],
        string='Include Risk Levels',
        required=True,
        default='high',
    )
    sync_reorder_rules = fields.Boolean(
        string='Also Sync Native Odoo Reorder Rules',
        default=True,
        help="Updates stock.warehouse.orderpoint min/max quantities with AI recommendations.",
    )
    forecast_ids = fields.Many2many(
        'ai.demand.forecast',
        string='SKUs to Replenish',
        compute='_compute_forecast_ids',
        store=True,
        readonly=False,
    )
    sku_count = fields.Integer(string='Selected SKUs', compute='_compute_summary')
    total_units = fields.Float(string='Total Order Units', compute='_compute_summary')
    total_estimated_cost = fields.Monetary(
        string='Total Est. Cost',
        compute='_compute_summary',
        currency_field='currency_id',
    )
    currency_id = fields.Many2one(
        related='model_id.company_id.currency_id',
        readonly=True,
    )

    def _default_model_id(self):
        return self.env['ai.forecast.model'].search(
            [('company_id', '=', self.env.company.id), ('state', '=', 'active')],
            limit=1,
        )

    @api.depends('model_id', 'min_risk_level')
    def _compute_forecast_ids(self):
        Forecast = self.env['ai.demand.forecast']
        for wiz in self:
            if not wiz.model_id:
                wiz.forecast_ids = [Command.clear()]
                continue
            domain = [
                ('model_id', '=', wiz.model_id.id),
                ('replenishment_state', '=', 'suggested'),
                ('recommended_order_qty', '>', 0),
            ]
            if wiz.min_risk_level == 'critical':
                domain.append(('risk_level', '=', 'critical'))
            elif wiz.min_risk_level == 'high':
                domain.append(('risk_level', 'in', ('critical', 'high')))
            wiz.forecast_ids = Forecast.search(domain)

    @api.depends('forecast_ids')
    def _compute_summary(self):
        for wiz in self:
            wiz.sku_count = len(wiz.forecast_ids)
            wiz.total_units = sum(wiz.forecast_ids.mapped('recommended_order_qty'))
            wiz.total_estimated_cost = sum(wiz.forecast_ids.mapped('estimated_order_cost'))

    def action_generate_rfqs(self):
        """Group selected AI forecast suggestions by preferred vendor and create consolidated RFQs."""
        self.ensure_one()
        if not self.forecast_ids:
            raise UserError(_('No eligible SKU suggestions selected for replenishment.'))

        vendor_buckets = defaultdict(list)
        for forecast in self.forecast_ids:
            vendor, unit_price = forecast._get_preferred_vendor()
            vendor_buckets[vendor].append((forecast, unit_price))

        PurchaseOrder = self.env['purchase.order']
        created_pos = PurchaseOrder

        for vendor, items in vendor_buckets.items():
            order_lines = []
            origins = []
            for forecast, unit_price in items:
                order_lines.append(Command.create({
                    'product_id': forecast.product_id.id,
                    'name': f"[AI Replenishment] {forecast.product_id.display_name}",
                    'product_qty': forecast.recommended_order_qty,
                    'product_uom_id': forecast.product_id.uom_id.id,
                    'price_unit': unit_price,
                    'date_planned': fields.Datetime.now(),
                }))
                origins.append(forecast.name)

            po = PurchaseOrder.create({
                'partner_id': vendor.id,
                'company_id': self.model_id.company_id.id,
                'origin': ', '.join(origins[:5]),
                'order_line': order_lines,
            })
            created_pos |= po

            for forecast, _price in items:
                forecast.write({
                    'purchase_order_id': po.id,
                    'replenishment_state': 'ordered',
                })
                if self.sync_reorder_rules:
                    forecast.action_apply_reorder_rule()

        return {
            'type': 'ir.actions.act_window',
            'name': _('Generated AI Replenishment RFQs'),
            'res_model': 'purchase.order',
            'view_mode': 'list,form',
            'domain': [('id', 'in', created_pos.ids)],
        }
