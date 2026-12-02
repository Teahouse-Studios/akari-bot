from simpleeval import simple_eval

from core.builtins.bot import Bot
from core.builtins.message.internal import Button, ButtonFrame, ButtonRows, I18NContext, Plain
from core.component import module
from core.utils.game import PlayState, GAME_EXPIRED
from core.utils.petal import cost_petal, gained_petal, lost_petal
from core.utils.func import is_int
from core.utils.random import Random

no_solution_lst = [
    "无解",
    "無解",
    "none",
    "n/a",
    "na",
    "n.a.",
]

EXPR_TRANSLATION = str.maketrans(
    {
        "＋": "+",
        "−": "-",
        "×": "*",
        "÷": "/",
        "（": "(",
        "）": ")",
        "【": "(",
        "】": ")",
        "[": "(",
        "]": ")",
    }
)


def normalize_expr(expr: str) -> str:
    return expr.replace("\\", "").translate(EXPR_TRANSLATION)


def calc(expr: str) -> int | float | None:
    try:
        return simple_eval(normalize_expr(expr))
    except Exception:
        return None


def check_valid(expr: str) -> bool:
    expr = normalize_expr(expr).replace(" ", "")

    operators = {"+", "-", "*", "/"}
    open_parens = 0
    prev_char = ""

    i = 0
    while i < len(expr):
        char = expr[i]
        if is_int(char):
            while i < len(expr) and is_int(expr[i]):
                i += 1
            prev_char = "X"
            continue
        if char in operators:
            if prev_char in operators or prev_char in ("", "("):
                return False
            prev_char = char
            i += 1
            continue
        if char == "(":
            if prev_char in ("X", ")"):
                return False
            open_parens += 1
            prev_char = char
            i += 1
            continue
        if char == ")":
            if open_parens <= 0 or prev_char in operators or prev_char in ("", "("):
                return False
            open_parens -= 1
            prev_char = char
            i += 1
            continue
        return False

    if open_parens != 0:
        return False
    if prev_char in operators:
        return False

    return True


def contains_all_numbers(expr: str, numbers: tuple[int, int, int, int]) -> bool:
    expr = normalize_expr(expr)
    used_numbers = [str(num) for num in numbers]
    used_count = {str(num): 0 for num in numbers}
    i = 0
    while i < len(expr):
        char = expr[i]
        if is_int(char):
            number = char
            while i + 1 < len(expr) and is_int(expr[i + 1]):
                number += expr[i + 1]
                i += 1
            if number in used_numbers:
                used_count[number] += 1
                if used_count[number] > numbers.count(int(number)):
                    return False
            else:
                return False
        i += 1

    return all(used_count[str(num)] == numbers.count(num) for num in numbers)


def find_solution(numbers: tuple[int, int, int, int]) -> list[str] | None:
    ops = {
        "+": (lambda a, b: a + b, 1),
        "-": (lambda a, b: a - b, 1),
        "*": (lambda a, b: a * b, 2),
        "/": (lambda a, b: a / b if b != 0 else None, 2),
    }

    results = set()

    def dfs(nums, exprs):
        if len(nums) == 1:
            if nums[0] is not None and abs(nums[0] - 24) < 1e-10:
                results.add(exprs[0][0])
            return

        for i in range(len(nums)):
            for j in range(len(nums)):
                if i == j:
                    continue

                a, b = nums[i], nums[j]
                expr_a, prec_a = exprs[i]
                expr_b, prec_b = exprs[j]

                rest_nums = [nums[k] for k in range(len(nums)) if k not in (i, j)]
                rest_exprs = [exprs[k] for k in range(len(nums)) if k not in (i, j)]

                for op, (func, prec) in ops.items():
                    if op in ["+", "*"] and j < i:
                        continue

                    val = func(a, b)
                    if val is None:
                        continue

                    left = expr_a
                    if prec_a < prec:
                        left = f"({left})"

                    right = expr_b
                    if prec_b < prec or (op in ["-", "/"] and prec_b == prec):
                        right = f"({right})"

                    new_expr = f"{left}{op}{right}"

                    dfs(rest_nums + [val], rest_exprs + [(new_expr, prec)])

    dfs(numbers, [(str(x), 3) for x in numbers])

    return list(results) if results else None


tf = module(
    "twenty-four",
    alias=["twenty_four", "twentyfour", "24"],
    desc="{I18N:twenty_four.help.desc}",
    developers=["DoroWolf"],
    doc=True,
)


@tf.command("{{I18N:twenty_four.help}}")
async def _(msg: Bot.MessageSession):
    play_state = PlayState(f"twenty_four:{msg.session_info.sender_id}", msg)
    if play_state.check():
        await msg.finish(
            [
                I18NContext("game.message.running"),
                ButtonFrame(
                    [ButtonRows.assign([Button(msg.session_info.locale.t("game.button.stop"), "~twenty_four stop")])]
                ),
            ]
        )

    with play_state.running():
        numbers = tuple(Random.randint(1, 13) for _ in range(4))
        play_state.update(numbers=numbers)
        solution = find_solution(numbers)

        prompt = I18NContext("twenty_four.message", numbers=numbers)
        while True:
            answer = await msg.wait_next_message(
                prompt,
                timeout=GAME_EXPIRED,
            )
            prompt = None
            expr = answer.as_display(text_only=True)

            if expr.lower() in no_solution_lst:
                if solution:
                    play_state.disable()
                    send = [
                        I18NContext(
                            "twenty_four.message.incorrect.have_solution",
                            solution=solution[0],
                        )
                    ]
                    if lost_msg := await lost_petal(msg, 1):
                        send.append(lost_msg)
                    return await answer.finish(send)

                play_state.disable()
                send = [I18NContext("twenty_four.message.correct")]
                if g_msg := await gained_petal(msg, 1):
                    send.append(g_msg)
                return await answer.finish(send)

            if not contains_all_numbers(expr, numbers):
                await answer.send_message(I18NContext("twenty_four.message.incorrect.wrong_numbers"))
                continue

            if not check_valid(expr):
                await answer.send_message(I18NContext("twenty_four.message.incorrect.invalid"))
                continue

            result = calc(expr)
            if result is None:
                await answer.send_message(I18NContext("twenty_four.message.incorrect.invalid"))
                continue

            if abs(result - 24) < 1e-10 and contains_all_numbers(expr, numbers):
                play_state.disable()
                send = [I18NContext("twenty_four.message.correct")]
                if g_msg := await gained_petal(msg, 1):
                    send.append(g_msg)
                return await answer.finish(send)

            play_state.disable()
            send = [
                I18NContext(
                    "twenty_four.message.incorrect.result",
                    expr=expr,
                    result=result,
                    solution=solution[0] if solution else str(I18NContext("twenty_four.no_solution")),
                )
            ]
            if lost_msg := await lost_petal(msg, 1):
                send.append(lost_msg)
            await answer.finish(send)


@tf.command("stop {{I18N:game.help.stop}}")
async def _(msg: Bot.MessageSession):
    play_state = PlayState(f"twenty_four:{msg.session_info.sender_id}", msg)
    if play_state.check():
        solution = find_solution(play_state.get("numbers"))
        play_state.disable()
        await msg.finish(
            I18NContext(
                "twenty_four.message.stop",
                solution=solution[0] if solution else str(I18NContext("twenty_four.no_solution")),
            )
        )
    await msg.finish(I18NContext("game.message.stop.none"))


@tf.command("solve <num1> <num2> <num3> <num4> {{I18N:twenty_four.help.solve}}")
async def _(msg: Bot.MessageSession, num1: int, num2: int, num3: int, num4: int):
    numbers = (num1, num2, num3, num4)
    play_state = PlayState(f"twenty_four:{msg.session_info.sender_id}", msg)
    if play_state.check():
        await msg.finish(I18NContext("twenty_four.message.solve.running"))
    if not all(1 <= x <= 13 for x in numbers):
        await msg.finish(I18NContext("twenty_four.message.solve.invalid"))
    if not (msg.check_super_user() or await cost_petal(msg, 4)):
        await msg.finish()

    solutions = find_solution(numbers)
    if solutions:
        msg_chain = [I18NContext("twenty_four.message.solve.prompt", numbers=numbers)]
        for solution in solutions:
            msg_chain.append(Plain(solution))
    else:
        msg_chain = [I18NContext("twenty_four.message.solve.no_solution", numbers=numbers)]

    await msg.finish(msg_chain)
