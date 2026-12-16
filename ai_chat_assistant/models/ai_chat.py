from odoo import api, fields, models, _


class AiChatSession(models.Model):
    _name = 'ai.chat.session'
    _description = 'AI Chat Session'
    _order = 'last_activity desc, id desc'

    name = fields.Char(
        string='Title',
        required=True,
        default=lambda self: _('New Chat'),
    )
    user_id = fields.Many2one(
        'res.users',
        string='User',
        required=True,
        index=True,
        ondelete='cascade',
        default=lambda self: self.env.user,
    )
    message_ids = fields.One2many(
        'ai.chat.message',
        'session_id',
        string='Messages',
    )
    last_activity = fields.Datetime(
        string='Last Activity',
        default=fields.Datetime.now,
        required=True,
        index=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('user_id'):
                vals['user_id'] = self.env.user.id
        return super().create(vals_list)

    def action_open_chat(self):
        """Open this session in the AI Chat client action."""
        self.ensure_one()
        action = self.env.ref('ai_chat_assistant.action_ai_chat').sudo().read()[0]
        action['context'] = {'default_session_id': self.id}
        return action


class AiChatMessage(models.Model):
    _name = 'ai.chat.message'
    _description = 'AI Chat Message'
    _order = 'id asc'

    session_id = fields.Many2one(
        'ai.chat.session',
        string='Session',
        required=True,
        index=True,
        ondelete='cascade',
    )
    user_id = fields.Many2one(
        'res.users',
        related='session_id.user_id',
        string='User',
        store=True,
        index=True,
    )
    role = fields.Selection(
        selection=[
            ('user', 'User'),
            ('assistant', 'Assistant'),
        ],
        string='Role',
        required=True,
        default='user',
        index=True,
    )
    content = fields.Text(string='Content')
    attachment_id = fields.Many2one(
        'ir.attachment',
        string='Attachment',
        ondelete='set null',
    )
    file_ids = fields.One2many(
        'ai.chat.file',
        'message_id',
        string='Files',
    )
    status = fields.Selection(
        selection=[
            ('done', 'Done'),
            ('error', 'Error'),
        ],
        string='Status',
        required=True,
        default='done',
    )
    model_name = fields.Char(string='Model')
    prompt_tokens = fields.Integer(string='Prompt Tokens')
    completion_tokens = fields.Integer(string='Completion Tokens')
    total_tokens = fields.Integer(string='Total Tokens')
    error_message = fields.Text(string='Error Message')

    def unlink(self):
        attachments = self.mapped('attachment_id')
        res = super().unlink()
        attachments.sudo().exists().unlink()
        return res


class AiChatFile(models.Model):
    _name = 'ai.chat.file'
    _description = 'AI Chat File'
    _order = 'id asc'

    message_id = fields.Many2one(
        'ai.chat.message',
        string='Message',
        required=True,
        index=True,
        ondelete='cascade',
    )
    user_id = fields.Many2one(
        'res.users',
        related='message_id.user_id',
        string='User',
        store=True,
        index=True,
    )
    name = fields.Char(string='Filename', required=True)
    mimetype = fields.Char(string='MIME Type', default='application/octet-stream')
    size = fields.Integer(string='Size (bytes)', default=0)
    direction = fields.Selection(
        selection=[
            ('upload', 'Uploaded'),
            ('generated', 'Generated'),
        ],
        string='Direction',
        required=True,
        default='upload',
        index=True,
    )
    category = fields.Char(string='Category', default='other')
    data = fields.Binary(string='File Data', attachment=False)
    extracted_text = fields.Text(string='Extracted Text')
    extracted_info = fields.Text(string='Extraction Info')
