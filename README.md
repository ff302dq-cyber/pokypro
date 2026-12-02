
<div align="center">

![:name](https://count.getloli.com/@astrbot_plugin_pokepro?name=astrbot_plugin_pokepro&theme=minecraft&padding=6&offset=0&align=top&scale=1&pixelated=1&darkmode=auto)

# astrbot_plugin_pokepro

_✨ 专业戳一戳 ✨_  

[![License](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0.html)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![AstrBot](https://img.shields.io/badge/AstrBot-4.0%2B-orange.svg)](https://github.com/Soulter/AstrBot)
[![GitHub](https://img.shields.io/badge/作者-Zhalslar-blue)](https://github.com/Zhalslar)
</div>

> 注意：戳一戳插件最新版依赖 `AstrBot v4.13.0+`  , 请先升级 AstrBot 至 v4.13.0+, 否则会无法加载插件

## 🤝 介绍

这是一个专业的戳一戳插件（菌菌自用改版）。机器人被戳时，会按权重随机触发反戳、LLM 回复或 QQ 黄脸表情；群里别人被戳时，会按多 bot 协调算法决定要不要跟戳。也支持命令戳人、关键词触发、LLM 主动戳。

## ⚙️ 配置说明

### 基础设置

| 配置项 | 类型 | 说明 | 默认值 |
|:------:|:----:|:-----|:------:|
| `on_poke` | 开关 | 戳一戳监听总开关（被戳回复 + 跟戳） | `true` |
| `poke_cd` | 整数 | 同一用户戳 Bot 的冷却时间（秒），防连戳，只影响被戳回复 | `10` |

### 跟戳 (follow)

群里有人被戳时：

1. **共享骰子**：所有装了本插件的 bot 用同一次戳事件的群号、发起人、被戳人、时间算哈希，得到同一个随机数。要么大家都觉得这波该跟，要么都不跟，所以 `prob` 就是整群的跟戳概率。
2. **排队抢答**：`ignore_ids` 里填了其他 bot 时，名单 + 自己组成花名册，所有 bot 用同一个种子排出同一个顺序。每一波的名额在 1 ~ `max_followers` 之间随机，也由共享种子决定。第 r 位等 `delay_min + r × queue_step` 秒，期间看到跟戳人数已满就放弃。排第一的没装插件或掉线，下一位自动顶上。名单为空时各自在 `delay_min ~ delay_max` 里随机等，偶尔会撞车。
3. **波次锁**：某人被戳后的 `window` 秒内，同一目标再被戳（包括其他 bot 的跟戳）只计数、不掷新骰子，掐断连锁反应。

| 配置项 | 类型 | 说明 | 默认值 |
|:------:|:----:|:-----|:------:|
| `prob` | 小数 | 全群跟戳概率 | `0.3` |
| `max_followers` | 整数 | 每波最多跟戳人数，实际人数在 1 ~ 这个数之间随机（全群一致） | `3` |
| `delay_min` | 小数 | 最短等待秒数 | `1.0` |
| `delay_max` | 小数 | 随机模式最长等待秒数（名单为空时用） | `8.0` |
| `queue_step` | 小数 | 排队模式相邻两位的间隔秒数 | `2.0` |
| `window` | 整数 | 波次时长（秒），会自动延长到覆盖排队时间 | `20` |
| `ignore_ids` | 列表 | 不跟戳名单：这些 QQ 号发起戳一戳时不跟戳 | `[]` |

> 建议：把同群所有 bot 的 QQ 号都填进每个 bot 的 `ignore_ids`（同一份名单，含自己也行）。这样 bot 之间不会互相跟戳，同时开启排队模式。

### 被戳回复（按权重随机触发）

所有回复动作都有 `weight`（触发权重），概率 = 本权重 / 所有权重之和。

#### 1. 反戳 (antipoke)

| 配置项 | 类型 | 说明 | 默认值 |
|:------:|:----:|:-----|:------:|
| `weight` | 整数 | 触发权重 | `10` |
| `max_times` | 整数 | 最大反戳次数（随机 1~N 次） | `5` |

#### 2. LLM 回复 (llm)

| 配置项 | 类型 | 说明 | 默认值 |
|:------:|:----:|:-----|:------:|
| `weight` | 整数 | 触发权重 | `10` |
| `template` | 文本 | LLM 提示模板，可用 `{username}` 变量 | `" {username} 戳了你一下..."` |

#### 3. QQ 黄脸表情回复 (face)

| 配置项 | 类型 | 说明 | 默认值 |
|:------:|:----:|:-----|:------:|
| `weight` | 整数 | 触发权重 | `10` |
| `pool` | 列表 | 表情 ID 池，随机选用 | `[1, 11, 14...]` |
| `max_copy_count` | 整数 | 最大复制数（随机发 1~N 个相同表情） | `3` |

### 主动戳设置

| 配置项 | 类型 | 说明 | 默认值 |
|:------:|:----:|:-----|:------:|
| `poke_max_times` | 整数 | 命令"戳 @某人 次数"和 LLM 主动戳的最大次数 | `5` |
| `poke_interval` | 小数 | 发戳间隔（秒），防风控 | `0.5` |
| `poke_keywords` | 列表 | 唤醒 bot 的消息含这些关键词时戳他一下 | `[笨蛋, 人机, 机器人, bot]` |

## ⌨️ 命令表

| 命令 | 说明 |
|:----:|:-----|
| （被戳） | 被动触发：随机执行反戳 / LLM / QQ黄脸表情 |
| `戳 @XXX` | 戳指定人，可跟数字指定次数（如`戳 @张三 3`） |
| `戳我` | 戳你自己 |
| `戳全体成员` | 戳全员（仅管理员，200人以上群随机抽200人） |

## 👥 贡献指南

- 🌟 **Star 这个项目！**（点右上角的星星，感谢支持！）
- 🐛 提交 Issue 报告问题
- 💡 提出新功能建议
- 🔧 提交 Pull Request 改进代码

## 📌 注意事项

- 想第一时间得到反馈可以来作者的插件反馈群（QQ群）：**460973561**（不点 star 不给进）
