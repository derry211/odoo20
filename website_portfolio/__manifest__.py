{
    'name': 'Website Portfolio',
    'version': '20.0.1.0.0',
    'category': 'Website/Website',
    'summary': 'Personal portfolio page for Derry Sabastian',
    'author': 'Derry Sabastian',
    'license': 'LGPL-3',
    'depends': ['website'],
    'data': [
        'data/portfolio_data.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'website_portfolio/static/src/css/portfolio.css',
            'website_portfolio/static/src/js/portfolio.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'post_init_hook': 'post_init_hook',
}
