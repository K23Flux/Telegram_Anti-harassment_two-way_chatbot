"""新用户人机验证：机器人出一道算术题，用户直接回复数字。

- 不再用按钮，乱点、查题库都过不了。
- 答错次数单独记在 failed_attempts 里，题目超时重新出题也不清零，
  只有答对或被封禁后才清掉，防止靠「等超时」无限重试。
"""

import time

from database import models as db
from config import config
from services.challenges import random_challenge, parse_numeric_answer

pending_verifications = {}
failed_attempts = {}

PROMPT = "请完成人机验证：直接回复下面算式的结果（只发数字）。\n\n"


def _question_text(verification) -> str:
    return PROMPT + verification['question']


def _new_verification(user_id: int):
    challenge = random_challenge()
    verification = {
        'answer': challenge['correct_answer'],
        'question': challenge['question'],
        'created_at': time.time(),
    }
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


async def create_verification(user_id: int):
    """出一道新题，返回 (提示文字, None)。第二项保留给调用方当 reply_markup 用。"""
    verification = _new_verification(user_id)
    return _question_text(verification), None


async def check_typed_answer(user_id: int, text) -> tuple[str, str]:
    """检查用户回复的答案。

    返回 (状态, 回复给用户的文字)，状态是：
    - "not_answer"：没有进行中的题，或这条不是纯数字，调用方按普通消息处理；
    - "success"：答对，已标记为通过验证；
    - "wrong"：答错，回复里带了一道新题；
    - "banned"：错太多次，已临时封禁。
    """
    verification = _active_verification(user_id)
    answer = parse_numeric_answer(text)
    if verification is None or answer is None:
        return "not_answer", ""

    if answer == verification['answer']:
        pending_verifications.pop(user_id, None)
        failed_attempts.pop(user_id, None)
        await db.update_user_verification(user_id, is_verified=True)
        return "success", "验证成功！"

    attempts = failed_attempts.get(user_id, 0) + 1
    failed_attempts[user_id] = attempts
    if attempts >= config.MAX_VERIFICATION_ATTEMPTS:
        pending_verifications.pop(user_id, None)
        failed_attempts.pop(user_id, None)
        await db.add_to_blacklist(user_id, reason="人机验证失败次数过多", blocked_by=config.BOT_ID)
        return "banned", (
            "答错次数过多，您已被暂时封禁。\n\n"
            "如果是误操作，可以再发一条消息，回答解封题解除限制（只有一次机会）。"
        )

    next_verification = _new_verification(user_id)
    remaining = config.MAX_VERIFICATION_ATTEMPTS - attempts
    return "wrong", (
        f"答案错误，还有 {remaining} 次机会。\n\n" + _question_text(next_verification)
    )


def is_verification_pending(user_id: int) -> tuple[bool, bool]:
    if user_id not in pending_verifications:
        return False, True
    if _active_verification(user_id) is None:
        return False, True
    return True, False


def get_pending_verification_message(user_id: int):
    """有进行中的题时返回 (题目, None)，否则 None。"""
    verification = _active_verification(user_id)
    if verification is None:
        return None
    return verification['question'], None
