from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

from nonebot import logger

from ..core.config import plugin_config
from ..core.message import strip_protocol_markup
from . import models
from .orm_bootstrap import ensure_statistics_orm_support


SEGMENT_SUMMARIES = {
    "image": "[图片]",
    "face": "[表情]",
    "mface": "[表情包]",
    "record": "[语音]",
    "video": "[视频]",
    "file": "[文件]",
    "at": "[@]",
    "reply": "[回复]",
    "forward": "[合并转发]",
    "json": "[JSON消息]",
    "xml": "[XML消息]",
    "markdown": "[Markdown消息]",
}


@dataclass(frozen=True)
class MessageSegmentAttribute:
    attribute_path: str
    value_text: str
    value_type: str


@dataclass(frozen=True)
class MessageSegmentSnapshot:
    position: int
    segment_type: str
    text_content: str
    summary: str
    attributes: tuple[MessageSegmentAttribute, ...]


@dataclass(frozen=True)
class MessageSnapshot:
    group_id: str
    user_id: str
    message_id: str | None
    message_key: str | None
    sender_name: str
    text_content: str
    segments: tuple[MessageSegmentSnapshot, ...]
    source_type: str
    message_date: dt.date
    message_hour: int
    sent_at: dt.datetime


def _normalize_datetime(value: dt.datetime | dt.date | int | float | str | None) -> dt.datetime:
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time.min)
    if isinstance(value, (int, float)):
        return dt.datetime.fromtimestamp(value)
    if isinstance(value, str):
        try:
            return dt.datetime.fromtimestamp(float(value))
        except (TypeError, ValueError, OSError):
            try:
                return dt.datetime.fromisoformat(value)
            except ValueError:
                pass
    return dt.datetime.now()


def _message_key(group_id: str, message_id: str | None) -> str | None:
    return f"{group_id}:{message_id}" if message_id else None


def _segment_values(message_segments: Any) -> list[Any]:
    if message_segments is None:
        return []
    if isinstance(message_segments, (str, bytes)):
        return []
    try:
        return list(message_segments)
    except TypeError:
        return [message_segments]


def _segment_parts(segment: Any) -> tuple[str, dict[str, Any]]:
    if isinstance(segment, dict):
        segment_type = str(segment.get("type") or "").strip()
        data = segment.get("data") or {}
    else:
        segment_type = str(getattr(segment, "type", "") or "").strip()
        data = getattr(segment, "data", {}) or {}
    try:
        return segment_type, dict(data)
    except (TypeError, ValueError):
        return segment_type, {}


def _scalar_value(value: Any) -> tuple[str, str]:
    if value is None:
        return "", "null"
    if isinstance(value, bool):
        return ("true" if value else "false"), "bool"
    if isinstance(value, int):
        return str(value), "int"
    if isinstance(value, float):
        return str(value), "float"
    return str(value), "text"


def _path_part(value: Any) -> str:
    return str(value).replace("~", "~0").replace(".", "~1")


def _restore_path_part(value: str) -> str:
    return value.replace("~1", ".").replace("~0", "~")


def _flatten_attributes(value: Any, path: str) -> Iterable[MessageSegmentAttribute]:
    if isinstance(value, dict):
        if path != "data":
            yield MessageSegmentAttribute(path, "", "object")
        if not value:
            return
        for key, child in value.items():
            yield from _flatten_attributes(child, f"{path}.{_path_part(key)}")
        return
    if isinstance(value, (list, tuple)):
        yield MessageSegmentAttribute(path, "", "array")
        if not value:
            return
        for index, child in enumerate(value):
            yield from _flatten_attributes(child, f"{path}.{index}")
        return
    value_text, value_type = _scalar_value(value)
    yield MessageSegmentAttribute(path, value_text, value_type)


def _segment_summary(segment_type: str, text_content: str) -> str:
    if segment_type == "text":
        return text_content[:255]
    return SEGMENT_SUMMARIES.get(segment_type, f"[{segment_type or '消息'}]")


def build_message_snapshot(
    group_id: int | str,
    user_id: int | str,
    *,
    message_id: int | str | None = None,
    message_segments: Any = None,
    fallback_text: str = "",
    sender_name: str = "",
    source_type: str = "event",
    sent_at: dt.datetime | dt.date | int | float | str | None = None,
) -> MessageSnapshot:
    normalized_group_id = str(group_id)
    normalized_user_id = str(user_id)
    normalized_message_id = None if message_id in (None, "") else str(message_id)
    segments: list[MessageSegmentSnapshot] = []

    for position, raw_segment in enumerate(_segment_values(message_segments)):
        segment_type, data = _segment_parts(raw_segment)
        if not segment_type:
            continue
        segment_type = segment_type[:32]
        text_content = str(data.get("text") or "") if segment_type == "text" else ""
        attributes = tuple(_flatten_attributes(data, "data"))
        segments.append(
            MessageSegmentSnapshot(
                position=position,
                segment_type=segment_type,
                text_content=text_content,
                summary=_segment_summary(segment_type, text_content),
                attributes=attributes,
            )
        )

    if not segments and str(fallback_text or ""):
        text_content = str(fallback_text)
        segments.append(
            MessageSegmentSnapshot(
                position=0,
                segment_type="text",
                text_content=text_content,
                summary=_segment_summary("text", text_content),
                attributes=(MessageSegmentAttribute("data.text", text_content, "text"),),
            )
        )

    normalized_sent_at = _normalize_datetime(sent_at)
    return MessageSnapshot(
        group_id=normalized_group_id,
        user_id=normalized_user_id,
        message_id=normalized_message_id,
        message_key=_message_key(normalized_group_id, normalized_message_id),
        sender_name=str(sender_name or "")[:255],
        text_content="".join(strip_protocol_markup(segment.text_content) for segment in segments),
        segments=tuple(segments),
        source_type=str(source_type or "event")[:32],
        message_date=normalized_sent_at.date(),
        message_hour=normalized_sent_at.hour,
        sent_at=normalized_sent_at,
    )


def sender_name_from_event(event: Any) -> str:
    sender = getattr(event, "sender", None)
    if isinstance(sender, dict):
        return str(sender.get("card") or sender.get("nickname") or "")
    return str(getattr(sender, "card", "") or getattr(sender, "nickname", "") or "")


def _models_available(*, require_content_capture: bool) -> bool:
    if not plugin_config.statistics_orm_enabled:
        return False
    if require_content_capture and not plugin_config.statistics_orm_capture_message_content:
        return False
    ensure_statistics_orm_support()
    return bool(
        models.ORM_MODELS_AVAILABLE
        and models.CompleteMessageRecord is not None
        and models.CompleteMessageSegment is not None
        and models.CompleteMessageSegmentAttribute is not None
    )


def _snapshot_defaults(snapshot: MessageSnapshot) -> dict[str, Any]:
    counts = Counter(segment.segment_type for segment in snapshot.segments)
    return {
        "group_id": snapshot.group_id,
        "user_id": snapshot.user_id,
        "message_id": snapshot.message_id,
        "sender_name": snapshot.sender_name,
        "text_content": snapshot.text_content,
        "text_length": len(snapshot.text_content),
        "segment_count": len(snapshot.segments),
        "image_count": counts["image"],
        "face_count": counts["face"] + counts["mface"],
        "record_count": counts["record"],
        "video_count": counts["video"],
        "file_count": counts["file"],
        "at_count": counts["at"],
        "source_type": snapshot.source_type,
        "message_date": snapshot.message_date,
        "message_hour": snapshot.message_hour,
        "sent_at": snapshot.sent_at,
    }


async def _write_snapshot(snapshot: MessageSnapshot, connection=None) -> bool:
    using_db = {"using_db": connection} if connection is not None else {}
    defaults = _snapshot_defaults(snapshot)
    if snapshot.message_key:
        record, created = await models.CompleteMessageRecord.get_or_create(
            message_key=snapshot.message_key,
            defaults=defaults,
            **using_db,
        )
    else:
        record = await models.CompleteMessageRecord.create(message_key=None, **defaults, **using_db)
        created = True

    if not created or not snapshot.segments:
        return True

    segments = [
        models.CompleteMessageSegment(
            message_record_id=record.id,
            position=segment.position,
            segment_type=segment.segment_type,
            text_content=segment.text_content,
            summary=segment.summary,
        )
        for segment in snapshot.segments
    ]
    await models.CompleteMessageSegment.bulk_create(segments, **using_db)

    segment_query = models.CompleteMessageSegment.filter(message_record_id=record.id).order_by("position")
    if connection is not None:
        segment_query = segment_query.using_db(connection)
    stored_segments = await segment_query
    segment_ids = {segment.position: segment.id for segment in stored_segments}
    attributes = [
        models.CompleteMessageSegmentAttribute(
            segment_id=segment_ids[segment.position],
            attribute_path=attribute.attribute_path,
            value_text=attribute.value_text,
            value_type=attribute.value_type,
        )
        for segment in snapshot.segments
        for attribute in segment.attributes
        if segment.position in segment_ids
    ]
    if attributes:
        await models.CompleteMessageSegmentAttribute.bulk_create(attributes, **using_db)
    return True


async def store_message_snapshot(snapshot: MessageSnapshot) -> bool:
    if not _models_available(require_content_capture=True):
        return False
    try:
        try:
            from tortoise.transactions import in_transaction
        except ModuleNotFoundError:
            return await _write_snapshot(snapshot)
        async with in_transaction() as connection:
            return await _write_snapshot(snapshot, connection)
    except Exception as err:
        logger.warning(f"完整消息记录写入失败: {type(err).__name__}: {err}")
        return False


async def store_event_message_snapshot(event: Any, *, source_type: str = "event") -> bool:
    try:
        fallback_text = event.get_plaintext()
    except Exception:
        fallback_text = ""
    return await store_message_snapshot(
        build_message_snapshot(
            getattr(event, "group_id", ""),
            getattr(event, "user_id", ""),
            message_id=getattr(event, "message_id", None),
            message_segments=getattr(event, "message", None),
            fallback_text=fallback_text,
            sender_name=sender_name_from_event(event),
            source_type=source_type,
            sent_at=getattr(event, "time", None),
        )
    )


def _decode_attribute_value(value_text: str, value_type: str) -> Any:
    if value_type == "null":
        return None
    if value_type == "bool":
        return value_text == "true"
    if value_type == "int":
        try:
            return int(value_text)
        except ValueError:
            return value_text
    if value_type == "float":
        try:
            return float(value_text)
        except ValueError:
            return value_text
    if value_type == "object":
        return {}
    if value_type == "array":
        return []
    return value_text


def _assign_attribute(data: dict[str, Any], attribute_path: str, value: Any) -> None:
    parts = [_restore_path_part(part) for part in attribute_path.split(".")]
    if not parts or parts[0] != "data":
        return
    current: Any = data
    for index, part in enumerate(parts[1:]):
        is_last = index == len(parts) - 2
        next_is_list = not is_last and parts[index + 2].isdigit()
        if isinstance(current, list):
            if not part.isdigit():
                return
            item_index = int(part)
            while len(current) <= item_index:
                current.append(None)
            if is_last:
                current[item_index] = value
            else:
                if current[item_index] is None:
                    current[item_index] = [] if next_is_list else {}
                current = current[item_index]
            continue
        if is_last:
            current[part] = value
        else:
            if part not in current or current[part] is None:
                current[part] = [] if next_is_list else {}
            current = current[part]


async def load_message_snapshot(group_id: int | str, message_id: int | str | None) -> dict[str, Any] | None:
    if not _models_available(require_content_capture=False) or message_id in (None, ""):
        return None
    normalized_group_id = str(group_id)
    normalized_message_id = str(message_id)
    message_key = _message_key(normalized_group_id, normalized_message_id)
    try:
        record = await models.CompleteMessageRecord.filter(message_key=message_key).first()
        if record is None:
            record = await models.CompleteMessageRecord.filter(
                group_id=normalized_group_id,
                message_id=normalized_message_id,
            ).first()
        if record is None:
            return None

        segments = await models.CompleteMessageSegment.filter(message_record_id=record.id).order_by("position")
        restored_segments: list[dict[str, Any]] = []
        for segment in segments:
            data: dict[str, Any] = {}
            attributes = await models.CompleteMessageSegmentAttribute.filter(segment_id=segment.id).all()
            for attribute in sorted(
                attributes,
                key=lambda item: (str(item.attribute_path).count("."), str(item.attribute_path)),
            ):
                _assign_attribute(
                    data,
                    str(attribute.attribute_path),
                    _decode_attribute_value(str(attribute.value_text), str(attribute.value_type)),
                )
            restored_segments.append({"type": str(segment.segment_type), "data": data})

        sent_at = getattr(record, "sent_at", dt.datetime.now())
        timestamp = int(sent_at.timestamp()) if isinstance(sent_at, dt.datetime) else int(dt.datetime.now().timestamp())
        return {
            "user_id": str(record.user_id),
            "time": timestamp,
            "message_id": str(record.message_id or normalized_message_id),
            "message_type": "group",
            "sender": {"user_id": str(record.user_id), "nickname": str(record.sender_name or ""), "card": ""},
            "raw_message": str(record.text_content or ""),
            "message": restored_segments,
            "message_format": "array",
            "post_type": "message",
            "group_id": str(record.group_id),
        }
    except Exception as err:
        logger.debug(f"完整消息记录读取失败 {normalized_group_id}:{normalized_message_id}: {type(err).__name__}: {err}")
        return None


async def mark_message_recalled(
    group_id: int | str,
    message_id: int | str | None,
    operator_id: int | str | None,
    recalled_at: dt.datetime | dt.date | int | float | str | None = None,
) -> bool:
    if not _models_available(require_content_capture=False) or message_id in (None, ""):
        return False
    normalized_group_id = str(group_id)
    normalized_message_id = str(message_id)
    try:
        record = await models.CompleteMessageRecord.filter(
            message_key=_message_key(normalized_group_id, normalized_message_id)
        ).first()
        if record is None:
            return False
        record.recalled_at = _normalize_datetime(recalled_at)
        record.recall_operator_id = None if operator_id in (None, "") else str(operator_id)
        await record.save()
        return True
    except Exception as err:
        logger.debug(f"完整消息撤回标记失败 {normalized_group_id}:{normalized_message_id}: {type(err).__name__}: {err}")
        return False
