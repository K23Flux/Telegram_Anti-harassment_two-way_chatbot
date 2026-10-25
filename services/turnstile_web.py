"""Cloudflare Turnstile 验证页（Telegram Mini App）和核验接口。

- GET  /            验证页：Telegram WebApp 脚本 + Turnstile 组件
- POST /api/verify  页面提交 {init_data, token}：
    1. 用 Bot Token 校验 Telegram 签名的 initData，拿到可信的用户 ID（转发链接给别人代过没用）；
    2. 向 Cloudflare siteverify 核验 Turnstile token；
    3. 两样都过了才标记该用户通过验证。
"""

import hashlib
import hmac
import html
import json
import logging
import time
from urllib.parse import parse_qsl

import httpx
from aiohttp import web

from config import config

logger = logging.getLogger(__name__)

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TURNSTILE_ACTION = "tg_verify"
INIT_DATA_MAX_AGE = 3600


def validate_init_data(init_data: str, bot_token: str, max_age: int = INIT_DATA_MAX_AGE, now=None):
    """校验 Telegram Mini App 的 initData，通过时返回 user 字典，否则 None。

    算法见 https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    """
    if not init_data or not bot_token:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError:
        return None
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(f"{key}={pairs[key]}" for key in sorted(pairs))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        return None

    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError:
        return None
    if (now or time.time()) - auth_date > max_age:
        return None

    try:
        user = json.loads(pairs.get("user", ""))
    except ValueError:
        return None
    if not isinstance(user, dict) or not isinstance(user.get("id"), int):
        return None
    return user


async def verify_turnstile_token(token: str, remote_ip: str | None, client=None) -> bool:
    if not token or len(token) > 2048:
        return False
    payload = {"secret": config.TURNSTILE_SECRET_KEY, "response": token}
    if remote_ip:
        payload["remoteip"] = remote_ip
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=10) as owned_client:
                response = await owned_client.post(SITEVERIFY_URL, data=payload)
        else:
            response = await client.post(SITEVERIFY_URL, data=payload)
        result = response.json()
    except (httpx.HTTPError, ValueError):
        logger.warning("Turnstile siteverify 请求失败", exc_info=True)
        return False
    if not result.get("success"):
        logger.info("Turnstile 核验未通过：%s", result.get("error-codes"))
        return False
    if result.get("action") not in (None, "", TURNSTILE_ACTION):
        logger.info("Turnstile action 不符：%s", result.get("action"))
        return False
    return True


PAGE_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>人机验证</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  :root {{ color-scheme: light dark; }}
  body {{
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    font: 16px/1.6 -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--tg-theme-bg-color, #fff); color: var(--tg-theme-text-color, #222);
  }}
  main {{ width: 100%; max-width: 360px; padding: 24px 16px; text-align: center; }}
  h1 {{ font-size: 20px; margin: 0 0 8px; }}
  p {{ margin: 8px 0; color: var(--tg-theme-hint-color, #777); }}
  #widget {{ display: flex; justify-content: center; margin: 20px 0; min-height: 70px; }}
  #status.ok {{ color: #2e9d48; }}
  #status.err {{ color: #d64545; }}
</style>
</head>
<body>
<main>
  <h1>人机验证</h1>
  <p>完成下面的验证后，页面会自动关闭。</p>
  <div id="widget"></div>
  <p id="status">正在加载验证组件…</p>
</main>
<script>
  var tg = window.Telegram && window.Telegram.WebApp;
  var statusEl = document.getElementById("status");
  var done = false;
  var widgetId = null;
  function show(text, kind) {{ statusEl.textContent = text; statusEl.className = kind || ""; }}
  var FALLBACK = "验证页面加载失败。请关闭页面，回到聊天里点「改答算术题」。";
  if (tg) {{ tg.ready(); tg.expand(); }}
  if (!tg || !tg.initData) {{
    show("请回到 Telegram 聊天里，点机器人消息下面的「点我验证」打开本页面。", "err");
  }}

  function submit(token) {{
    show("正在核验…");
    fetch("api/verify", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ init_data: tg.initData, token: token }})
    }}).then(function (r) {{ return r.json(); }}).then(function (data) {{
      if (data.ok) {{
        done = true;
        show(data.message || "验证成功！", "ok");
        setTimeout(function () {{ tg.close(); }}, 1200);
      }} else {{
        show(data.message || "验证没有通过，请重试。", "err");
        if (window.turnstile && widgetId !== null) {{ turnstile.reset(widgetId); }}
      }}
    }}).catch(function () {{
      show("提交失败，请检查网络后重试；还不行就回到聊天里点「改答算术题」。", "err");
      if (window.turnstile && widgetId !== null) {{ turnstile.reset(widgetId); }}
    }});
  }}

  window.onTurnstileLoad = function () {{
    if (!tg || !tg.initData) {{ return; }}
    show("请完成验证");
    widgetId = turnstile.render("#widget", {{
      sitekey: {site_key},
      action: "{action}",
      language: "zh-cn",
      theme: (tg.colorScheme === "dark") ? "dark" : "light",
      callback: submit,
      "error-callback": function () {{ show(FALLBACK, "err"); }},
      "expired-callback": function () {{ show("验证已过期，请重新验证。"); }}
    }});
  }};
  setTimeout(function () {{ if (!window.turnstile && !done && tg && tg.initData) {{ show(FALLBACK, "err"); }} }}, 15000);
</script>
<script src="https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit&onload=onTurnstileLoad"
        async defer onerror="document.getElementById('status').textContent = FALLBACK"></script>
</body>
</html>
"""


def render_page() -> str:
    return PAGE_TEMPLATE.format(
        site_key=json.dumps(config.TURNSTILE_SITE_KEY),
        action=html.escape(TURNSTILE_ACTION),
    )


def _client_ip(request: web.Request) -> str | None:
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.remote


RESULT_MESSAGES = {
    "ok": "验证成功！回到聊天就能继续发消息了。",
    "already": "您已经通过验证了，回到聊天直接发消息即可。",
    "unknown": "请先回到聊天给机器人发一条消息，再点验证按钮。",
    "blocked": "您当前处于封禁状态，请回到聊天按提示操作。",
}


def build_app(application, complete_verification) -> web.Application:
    """complete_verification(application, user_id) -> 状态字符串，见 RESULT_MESSAGES。"""

    async def page(_request):
        return web.Response(
            text=render_page(),
            content_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    async def api_verify(request: web.Request):
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            return web.json_response({"ok": False, "message": "请求格式不对。"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "message": "请求格式不对。"}, status=400)

        user = validate_init_data(str(body.get("init_data") or ""), config.BOT_TOKEN)
        if user is None:
            return web.json_response(
                {"ok": False, "message": "身份校验失败，请回到聊天重新点「点我验证」。"},
                status=403,
            )
        if not await verify_turnstile_token(str(body.get("token") or ""), _client_ip(request)):
            return web.json_response({"ok": False, "message": "验证没有通过，请重试。"}, status=403)

        status = await complete_verification(application, user["id"])
        logger.info("用户 %s 网页验证结果：%s", user["id"], status)
        return web.json_response(
            {"ok": status in ("ok", "already"), "message": RESULT_MESSAGES.get(status, "")}
        )

    async def health(_request):
        return web.Response(text="ok")

    app = web.Application(client_max_size=16 * 1024)
    app.router.add_get("/", page)
    app.router.add_post("/api/verify", api_verify)
    app.router.add_get("/healthz", health)
    return app


async def start_web_server(application, complete_verification):
    runner = web.AppRunner(build_app(application, complete_verification), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, config.WEB_LISTEN_HOST, config.WEB_LISTEN_PORT)
    await site.start()
    logger.info("Turnstile 验证页已在 %s:%s 监听", config.WEB_LISTEN_HOST, config.WEB_LISTEN_PORT)
    return runner
