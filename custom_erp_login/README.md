# Custom ERP Login for Odoo 20

## Important compatibility note
This is a starter module. Odoo 20's exact `web.login` template structure and frontend asset bundle must be confirmed against the exact Odoo 20 source checkout before production deployment. The inherited template adds the visual shell; the native login form must remain rendered by Odoo's `web.login` template.

## Install
1. Copy `custom_erp_login` into an addons directory.
2. Add the addons directory to `addons_path`.
3. Restart Odoo.
4. Update Apps List.
5. Install **Custom ERP Login**.
6. Open `/web/login` in a private browser window and test login, password reset, and mobile layout.

## Background image
Place an appropriately licensed warehouse image at:
`static/src/img/warehouse_bg.jpg`

If no image is supplied, the page uses the dark fallback background.

## Verify template before installing
Inspect the Odoo 20 source:
- `addons/web/views/webclient_templates.xml`
- Search for `id="web.login"` and inspect the login form's surrounding layout.
- Confirm `web.assets_frontend` is the appropriate asset bundle for the login route in this Odoo 20 build.

The CSS styles the native `.oe_login_form` and does not replace its fields, CSRF token, or submit action.

## Test checklist
- Valid and invalid credentials
- Forgot password
- Remember me
- Database selector (if enabled)
- Login with MFA (if configured)
- Desktop, tablet, mobile
- Reduced motion
- Browser console and Odoo server logs
