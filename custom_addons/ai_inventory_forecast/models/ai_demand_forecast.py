from odoo import Command, api, fields, models, _
from odoo.exceptions import UserError


class AiDemandForecast(models.Model):
    _name = 'ai.demand.forecast'
    _description = 'AI Product Demand Forecast & Risk Assessment'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'stockout_risk_score desc, forecast_total_qty desc, id desc'

    name = fields.Char(
        string='Forecast Ref',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
    )
    model_id = fields.Many2one(
        'ai.forecast.model',
        string='ML Model',
        required=True,
        ondelete='cascade',
        index=True,
    )
    product_id = fields.Many2one(
        'product.product',
        string='Product',
        required=True,
        index=True,
    )
    product_tmpl_id = fields.Many2one(
        related='product_id.product_tmpl_id',
        store=True,
        index=True,
    )
    categ_id = fields.Many2one(
        related='product_id.categ_id',
        string='Category',
        store=True,
    )
    warehouse_id = fields.Many2one(
        'stock.warehouse',
        string='Warehouse',
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    currency_id = fields.Many2one(
        related='company_id.currency_id',
        readonly=True,
    )

    # Segmentation
    abc_class = fields.Selection(
        [('A', 'A - Top Revenue'), ('B', 'B - Mid Revenue'), ('C', 'C - Low Revenue')],
        string='ABC Class',
        required=True,
        default='B',
    )
    xyz_class = fields.Selection(
        [('X', 'X - Steady'), ('Y', 'Y - Variable'), ('Z', 'Z - Erratic')],
        string='XYZ Class',
        required=True,
        default='Y',
    )
    abc_xyz = fields.Char(
        string='ABC/XYZ',
        compute='_compute_abc_xyz',
        store=True,
        index=True,
    )
    behavior_cluster = fields.Selection(
        selection=[
            ('star', 'Star Mover'),
            ('seasonal', 'Seasonal Spiker'),
            ('steady', 'Steady Core'),
            ('lumpy', 'Long-Tail / Lumpy'),
        ],
        string='K-Means Cluster',
        default='steady',
    )

    # Inventory & Demand Metrics
    qty_on_hand = fields.Float(string='On Hand', digits='Product Unit')
    qty_incoming = fields.Float(string='Incoming', digits='Product Unit')
    lead_time_days = fields.Integer(string='Lead Time (Days)', default=7)
    avg_weekly_demand = fields.Float(string='Recent Weekly Demand', digits=(10, 2))
    demand_trend_pct = fields.Float(string='Demand Trend (%)', digits=(6, 1))
    forecast_total_qty = fields.Float(string='Forecast Horizon Qty', digits=(12, 2))
    forecast_weekly_avg = fields.Float(string='Forecast Weekly Avg', digits=(10, 2))

    # AI Replenishment & Risk
    ai_safety_stock = fields.Float(string='AI Safety Stock', digits=(10, 2))
    ai_reorder_point = fields.Float(string='AI Reorder Point', digits=(10, 2))
    recommended_order_qty = fields.Float(string='Suggested Order Qty', digits=(10, 0))
    estimated_order_cost = fields.Monetary(string='Est. Replenishment Cost', currency_field='currency_id')
    days_of_supply = fields.Float(string='Days of Supply', digits=(8, 1))
    stockout_date = fields.Date(string='Projected Stockout')
    stockout_risk_score = fields.Float(string='Stockout Risk (0-100)', digits=(5, 1))
    risk_level = fields.Selection(
        selection=[
            ('critical', 'Critical'),
            ('high', 'High'),
            ('medium', 'Medium'),
            ('low', 'Low'),
        ],
        string='Risk Level',
        required=True,
        default='low',
        index=True,
    )

    # Replenishment Execution
    replenishment_state = fields.Selection(
        selection=[
            ('not_needed', 'Healthy Stock'),
            ('suggested', 'RFQ Suggested'),
            ('ordered', 'RFQ Created'),
            ('dismissed', 'Dismissed'),
        ],
        string='Replenishment Status',
        default='not_needed',
        tracking=True,
        index=True,
    )
    purchase_order_id = fields.Many2one('purchase.order', string='Generated RFQ', readonly=True)
    orderpoint_id = fields.Many2one('stock.warehouse.orderpoint', string='Synced Reorder Rule', readonly=True)

    # v2.0 Multi-Warehouse Rebalancing
    rebalance_source_warehouse_id = fields.Many2one(
        'stock.warehouse',
        string='Rebalance Source Warehouse',
        readonly=True,
    )
    rebalance_available_qty = fields.Float(
        string='Transferable Excess Qty',
        digits=(10, 0),
        readonly=True,
    )
    rebalance_savings_amount = fields.Monetary(
        string='Est. Transfer Savings',
        currency_field='currency_id',
        readonly=True,
    )
    transfer_picking_id = fields.Many2one(
        'stock.picking',
        string='Internal Transfer',
        readonly=True,
    )

    # Explainability & Time Series
    top_driver_summary = fields.Char(string='Top ML Drivers')
    explanation_text = fields.Text(string='AI Explanation')
    line_ids = fields.One2many('ai.demand.forecast.line', 'forecast_id', string='Weekly Forecast Series')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ai.demand.forecast') or _('New')
        return super().create(vals_list)

    @api.depends('abc_class', 'xyz_class')
    def _compute_abc_xyz(self):
        for rec in self:
            rec.abc_xyz = f"{rec.abc_class or ''}{rec.xyz_class or ''}"

    def _get_preferred_vendor(self):
        self.ensure_one()
        seller = self.product_id.seller_ids[:1]
        if seller and seller.partner_id:
            return seller.partner_id, seller.price or self.product_id.standard_price or 1.0
        # Fallback to any vendor partner in the system if seller_ids is not set
        fallback = self.env['res.partner'].search([('supplier_rank', '>', 0)], limit=1)
        if fallback:
            return fallback, self.product_id.standard_price or 1.0
        raise UserError(
            _('No vendor is configured on product "%s". Please add a Vendor in the Purchase tab.')
            % self.product_id.display_name
        )

    def action_create_rfq(self):
        """Create a draft Purchase Order (RFQ) for the AI-recommended replenishment quantity."""
        PurchaseOrder = self.env['purchase.order']
        created_pos = PurchaseOrder

        for rec in self:
            if rec.recommended_order_qty <= 0:
                raise UserError(
                    _('Product "%s" does not require replenishment (Suggested Qty is 0).')
                    % rec.product_id.display_name
                )
            if rec.purchase_order_id and rec.purchase_order_id.state != 'cancel':
                raise UserError(
                    _('An active RFQ (%s) is already linked to this forecast.')
                    % rec.purchase_order_id.display_name
                )

            vendor, unit_price = rec._get_preferred_vendor()
            po_vals = {
                'partner_id': vendor.id,
                'company_id': rec.company_id.id,
                'origin': rec.name,
                'order_line': [
                    Command.create({
                        'product_id': rec.product_id.id,
                        'name': f"[AI Replenishment] {rec.product_id.display_name}",
                        'product_qty': rec.recommended_order_qty,
                        'product_uom_id': rec.product_id.uom_id.id,
                        'price_unit': unit_price,
                        'date_planned': fields.Datetime.now(),
                    })
                ],
            }
            po = PurchaseOrder.create(po_vals)
            rec.write({
                'purchase_order_id': po.id,
                'replenishment_state': 'ordered',
            })
            rec.message_post(
                body=_('Created AI Replenishment RFQ <b>%s</b> for %.0f units from %s.')
                % (po.display_name, rec.recommended_order_qty, vendor.display_name)
            )
            created_pos |= po

        if len(created_pos) == 1:
            return {
                'type': 'ir.actions.act_window',
                'name': _('AI Replenishment RFQ'),
                'res_model': 'purchase.order',
                'res_id': created_pos.id,
                'view_mode': 'form',
            }
        return True

    def action_apply_reorder_rule(self):
        """Sync AI Reorder Point & Target Max directly into native Odoo stock.warehouse.orderpoint."""
        Orderpoint = self.env['stock.warehouse.orderpoint']
        for rec in self:
            warehouse = rec.warehouse_id or self.env['stock.warehouse'].search(
                [('company_id', '=', rec.company_id.id)], limit=1
            )
            if not warehouse:
                raise UserError(_('No warehouse found for company %s.') % rec.company_id.name)

            min_qty = round(rec.ai_reorder_point, 0)
            max_qty = round(rec.ai_reorder_point + max(rec.forecast_weekly_avg * 4.0, rec.recommended_order_qty), 0)

            existing = Orderpoint.search([
                ('product_id', '=', rec.product_id.id),
                ('warehouse_id', '=', warehouse.id),
                ('company_id', '=', rec.company_id.id),
            ], limit=1)
            if existing:
                existing.write({
                    'product_min_qty': min_qty,
                    'product_max_qty': max_qty,
                })
                op = existing
            else:
                op = Orderpoint.create({
                    'product_id': rec.product_id.id,
                    'warehouse_id': warehouse.id,
                    'location_id': warehouse.lot_stock_id.id,
                    'company_id': rec.company_id.id,
                    'product_min_qty': min_qty,
                    'product_max_qty': max_qty,
                })
            rec.orderpoint_id = op.id
            rec.message_post(
                body=_('Synced AI Reorder Rule: Min=<b>%.0f</b>, Max=<b>%.0f</b> (%s).')
                % (min_qty, max_qty, warehouse.name)
            )
        return True

    def action_dismiss_suggestion(self):
        self.write({'replenishment_state': 'dismissed'})
        return True

    def action_create_internal_transfer(self):
        """Create an internal stock.picking from the excess warehouse to avoid external vendor spend."""
        Picking = self.env['stock.picking']
        created_pickings = Picking

        for rec in self:
            if not rec.rebalance_source_warehouse_id or rec.rebalance_available_qty <= 0:
                raise UserError(
                    _('No multi-warehouse excess stock is available to rebalance for "%s".')
                    % rec.product_id.display_name
                )
            if rec.transfer_picking_id and rec.transfer_picking_id.state != 'cancel':
                raise UserError(
                    _('An internal transfer (%s) is already linked to this forecast.')
                    % rec.transfer_picking_id.display_name
                )

            source_wh = rec.rebalance_source_warehouse_id
            target_wh = rec.warehouse_id or self.env['stock.warehouse'].search(
                [('company_id', '=', rec.company_id.id), ('id', '!=', source_wh.id)], limit=1
            )
            if not target_wh:
                raise UserError(_('Target warehouse not found for internal transfer.'))

            transfer_qty = min(rec.rebalance_available_qty, rec.recommended_order_qty or rec.rebalance_available_qty)
            picking = Picking.create({
                'picking_type_id': source_wh.int_type_id.id,
                'location_id': source_wh.lot_stock_id.id,
                'location_dest_id': target_wh.lot_stock_id.id,
                'origin': f"AI-REBAL/{rec.name}",
                'company_id': rec.company_id.id,
                'move_ids': [
                    Command.create({
                        'product_id': rec.product_id.id,
                        'product_uom_qty': transfer_qty,
                        'product_uom': rec.product_id.uom_id.id,
                        'location_id': source_wh.lot_stock_id.id,
                        'location_dest_id': target_wh.lot_stock_id.id,
                        'company_id': rec.company_id.id,
                    })
                ],
            })
            picking.action_confirm()

            remaining_order = max(0.0, rec.recommended_order_qty - transfer_qty)
            unit_cost = rec.product_id.standard_price or 0.0
            rec.write({
                'transfer_picking_id': picking.id,
                'recommended_order_qty': remaining_order,
                'estimated_order_cost': round(remaining_order * unit_cost, 2),
                'replenishment_state': 'ordered' if remaining_order <= 0 else rec.replenishment_state,
            })
            rec.message_post(
                body=_(
                    'Created AI Rebalancing Transfer <b>%s</b> for %.0f units (%s → %s), '
                    'reducing external RFQ requirement to %.0f units.'
                )
                % (
                    picking.display_name,
                    transfer_qty,
                    source_wh.name,
                    target_wh.name,
                    remaining_order,
                )
            )
            created_pickings |= picking

        if len(created_pickings) == 1:
            return {
                'type': 'ir.actions.act_window',
                'name': _('AI Rebalancing Transfer'),
                'res_model': 'stock.picking',
                'res_id': created_pickings.id,
                'view_mode': 'form',
            }
        return True
