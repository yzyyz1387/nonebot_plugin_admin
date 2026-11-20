from __future__ import annotations

import datetime as dt
import json
from typing import Any

from nonebot import logger
from nonebot.adapters.onebot.v11 import GroupMessageEvent

from ..core.config import plugin_config
from ..core.func_hook import check_func_status
from ..statistics import models
from ..statistics.message_snapshot import load_message_snapshot, store_event_message_snapshot


def _archive_enabled() -> bool:
    """
    归档enabled
    :return: bool
    """
    return bool(
        plugin_config.statistics_orm_enabled
        and plugin_config.statistics_orm_capture_message_content
        and models.ORM_MODELS_AVAILABLE
        and models.CompleteMessageRecord is not None
    )


def _message_record_enabled() -> bool:
    """
    处理 _message_record_enabled 的业务逻辑
    :return: bool
    """
    return bool(
        plugin_config.statistics_orm_enabled
        and models.ORM_MODELS_AVAILABLE
        and models.StatisticsMessageRecord is not None
    )


def _normalize_group_id(group_id: int | str) -> str:
    """
    规范化群id
    :param group_id: 群号
    :return: str
    """
    return str(group_id)


def _normalize_user_id(user_id: int | str) -> str:
    """
    规范化userid
    :param user_id: 用户号
    :return: str
    """
    return str(user_id)


def _normalize_message_id(message_id: int | str | None) -> str | None:
    """
    规范化消息id
    :param message_id: 标识值
    :return: str | None
    """
    if message_id in (None, ""):
        return None
    return str(message_id)


def _build_message_key(group_id: int | str, message_id: int | str | None) -> str | None:
    """
    构建消息key
    :param group_id: 群号
    :param message_id: 标识值
    :return: str | None
    """
    normalized_message_id = _normalize_message_id(message_id)
    if normalized_message_id is None:
        return None
    return f"{_normalize_group_id(group_id)}:{normalized_message_id}"


async def archive_group_message_snapshot(event: GroupMessageEvent) -> bool:
    """
    归档群消息snapshot
    :param event: 事件对象
    :return: bool
    """
    if not _archive_enabled():
        return False
    # 防撤回使用自身开关，停止统计记录不应关闭撤回快照。
    if not await check_func_status("group_recall", str(event.group_id)):
        return False
    return await store_event_message_snapshot(event, source_type="event")


async def _load_archive_record(group_id: int | str, message_id: int | str | None) -> dict[str, Any] | None:
    """
    加载archive记录
    :param group_id: 群号
    :param message_id: 标识值
    :return: dict[str, Any] | None
    """
    if not _archive_enabled():
        return None

    message_key = _build_message_key(group_id, message_id)
    if message_key is None:
        return None

    try:
        record = await models.RecallMessageArchive.filter(message_key=message_key).first()
    except Exception as err:
        logger.debug(f"Failed to query recall archive {message_key}: {type(err).__name__}: {err}")
        return None
    if record is None:
        return None

    try:
        payload = json.loads(str(record.payload_json or "{}"))
    except Exception:
        payload = {}

    if isinstance(payload, dict) and payload:
        return payload

    plain_text = str(getattr(record, "plain_text", "") or "")
    normalized_group_id = _normalize_group_id(group_id)
    normalized_message_id = _normalize_message_id(message_id)
    return {
        "user_id": str(getattr(record, "user_id", "") or ""),
        "time": int(getattr(record, "sent_at", dt.datetime.now()).timestamp()),
        "message_id": normalized_message_id,
        "message_type": "group",
        "sender": {"user_id": str(getattr(record, "user_id", "") or "")},
        "raw_message": plain_text,
        "message": [{"type": "text", "data": {"text": plain_text}}] if plain_text else [],
        "message_format": "array",
        "post_type": "message",
        "group_id": normalized_group_id,
    }


async def _load_statistics_record_snapshot(
    group_id: int | str,
    message_id: int | str | None,
) -> dict[str, Any] | None:
    """
    加载statistics记录snapshot
    :param group_id: 群号
    :param message_id: 标识值
    :return: dict[str, Any] | None
    """
    if not _message_record_enabled():
        return None

    message_key = _build_message_key(group_id, message_id)
    if message_key is None:
        return None

    try:
        record = await models.StatisticsMessageRecord.filter(message_key=message_key).first()
        if record is None:
            record = await models.StatisticsMessageRecord.filter(
                group_id=_normalize_group_id(group_id),
                message_id=_normalize_message_id(message_id),
            ).first()
    except Exception as err:
        logger.debug(f"Failed to query statistics message record {message_key}: {type(err).__name__}: {err}")
        return None
    if record is None:
        return None

    plain_text = str(getattr(record, "plain_text", "") or "")
    created_at = getattr(record, "created_at", None)
    if isinstance(created_at, dt.datetime):
        timestamp = int(created_at.timestamp())
    else:
        timestamp = int(dt.datetime.now().timestamp())

    normalized_group_id = _normalize_group_id(group_id)
    normalized_message_id = _normalize_message_id(message_id)
    normalized_user_id = _normalize_user_id(getattr(record, "user_id", ""))
    return {
        "user_id": normalized_user_id,
        "time": timestamp,
        "message_id": normalized_message_id,
        "message_type": "group",
        "sender": {
            "user_id": normalized_user_id,
            "nickname": "",
            "card": "",
            "role": "member",
        },
        "raw_message": plain_text,
        "message": [{"type": "text", "data": {"text": plain_text}}] if plain_text else [],
        "message_format": "array",
        "post_type": "message",
        "group_id": normalized_group_id,
    }


async def load_recalled_message_snapshot(
    group_id: int | str,
    message_id: int | str | None,
) -> dict[str, Any] | None:
    """
    加载recalled消息snapshot
    :param group_id: 群号
    :param message_id: 标识值
    :return: dict[str, Any] | None
    """
    structured = await load_message_snapshot(group_id, message_id)
    if structured is not None:
        return structured
    archived = await _load_archive_record(group_id, message_id)
    if archived is not None:
        return archived
    return await _load_statistics_record_snapshot(group_id, message_id)
