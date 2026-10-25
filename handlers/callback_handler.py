import logging
from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes
from services.blacklist import (
    block_user,
    build_blacklist_view,
    build_stats_view,
    build_users_view,
    unblock_user,
)
from database import models as db
from services.verification import SWITCH_TO_MATH_CALLBACK, create_verification
from services.thread_manager import build_user_info_card_keyboard

logger = logging.getLogger(__name__)


async def _refresh_usercard_keyboard(query, target_user_id: int):
    keyboard = await build_user_info_card_keyboard(target_user_id)

    try:
        await query.edit_message_reply_markup(reply_markup=keyboard)
    except BadRequest as exc:
        if "message is not modified" not in exc.message.lower():
            raise


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """所有内联按钮的入口。每个回调只 answer 一次（重复 answer 会报错，导致后续逻辑不执行）。"""
    query = update.callback_query
    data = query.data or ""
    user_id = query.from_user.id

    # ---- 用户按钮：Turnstile 页面打不开，改答算术题 ----
    if data == SWITCH_TO_MATH_CALLBACK:
        await query.answer()
        user_data = await db.get_user(user_id)
        if user_data and user_data.get("is_verified"):
            await query.edit_message_text(text="您已通过验证，可以直接发送消息。", reply_markup=None)
            return
        is_blocked, _ = await db.is_blacklisted(user_id)
        if is_blocked:
            await query.edit_message_text(text="您当前处于封禁状态，请重新发一条消息按提示操作。", reply_markup=None)
            return
        text, _ = await create_verification(user_id, "math")
        await query.edit_message_text(text=text, reply_markup=None)
        return

    # ---- 旧版验证 / 解封题的按钮：已改成直接回复数字，旧消息上的按钮点了只提示 ----
    if data.startswith("verify:") or data.startswith("unblock_"):
        await query.answer()
        try:
            await query.edit_message_text(
                text="验证方式已更新，这道题已失效。请重新发一条消息，按提示直接回复数字答案。",
                reply_markup=None,
            )
        except TelegramError:
            logger.debug("旧验证按钮所在消息无法修改", exc_info=True)
        return

    # ---- 以下都是管理员按钮 ----
    if not await db.is_admin(user_id):
        await query.answer("只有管理员可以操作。", show_alert=True)
        return

    if data.startswith("usercard_block_"):
        target = _int_suffix(data, 2)
        if target is None:
            await query.answer()
            return
        is_blocked, _ = await db.is_blacklisted(target)
        if is_blocked:
            response = await unblock_user(target)
        else:
            response = await block_user(target, "用户信息卡片快捷封禁", user_id, permanent=True)
        await query.answer(response, show_alert=True)
        await _refresh_usercard_keyboard(query, target)
        return

    if data.startswith("admin_unblock_"):
        parts = data.split("_")
        target = _int_suffix(data, 2)
        page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
        if target is None:
            await query.answer()
            return
        await query.answer(await unblock_user(target), show_alert=True)
        text, keyboard = await build_blacklist_view(page)
        await _edit_html(query, text, keyboard)
        return

    await query.answer()
    if data == "stats_menu":
        text, keyboard = await build_stats_view()
    elif data.startswith("users_page_"):
        text, keyboard = await build_users_view(_int_suffix(data, 2) or 1)
    elif data.startswith("bl_page_"):
        text, keyboard = await build_blacklist_view(_int_suffix(data, 2) or 1)
    else:
        return
    await _edit_html(query, text, keyboard)


def _int_suffix(data: str, index: int):
    try:
        return int(data.split("_")[index])
    except (IndexError, ValueError):
        return None


async def _edit_html(query, text, keyboard):
    try:
        await query.edit_message_text(text=text, reply_markup=keyboard, parse_mode=ParseMode.HTML)
    except BadRequest as exc:
        if "message is not modified" not in exc.message.lower():
            raise
