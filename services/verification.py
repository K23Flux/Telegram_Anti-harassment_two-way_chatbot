"""新用户人机验证。

两种方式：
- turnstile：默认（配置了 Turnstile 时）。机器人发一个按钮，以 Telegram Mini App
  打开验证页，过了 Cloudflare Turnstile 后由网页服务调 complete_turnstile_verification。
- math：页面打不开时用户可以点「改答算术题」，直接回复数字作答；没配 Turnstile 时只用它。

答错次数单独记在 failed_attempts 里，题目超时重新出题也不清零，
只有通过验证或被封禁后才清掉，防止靠「等超时」无限重试。
"""

import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from database import models as db
from config import config
from services.challenges import random_challenge, parse_numeric_answer

pending_verifications = {}
failed_attempts = {}

MATH_PROMPT = "请完成人机验证：直接回复下面算式的结果（只发数字）。\n\n"
TURNSTILE_PROMPT = (
    "请完成人机验证：点下面的「点我验证」，在打开的页面里完成验证即可。\n\n"
    "页面打不开或一直转圈的话，点「改答算术题」。"
)
SWITCH_TO_MATH_CALLBACK = "verify_math"


def _turnstile_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ 点我验证", web_app=WebAppInfo(url=config.VERIFY_WEBAPP_URL))],
        [InlineKeyboardButton("页面打不开？改答算术题", callback_data=SWITCH_TO_MATH_CALLBACK)],
    ])


def _prompt(verification):
    """返回 (提示文字, 按钮或 None)。"""
    if verification['mode'] == 'turnstile':
        return TURNSTILE_PROMPT, _turnstile_keyboard()
    return MATH_PROMPT + verification['question'], None


def _new_verification(user_id: int, mode: str):
    verification = {'mode': mode, 'created_at': time.time()}
    if mode == 'math':
        challenge = random_challenge()
        verification['answer'] = challenge['correct_answer']
        verification['question'] = challenge['question']
    pending_verifications[user_id] = verification
    return verification


def _active_verification(user_id: int):
    verification = pending_verifications.get(user_id)
    if not verification:
        return None
    if time.time() - verification['created_at'] > config.VERIFICATION_TIMEOUT:
        del pending_verifications[user_id]
        return None
    return verification


def default_mode() -> str:
    return 'turnstile' if config.turnstile_enabled() else 'math'


async def create_verification(user_id: int, mode: str | None = None):
    """出一道新题，返回 (提示文字, 按钮或 None)。"""
    verification = _new_verification(user_id, mode or default_mode())
    return _prompt(verification)


def clear_verification(user_id: int) -> None:
    pending_verifications.pop(user_id, None)
    failed_attempts.pop(user_id, None)


async def check_typed_answer(user_id: int, text) -> tuple[str, str]:
    """检查用户回复的算术题答案。

    返回 (状态, 回复给用户的文字)，状态是：
    - "not_answer"：没有进行中的算术题，或这条不是纯数字，调用方按普通消息处理；
    - "success"：答对，已标记为通过验证；
    - "wrong"：答错，回复里带了一道新题；
    - "banned"：错太多次，已临时封禁。
    """
    verification = _active_verification(user_id)
    answer = parse_numeric_answer(text)
    if verification is None or verification['mode'] != 'math' or answer is None:
        return "not_answer", ""

    if answer == verification['answer']:
        clear_verification(user_id)
        await db.update_user_verification(user_id, is_verified=True)
        return "success", "验证成功！"

    attempts = failed_attempts.get(user_id, 0) + 1
    failed_attempts[user_id] = attempts
    if attempts >= config.MAX_VERIFICATION_ATTEMPTS:
        clear_verification(user_id)
        await db.add_to_blacklist(user_id, reason="人机验证失败次数过多", blocked_by=config.BOT_ID)
        return "banned", (
            "答错次数过多，您已被暂时封禁。\n\n"
            "如果是误操作，可以再发一条消息，回答解封题解除限制（只有一次机会）。"
        )

    next_verification = _new_verification(user_id, 'math')
    remaining = config.MAX_VERIFICATION_ATTEMPTS - attempts
    text, _ = _prompt(next_verification)
    return "wrong", f"答案错误，还有 {remaining} 次机会。\n\n{text}"


def is_verification_pending(user_id: int) -> tuple[bool, bool]:
    if user_id not in pending_verifications:
        return False, True
    if _active_verification(user_id) is None:
        return False, True
    return True, False


def get_pending_verification_message(user_id: int):
    """有进行中的验证时返回 (提示文字, 按钮或 None)，否则 None。"""
    verification = _active_verification(user_id)
    if verification is None:
        return None
    return _prompt(verification)
