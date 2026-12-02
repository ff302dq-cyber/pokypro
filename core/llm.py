from astrbot.api import logger
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)
from astrbot.core.star.context import Context

from .config import PluginConfig
from .utils import get_nickname
from .._ledger_shim import billed_text_chat  # ledger patch


class LLMService:
    def __init__(self, context: Context, config: PluginConfig):
        self.context = context
        self.cfg = config

    async def get_persona_prompt(self, event: AiocqhttpMessageEvent) -> str:
        try:
            persona_mgr = getattr(self.context, "persona_manager", None)
            if not persona_mgr:
                return ""
            persona = await persona_mgr.get_default_persona_v3(
                umo=event.unified_msg_origin
            )
            if isinstance(persona, dict):
                return str(persona.get("prompt", "") or "").strip()
        except Exception as e:
            logger.warning(f"[Pokepro] 读取 persona 失败: {e}")
        return ""

    async def generate_reply(
        self,
        event: AiocqhttpMessageEvent,
        prompt: str,
        contexts=None,
    ) -> str:
        prompt = str(prompt or "").strip()
        if not prompt:
            return ""

        try:
            provider = self.context.get_using_provider()
        except Exception as e:
            logger.warning(f"[Pokepro] 获取默认 provider 失败: {e}")
            provider = None

        if not provider:
            logger.warning("[Pokepro] 没有可用的默认 provider，跳过 LLM 戳一戳回复")
            return ""

        try:
            response = await billed_text_chat(  # ledger patch：话费不足时不回复
                provider, event, "poke", silent=True,
                prompt=prompt,
                system_prompt=await self.get_persona_prompt(event),
                contexts=contexts or [],
            )
            return str(getattr(response, "completion_text", "") or "").strip()
        except Exception as e:
            logger.error(f"[Pokepro] LLM 戳一戳回复失败: {e}", exc_info=True)
            return ""

    async def get_conversation(self, event: AiocqhttpMessageEvent):
        """获取或创建当前会话的 conversation 对象"""
        umo = event.unified_msg_origin
        conv_mgr = self.context.conversation_manager
        try:
            cid = await conv_mgr.get_curr_conversation_id(umo)
            if not cid:
                cid = await conv_mgr.new_conversation(umo, event.get_platform_id())
            return await conv_mgr.get_conversation(umo, cid)
        except Exception as e:
            logger.warning(f"[Pokepro] 获取 conversation 失败: {e}")
            return None

    async def build_prompt(
        self, event: AiocqhttpMessageEvent, prompt_template: str
    ) -> str:
        """构建用户 prompt"""
        username = await get_nickname(
            event.bot, event.get_group_id(), event.get_sender_id()
        )
        return prompt_template.format(username=username)
