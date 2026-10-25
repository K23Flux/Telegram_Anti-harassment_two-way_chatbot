import logging
import asyncio
from telegram import Update
from telegram.ext import Application
from config import config
from handlers import register_handlers
from database.db_manager import DatabaseManager
from services.error_notifier import error_handler
from services.telegram_commands import register_bot_commands

async def post_init(app: Application):
    config.BOT_ID = app.bot.id
    config.BOT_USERNAME = app.bot.username
    print(f"Bot ID: {config.BOT_ID} 已设置")
    print(f"Bot Username: {config.BOT_USERNAME} 已设置")
    await register_bot_commands(app)

    if config.turnstile_enabled():
        from handlers.user_handler import complete_turnstile_verification
        from services.turnstile_web import start_web_server
        app.bot_data["turnstile_web_runner"] = await start_web_server(
            app, complete_turnstile_verification
        )
    else:
        logging.info("未配置 Turnstile，人机验证只用算术题")


async def post_shutdown(app: Application):
    runner = app.bot_data.pop("turnstile_web_runner", None)
    if runner is not None:
        await runner.cleanup()

def main():
    logging.basicConfig(
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        level=logging.INFO
    )
    # httpx 的 INFO 日志会把带 Bot Token 的完整请求地址打出来，而且每次轮询都打一条
    logging.getLogger("httpx").setLevel(logging.WARNING)

    # Python 3.14 不再为主线程隐式创建事件循环，显式设置可兼容 PTB 的 run_polling。
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    db_manager = DatabaseManager(config.DATABASE_PATH)
    loop.run_until_complete(db_manager.initialize())

    app = Application.builder().token(config.BOT_TOKEN).post_init(post_init).post_shutdown(post_shutdown).build()

    register_handlers(app)
    app.add_error_handler(error_handler)

    config.validate()

    logging.info("Bot启动中...")
    app.run_polling(allowed_updates=[
        Update.MESSAGE,
        Update.EDITED_MESSAGE,
        Update.CALLBACK_QUERY,
    ])

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        logging.info("Bot已停止")
    except Exception as e:
        logging.error(f"启动失败: {e}")
        import traceback
        traceback.print_exc()
