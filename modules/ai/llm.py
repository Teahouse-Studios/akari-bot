import io
from datetime import datetime
from decimal import Decimal

from PIL import Image as PILImage

from core.builtins.bot import Bot
from core.builtins.message.internal import ImageElement, Image, Markdown, Plain, PlainElement
from core.builtins.message.chain import MessageChain
from core.builtins.utils import command_prefix
from core.constants.exceptions import ExternalException
from core.utils.dirty_check import check, rickroll
from core.logger import Logger
from .config import AiConfig
from .formatting import parse_markdown, generate_code_snippet, generate_latex, generate_md_table, format_refs
from .setting import INSTRUCTIONS, PERSONA
from .tools import IMAGE_TOOL_NAMES, TOOLS, create_tool_context, tool_function_calls
from .endpoints import build_endpoint, RETRYABLE_EXCEPTIONS

max_iterations = AiConfig.llm_max_calling_iteration


async def _build_user_content(prompt: str | MessageChain) -> list[dict]:
    elements = MessageChain.assign(prompt).values if isinstance(prompt, str) else prompt.values
    content = []
    for element in elements:
        if isinstance(element, PlainElement):
            content.append({"type": "text", "text": element.text})
        elif isinstance(element, ImageElement):
            try:
                image_url = await element.get_base64(mime=True)
            except Exception:
                Logger.exception(f"Unable to get image {element.path}, skipping this element: ")
                continue
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": image_url},
                }
            )
    return content


async def ask_llm(
    session: Bot.MessageSession,
    prompt: str | MessageChain,
    model_name: str,
    api_url: str,
    api_key: str,
    endpoint: str = "openai",
    use_tools: bool = True,
    history: list[dict] | None = None,
    extra_instructions: str | None = None,
    generation: dict | None = None,
) -> tuple[list, int, int, int, int, list, Decimal]:
    client = build_endpoint(endpoint, api_url, api_key, model_name, generation)

    tz_label = session.session_info.display_tz_label
    now_tz = datetime.now(session.session_info.display_tz)
    fmt_now = now_tz.strftime("%Y-%m-%d %H:%M:%S %A") + (f"(UTC{tz_label})" if tz_label != "+0" else "(UTC)")

    session_locale = session.session_info.locale
    system_messages = [
        {
            "role": "system",
            "content": INSTRUCTIONS.safe_substitute(
                model_name=model_name,
                prefix=command_prefix[0],
                language=session_locale.t("language"),
            ),
        },
    ]
    sender_union_info = session.session_info.sender_union_info
    sender_data = sender_union_info.sender_data if sender_union_info is not None else {}
    ai_persona = sender_data.get("ai_enable_persona")
    if ai_persona:
        system_messages.append({"role": "system", "content": PERSONA})
    custom_instructions = sender_data.get("ai_custom_instructions")
    if custom_instructions:
        custom_instructions = custom_instructions.replace("<", "&lt;").replace(">", "&gt;")
        system_messages.append(
            {
                "role": "system",
                "content": f"<user_custom_instruction>{custom_instructions}</user_custom_instruction>",
            }
        )
    if extra_instructions:
        system_messages.append({"role": "system", "content": extra_instructions})

    # 延续上下文时，历史对话（不含 system 消息）会被拼接到本次请求之前。
    conversation = list(history) if history else []
    conversation.append(
        {
            "role": "user",
            "content": await _build_user_content(prompt),
        }
    )
    # 动态上下文放最后，省 Token 费用
    dynamic_ctx = {"role": "system", "content": f"Current datetime: {fmt_now}"}
    messages = [*system_messages, *conversation, dynamic_ctx]

    total_input_tokens = 0
    total_cache_read_tokens = 0
    total_cache_write_tokens = 0
    total_output_tokens = 0
    content_pieces = []
    tool_choice = "auto" if use_tools else "none"
    tool_context = create_tool_context(
        client,
        api_url,
        api_key,
        getattr(session.session_info, "superuser", False),
    )

    iterations = 0
    available_tools = TOOLS
    while iterations <= max_iterations:
        try:
            result = await client.create(messages, tool_choice=tool_choice, tools=available_tools)
        except RETRYABLE_EXCEPTIONS as e:
            raise ExternalException(e)
        except Exception as e:
            raise e

        total_input_tokens += result.input_tokens
        total_cache_read_tokens += result.cache_read_tokens
        total_cache_write_tokens += result.cache_write_tokens
        total_output_tokens += result.output_tokens

        messages.append(result.assistant_message)
        if result.text:
            content_pieces.append(result.text)

        if result.tool_calls:
            iterations += 1
            messages = await tool_function_calls(result.tool_calls, messages, context=tool_context)
            if tool_context.image_tool_used:
                # 本轮已用过生图工具，后续迭代不再提供生图与改图工具。
                available_tools = [tool for tool in TOOLS if tool["function"]["name"] not in IMAGE_TOOL_NAMES]
            if iterations == max_iterations:
                Logger.warning("LLM tool calling reached maximum iterations.")
                messages.append(
                    {
                        "role": "system",
                        "content": "Warning: Iteration limit reached. Provide the final answer based on the available information and do not attempt to call tools again.",
                    }
                )
                tool_choice = "none"
            continue
        else:
            break

    extra_input, extra_output, extra_cache_read, extra_cache_write = tool_context.prompt_usage()
    total_input_tokens += extra_input
    total_output_tokens += extra_output
    total_cache_read_tokens += extra_cache_read
    total_cache_write_tokens += extra_cache_write

    response = "\n\n".join(content_pieces)
    if "SEVERE_REFUSAL_RICKROLL" in response:
        chain = [Plain(rickroll())]
    else:
        res = await check(response, session=session)
        resm = "".join(m["content"] for m in res)
        resm = format_refs(session, resm)

        if session.session_info.support_markdown and session.session_info.support_markdown_extension:
            chain = [Markdown(resm)]
        elif session.session_info.support_image:
            blocks = parse_markdown(resm)
            chain = []
            for block in blocks:
                if block["type"] == "text":
                    chain.append(Plain(block["content"]))
                elif block["type"] == "latex":
                    content = block["content"]
                    try:
                        path = generate_latex(content)
                        chain.append(Image(path))
                    except Exception:
                        chain.append(Plain(content))
                elif block["type"] == "code":
                    content = block["content"]["code"]
                    try:
                        content = await generate_code_snippet(content, block["content"]["language"])
                        img = PILImage.open(io.BytesIO(content))
                        chain.append(Image(img))
                    except Exception:
                        chain.append(Plain(content))
                elif block["type"] == "table":
                    content = block["content"]
                    try:
                        path_lst = await generate_md_table(content, dark_mode=session.session_info.dark_mode)
                        for path in path_lst:
                            chain.append(Image(path))
                    except Exception:
                        chain.append(Plain(content))
        else:
            chain = [Plain(resm)]

    # 仅保留对话部分（去掉每次动态重建的 system 消息与工具迭代警告）作为新的上下文历史。
    # 所有消息现均为 dict（OpenAI Chat Completions 格式）。
    new_history = [m for m in messages[len(system_messages) :] if m.get("role") != "system"]
    return (
        chain,
        total_input_tokens,
        total_output_tokens,
        total_cache_read_tokens,
        total_cache_write_tokens,
        new_history,
        tool_context.cost,
    )
