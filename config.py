import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    BOT_TOKEN = os.getenv('BOT_TOKEN')
    BOT_ID = None
    BOT_USERNAME = None
    FORUM_GROUP_ID = int(os.getenv('FORUM_GROUP_ID') or 0)
    ADMIN_IDS = [int(id) for id in os.getenv('ADMIN_IDS', '').split(',') if id]
    
    VERIFICATION_ENABLED = os.getenv('VERIFICATION_ENABLED', 'true').lower() == 'true'
    AUTO_UNBLOCK_ENABLED = os.getenv('AUTO_UNBLOCK_ENABLED', 'true').lower() == 'true'
    
    DATABASE_PATH = os.getenv('DATABASE_PATH', './data/bot.db')
    
    MAX_WORKERS = int(os.getenv('MAX_WORKERS', '5'))
    
    VERIFICATION_TIMEOUT = int(os.getenv('VERIFICATION_TIMEOUT', '300'))
    MAX_VERIFICATION_ATTEMPTS = int(os.getenv('MAX_VERIFICATION_ATTEMPTS', '3'))
    
    MAX_MESSAGES_PER_MINUTE = int(os.getenv('MAX_MESSAGES_PER_MINUTE', '30'))

    # Cloudflare Turnstile 验证（三项都填了才启用，否则只用算术题）
    TURNSTILE_SITE_KEY = os.getenv('TURNSTILE_SITE_KEY', '').strip()
    TURNSTILE_SECRET_KEY = os.getenv('TURNSTILE_SECRET_KEY', '').strip()
    # 验证页面的公网地址（https），由反代转到下面的监听端口
    VERIFY_WEBAPP_URL = os.getenv('VERIFY_WEBAPP_URL', '').strip()
    WEB_LISTEN_HOST = os.getenv('WEB_LISTEN_HOST', '0.0.0.0')
    WEB_LISTEN_PORT = int(os.getenv('WEB_LISTEN_PORT', '8080'))

    def turnstile_enabled(self) -> bool:
        return bool(self.TURNSTILE_SITE_KEY and self.TURNSTILE_SECRET_KEY and self.VERIFY_WEBAPP_URL)

    @classmethod
    def validate(cls):
        if not cls.BOT_TOKEN:
            raise ValueError("BOT_TOKEN未设置")
        if not cls.FORUM_GROUP_ID or not cls.ADMIN_IDS:
            print("警告: FORUM_GROUP_ID 或 ADMIN_IDS 未设置。只有 /getid 功能可用。")

config = Config()
