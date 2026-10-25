"""验证改成手打数字之后：答对把之前存着的消息按顺序转出去；旧按钮只提示失效。"""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest


def _stub_module(monkeypatch, name, **attributes):
    module = ModuleType(name)
    for attribute, value in attributes.items():
        setattr(module, attribute, value)
    monkeypatch.setitem(sys.modules, name, module)
    return module


def _load(monkeypatch, relative_path, module_name):
    module_path = Path(__file__).resolve().parents[1] / relative_path
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_user_handler(monkeypatch, check_result):
    check = AsyncMock(return_value=check_result)
    _stub_module(
        monkeypatch,
        "services.verification",
        check_typed_answer=check,
        clear_verification=lambda user_id: None,
        create_verification=AsyncMock(return_value=("new question", None)),
        is_verification_pending=lambda user_id: (True, False),
        get_pending_verification_message=lambda user_id: ("pending question", None),
    )
    _stub_module(monkeypatch, "services.thread_manager", get_or_create_thread=AsyncMock())
    _stub_module(monkeypatch, "services.rate_limiter", rate_limiter=SimpleNamespace())
    module = _load(monkeypatch, "handlers/user_handler.py", "tests.typed_verification_user_handler")
    monkeypatch.setattr(module.config, "VERIFICATION_ENABLED", True)
    monkeypatch.setattr(
        module.rate_limiter,
        "check_user_rate_limit",
        AsyncMock(return_value=(False, False)),
        raising=False,
    )
    monkeypatch.setattr(module.db, "is_blacklisted", AsyncMock(return_value=(False, False)))
    monkeypatch.setattr(module.db, "get_user", AsyncMock(return_value={"is_verified": False}))
    monkeypatch.setattr(module.db, "update_user_profile", AsyncMock())
    return module, check


def _update(message_id, text):
    user = SimpleNamespace(
        id=42, username="u", first_name="U", last_name=None, language_code="zh"
    )
    message = SimpleNamespace(
        message_id=message_id, chat_id=42, text=text, reply_text=AsyncMock()
    )
    return SimpleNamespace(effective_message=message, effective_user=user)


@pytest.mark.asyncio
async def test_correct_answer_forwards_pending_batches_in_order(monkeypatch):
    user_handler, check = _load_user_handler(monkeypatch, ("success", "验证成功！"))
    first_batch = [object()]
    second_batch = [object(), object()]
    context = SimpleNamespace(user_data={"pending_updates": [first_batch, second_batch]})
    forwarded = []

    async def record_forward(batch, forwarded_context, user_id):
        forwarded.append(batch)
        return True

    monkeypatch.setattr(user_handler, "_forward_verified_messages", record_forward)
    answer = _update(300, "57")

    await user_handler._handle_new_messages([answer], context)

    check.assert_awaited_once_with(42, "57")
    assert forwarded == [first_batch, second_batch]
    assert "pending_updates" not in context.user_data
    answer.effective_message.reply_text.assert_awaited_once_with("验证成功！")


@pytest.mark.asyncio
async def test_wrong_answer_is_not_queued_for_forwarding(monkeypatch):
    user_handler, _ = _load_user_handler(monkeypatch, ("wrong", "答案错误"))
    context = SimpleNamespace(user_data={})
    answer = _update(300, "1")

    await user_handler._handle_new_messages([answer], context)

    assert "pending_updates" not in context.user_data
    answer.effective_message.reply_text.assert_awaited_once_with("答案错误")


@pytest.mark.asyncio
async def test_ban_drops_messages_waiting_for_verification(monkeypatch):
    user_handler, _ = _load_user_handler(monkeypatch, ("banned", "封禁"))
    context = SimpleNamespace(user_data={"pending_updates": [[object()]]})

    await user_handler._handle_new_messages([_update(300, "1")], context)

    assert "pending_updates" not in context.user_data


@pytest.mark.asyncio
async def test_unanswered_spam_keeps_only_recent_batches(monkeypatch):
    user_handler, _ = _load_user_handler(monkeypatch, ("not_answer", ""))
    context = SimpleNamespace(user_data={})

    for message_id in range(1, 31):
        await user_handler._handle_new_messages([_update(message_id, "广告")], context)

    batches = context.user_data["pending_updates"]
    assert len(batches) == user_handler.MAX_PENDING_BATCHES
    assert batches[-1][0].effective_message.message_id == 30


@pytest.mark.asyncio
async def test_failed_batch_keeps_requeued_current_batch_and_unprocessed_tail(monkeypatch):
    user_handler, _ = _load_user_handler(monkeypatch, ("not_answer", ""))
    current_batch = [object()]
    second_batch = [object()]
    third_batch = [object()]
    requeued_current = [object()]
    context = SimpleNamespace(
        user_data={"pending_updates": [current_batch, second_batch, third_batch]},
    )

    async def fail_after_requeue(batch, forwarded_context, user_id):
        assert batch == current_batch
        forwarded_context.user_data["pending_updates"] = [requeued_current]
        return False

    monkeypatch.setattr(user_handler, "_forward_verified_messages", fail_after_requeue)

    forwarded = await user_handler._forward_pending_batches(context, 42)

    assert forwarded is False
    assert context.user_data["pending_updates"] == [
        requeued_current,
        second_batch,
        third_batch,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("data", ["verify:abc:1", "unblock_2"])
async def test_old_verification_buttons_only_say_expired(monkeypatch, data):
    handlers_package = _stub_module(monkeypatch, "handlers")
    handlers_package.__path__ = []
    _stub_module(monkeypatch, "services.thread_manager", build_user_info_card_keyboard=AsyncMock())
    _stub_module(
        monkeypatch,
        "services.verification",
        SWITCH_TO_MATH_CALLBACK="verify_math",
        create_verification=AsyncMock(),
    )
    database_package = _stub_module(monkeypatch, "database")
    database_package.__path__ = []
    database_models = _stub_module(monkeypatch, "database.models", is_admin=AsyncMock())
    database_package.models = database_models
    callback_handler = _load(
        monkeypatch, "handlers/callback_handler.py", "handlers.callback_handler_under_test"
    )
    query = SimpleNamespace(
        answer=AsyncMock(),
        data=data,
        from_user=SimpleNamespace(id=42),
        edit_message_text=AsyncMock(),
    )

    await callback_handler.handle_callback(SimpleNamespace(callback_query=query), SimpleNamespace())

    query.answer.assert_awaited_once()
    assert "已失效" in query.edit_message_text.await_args.kwargs["text"]
    database_models.is_admin.assert_not_awaited()



def _fake_application(pending=None):
    from collections import defaultdict

    application = SimpleNamespace(
        bot=SimpleNamespace(send_message=AsyncMock()),
        user_data=defaultdict(dict),
        chat_data=defaultdict(dict),
        bot_data={},
    )
    if pending is not None:
        application.user_data[42]["pending_updates"] = pending
    return application



@pytest.mark.asyncio
async def test_web_verification_marks_user_and_forwards_pending(monkeypatch):
    user_handler, _ = _load_user_handler(monkeypatch, ("not_answer", ""))
    monkeypatch.setattr(user_handler.db, "is_blacklisted", AsyncMock(return_value=(False, False)))
    monkeypatch.setattr(user_handler.db, "update_user_verification", AsyncMock())
    clear = []
    monkeypatch.setattr(user_handler, "clear_verification", clear.append)
    first, second = [object()], [object()]
    application = _fake_application([first, second])
    forwarded = []

    async def record_forward(batch, context, user_id):
        assert context.user_data is application.user_data[42]
        forwarded.append(batch)
        return True

    monkeypatch.setattr(user_handler, "_forward_verified_messages", record_forward)
    queued = []

    def enqueue(context, conversation_id, callback, **kwargs):
        queued.append(callback)
        return True

    monkeypatch.setattr(user_handler, "enqueue_serialized", enqueue)

    status = await user_handler.complete_turnstile_verification(application, 42)
    await queued[0]()

    assert status == "ok"
    user_handler.db.update_user_verification.assert_awaited_once_with(42, is_verified=True)
    assert clear == [42]
    assert forwarded == [first, second]
    application.bot.send_message.assert_awaited_once_with(42, "验证成功！")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("blocked", "user", "expected"),
    [
        ((True, False), {"is_verified": False}, "blocked"),
        ((False, False), None, "unknown"),
        ((False, False), {"is_verified": True}, "already"),
    ],
)
async def test_web_verification_edge_cases(monkeypatch, blocked, user, expected):
    user_handler, _ = _load_user_handler(monkeypatch, ("not_answer", ""))
    monkeypatch.setattr(user_handler.db, "is_blacklisted", AsyncMock(return_value=blocked))
    monkeypatch.setattr(user_handler.db, "get_user", AsyncMock(return_value=user))
    monkeypatch.setattr(user_handler.db, "update_user_verification", AsyncMock())
    monkeypatch.setattr(user_handler, "clear_verification", lambda user_id: None)

    status = await user_handler.complete_turnstile_verification(_fake_application(), 42)

    assert status == expected
    user_handler.db.update_user_verification.assert_not_awaited()


@pytest.mark.asyncio
async def test_switch_to_math_button_sends_math_question(monkeypatch):
    handlers_package = _stub_module(monkeypatch, "handlers")
    handlers_package.__path__ = []
    _stub_module(monkeypatch, "services.thread_manager", build_user_info_card_keyboard=AsyncMock())
    create = AsyncMock(return_value=("算术题 12 + 30 = ?", None))
    _stub_module(
        monkeypatch,
        "services.verification",
        SWITCH_TO_MATH_CALLBACK="verify_math",
        create_verification=create,
    )
    database_package = _stub_module(monkeypatch, "database")
    database_package.__path__ = []
    database_models = _stub_module(
        monkeypatch,
        "database.models",
        get_user=AsyncMock(return_value={"is_verified": False}),
        is_blacklisted=AsyncMock(return_value=(False, False)),
        is_admin=AsyncMock(),
    )
    database_package.models = database_models
    callback_handler = _load(
        monkeypatch, "handlers/callback_handler.py", "handlers.callback_handler_math_test"
    )
    query = SimpleNamespace(
        answer=AsyncMock(),
        data="verify_math",
        from_user=SimpleNamespace(id=42),
        edit_message_text=AsyncMock(),
    )

    await callback_handler.handle_callback(SimpleNamespace(callback_query=query), SimpleNamespace())

    create.assert_awaited_once_with(42, "math")
    assert query.edit_message_text.await_args.kwargs["text"] == "算术题 12 + 30 = ?"
