{
    'name': 'AI Chat Assistant',
    'version': '20.0.1.2.0',
    'category': 'Productivity',
    'summary': 'Chat with AI inside Odoo with live internet access, file extraction, document creation, and archive tools',
    'author': 'Derry Sabastian',
    'license': 'LGPL-3',
    'depends': ['base', 'web', 'base_setup'],
    'data': [
        'security/ir.access.csv',
        'views/res_config_settings_views.xml',
        'views/ai_chat_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ai_chat_assistant/static/src/**/*.scss',
            'ai_chat_assistant/static/src/**/*.js',
            'ai_chat_assistant/static/src/**/*.xml',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
}
