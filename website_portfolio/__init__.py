# Part of the website_portfolio module.

PORTFOLIO_SECTIONS = [
    ('Tentang', '/portfolio#tentang', 10),
    ('Sistem', '/portfolio#sistem', 15),
    ('Keahlian', '/portfolio#keahlian', 20),
    ('Pengalaman', '/portfolio#pengalaman', 30),
    ('Proyek', '/portfolio#proyek', 40),
    ('Kredensial', '/portfolio#kredensial', 50),
    ('Kontak', '/portfolio#kontak', 60),
]


def _setup_portfolio_menu(env):
    """Attach the portfolio page and its section links to the active site menu."""
    website = env['website'].search([], limit=1)
    page = env.ref('website_portfolio.portfolio_page_record', raise_if_not_found=False)
    if not website or not page:
        return

    Menu = env['website.menu']
    root = website.menu_id
    if not root:
        return

    parent = Menu.search([
        ('website_id', '=', website.id),
        ('parent_id', '=', root.id),
        ('page_id', '=', page.id),
    ], limit=1)
    parent_values = {
        'name': 'Portfolio',
        'page_id': page.id,
        'parent_id': root.id,
        'website_id': website.id,
        'sequence': 30,
    }
    if parent:
        parent.write(parent_values)
    else:
        parent = Menu.create(parent_values)

    for name, url, sequence in PORTFOLIO_SECTIONS:
        child = Menu.search([
            ('website_id', '=', website.id),
            ('parent_id', '=', parent.id),
            ('name', '=', name),
        ], limit=1)
        values = {
            'name': name,
            'url': url,
            'parent_id': parent.id,
            'website_id': website.id,
            'sequence': sequence,
        }
        if child:
            child.write(values)
        else:
            Menu.create(values)


def post_init_hook(env):
    """Use the portfolio as homepage and wire its navigation."""
    website = env['website'].search([], limit=1)
    if website and not website.homepage_url:
        website.homepage_url = '/portfolio'
    _setup_portfolio_menu(env)
