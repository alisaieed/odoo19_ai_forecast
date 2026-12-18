import json
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestAiAuditGuard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.journal = cls.env['account.journal'].search([
            ('company_id', '=', cls.company.id),
            ('type', '=', 'purchase'),
        ], limit=1)
        cls.expense_account = cls.env['account.account'].search([
            ('account_type', '=', 'expense'),
        ], limit=1)

        cls.vendor_a = cls.env['res.partner'].create({'name': 'Apex Cloud Services', 'supplier_rank': 1})
        cls.vendor_b = cls.env['res.partner'].create({'name': 'Nordic Logistics Ltd', 'supplier_rank': 1})

        # Create 20 normal historical posted vendor bills (bypassing guard since no model exists yet)
        today = fields.Date.context_today(cls.env['ai.audit.model'])
        Move = cls.env['account.move']
        cls.posted_bills = Move
        for i in range(20):
            vendor = cls.vendor_a if i % 2 == 0 else cls.vendor_b
            base_amt = 1200.0 + (i % 5) * 85.0 if vendor == cls.vendor_a else 2400.0 + (i % 4) * 140.0
            inv_date = today - timedelta(days=90 - i * 4)
            # Keep on weekdays
            if inv_date.weekday() >= 5:
                inv_date -= timedelta(days=2)
            bill = Move.create({
                'move_type': 'in_invoice',
                'partner_id': vendor.id,
                'journal_id': cls.journal.id,
                'invoice_date': inv_date,
                'ref': f"INV-HIST-{i + 1:03d}",
                'invoice_line_ids': [
                    Command.create({
                        'name': f'Monthly Service #{i + 1}',
                        'account_id': cls.expense_account.id,
                        'quantity': 1.0,
                        'price_unit': base_amt,
                    })
                ],
            })
            bill.action_post()
            cls.posted_bills |= bill

    def _create_draft_bill(self, vendor, amount, ref, inv_date=None):
        inv_date = inv_date or fields.Date.context_today(self.env['ai.audit.model'])
        if inv_date.weekday() >= 5:
            inv_date -= timedelta(days=2)
        return self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': vendor.id,
            'journal_id': self.journal.id,
            'invoice_date': inv_date,
            'ref': ref,
            'invoice_line_ids': [
                Command.create({
                    'name': 'Vendor Charge',
                    'account_id': self.expense_account.id,
                    'quantity': 1.0,
                    'price_unit': amount,
                })
            ],
        })

    def test_01_train_isolation_forest_and_benford(self):
        model = self.env['ai.audit.model'].create({
            'title': 'Test AP Fraud Guard',
            'quarantine_threshold': 60.0,
            'approval_limit': 10000.0,
            'contamination': 0.08,
        })
        self.assertTrue(model.name.startswith('AUDM-'))

        model.action_train_model()
        self.assertEqual(model.state, 'trained')
        self.assertTrue(model.model_binary)
        self.assertGreaterEqual(model.training_samples, 20)
        self.assertIn(model.benford_conformity, ('close', 'acceptable', 'marginal', 'nonconforming'))

        benford = json.loads(model.benford_json)
        self.assertEqual(len(benford['digits']), 9)

        model.action_activate()
        self.assertEqual(model.state, 'active')

    def test_02_pre_posting_quarantine_gate_and_controller_verdict(self):
        model = self.env['ai.audit.model'].create({
            'title': 'Active Quarantine Gate',
            'quarantine_threshold': 55.0,
            'approval_limit': 10000.0,
        })
        model.action_train_model()
        model.action_activate()

        # 1. Clean baseline bill should post without interruption
        clean_bill = self._create_draft_bill(self.vendor_a, 1290.0, 'INV-CLEAN-001')
        clean_bill.action_post()
        self.assertEqual(clean_bill.state, 'posted')
        self.assertEqual(clean_bill.ai_audit_state, 'cleared')

        # 2. Extreme vendor amount spike + round dollar should be blocked by pre-posting gate
        spike_bill = self._create_draft_bill(self.vendor_a, 18000.0, 'INV-SPIKE-999')
        with self.assertRaises(UserError):
            spike_bill.action_post()
        # Scan explicitly so case is persisted outside the rolled-back UserError if needed
        spike_bill.action_scan_ai_audit()
        self.assertEqual(spike_bill.ai_audit_state, 'quarantined')
        self.assertTrue(spike_bill.ai_audit_case_id)
        self.assertGreaterEqual(spike_bill.ai_risk_score, 55.0)

        # 3. Fuzzy near-duplicate bill of INV-CLEAN-001 -> INV-CLEAN-001A
        dup_bill = self._create_draft_bill(self.vendor_a, 1290.0, 'INV-CLEAN-001A')
        dup_bill.action_scan_ai_audit()
        self.assertEqual(dup_bill.ai_audit_state, 'quarantined')
        self.assertEqual(dup_bill.ai_audit_case_id.duplicate_move_id, clean_bill)

        # 4. Structuring bill ($9,850 just below $10,000 limit)
        struct_bill = self._create_draft_bill(self.vendor_b, 9850.0, 'INV-STRUCT-777')
        struct_bill.action_scan_ai_audit()
        self.assertGreaterEqual(struct_bill.ai_risk_score, 55.0)

        # 5. Controller approves spike_bill -> unblocks and posts!
        spike_bill.ai_audit_case_id.action_approve_and_post()
        self.assertEqual(spike_bill.state, 'posted')
        self.assertEqual(spike_bill.ai_audit_state, 'approved')

        # 6. Controller confirms dup_bill as Fraud -> cancels draft bill!
        dup_bill.ai_audit_case_id.action_confirm_fraud()
        self.assertEqual(dup_bill.state, 'cancel')
        self.assertEqual(dup_bill.ai_audit_state, 'fraud')

        # 7. Active Learning retrain with labeled feedback
        extra_legit = self._create_draft_bill(self.vendor_b, 2500.0, 'INV-EXTRA-L')
        extra_legit.action_scan_ai_audit()
        self.env['ai.audit.case'].create({
            'model_id': model.id,
            'move_id': extra_legit.id,
            'risk_score': 20.0,
            'risk_level': 'low',
            'state': 'approved_legitimate',
        })
        struct_bill.ai_audit_case_id.action_confirm_fraud()

        model.action_train_model()
        self.assertGreaterEqual(model.labeled_feedback_count, 4)
        self.assertGreater(model.f1_score, 0.0)

    def test_03_dashboard_rpc_and_constraints(self):
        model = self.env['ai.audit.model'].create({
            'title': 'Dashboard Guard',
            'quarantine_threshold': 60.0,
        })
        model.action_train_model()
        model.action_activate()

        spike = self._create_draft_bill(self.vendor_a, 16000.0, 'INV-DASH-001')
        model.action_scan_open_bills()

        payload = self.env['ai.audit.dashboard'].get_dashboard_data('all', False)
        self.assertTrue(payload['has_model'])
        self.assertGreaterEqual(payload['kpis']['pending_count'], 1)
        self.assertEqual(len(payload['benford']['digits']), 9)
        self.assertTrue(payload['selected_case'])

        # SQL constraint check
        with mute_logger('odoo.sql_db'), self.assertRaises(Exception), self.cr.savepoint():
            self.env['ai.audit.model'].create({
                'title': 'Bad Threshold',
                'quarantine_threshold': 5.0,
            })
