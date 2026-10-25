"""人机验证题：随机生成算术题，用户直接回复数字作答。

以前是固定题库 + 4 个按钮：题库公开可以查表，乱点按钮通过率也很高，
广告号很容易混进来。现在每次现算一道题，没有选项可以猜。
"""

import random
import unicodedata


def random_challenge() -> dict:
    """随机出一道两位数加减或一位数乘两位数的题，答案是非负整数。"""
    kind = random.choice(("add", "sub", "mul"))
    if kind == "add":
        a, b = random.randint(11, 89), random.randint(11, 89)
        expression, answer = f"{a} + {b}", a + b
    elif kind == "sub":
        a = random.randint(30, 99)
        b = random.randint(11, a - 5)
        expression, answer = f"{a} - {b}", a - b
    else:
        a, b = random.randint(3, 9), random.randint(12, 29)
        expression, answer = f"{a} × {b}", a * b
    return {
        "question": f"{expression} = ?",
        "correct_answer": str(answer),
    }


def parse_numeric_answer(text) -> str | None:
    """把用户发来的文字解析成答案数字；不是纯数字（允许空格、全角数字、结尾的句号）就返回 None。"""
    if not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFKC", text).strip().rstrip("。.")
    normalized = normalized.replace(" ", "")
    if not normalized or len(normalized) > 6 or not normalized.isdigit():
        return None
    return str(int(normalized))
