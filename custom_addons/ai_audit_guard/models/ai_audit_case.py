from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AiAuditCase(models.Model):
    _name = 'ai.audit.case'
    _description = 'AI Invoice Fraud Quarantine & Review Case'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'risk_score desc, create_date desc, id desc'

    name = fields.Char(
        string='Case Ref',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
    )
    model_id = fields.Many2one(
        'ai.audit.model',
        string='Audit Model',
        required=True,
        ondelete='cascade',
        index=True,
    )
    move_id = fields.Many2one(
        'account.move',
        string='Vendor Bill',
        required=True,
        ondelete='cascade',
        index=True,
    )
    partner_id = fields.Many2one(
        related='move_id.partner_id',
        string='Vendor',
        store=True,
        index=True,
    )
    invoice_date = fields.Date(
        related='move_id.invoice_date',
        string='Bill Date',
        store=True,
    )
    bill_ref = fields.Char(
        related='move_id.ref',
        string='Vendor Ref',
        store=True,
    )
    amount_total = fields.Monetary(
        related='move_id.amount_total',
        string='Bill Amount',
        store=True,
        currency_field='currency_id',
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

    # AI Risk & Forensics
    risk_score = fields.Float(string='AI Risk Score (0-100)', digits=(5, 1), tracking=True)
    risk_level = fields.Selection(
        selection=[
            ('critical', 'Critical'),
            ('high', 'High'),
            ('medium', 'Medium'),
            ('low', 'Low'),
        ],
        string='Risk Level',
        required=True,
        default='high',
        index=True,
    )
    iso_score = fields.Float(string='Isolation Forest Score', digits=(5, 1))
    vendor_zscore = fields.Float(string='Vendor Z-Score (σ)', digits=(6, 2))
    duplicate_move_id = fields.Many2one('account.move', string='Suspected Duplicate Bill', readonly=True)
    flags_summary = fields.Char(string='Triggered Flags')
    flags_json = fields.Text(string='Forensic Flags (JSON)')
    explanation_text = fields.Text(string='AI Forensic Explanation')

    # Controller Human-in-the-Loop Verdict
    state = fields.Selection(
        selection=[
            ('pending_review', 'Quarantined (Pending)'),
            ('approved_legitimate', 'Verified Legitimate'),
            ('confirmed_fraud', 'Confirmed Fraud / Blocked'),
        ],
        string='Audit Verdict',
        required=True,
        default='pending_review',
        tracking=True,
        index=True,
    )
    reviewed_by_id = fields.Many2one('res.users', string='Reviewed By', readonly=True)
    reviewed_at = fields.Datetime(string='Reviewed At', readonly=True)
    controller_notes = fields.Text(string='Controller Notes')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ai.audit.case') or _('New')
        return super().create(vals_list)

    def action_approve_legitimate(self):
        """Approve bill as legitimate (Active Learning negative label) and release quarantine."""
        for rec in self:
            rec.write({
                'state': 'approved_legitimate',
                'reviewed_by_id': self.env.user.id,
                'reviewed_at': fields.Datetime.now(),
            })
            if rec.move_id:
                rec.move_id.write({'ai_audit_state': 'approved'})
                rec.move_id.message_post(
                    body=_('AI Audit Case <b>%s</b> approved as <b>Legitimate</b> by %s. Quarantine lifted.')
                    % (rec.name, self.env.user.name)
                )
            rec.message_post(
                body=_('Marked <b>Verified Legitimate</b> by %s (queued for Active Learning retrain).')
                % self.env.user.name
            )
        return True

    def action_approve_and_post(self):
        """Approve bill as legitimate and immediately post it through the quarantine gate."""
        self.action_approve_legitimate()
        for rec in self:
            if rec.move_id and rec.move_id.state == 'draft':
                rec.move_id.with_context(bypass_audit_guard=True).action_post()
        return True

    def action_confirm_fraud(self):
        """Confirm bill as fraudulent/erroneous (Active Learning positive label) and cancel draft bill."""
        for rec in self:
            rec.write({
                'state': 'confirmed_fraud',
                'reviewed_by_id': self.env.user.id,
                'reviewed_at': fields.Datetime.now(),
            })
            if rec.move_id:
                rec.move_id.write({'ai_audit_state': 'fraud'})
                if rec.move_id.state == 'draft':
                    rec.move_id.button_cancel()
                rec.move_id.message_post(
                    body=_('AI Audit Case <b>%s</b> marked <b>CONFIRMED FRAUD / BLOCKED</b> by %s.')
                    % (rec.name, self.env.user.name)
                )
            rec.message_post(
                body=_('Marked <b>Confirmed Fraud / Blocked</b> by %s (queued for Active Learning retrain).')
                % self.env.user.name
            )
        return True

    def action_reopen_review(self):
        for rec in self:
            rec.write({
                'state': 'pending_review',
                'reviewed_by_id': False,
                'reviewed_at': False,
            })
            if rec.move_id:
                rec.move_id.write({'ai_audit_state': 'quarantined'})
        return True

    def action_open_bill(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Vendor Bill'),
            'res_model': 'account.move',
            'res_id': self.move_id.id,
            'view_mode': 'form',
        }
