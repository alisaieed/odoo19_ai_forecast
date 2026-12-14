{
    'name': 'AI Demand Forecasting & Smart Replenishment',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Inventory',
    'summary': 'Machine Learning demand forecasting, ABC/XYZ clustering, stockout prediction, and automated RFQ replenishment with an OWL Command Center',
    'description': """
AI Demand Forecasting & Smart Inventory Replenishment for Odoo 19
=================================================================
- Native ML Model Registry (Gradient Boosting, Random Forest, Ridge & Auto-Benchmark Arena)
- Weekly Time-Series Forecasting with 95% Prediction Intervals & Feature Explainability
- K-Means Behavioral & ABC/XYZ Product Segmentation
- Dynamic AI Safety Stock, Reorder Points & Stockout Risk Scoring
- One-Click & Batch Vendor RFQ Generation + Native Reorder Rule Sync
- Interactive OWL Forecast Command Center Dashboard
    """,
    'author': 'Ali Saieed',
    'license': 'LGPL-3',
    'depends': [
        'mail',
        'sale_stock',
        'purchase',
        'stock',
        'web',
    ],
    'data': [
        'security/ai_forecast_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'data/ir_cron_data.xml',
        'wizard/ai_replenishment_wizard_views.xml',
        'views/ai_forecast_model_views.xml',
        'views/ai_demand_forecast_views.xml',
        'views/product_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ai_inventory_forecast/static/src/dashboard/ai_forecast_dashboard.scss',
            'ai_inventory_forecast/static/src/dashboard/ai_forecast_dashboard.js',
            'ai_inventory_forecast/static/src/dashboard/ai_forecast_dashboard.xml',
        ],
    },
    'application': True,
    'installable': True,
}
