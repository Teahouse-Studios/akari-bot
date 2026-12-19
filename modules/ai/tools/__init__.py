import asyncio
from typing import Any

import orjson

from core.logger import Logger
from .context import ToolContext, create_tool_context as create_tool_context
from .execute_python_code import execute_python_code, execute_python_code_desc
from .fetch_webpage import DEFAULT_LENGTH, fetch_webpage, fetch_webpage_desc
from .image_generation import IMAGE_TOOL_NAMES, edit_image, edit_image_desc, generate_image, generate_image_desc
from .search_images import search_images, search_images_desc
from .search_web import search_web, search_web_desc

_tools = [
    execute_python_code_desc,
    fetch_webpage_desc,
    search_web_desc,
    search_images_desc,
    generate_image_desc,
    edit_image_desc,
]
TOOLS: list[dict[str, Any]] = [fnd for fnd in _tools if fnd]
IMAGE_TOOL_LIMIT_MESSAGE = "Only one image tool call is allowed per turn."


def _split_images(result: str) -> tuple[str, list[dict]]:
    if not result:
        return result, []
    try:
        payload = orjson.loads(result)
    except ValueError:
        return result, []
    if not isinstance(payload, dict):
        return result, []
    images = payload.pop("images", None)
    if not images:
        return result, []
    return orjson.dumps(payload).decode("utf-8"), images


def _build_image_message(images: list[dict]) -> dict:
    # 图片以独立用户消息回传，避免把 base64 塞进模型可见的工具文本。
    content = [
        {
            "type": "text",
            "text": "The images below were produced by the tool calls above. Each image follows its KE code. "
            "To show an image to the user, copy its `[KE:image,path=...]` code exactly into your reply.",
        }
    ]
    for image in images:
        content.append({"type": "text", "text": f"[KE:image,path={image['path']}]"})
        content.append({"type": "image_url", "image_url": {"url": image["data_url"]}})
    return {"role": "user", "content": content}


def _collect_images(messages: list[dict[str, Any]]) -> list[str]:
    images = []
    for message in messages:
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            image_url = part.get("image_url")
            if not isinstance(image_url, dict):
                continue
            url = image_url.get("url")
            if isinstance(url, str) and url:
                images.append(url)
    return images


async def tool_function_calls(
    tool_calls,
    messages: list[dict[str, Any]],
    context: ToolContext | None = None,
):
    if context is not None:
        context.images = _collect_images(messages)

    # 同一批平行工具调用中只放行第一个生图调用，其余直接拒绝。
    tool_calls = list(tool_calls)
    image_tool_used = context.image_tool_used if context is not None else False
    allowed_image_call = None
    for index, tool_call in enumerate(tool_calls):
        if tool_call.name not in IMAGE_TOOL_NAMES:
            continue
        if image_tool_used:
            continue
        image_tool_used = True
        allowed_image_call = index
    if context is not None:
        context.image_tool_used = image_tool_used

    async def execute_single_tool(index, tool_call):
        fn_name = tool_call.name
        args = tool_call.arguments

        if fn_name in IMAGE_TOOL_NAMES and index != allowed_image_call:
            return tool_call.id, fn_name, IMAGE_TOOL_LIMIT_MESSAGE

        Logger.info(f"Calling function: {fn_name} with args: {args}")

        try:
            if fn_name == "execute_python_code":
                result = await execute_python_code(args["code"])
            elif fn_name == "fetch_webpage":
                result = await fetch_webpage(
                    args["url"],
                    args.get("start_index", 0),
                    args.get("max_length", DEFAULT_LENGTH),
                )
            elif fn_name == "search_images":
                result = await search_images(args["query"], args.get("search_results", 5))
            elif fn_name == "search_web":
                result = await search_web(args["query"], args.get("search_results", 10))
            elif fn_name == "generate_image":
                result = await generate_image(
                    args.get("prompt", ""),
                    args.get("size"),
                    args.get("quality"),
                    context=context,
                )
            elif fn_name == "edit_image":
                result = await edit_image(
                    args.get("prompt", ""),
                    args.get("image_indexes"),
                    args.get("size"),
                    args.get("quality"),
                    context=context,
                )
            else:
                result = f"Unknown tool: {fn_name}"
        except Exception as e:
            result = str(e)

        return tool_call.id, fn_name, result

    tool_results = await asyncio.gather(
        *[execute_single_tool(index, tool_call) for index, tool_call in enumerate(tool_calls)]
    )

    images = []
    for tool_call_id, fn_name, result in tool_results:
        content, tool_images = _split_images(result)
        messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_call_id,
                "content": content,
            }
        )
        images.extend(tool_images)
    if images:
        # 所有工具结果之后再追加图片，避免 user 消息夹在并行的 tool 消息之间。
        messages.append(_build_image_message(images))

    return messages
