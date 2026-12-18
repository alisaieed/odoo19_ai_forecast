import json
from collections import defaultdict
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

from ..ml import fraud_engine


class AiAuditModel(models.Model):
    _name = 'ai.audit.model'
    _description = 'AI Invoice Fraud & Anomaly Model Registry'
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
        default='AP Fraud & Anomaly Guard',
        tracking=True,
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
    state = fields.Selection(
        selection=[
            ('draft', 'Draft'),
            ('trained', 'Trained'),
            ('active', 'Active Guard'),
            ('archived', 'Archived'),
        ],
        string='Status',
        required=True,
        default='draft',
        tracking=True,
        index=True,
    )

    # Policy & ML Hyperparameters
    quarantine_threshold = fields.Float(
        string='Quarantine Threshold (0-100)',
        default=65.0,
        required=True,
        help="Vendor bills scoring at or above this threshold are intercepted before posting.",
    )
    approval_limit = fields.Monetary(
        string='Approval Threshold (Structuring)',
        currency_field='currency_id',
        default=10000.0,
        required=True,
        help="Flags bills priced between 90% and 99.9% of this threshold as potential split-invoice structuring.",
    )
    contamination = fields.Float(
        string='Expected Anomaly Rate',
        default=0.08,
        required=True,
        help="Isolation Forest contamination prior (between 0.02 and 0.30).",
    )
    active_learning_weight = fields.Float(
        string='Active Learning Blend',
        default=0.45,
        required=True,
        help="Weight given to the supervised Controller-feedback Random Forest once labeled verdicts exist.",
    )

    # Training & Active Learning Metrics
    training_samples = fields.Integer(string='Historical Bills Trained', readonly=True)
    labeled_feedback_count = fields.Integer(string='Controller Feedback Labels', readonly=True)
    precision_score = fields.Float(string='Precision (%)', digits=(5, 1), readonly=True)
    recall_score = fields.Float(string='Recall (%)', digits=(5, 1), readonly=True)
    f1_score = fields.Float(string='F1 Score (%)', digits=(5, 1), readonly=True)
    training_duration_sec = fields.Float(string='Train Time (s)', digits=(8, 3), readonly=True)
    trained_at = fields.Datetime(string='Last Trained At', readonly=True)

    # Benford's Law Forensics
    benford_mad = fields.Float(string="Benford's MAD", digits=(6, 4), readonly=True)
    benford_conformity = fields.Selection(
        selection=[
            ('close', 'Close Conformity'),
            ('acceptable', 'Acceptable Conformity'),
            ('marginal', 'Marginal Conformity'),
            ('nonconforming', 'Nonconforming (Alert)'),
            ('insufficient', 'Insufficient Data'),
        ],
        string="Benford's Law Grade",
        readonly=True,
    )
    benford_json = fields.Text(string='Benford Digit Distribution (JSON)', readonly=True)
    feature_importance_json = fields.Text(string='Feature Importances (JSON)', readonly=True)
    model_binary = fields.Binary(string='Serialized ML Artifact', attachment=True, readonly=True)
    model_filename = fields.Char(string='Artifact Filename', readonly=True)

    case_ids = fields.One2many('ai.audit.case', 'model_id', string='Audit Cases')
    pending_case_count = fields.Integer(string='Pending Review', compute='_compute_case_counts')
    fraud_case_count = fields.Integer(string='Confirmed Fraud', compute='_compute_case_counts')

    _threshold_range = models.Constraint(
        'CHECK(quarantine_threshold >= 20 AND quarantine_threshold <= 99)',
        'Quarantine threshold must be between 20 and 99.',
    )
    _contamination_range = models.Constraint(
        'CHECK(contamination >= 0.02 AND contamination <= 0.30)',
        'Expected anomaly rate must be between 0.02 and 0.30.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ai.audit.model') or _('New')
        return super().create(vals_list)

    def _compute_case_counts(self):
        for rec in self:
            cases = rec.case_ids
            rec.pending_case_count = len(cases.filtered(lambda c: c.state == 'pending_review'))
            rec.fraud_case_count = len(cases.filtered(lambda c: c.state == 'confirmed_fraud'))

    @api.constrains('quarantine_threshold', 'contamination')
    def _check_policy_bounds(self):
        for rec in self:
            if rec.quarantine_threshold < 20 or rec.quarantine_threshold > 99:
                raise ValidationError(_('Quarantine threshold must be between 20 and 99.'))
            if rec.contamination < 0.02 or rec.contamination > 0.30:
                raise ValidationError(_('Expected anomaly rate must be between 0.02 and 0.30.'))

    def _serialize_bill_records(self, moves):
        """Extract clean numeric/metadata dicts from account.move records for ML training/scoring."""
        today = fields.Date.context_today(self)
        # Precompute 30-day bill frequency per vendor
        vendor_dates = defaultdict(list)
        for mv in moves:
            dt = mv.invoice_date or mv.date or today
            if mv.partner_id:
                vendor_dates[mv.partner_id.id].append(dt)

        records = []
        for mv in moves:
            inv_date = mv.invoice_date or mv.date or today
            vid = mv.partner_id.id if mv.partner_id else False
            if mv.partner_id and mv.partner_id.create_date:
                v_created = fields.Date.to_date(mv.partner_id.create_date)
                v_age = max(0, (inv_date - v_created).days)
            else:
                v_age = 90

            freq_30d = 1
            if vid:
                freq_30d = sum(
                    1 for d in vendor_dates[vid]
                    if 0 <= (inv_date - d).days <= 30
                )

            records.append({
                'id': mv.id,
                'name': mv.display_name,
                'ref': mv.ref or '',
                'partner_id': vid,
                'amount_total': abs(float(mv.amount_total)),
                'invoice_date': inv_date,
                'vendor_age_days': v_age,
                'line_count': len(mv.invoice_line_ids) or 1,
                'vendor_freq_30d': freq_30d,
            })
        return records

    def action_train_model(self):
        """Train Isolation Forest on posted vendor bills + Active Learning on controller verdicts."""
        Move = self.env['account.move']
        Case = self.env['ai.audit.case']

        for rec in self:
            posted_bills = Move.search([
                ('company_id', '=', rec.company_id.id),
                ('move_type', 'in', ('in_invoice', 'in_refund')),
                ('state', '=', 'posted'),
            ])
            bill_records = rec._serialize_bill_records(posted_bills)

            # Gather Human-in-the-Loop labeled cases for Active Learning
            labeled_cases = Case.search([
                ('company_id', '=', rec.company_id.id),
                ('state', 'in', ('confirmed_fraud', 'approved_legitimate')),
                ('move_id', '!=', False),
            ])
            labeled_records = []
            if labeled_cases:
                lbl_moves = labeled_cases.mapped('move_id')
                ser_map = {r['id']: r for r in rec._serialize_bill_records(lbl_moves)}
                for c in labeled_cases:
                    if c.move_id.id in ser_map:
                        item = dict(ser_map[c.move_id.id])
                        item['label'] = 1 if c.state == 'confirmed_fraud' else 0
                        labeled_records.append(item)

            try:
                res = fraud_engine.train_audit_model(
                    bill_records,
                    labeled_records=labeled_records,
                    contamination=rec.contamination,
                    approval_limit=rec.approval_limit,
                )
            except ValueError as err:
                raise UserError(str(err)) from err

            benford = res['benford']
            rec.write({
                'model_binary': res['model_binary'],
                'model_filename': f"{rec.name}_audit_guard.joblib",
                'training_samples': res['training_samples'],
                'labeled_feedback_count': res['labeled_feedback_count'],
                'precision_score': res['precision_score'],
                'recall_score': res['recall_score'],
                'f1_score': res['f1_score'],
                'training_duration_sec': res['training_duration_sec'],
                'trained_at': fields.Datetime.now(),
                'benford_mad': benford['mad'],
                'benford_conformity': benford['conformity'],
                'benford_json': json.dumps(benford, indent=2),
                'feature_importance_json': json.dumps(res['feature_importances'], indent=2),
                'state': 'trained' if rec.state == 'draft' else rec.state,
            })

            rec.message_post(
                body=_(
                    "AI Audit Guard trained on <b>%s</b> posted bills (+<b>%s</b> Active Learning labels) in %.2fs.<br/>"
                    "Benford's Law: <b>%s</b> (MAD=%.4f) | Active Learning F1: <b>%.1f%%</b>"
                )
                % (
                    res['training_samples'],
                    res['labeled_feedback_count'],
                    res['training_duration_sec'],
                    benford['conformity'].title(),
                    benford['mad'],
                    res['f1_score'],
                )
            )
        return True

    def action_activate(self):
        for rec in self:
            if not rec.model_binary:
                raise UserError(_('Please train the audit model before activating it.'))
            others = self.search([
                ('company_id', '=', rec.company_id.id),
                ('state', '=', 'active'),
                ('id', '!=', rec.id),
            ])
            if others:
                others.write({'state': 'trained'})
            rec.state = 'active'
            rec.message_post(body=_('Model activated as <b>Active Pre-Posting Guard</b>.'))
        return True

    def action_archive_model(self):
        self.write({'state': 'archived'})
        return True

    def score_vendor_bill(self, move, create_case_if_flagged=True):
        """Score a single vendor bill using this model and optionally open/update a Quarantine Case."""
        self.ensure_one()
        if not self.model_binary:
            raise UserError(_('Active AI Audit Guard model has no trained artifact.'))

        artifact = fraud_engine.load_artifact(self.model_binary)
        existing_moves = self.env['account.move'].search([
            ('company_id', '=', self.company_id.id),
            ('move_type', 'in', ('in_invoice', 'in_refund')),
            ('state', 'in', ('posted', 'draft')),
            ('partner_id', '=', move.partner_id.id if move.partner_id else False),
            ('id', '!=', move.id),
        ])
        all_for_ser = existing_moves | move
        ser_list = self._serialize_bill_records(all_for_ser)
        ser_map = {r['id']: r for r in ser_list}
        target_rec = ser_map[move.id]
        other_recs = [r for r in ser_list if r['id'] != move.id]

        score_res = fraud_engine.score_bill(
            artifact=artifact,
            bill=target_rec,
            existing_bills=other_recs,
            approval_limit=self.approval_limit,
            active_learning_weight=self.active_learning_weight,
            currency_symbol=self.company_id.currency_id.symbol or '$',
        )

        flagged = score_res['risk_score'] >= self.quarantine_threshold
        case = self.env['ai.audit.case'].search([('move_id', '=', move.id)], limit=1)

        if create_case_if_flagged and (flagged or score_res['risk_level'] in ('critical', 'high')):
            case_vals = {
                'model_id': self.id,
                'move_id': move.id,
                'company_id': self.company_id.id,
                'risk_score': score_res['risk_score'],
                'risk_level': score_res['risk_level'],
                'iso_score': score_res['iso_score'],
                'vendor_zscore': score_res['vendor_zscore'],
                'duplicate_move_id': score_res['duplicate_move_id'] or False,
                'flags_summary': score_res['flags_summary'],
                'flags_json': json.dumps(score_res['flags'], indent=2),
                'explanation_text': score_res['explanation_text'],
            }
            if case:
                if case.state not in ('approved_legitimate', 'confirmed_fraud'):
                    case_vals['state'] = 'pending_review'
                case.write(case_vals)
            else:
                case_vals['state'] = 'pending_review'
                case = self.env['ai.audit.case'].create(case_vals)

        audit_state = 'cleared'
        if case and case.state == 'approved_legitimate':
            audit_state = 'approved'
        elif case and case.state == 'confirmed_fraud':
            audit_state = 'fraud'
        elif flagged:
            audit_state = 'quarantined'

        move.write({
            'ai_risk_score': score_res['risk_score'],
            'ai_risk_level': score_res['risk_level'],
            'ai_flags_summary': score_res['flags_summary'],
            'ai_audit_state': audit_state,
            'ai_audit_case_id': case.id if case else False,
        })
        return score_res, flagged, case

    def action_scan_open_bills(self):
        """Batch-scan all draft vendor bills for anomalies and populate the Quarantine Queue."""
        Move = self.env['account.move']
        for rec in self:
            if not rec.model_binary:
                raise UserError(_('Please train the audit model before scanning bills.'))
            draft_bills = Move.search([
                ('company_id', '=', rec.company_id.id),
                ('move_type', 'in', ('in_invoice', 'in_refund')),
                ('state', '=', 'draft'),
            ])
            flagged_count = 0
            for bill in draft_bills:
                _res, flagged, _case = rec.score_vendor_bill(bill, create_case_if_flagged=True)
                if flagged:
                    flagged_count += 1
            rec.message_post(
                body=_('Scanned <b>%s</b> draft vendor bills: <b>%s</b> quarantined for Finance Controller review.')
                % (len(draft_bills), flagged_count)
            )
        return True

    def action_view_cases(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('AI Audit Quarantine Cases'),
            'res_model': 'ai.audit.case',
            'view_mode': 'list,kanban,form',
            'domain': [('model_id', '=', self.id)],
        }

    @api.model
    def _cron_retrain_audit_model(self):
        active_models = self.search([('state', '=', 'active')])
        for m in active_models:
            try:
                m.action_train_model()
                m.action_scan_open_bills()
            except Exception as exc:
                m.message_post(body=_('Scheduled audit retrain skipped: %s') % str(exc))
