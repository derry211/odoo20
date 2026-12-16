{
    "name": "Custom ERP Login",
    "version": "20.0.1.0.0",
    "category": "Themes/Backend",
    "summary": "Modern interactive login page for Odoo 20",
    "license": "LGPL-3",
    "depends": ["web"],
    "data": [
        "views/login_templates.xml",
    ],
    "assets": {
        "web.assets_frontend": [
            "custom_erp_login/static/src/scss/login.scss",
            "custom_erp_login/static/src/js/login.js",
        ],
    },
    "installable": True,
    "application": False,
}
