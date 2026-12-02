import random

from astrbot.api import logger
from astrbot.api.message_components import Face
from astrbot.core.message.components import Plain
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)
from astrbot.core.star.context import Context

from .config import PluginConfig
from .cooldown import Cooldown
from .follow import FollowCoordinator
from .llm import LLMService
from .model import PokeEvent, PokeModel
from .send_poke import PokeSender


class GetPokeHandler:
    def __init__(self, context: Context, config: PluginConfig, poke_sender: PokeSender):
        self.context = context
        self.cfg = config
        self.sender = poke_sender
        self.llm = LLMService(context, self.cfg)
        self.cooldown = Cooldown(self.cfg)
        self.follow = FollowCoordinator(self.cfg, self.sender)

        # 响应池：模块 → handler
        self.handlers = {
            PokeModel.ANTIPOKE: self.respond_poke,
            PokeModel.LLM: self.respond_llm,
            PokeModel.FACE: self.respond_face,
        }

        # 构建“可选模块池”
        self._modules, self._weights = self._build_response_pool()

    def _build_response_pool(self):
        pool = []
        for module in self.handlers:
            weight = self.cfg.weight_of(module)
            if weight > 0:
                pool.append((module, weight))

        if not pool:
            logger.warning("所有响应模块权重均为 0，被戳回复已禁用（跟戳不受影响）")
            return (), ()

        modules, weights = zip(*pool)
        return modules, weights

    async def handle(self, event: AiocqhttpMessageEvent):
        """响应戳一戳事件"""
        if event.get_extra("is_poked"):
            return
        evt = PokeEvent.from_event(event)
        if not evt:
            return
        event.stop_event()

        # 别人被戳（含本 bot 自己发出的戳）：交给跟戳协调器
        if not evt.is_self_poked:
            self.follow.observe(evt, event.bot)
            return

        # 以下只处理戳本 bot 的情况
        if evt.is_self_send or not self._modules:
            return

        # 冷却机制
        if not self.cooldown.allow(evt.group_id, evt.user_id):
            return

        module = random.choices(self._modules, self._weights, k=1)[0]
        logger.debug(f"[戳一戳] 触发响应模块: {module}")
        handler = self.handlers[module]

        try:
            result = handler(event)
            if hasattr(result, "__aiter__"):
                async for msg in result:
                    if msg is not None:
                        yield msg
            else:
                msg = await result
                if msg is not None:
                    yield msg
        except Exception as e:
            logger.error(f"执行戳一戳响应失败: {e}", exc_info=True)

    # ========== 响应函数 ==========

    async def respond_poke(self, event: AiocqhttpMessageEvent):
        """反戳"""
        await self.sender.event_send(
            event,
            target_ids=[event.get_sender_id()],
            times=self.cfg.get_antipoke_times(),
        )
        event.stop_event()
        return

    async def respond_llm(self, event: AiocqhttpMessageEvent):
        """调用llm回复"""
        template = self.cfg.llm.template
        prompt = await self.llm.build_prompt(event, template)
        reply = await self.llm.generate_reply(event, prompt)
        if reply:
            yield event.chain_result([Plain(text=reply)])

    async def respond_face(self, event: AiocqhttpMessageEvent):
        """回复emoji(QQ黄脸表情)"""
        face_id = self.cfg.get_face()
        copy_count = self.cfg.get_face_copy_count()
        faces_chain: list[Face] = [Face(id=face_id)] * copy_count
        if faces_chain:
            yield event.chain_result(faces_chain)  # type: ignore
