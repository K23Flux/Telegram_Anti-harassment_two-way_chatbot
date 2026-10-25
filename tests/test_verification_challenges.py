import importlib.util
from pathlib import Path
import re
import sys
from unittest.mock import AsyncMock

import pytest

from services import challenges


@pytest.fixture
def verification(monkeypatch):
    monkeypatch.setitem(sys.modules, "services.challenges", challenges)
    module_path = Path(__file__).resolve().parents[1] / "services" / "verification.py"
    spec = importlib.util.spec_from_file_location(
        "services.verification_under_test",
        module_path,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    monkeypatch.setattr(module.config, "MAX_VERIFICATION_ATTEMPTS", 3)
    monkeypatch.setattr(module.config, "VERIFICATION_TIMEOUT", 300)
    monkeypatch.setattr(module.db, "update_user_verification", AsyncMock())
    monkeypatch.setattr(module.db, "add_to_blacklist", AsyncMock())
    yield module
    module.pending_verifications.clear()
    module.failed_attempts.clear()


def _solve(question: str) -> str:
    a, op, b = re.match(r"(\d+) ([+\-×]) (\d+) = \?", question).groups()
    a, b = int(a), int(b)
    return str({"+": a + b, "-": a - b, "×": a * b}[op])


def test_random_challenge_answers_are_correct_and_non_negative():
    for _ in range(500):
        challenge = challenges.random_challenge()
        assert challenge["correct_answer"] == _solve(challenge["question"])
        assert int(challenge["correct_answer"]) >= 0
        assert "options" not in challenge


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("42", "42"),
        (" 42 ", "42"),
        ("４２", "42"),
        ("4 2", "42"),
        ("042", "42"),
        ("42。", "42"),
        ("abc", None),
        ("42元", None),
        ("http://t.me/42", None),
        ("", None),
        (None, None),
        ("1234567", None),
    ],
)
def test_parse_numeric_answer(text, expected):
    assert challenges.parse_numeric_answer(text) == expected


@pytest.mark.asyncio
async def test_correct_typed_answer_verifies_user(verification):
    text, markup = await verification.create_verification(42)
    question = verification.pending_verifications[42]["question"]
    assert question in text
    assert markup is None

    status, _ = await verification.check_typed_answer(42, _solve(question))

    assert status == "success"
    verification.db.update_user_verification.assert_awaited_once_with(42, is_verified=True)
    assert 42 not in verification.pending_verifications


@pytest.mark.asyncio
async def test_non_numeric_text_is_not_an_attempt(verification):
    await verification.create_verification(42)

    status, _ = await verification.check_typed_answer(42, "加我微信 abc123")

    assert status == "not_answer"
    assert verification.failed_attempts.get(42, 0) == 0
    assert 42 in verification.pending_verifications


@pytest.mark.asyncio
async def test_no_pending_question_means_not_an_answer(verification):
    status, _ = await verification.check_typed_answer(42, "12")
    assert status == "not_answer"


@pytest.mark.asyncio
async def test_wrong_answers_then_ban(verification):
    await verification.create_verification(42)

    for remaining in (2, 1):
        question = verification.pending_verifications[42]["question"]
        wrong = str(int(_solve(question)) + 1)
        status, reply = await verification.check_typed_answer(42, wrong)
        assert status == "wrong"
        assert f"还有 {remaining} 次" in reply
        assert verification.pending_verifications[42]["question"] in reply

    question = verification.pending_verifications[42]["question"]
    status, _ = await verification.check_typed_answer(42, str(int(_solve(question)) + 1))

    assert status == "banned"
    verification.db.add_to_blacklist.assert_awaited_once()
    assert 42 not in verification.pending_verifications
    assert 42 not in verification.failed_attempts


@pytest.mark.asyncio
async def test_timeout_does_not_reset_failed_attempts(verification):
    await verification.create_verification(42)
    question = verification.pending_verifications[42]["question"]
    await verification.check_typed_answer(42, str(int(_solve(question)) + 1))

    verification.pending_verifications[42]["created_at"] -= 10_000
    assert verification.get_pending_verification_message(42) is None

    await verification.create_verification(42)
    assert verification.failed_attempts[42] == 1


@pytest.mark.asyncio
async def test_typed_unblock_answer(monkeypatch):
    from services import blacklist

    monkeypatch.setattr(blacklist.db, "is_blacklisted", AsyncMock(return_value=(True, False)))
    monkeypatch.setattr(blacklist.db, "remove_from_blacklist", AsyncMock())
    monkeypatch.setattr(blacklist.db, "set_user_blacklist_strikes", AsyncMock())
    monkeypatch.setattr(blacklist.db, "add_to_blacklist", AsyncMock())
    blacklist.pending_unblocks.clear()

    text, markup = await blacklist.start_unblock_process(42)
    assert markup is None and blacklist.has_pending_unblock(42)
    question = blacklist.pending_unblocks[42]["question"]
    assert question in text

    reply, ok = await blacklist.verify_unblock_text(42, "不是数字")
    assert reply is None and ok is False and blacklist.has_pending_unblock(42)

    reply, ok = await blacklist.verify_unblock_text(42, _solve(question))
    assert ok is True
    blacklist.db.remove_from_blacklist.assert_awaited_once_with(42)

    await blacklist.start_unblock_process(42)
    question = blacklist.pending_unblocks[42]["question"]
    reply, ok = await blacklist.verify_unblock_text(42, str(int(_solve(question)) + 1))
    assert ok is False and "永久" in reply
    assert blacklist.db.add_to_blacklist.await_args.kwargs["permanent"] is True


@pytest.mark.asyncio
async def test_turnstile_is_default_when_configured(monkeypatch, verification):
    monkeypatch.setattr(verification.config, "TURNSTILE_SITE_KEY", "site")
    monkeypatch.setattr(verification.config, "TURNSTILE_SECRET_KEY", "secret")
    monkeypatch.setattr(verification.config, "VERIFY_WEBAPP_URL", "https://verify.example.com/")

    text, keyboard = await verification.create_verification(42)

    buttons = [button for row in keyboard.inline_keyboard for button in row]
    assert buttons[0].web_app.url == "https://verify.example.com/"
    assert buttons[1].callback_data == verification.SWITCH_TO_MATH_CALLBACK
    # 等 Turnstile 时发数字不算作答
    status, _ = await verification.check_typed_answer(42, "12")
    assert status == "not_answer"

    text, keyboard = await verification.create_verification(42, "math")
    assert keyboard is None and "= ?" in text


@pytest.mark.asyncio
async def test_math_only_when_turnstile_not_configured(monkeypatch, verification):
    monkeypatch.setattr(verification.config, "TURNSTILE_SITE_KEY", "")
    text, keyboard = await verification.create_verification(42)
    assert keyboard is None and "= ?" in text
