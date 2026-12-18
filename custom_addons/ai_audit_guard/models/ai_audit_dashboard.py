import json
from collections import defaultdict

from odoo import api, models, _


class AiAuditDashboard(models.AbstractModel):
    _name = 'ai.audit.dashboard'
    _description = 'AI Audit Guard Command Center RPC Service'

    @api.model
    def get_dashboard_data(self, state_filter='pending_review', selected_case_id=False):
        """Return complete JSON payload for the OWL Audit Command Center."""
        company = self.env.company
        ModelReg = self.env['ai.audit.model']
        Case = self.env['ai.audit.case']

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
                'cases': [],
                'selected_case': False,
                'benford': {'digits': [], 'mad': 0.0, 'conformity': 'insufficient'},
                'feature_importances': [],
                'vendor_leaderboard': [],
            }

        all_cases = Case.search(
            [('company_id', '=', company.id)],
            order='risk_score desc, id desc',
        )

        pending = all_cases.filtered(lambda c: c.state == 'pending_review')
        fraud = all_cases.filtered(lambda c: c.state == 'confirmed_fraud')
        legit = all_cases.filtered(lambda c: c.state == 'approved_legitimate')

        pending_exposure = sum(pending.mapped('amount_total'))
        fraud_prevented = sum(fraud.mapped('amount_total'))

        # Vendor Risk Leaderboard (top 5 riskiest vendors across cases)
        v_buckets = defaultdict(lambda: {'scores': [], 'exposure': 0.0, 'fraud': 0, 'name': ''})
        for c in all_cases:
            if not c.partner_id:
                continue
            b = v_buckets[c.partner_id.id]
            b['name'] = c.partner_id.display_name
            b['scores'].append(c.risk_score)
            if c.state in ('pending_review', 'confirmed_fraud'):
                b['exposure'] += c.amount_total
            if c.state == 'confirmed_fraud':
                b['fraud'] += 1

        vendor_leaderboard = []
        for vid, info in v_buckets.items():
            avg_s = sum(info['scores']) / len(info['scores'])
            vendor_leaderboard.append({
                'partner_id': vid,
                'name': info['name'],
                'avg_risk': round(avg_s, 1),
                'case_count': len(info['scores']),
                'fraud_count': info['fraud'],
                'exposure': round(info['exposure'], 2),
            })
        vendor_leaderboard.sort(key=lambda x: (x['avg_risk'], x['exposure']), reverse=True)
        vendor_leaderboard = vendor_leaderboard[:5]

        # Filter table cases
        if state_filter == 'pending_review':
            filtered = pending
        elif state_filter == 'confirmed_fraud':
            filtered = fraud
        elif state_filter == 'approved_legitimate':
            filtered = legit
        elif state_filter == 'critical':
            filtered = all_cases.filtered(lambda c: c.risk_level == 'critical')
        else:
            filtered = all_cases

        case_rows = []
        for c in filtered:
            case_rows.append({
                'id': c.id,
                'name': c.name,
                'move_id': c.move_id.id,
                'bill_name': c.move_id.display_name,
                'bill_ref': c.bill_ref or '',
                'vendor_name': c.partner_id.display_name if c.partner_id else '',
                'invoice_date': str(c.invoice_date) if c.invoice_date else '',
                'amount_total': round(c.amount_total, 2),
                'risk_score': round(c.risk_score, 1),
                'risk_level': c.risk_level,
                'iso_score': round(c.iso_score, 1),
                'vendor_zscore': round(c.vendor_zscore, 2),
                'flags_summary': c.flags_summary or '',
                'state': c.state,
                'duplicate_bill_name': c.duplicate_move_id.display_name if c.duplicate_move_id else '',
                'duplicate_move_id': c.duplicate_move_id.id if c.duplicate_move_id else False,
            })

        # Selected case forensic breakdown
        selected = False
        if selected_case_id:
            selected = all_cases.filtered(lambda c: c.id == int(selected_case_id))[:1]
        if not selected:
            selected = filtered[:1] or all_cases[:1]

        selected_payload = False
        if selected:
            try:
                parsed_flags = json.loads(selected.flags_json or '[]')
            except ValueError:
                parsed_flags = []
            selected_payload = {
                'id': selected.id,
                'name': selected.name,
                'move_id': selected.move_id.id,
                'bill_name': selected.move_id.display_name,
                'bill_ref': selected.bill_ref or '',
                'vendor_name': selected.partner_id.display_name if selected.partner_id else '',
                'amount_total': round(selected.amount_total, 2),
                'risk_score': round(selected.risk_score, 1),
                'risk_level': selected.risk_level,
                'iso_score': round(selected.iso_score, 1),
                'vendor_zscore': round(selected.vendor_zscore, 2),
                'state': selected.state,
                'flags': parsed_flags,
                'explanation_text': selected.explanation_text or '',
                'duplicate_bill_name': selected.duplicate_move_id.display_name if selected.duplicate_move_id else '',
                'duplicate_move_id': selected.duplicate_move_id.id if selected.duplicate_move_id else False,
            }

        try:
            benford = json.loads(champion.benford_json or '{}')
        except ValueError:
            benford = {'digits': [], 'mad': 0.0, 'conformity': 'insufficient'}

        try:
            feature_importances = json.loads(champion.feature_importance_json or '[]')[:6]
        except ValueError:
            feature_importances = []

        return {
            'has_model': True,
            'currency_symbol': company.currency_id.symbol or '$',
            'model': {
                'id': champion.id,
                'name': champion.name,
                'title': champion.title,
                'state': champion.state,
                'quarantine_threshold': champion.quarantine_threshold,
                'approval_limit': champion.approval_limit,
                'training_samples': champion.training_samples,
                'labeled_feedback_count': champion.labeled_feedback_count,
                'precision_score': champion.precision_score,
                'recall_score': champion.recall_score,
                'f1_score': champion.f1_score,
                'benford_mad': round(champion.benford_mad, 4),
                'benford_conformity': champion.benford_conformity or 'insufficient',
                'trained_at': champion.trained_at.strftime('%Y-%m-%d %H:%M') if champion.trained_at else '',
            },
            'kpis': {
                'pending_count': len(pending),
                'pending_exposure': round(pending_exposure, 2),
                'fraud_count': len(fraud),
                'fraud_prevented': round(fraud_prevented, 2),
                'legit_count': len(legit),
                'total_cases': len(all_cases),
            },
            'cases': case_rows,
            'selected_case': selected_payload,
            'benford': benford,
            'feature_importances': feature_importances,
            'vendor_leaderboard': vendor_leaderboard,
        }

    @api.model
    def action_retrain_and_scan(self):
        company = self.env.company
        champion = self.env['ai.audit.model'].search(
            [('company_id', '=', company.id), ('state', 'in', ('active', 'trained'))],
            order='state asc, id desc',
            limit=1,
        )
        if not champion:
            champion = self.env['ai.audit.model'].create({'title': 'AP Fraud & Anomaly Guard'})
        champion.action_train_model()
        if champion.state != 'active':
            champion.action_activate()
        champion.action_scan_open_bills()
        return {'status': 'ok', 'model_id': champion.id}

    @api.model
    def action_scan_drafts(self):
        champion = self.env['ai.audit.model'].search(
            [('company_id', '=', self.env.company.id), ('state', '=', 'active')],
            limit=1,
        )
        if not champion:
            return {'status': 'error', 'message': _('No active AI Audit Guard model found.')}
        champion.action_scan_open_bills()
        return {'status': 'ok'}

    @api.model
    def action_verdict_case(self, case_id, verdict):
        case = self.env['ai.audit.case'].browse(int(case_id)).exists()
        if not case:
            return {'status': 'error', 'message': _('Audit case not found.')}
        if verdict == 'legitimate':
            case.action_approve_legitimate()
        elif verdict == 'fraud':
            case.action_confirm_fraud()
        elif verdict == 'reopen':
            case.action_reopen_review()
        return {'status': 'ok', 'state': case.state}
