import html
import re
from typing import Union

from nonebot.adapters import Bot
from nonebot.adapters.onebot.v11 import GroupMessageEvent

_CQ_MESSAGE_START_PATTERN = re.compile(r"\[CQ:", re.IGNORECASE)
_XML_MARKER_PATTERN = re.compile(r"<\?xml|<(?:msg|xml)\b", re.IGNORECASE)
_XML_TAG_PATTERN = re.compile(r"<[^>]*>", re.DOTALL)


def _strip_cq_segments(text: str) -> str:
    """按方括号层级跳过 CQ 段，兼容 summary=[动画表情] 这类嵌套方括号。"""
    parts: list[str] = []
    cursor = 0
    while match := _CQ_MESSAGE_START_PATTERN.search(text, cursor):
        parts.append(text[cursor : match.start()])
        depth = 0
        for index in range(match.start(), len(text)):
            if text[index] == "[":
                depth += 1
            elif text[index] == "]":
                depth -= 1
                if depth == 0:
                    cursor = index + 1
                    break
        else:
            return "".join(parts)
    parts.append(text[cursor:])
    return "".join(parts)


def strip_protocol_markup(message: str) -> str:
    """移除 OneBot CQ 码及 XML 消息协议内容，只保留人可读文本。"""
    text = html.unescape(str(message or ""))
    text = _strip_cq_segments(text)
    if _XML_MARKER_PATTERN.search(text):
        text = _XML_TAG_PATTERN.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()

async def msg_text(event: GroupMessageEvent) -> str:
    """
    处理 msg_text 的业务逻辑
    :param event: 事件对象
    :return: str
    """
    return event.get_plaintext()

async def msg_text_no_url(event: GroupMessageEvent) -> str:
    """
    处理 msg_text_no_url 的业务逻辑
    :param event: 事件对象
    :return: str
    """
    msg = event.get_plaintext()
    no_url = re.sub(r'https?://[-A-Za-z0-9+&@#/%?=~_|!:,.;]+[-A-Za-z0-9+&@#/%=~_|]', '', msg)
    return re.sub(r'\s+', '', no_url)

async def msg_img(event: GroupMessageEvent) -> list:
    """
    处理 msg_img 的业务逻辑
    :param event: 事件对象
    :return: list
    """
    img = []
    for msg in event.message:
        if msg.type in ['image', 'mface']:
            img.append(msg.data['url'])
    return img

async def msg_raw(bot: Bot, event: GroupMessageEvent) -> str:
    """
    处理 msg_raw 的业务逻辑
    :param bot: Bot 实例
    :param event: 事件对象
    :return: str
    """
    raw = event.raw_message
    for msg in event.message:
        if msg.type in ['image', 'mface']:
            if msg.type == 'image':
                try:
                    res = await bot.call_api(api='ocr_image', image=msg.data['url'])
                    raw = raw.replace(str(msg), ' ' + ' '.join([i['text'] for i in res['texts']]) + ' ', 1)
                    continue
                except Exception:
                    pass
            raw = raw.replace(str(msg), ' ' + msg.data['url'] + ' ', 1)
        elif msg.type == 'forward':  # 合并转发不可能与其他消息结合
            try:
                forward = await bot.get_forward_msg(id=msg.data['id'])
                return ' '.join([i['raw_message'] for i in forward['messages']])
            except Exception:
                break
    return raw

async def msg_at(event: GroupMessageEvent) -> list:
    """
    处理 msg_at 的业务逻辑
    :param event: 事件对象
    :return: list
    """
    qq = []
    for msg in event.message:
        if msg.type == 'at':
            qq.append(msg.data['qq'])
    return qq

async def msg_reply(event: GroupMessageEvent) -> Union[int, None]:
    """
    处理 msg_reply 的业务逻辑
    :param event: 事件对象
    :return: Union[int, None]
    """
    return event.reply.message_id if event.reply else None
