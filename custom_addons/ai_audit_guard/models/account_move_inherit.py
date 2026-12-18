from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = 'account.move'

    ai_risk_score = fields.Float(string='AI Fraud Risk (0-100)', digits=(5, 1), readonly=True, copy=False)
    ai_risk_level = fields.Selection(
        selection=[
            ('critical', 'Critical'),
            ('high', 'High'),
            ('medium', 'Medium'),
            ('low', 'Low'),
        ],
        string='AI Risk Level',
        readonly=True,
        copy=False,
    )
    ai_audit_state = fields.Selection(
        selection=[
            ('not_scanned', 'Not Scanned'),
            ('cleared', 'AI Cleared'),
            ('quarantined', 'Quarantined (Blocked)'),
            ('approved', 'Controller Approved'),
            ('fraud', 'Confirmed Fraud'),
        ],
        string='AI Audit Status',
        default='not_scanned',
        readonly=True,
        copy=False,
    )
    ai_flags_summary = fields.Char(string='AI Forensic Flags', readonly=True, copy=False)
    ai_audit_case_id = fields.Many2one('ai.audit.case', string='AI Audit Case', readonly=True, copy=False)

    def action_scan_ai_audit(self):
        """Manually score selected vendor bill(s) with the Active AI Audit Guard."""
        AuditModel = self.env['ai.audit.model']
        for move in self:
            if move.move_type not in ('in_invoice', 'in_refund'):
                continue
            active_model = AuditModel.search([
                ('company_id', '=', move.company_id.id),
                ('state', '=', 'active'),
            ], limit=1)
            if not active_model:
                raise UserError(_('No Active AI Audit Guard model found. Please train & activate one first.'))
            active_model.score_vendor_bill(move, create_case_if_flagged=True)
        return True

    def action_open_ai_audit_case(self):
        self.ensure_one()
        if not self.ai_audit_case_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'name': _('AI Audit Case'),
            'res_model': 'ai.audit.case',
            'res_id': self.ai_audit_case_id.id,
            'view_mode': 'form',
        }

    def action_post(self):
        """Pre-posting AI Quarantine Gate: intercepts high-risk vendor bills before posting."""
        if not self.env.context.get('bypass_audit_guard'):
            AuditModel = self.env['ai.audit.model']
            for move in self:
                if move.move_type not in ('in_invoice', 'in_refund'):
                    continue
                if move.ai_audit_state == 'approved':
                    continue
                if move.ai_audit_state == 'fraud':
                    raise UserError(
                        _('Posting blocked: Vendor bill %s was confirmed as FRAUD in AI Audit Guard.')
                        % move.display_name
                    )

                active_model = AuditModel.search([
                    ('company_id', '=', move.company_id.id),
                    ('state', '=', 'active'),
                ], limit=1)
                if not active_model or not active_model.model_binary:
                    continue

                score_res, flagged, case = active_model.score_vendor_bill(
                    move, create_case_if_flagged=True
                )
                if flagged and (not case or case.state != 'approved_legitimate'):
                    raise UserError(
                        _(
                            "AI Audit Guard blocked posting of %s (Risk Score: %.1f / 100 — %s).\n\n"
                            "Forensic Triggers:\n%s\n\n"
                            "Audit Case %s has been quarantined for Finance Controller review."
                        )
                        % (
                            move.display_name,
                            score_res['risk_score'],
                            score_res['risk_level'].upper(),
                            score_res['explanation_text'],
                            case.name if case else '',
                        )
                    )
        return super().action_post()
