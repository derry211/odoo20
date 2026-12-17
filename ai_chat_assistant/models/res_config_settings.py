from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ai_chat_api_key = fields.Char(
        string='Command Code API Key',
        config_parameter='ai_chat_assistant.api_key',
        help='API key used to authenticate against the AI provider.',
    )
    ai_chat_base_url = fields.Char(
        string='Base URL',
        config_parameter='ai_chat_assistant.base_url',
        default='https://api.commandcode.ai/provider/v1',
        help='OpenAI-compatible API base URL (without /chat/completions).',
    )
    ai_chat_text_model = fields.Char(
        string='Text Model',
        config_parameter='ai_chat_assistant.text_model',
        default='deepseek/deepseek-v4.1-flash-fast',
    )
    ai_chat_vision_model = fields.Char(
        string='Vision Model',
        config_parameter='ai_chat_assistant.vision_model',
        default='deepseek/deepseek-v4-flash-vision-exp',
        help='Model automatically used when the user attaches an image.',
    )
    ai_chat_system_prompt = fields.Char(
        string='System Prompt',
        config_parameter='ai_chat_assistant.system_prompt',
        default=(
            'Kamu adalah asisten AI yang ramah dan membantu di dalam Odoo. '
            'Jawab dengan jelas, akurat, dan terstruktur dalam Bahasa Indonesia '
            'kecuali pengguna menggunakan bahasa lain. Gunakan format Markdown '
            'bila perlu.'
        ),
    )
    ai_chat_history_limit = fields.Integer(
        string='History Limit',
        config_parameter='ai_chat_assistant.history_limit',
        default=20,
        help='Maximum number of previous messages sent as context (excluding the system prompt).',
    )
    ai_chat_max_image_mb = fields.Float(
        string='Max Image Size (MB)',
        config_parameter='ai_chat_assistant.max_image_mb',
        default=5.0,
    )
    ai_chat_max_file_mb = fields.Float(
        string='Max File Size (MB)',
        config_parameter='ai_chat_assistant.max_file_mb',
        default=20.0,
    )
    ai_chat_max_video_mb = fields.Float(
        string='Max Video Size (MB)',
        config_parameter='ai_chat_assistant.max_video_mb',
        default=100.0,
        help='Maximum size of a video uploaded for editing.',
    )
    ai_chat_max_files = fields.Integer(
        string='Max Files per Message',
        config_parameter='ai_chat_assistant.max_files',
        default=8,
    )
    ai_chat_max_tokens = fields.Integer(
        string='Max Tokens',
        config_parameter='ai_chat_assistant.max_tokens',
        default=4096,
    )
    ai_chat_temperature = fields.Float(
        string='Temperature',
        config_parameter='ai_chat_assistant.temperature',
        default=0.7,
    )
    ai_chat_web_enabled = fields.Boolean(
        string='Web Access (Internet Tools)',
        config_parameter='ai_chat_assistant.web_enabled',
        default=True,
        help='Allow the AI to search the internet, read web pages, and get live weather data.',
    )
    ai_chat_web_max_results = fields.Integer(
        string='Web Search Max Results',
        config_parameter='ai_chat_assistant.web_max_results',
        default=6,
        help='Maximum number of search results returned to the AI per web search (1-10).',
    )
    ai_chat_web_fetch_chars = fields.Integer(
        string='Web Page Max Characters',
        config_parameter='ai_chat_assistant.web_fetch_chars',
        default=8000,
        help='Maximum characters read from a web page (500-20000).',
    )
