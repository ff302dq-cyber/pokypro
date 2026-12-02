# core/follow.py
"""
跟戳协调器（多 bot 同群也不会扎堆跟戳）

旧算法：每个 bot 各自掷骰子 random() < p。
  - 10 个 bot、p=0.1 时，跟戳人数服从二项分布：35% 一个都不跟，26% 两个以上一起跟；
  - 更要命的是 bot 的跟戳本身又是一次"别人被戳"，其他 bot 再掷一次骰子，越戳越多停不下来。

新算法分三层，bot 之间不需要任何通信：

1. 共享骰子（决定这一波"跟不跟"）
   用同一次戳事件里所有 bot 都看得到的信息（群号、发起人、被戳人、时间桶）算哈希，
   所有装了本插件的 bot 算出来是同一个数，于是要么大家都认为"这波该跟"，要么都认为"不跟"。
   全群跟戳概率 = follow.prob，不再随 bot 数量膨胀。

2. 排队抢答（决定"谁来跟"）
   - 排队模式（不跟戳名单里填了其他 bot 的 QQ 号时）：
     名单里的 QQ 号 + 本 bot 组成花名册，用同一个共享种子给花名册排序，
     所有 bot 排出来是同一个顺序。排第 r 位的 bot 等 delay_min + r × queue_step 秒再出手，
     等待期间看到跟戳人数已经达到这一波的名额就放弃。
     每一波的名额也由共享种子决定：在 1 ~ max_followers 之间随机，全群一致。
     排第一的没装插件或掉线了，下一位会自动顶上。
   - 随机模式（名单为空时）：各自在 delay_min ~ delay_max 秒里随机等，先到先得，偶尔会撞车。

3. 波次锁（掐断连锁反应）
   某个人在群里被戳后开启一个"波次"，window 秒内同一目标再被戳（包括其他 bot 的跟戳），
   只当作"有人跟过了"的信号计数，不会再触发新一轮掷骰。

另外：发起人在不跟戳名单里时，不开启新波次（但他的戳仍会被当作"有人跟过了"计数）。
"""

from __future__ import annotations

import asyncio
import hashlib
import random
import time
from dataclasses import dataclass, field

from astrbot.api import logger

from .config import PluginConfig
from .model import PokeEvent
from .send_poke import PokeSender

# 时间桶宽度（秒）。各 bot 收到同一个戳的本地时间可能差几百毫秒，
# 用 10 秒一桶，算出来的骰子绝大多数时候一致。
_TIME_BUCKET = 10


@dataclass
class _Wave:
    """一波跟戳：某群里某人被戳后的一段时间"""

    initiator: str
    expires_at: float
    followers: set[str] = field(default_factory=set)
    quota: int = 1  # 这一波允许几个人跟戳


class FollowCoordinator:
    def __init__(self, config: PluginConfig, sender: PokeSender):
        self.cfg = config
        self.sender = sender
        # (self_id, group_id, target_id) -> _Wave
        # 带上 self_id：同一个 AstrBot 进程挂多个 bot 时，每个 bot 各自排队
        self._waves: dict[tuple[str, str, str], _Wave] = {}
        self._tasks: set[asyncio.Task] = set()
        self._clock = time.monotonic

    # ========= 工具 =========

    @staticmethod
    def _hash_unit(text: str) -> float:
        """把字符串映射成 [0, 1) 内的均匀数，各 bot 算出来一样"""
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        return int.from_bytes(digest[:8], "big") / 2**64

    def _prune(self, now: float) -> None:
        expired = [k for k, w in self._waves.items() if now > w.expires_at]
        for k in expired:
            self._waves.pop(k, None)

    @staticmethod
    def _shared_seed(evt: PokeEvent) -> str:
        ts = int(evt.time or 0) or int(time.time())
        return f"{evt.group_id}|{evt.user_id}|{evt.target_id}|{ts // _TIME_BUCKET}"

    def _plan_delay(
        self, seed: str, self_id: str, target: str, initiator: str
    ) -> tuple[float, float]:
        """返回 (本 bot 的等待秒数, 这一波需要覆盖的总时长)"""
        f = self.cfg.follow
        lo = max(0.0, float(f.delay_min or 0))
        hi = max(lo, float(f.delay_max or 0))
        step = max(0.5, float(f.queue_step or 0))

        roster = (self.cfg.follow_ignore_set() | {self_id}) - {target, initiator}
        if len(roster) > 1:
            # 排队模式：所有 bot 用同一个种子排出同一个顺序
            order = sorted(roster, key=lambda qq: self._hash_unit(f"{seed}|{qq}"))
            rank = order.index(self_id)
            delay = lo + rank * step + random.uniform(0, min(0.3, step / 4))
            span = lo + len(order) * step
        else:
            # 随机模式
            delay = random.uniform(lo, hi)
            span = hi
        return delay, span

    # ========= 主入口 =========

    def observe(self, evt: PokeEvent, client) -> None:
        """
        处理一个"不是戳本 bot"的戳事件（包括本 bot 自己发出的戳）。
        不阻塞，真正的跟戳在后台任务里延迟执行。
        """
        if evt.group_id is None:
            return  # 私聊戳不跟

        gid = str(evt.group_id)
        target = str(evt.target_id)
        initiator = str(evt.user_id)
        self_id = str(evt.self_id)
        now = self._clock()
        self._prune(now)

        key = (self_id, gid, target)
        wave = self._waves.get(key)

        # 已有波次：这是一次"后续戳"，只计数
        if wave is not None:
            if initiator != wave.initiator:
                wave.followers.add(initiator)
            return

        # 本 bot 自己发出的戳不开新波次（比如命令戳、反戳）
        if initiator == self_id:
            return

        # 自己戳自己，不跟
        if target == initiator:
            return

        f = self.cfg.follow
        wave = _Wave(initiator=initiator, expires_at=now + float(f.window or 0))
        self._waves[key] = wave

        # 不跟戳名单
        if initiator in self.cfg.follow_ignore_set():
            logger.debug(f"[跟戳] 发起人 {initiator} 在不跟戳名单中，跳过")
            return

        prob = float(f.prob or 0)
        if prob <= 0:
            return

        seed = self._shared_seed(evt)
        roll = self._hash_unit(seed)
        if roll >= prob:
            logger.debug(f"[跟戳] 共享骰子 {roll:.3f} >= {prob}，这波不跟")
            return

        max_followers = max(1, int(f.max_followers or 1))
        wave.quota = 1 + int(self._hash_unit(f"{seed}|quota") * max_followers)
        delay, span = self._plan_delay(seed, self_id, target, initiator)
        # 波次至少要覆盖完整的排队时间，避免排在后面的 bot 把别人的跟戳当成新一波
        wave.expires_at = max(wave.expires_at, now + span + 3.0)
        logger.debug(
            f"[跟戳] 共享骰子命中，本波名额 {wave.quota}，{delay:.2f}s 后尝试跟戳 {target}"
        )

        task = asyncio.create_task(
            self._delayed_follow(key, wave, client, gid, target, self_id, delay)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _delayed_follow(
        self,
        key: tuple[str, str, str],
        wave: _Wave,
        client,
        gid: str,
        target: str,
        self_id: str,
        delay: float,
    ) -> None:
        try:
            await asyncio.sleep(delay)
            # 波次已经被替换或过期
            if self._waves.get(key) is not wave:
                return
            if len(wave.followers) >= wave.quota:
                logger.debug(
                    f"[跟戳] 已有 {len(wave.followers)} 人跟戳 {target}，本 bot 放弃"
                )
                return
            wave.followers.add(self_id)
            await self.sender.client_send(
                client, target_ids=[target], group_id=gid, times=1
            )
            logger.info(f"[跟戳] 群 {gid} 跟戳了 {target}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.warning(f"[跟戳] 跟戳失败: {e}")

    def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        self._waves.clear()
