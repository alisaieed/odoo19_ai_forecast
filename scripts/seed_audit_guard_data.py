"""Seed realistic historical AP vendor bills + forensic fraud/anomaly test cases for AI Audit Guard.

Run via:
    Get-Content -Raw D:\MyProjects\Odoo\odoo19-ai-audit-guard\scripts\seed_demo_data.py | `
      & D:\MyProjects\Odoo\odoo19-core\.venv\Scripts\python.exe D:\MyProjects\Odoo\odoo19-core\odoo\odoo-bin `
      shell -c D:\MyProjects\Odoo\odoo19-ai-audit-guard\config\odoo.conf -d odoo19_ai_audit_guard --no-http
"""
import math
import random
from datetime import timedelta

from odoo import Command, fields

rng = random.Random(2026)

company = env.company
Partner = env['res.partner']
Move = env['account.move']
AuditModel = env['ai.audit.model']

journal = env['account.journal'].search([
    ('company_id', '=', company.id),
    ('type', '=', 'purchase'),
], limit=1)
expense_account = env['account.account'].search([
    ('account_type', '=', 'expense'),
], limit=1)

if Partner.search([('name', '=', 'Apex Cloud Infrastructure')], limit=1):
    print("Demo data already seeded. Skipping.")
else:
    print("Seeding 8 established vendors + 110 historical posted vendor bills...")
    vendor_specs = [
        ('Apex Cloud Infrastructure', 3200.0, 420.0),
        ('Nordic Freight & Customs', 1850.0, 290.0),
        ('Meridian Legal Partners', 4600.0, 650.0),
        ('Quantum Office Systems', 820.0, 140.0),
        ('Helios Energy Utilities', 1420.0, 190.0),
        ('Pacific Packaging Group', 2350.0, 360.0),
        ('Vector Cybersecurity Inc.', 5400.0, 580.0),
        ('Summit Facilities Maint.', 1150.0, 180.0),
    ]
    vendors = []
    for name, mean_amt, std_amt in vendor_specs:
        v = Partner.create({'name': name, 'supplier_rank': 1})
        vendors.append((v, mean_amt, std_amt))

    # Backdate vendor create_date so established vendors look > 180 days old
    v_ids = tuple(v.id for v, _, _ in vendors)
    env.cr.execute(
        "UPDATE res_partner SET create_date = NOW() - INTERVAL '220 days' WHERE id IN %s",
        (v_ids,),
    )

    today = fields.Date.context_today(AuditModel)
    posted_refs = {}

    for i in range(110):
        v, mean_amt, std_amt = vendors[i % len(vendors)]
        # Log-normal / Benford-friendly realistic invoice amounts
        amt = round(max(125.0, rng.gauss(mean_amt, std_amt) * rng.uniform(0.75, 1.28)), 2)
        inv_date = today - timedelta(days=rng.randint(8, 175))
        if inv_date.weekday() >= 5:
            inv_date -= timedelta(days=2)
        ref = f"INV-2026-{1000 + i}"
        bill = Move.create({
            'move_type': 'in_invoice',
            'partner_id': v.id,
            'journal_id': journal.id,
            'invoice_date': inv_date,
            'ref': ref,
            'invoice_line_ids': [
                Command.create({
                    'name': f'Recurring Vendor Service ({ref})',
                    'account_id': expense_account.id,
                    'quantity': 1.0,
                    'price_unit': amt,
                })
            ],
        })
        bill.with_context(bypass_audit_guard=True).action_post()
        if i in (104, 105, 106):
            posted_refs[v.name] = (bill, amt, ref, inv_date)

    # Create 1 brand-new shell vendor (today) for "New Vendor High Billing" anomaly
    shell_vendor = Partner.create({'name': 'Orion Offshore Advisory LLC', 'supplier_rank': 1})

    # Train & Activate Champion AI Audit Guard Model
    print("Training Isolation Forest & Benford's Law Forensics model...")
    guard = AuditModel.create({
        'title': 'AP Fraud & Anomaly Guard (Production)',
        'quarantine_threshold': 60.0,
        'approval_limit': 10000.0,
        'contamination': 0.08,
        'active_learning_weight': 0.45,
    })
    guard.action_train_model()
    guard.action_activate()

    def _make_draft(vendor, amount, ref, days_ago=1, force_weekend=False):
        dt = today - timedelta(days=days_ago)
        if force_weekend:
            while dt.weekday() < 5:
                dt -= timedelta(days=1)
        elif dt.weekday() >= 5:
            dt -= timedelta(days=2)
        return Move.create({
            'move_type': 'in_invoice',
            'partner_id': vendor.id,
            'journal_id': journal.id,
            'invoice_date': dt,
            'ref': ref,
            'invoice_line_ids': [
                Command.create({
                    'name': f'Audit Scenario ({ref})',
                    'account_id': expense_account.id,
                    'quantity': 1.0,
                    'price_unit': amount,
                })
            ],
        })

    print("Creating realistic suspicious draft bills + controller-reviewed Active Learning cases...")
    # 1. Pending Critical: Extreme 6x vendor spike + round dollar
    _make_draft(vendors[0][0], 24000.0, 'INV-APEX-9920', days_ago=1)

    # 2. Pending Critical: Fuzzy Near-Duplicate of a recently posted bill
    dup_source_v = vendors[104 % len(vendors)][0]
    if dup_source_v.name in posted_refs:
        _orig_bill, orig_amt, orig_ref, orig_dt = posted_refs[dup_source_v.name]
        _make_draft(dup_source_v, orig_amt, f"{orig_ref}A", days_ago=max(1, (today - orig_dt).days - 2))

    # 3. Pending High: Split-invoice structuring ($9,890 just below $10,000 approval threshold)
    _make_draft(vendors[1][0], 9890.0, 'INV-NORD-8812', days_ago=2)

    # 4. Pending Critical: Brand-new vendor billing round $15,000 on a weekend
    _make_draft(shell_vendor, 15000.0, 'ORION-0001', days_ago=2, force_weekend=True)

    # 5. Pending High: Structuring + Weekend ($9,750)
    _make_draft(vendors[5][0], 9750.0, 'PAC-7741', days_ago=3, force_weekend=True)

    # 6-9. Pre-reviewed Controller Cases (2 Confirmed Fraud + 2 Verified Legitimate) so Active Learning F1 is live!
    fraud1 = _make_draft(shell_vendor, 19500.0, 'ORION-0000', days_ago=5, force_weekend=True)
    fraud2 = _make_draft(vendors[3][0], 9950.0, 'QOS-9991', days_ago=6)
    legit1 = _make_draft(vendors[2][0], 11200.0, 'MERID-RET-Q4', days_ago=4)
    legit2 = _make_draft(vendors[6][0], 12450.0, 'VEC-ANNUAL-LIC', days_ago=5)

    # Scan all drafts to create cases
    guard.action_scan_open_bills()

    # Record controller verdicts on the 4 pre-reviewed cases
    for b in (fraud1, fraud2):
        if b.ai_audit_case_id:
            b.ai_audit_case_id.action_confirm_fraud()
    for b in (legit1, legit2):
        if b.ai_audit_case_id:
            b.ai_audit_case_id.action_approve_and_post()

    # Retrain with Active Learning feedback so Precision / Recall / F1 are populated!
    guard.action_train_model()
    guard.action_scan_open_bills()

    env.cr.commit()
    print(
        f"DONE! {guard.name} trained on {guard.training_samples} bills "
        f"(Active Learning: {guard.labeled_feedback_count} labels, F1={guard.f1_score}%) | "
        f"Benford={guard.benford_conformity} (MAD={guard.benford_mad}) | "
        f"Pending={guard.pending_case_count}, Fraud={guard.fraud_case_count}"
    )
