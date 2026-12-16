# -*- coding: utf-8 -*-
{
    'name': 'Aesthetic Login Page',
    'version': '20.0.1.1.0',
    'category': 'Hidden',
    'summary': 'Modern and responsive Odoo login page design',
    'description': '''
        Gives the standard Odoo login page a clean, modern and responsive
        appearance without changing the login flow or Odoo core files.
    ''',
    'author': 'Custom20',
    'license': 'LGPL-3',
    'depends': ['web'],
    'data': [
        'views/login_templates.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'aesthetic_login_page/static/src/scss/login.scss',
            'aesthetic_login_page/static/src/js/login.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
