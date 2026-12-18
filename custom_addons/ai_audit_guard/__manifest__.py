{
    'name': 'AI Invoice Fraud & Accounting Anomaly Guard',
    'version': '19.0.1.0.0',
    'category': 'Accounting/Accounting',
    'summary': 'Unsupervised Isolation Forest, Active Learning, Benford Law forensics, fuzzy duplicate detection, and pre-posting quarantine gate with an OWL Audit Command Center',
    'description': """
AI Invoice Fraud & Accounting Anomaly Guard for Odoo 19
=======================================================
- Isolation Forest unsupervised anomaly detection on vendor bills
- Human-in-the-Loop Active Learning (Random Forest retrained on controller verdicts)
- Benford's Law leading-digit forensics & fuzzy near-duplicate bill detection
- Structuring / split-invoice detection below approval thresholds
- Pre-posting quarantine gate on account.move with explainable forensic reasons
- Interactive OWL 2 Audit Command Center Dashboard
    """,
    'author': 'Ali Saieed',
    'license': 'LGPL-3',
    'depends': [
        'mail',
        'account',
        'web',
    ],
    'data': [
        'security/ai_audit_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'data/ir_cron_data.xml',
        'views/ai_audit_model_views.xml',
        'views/ai_audit_case_views.xml',
        'views/account_move_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ai_audit_guard/static/src/dashboard/ai_audit_dashboard.scss',
            'ai_audit_guard/static/src/dashboard/ai_audit_dashboard.js',
            'ai_audit_guard/static/src/dashboard/ai_audit_dashboard.xml',
        ],
    },
    'application': True,
    'installable': True,
}
