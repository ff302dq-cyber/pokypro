import asyncio
import json
import os
import sqlite3
from typing import Any

from astrbot.api import logger
from astrbot.api.event import filter
from astrbot.api.star import Context, Star
from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)

from .core.config import PluginConfig
from .core.on_poke import GetPokeHandler
from .core.send_poke import PokeSender
from .core.utils import get_ats, get_member_ids


class PokeproPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.cfg = PluginConfig(config, context)
        self.sender = PokeSender(self.cfg)
        self.get_poke_handler = GetPokeHandler(context, self.cfg, self.sender)

    def _normalize_poke_times(self, times: int | str | None) -> int:
        try:
            value = int(times) if times is not None else 1
        except (TypeError, ValueError):
            value = 1
        return max(1, min(self.cfg.poke_max_times, value))

    @staticmethod
    def _extract_text(content: Any) -> str:
        if content is None:
            return ""
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            texts = []
            for part in content:
                if isinstance(part, dict):
                    text = part.get("text")
                    if not text and isinstance(part.get("data"), dict):
                        text = part["data"].get("text")
                    if not text and part.get("type") == "text":
                        text = part.get("content")
                    if isinstance(text, str) and text.strip():
                        texts.append(text.strip())
                elif isinstance(part, str) and part.strip():
                    texts.append(part.strip())
            return "\n".join(texts).strip()
        if isinstance(content, dict):
            for key in ("text", "content", "message"):
                value = content.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            data = content.get("data")
            if isinstance(data, dict):
                value = data.get("text")
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return str(content).strip()

    def _sanitize_history(self, history: Any) -> tuple[list[dict[str, str]], bool]:
        if not isinstance(history, list):
            return [], history not in (None, [], "")

        cleaned = []
        changed = False
        for item in history:
            if not isinstance(item, dict):
                changed = True
                continue

            role = str(item.get("role", "") or "").strip()
            content = item.get("content")
            has_tool = any(
                key in item for key in ("tool_calls", "tool_call_id", "function_call")
            )

            if role in ("tool", "function") or item.get("type") == "think":
                changed = True
                continue

            text = self._extract_text(content)
            if not text:
                changed = True
                continue

            if role not in ("system", "user", "assistant"):
                changed = True
                continue

            clean_item = {"role": role, "content": text}
            if item.get("name") and not has_tool:
                clean_item["name"] = str(item["name"])
            if has_tool or clean_item != item:
                changed = True
            cleaned.append(clean_item)

        return cleaned, changed

    async def _cleanup_tool_context_later(self, event: AiocqhttpMessageEvent, delay: float):
        try:
            await asyncio.sleep(delay)
            conv_mgr = self.context.conversation_manager
            cid = await conv_mgr.get_curr_conversation_id(event.unified_msg_origin)
            if not cid:
                return
            self._cleanup_tool_context_in_db(str(cid))
        except Exception as e:
            logger.warning(f"[Pokepro] 清理工具上下文失败: {e}")

    def _schedule_tool_context_cleanup(self, event: AiocqhttpMessageEvent):
        for delay in (0.0, 0.05, 0.2, 1.0, 3.0, 8.0):
            asyncio.create_task(self._cleanup_tool_context_later(event, delay))

    def _cleanup_tool_context_in_db(self, conversation_id: str):
        db_path = "/AstrBot/data/data_v4.db"
        if not os.path.exists(db_path):
            return

        conn = sqlite3.connect(db_path, timeout=30)
        try:
            columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(conversations)").fetchall()
            }
            id_columns = [
                col
                for col in ("inner_conversation_id", "conversation_id", "cid", "id")
                if col in columns
            ]
            if not id_columns or "content" not in columns:
                return

            where = " OR ".join(f"{col}=?" for col in id_columns)
            rows = conn.execute(
                f"SELECT rowid, content FROM conversations WHERE {where}",
                [conversation_id] * len(id_columns),
            ).fetchall()

            changed_count = 0
            for row in rows:
                rowid, content = row
                try:
                    history = json.loads(content or "[]")
                except Exception:
                    continue
                cleaned, changed = self._sanitize_history(history)
                if not changed:
                    continue
                conn.execute(
                    "UPDATE conversations SET content=? WHERE rowid=?",
                    (json.dumps(cleaned, ensure_ascii=False), rowid),
                )
                changed_count += 1

            if changed_count:
                conn.commit()
                logger.info(f"[Pokepro] 已清理 {changed_count} 条主动戳工具上下文记录")
        finally:
            conn.close()

    def _load_clean_contexts_from_db(
        self,
        conversation_id: str,
        limit: int = 20,
    ) -> list[dict[str, str]]:
        db_path = "/AstrBot/data/data_v4.db"
        if not os.path.exists(db_path):
            return []

        conn = sqlite3.connect(db_path, timeout=30)
        try:
            columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(conversations)").fetchall()
            }
            id_columns = [
                col
                for col in ("inner_conversation_id", "conversation_id", "cid", "id")
                if col in columns
            ]
            if not id_columns or "content" not in columns:
                return []

            where = " OR ".join(f"{col}=?" for col in id_columns)
            rows = conn.execute(
                f"SELECT content FROM conversations WHERE {where}",
                [conversation_id] * len(id_columns),
            ).fetchall()

            contexts: list[dict[str, str]] = []
            for (content,) in rows:
                try:
                    history = json.loads(content or "[]")
                except Exception:
                    continue
                cleaned, _ = self._sanitize_history(history)
                contexts.extend(cleaned)

            if limit > 0:
                contexts = contexts[-limit:]
            return contexts
        finally:
            conn.close()

    async def _get_clean_contexts_for_event(
        self,
        event: AiocqhttpMessageEvent,
        limit: int = 20,
    ) -> list[dict[str, str]]:
        try:
            cid = await self.context.conversation_manager.get_curr_conversation_id(
                event.unified_msg_origin
            )
        except Exception as e:
            logger.warning(f"[Pokepro] 获取当前会话上下文失败: {e}")
            return []
        if not cid:
            return []
        return self._load_clean_contexts_from_db(str(cid), limit=limit)

    async def _send_llm_tool_followup(
        self,
        event: AiocqhttpMessageEvent,
        user_id: str,
        times: int,
    ) -> None:
        message_text = str(getattr(event, "message_str", "") or "").strip()
        prompt = (
            f"你刚刚已经主动戳了 QQ 用户 {user_id} {times} 次。\n"
            "请基于当前对话语境，用你的角色语气继续发一句自然的后续回复。\n"
            "不要提到工具、函数、调用成功、系统、上下文。不要使用列表。回复要简短。"
        )
        if message_text:
            prompt += f"\n\n本轮用户消息：{message_text}"

        contexts = await self._get_clean_contexts_for_event(event)
        reply = await self.get_poke_handler.llm.generate_reply(
            event,
            prompt,
            contexts=contexts,
        )
        if not reply:
            return

        try:
            await event.send(event.plain_result(reply))
            self._schedule_tool_context_cleanup(event)
        except Exception as e:
            logger.warning(f"[Pokepro] LLM 主动戳后续回复发送失败: {e}")

    async def terminate(self):
        self.get_poke_handler.follow.shutdown()

    @filter.command("戳", alias={"戳我", "戳全体成员"})
    async def on_poke_cmd(self, event: AiocqhttpMessageEvent):
        """戳 @某人/我/全体成员"""
        msg = event.message_str
        end = msg.split()[-1]
        times = self._normalize_poke_times(end if end.isdigit() else 1)

        is_admin = event.is_admin()
        gid = event.get_group_id()
        self_id = event.get_self_id()

        # 获取目标用户ID
        target_ids: list[str] = get_ats(event)
        if "我" in msg:
            target_ids.append(event.get_sender_id())
        if "全体成员" in msg and is_admin:
            target_ids = [str(mid) for mid in await get_member_ids(event)]
        if not target_ids:
            result: dict = await event.bot.get_group_msg_history(group_id=int(gid))
            target_ids = [str(msg["sender"]["user_id"]) for msg in result["messages"]]
        if self_id in target_ids:
            target_ids.remove(self_id)
        if not target_ids:
            return

        await self.sender.event_send(
            event,
            target_ids=target_ids,
            times=times,
        )
        event.stop_event()

    @filter.llm_tool()
    async def llm_poke_user(
        self,
        event: AiocqhttpMessageEvent,
        user_id: str,
        times: int = 1,
    ):
        """
        戳指定用户。
        Args:
            user_id(string): 要戳的目标用户QQ号，必定为一串数字，如(12345678)
            times(number): 戳的次数，默认为1，实际会限制在插件配置允许的最大次数内
        """
        user_id = str(user_id).strip()
        self._schedule_tool_context_cleanup(event)

        if not user_id or not user_id.isdigit():
            logger.warning("[Pokepro] LLM 主动戳失败：user_id 必须是纯数字 QQ 号")
            return

        if user_id == event.get_self_id():
            logger.warning("[Pokepro] LLM 主动戳失败：不能戳机器人自己")
            return

        actual_times = self._normalize_poke_times(times)

        try:
            await self.sender.event_send(
                event,
                target_ids=[user_id],
                times=actual_times,
            )
            await self._send_llm_tool_followup(event, user_id, actual_times)
            logger.info(f"[Pokepro] LLM 已主动戳用户 {user_id} {actual_times} 次")
        except Exception as e:
            logger.error(f"[Pokepro] LLM 主动戳用户 {user_id} 失败：{e}", exc_info=True)

            return

        return

    @filter.platform_adapter_type(filter.PlatformAdapterType.AIOCQHTTP)
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_message(self, event: AiocqhttpMessageEvent):
        """监听消息"""
        # 戳一戳事件（被戳回复 + 跟戳）
        if self.cfg.on_poke:
            async for msg in self.get_poke_handler.handle(event):
                yield msg

        # 关键字触发戳一戳
        if event.is_at_or_wake_command and self.cfg.poke_keywords:
            if self.cfg.hit_poke_keywords(event.message_str):
                await self.sender.event_send(
                    event,
                    target_ids=[event.get_sender_id()],
                    times=1,
                )
