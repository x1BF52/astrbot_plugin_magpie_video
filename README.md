# astrbot_plugin_magpie_video (v3.0.0)

为 **AstrBot** 开发的 AI 视频导演与生成插件，直连 **Magpie** 网关标准 OpenAI `/v1/videos` 接口，专门针对 **QQ 官方 Bot**、**Kling v3 / MiniMax H3** 及自然语言编剧/分镜创作体验做了彻底重构。

## v3.0.0 核心特性

1. **纯主动推送 + 彻底取消等待超时**：
   - 默认采用 `delivery_mode: "proactive"`（直走 `context.send_message`，在 QQ 官方单聊/群聊中直接走主动发送，不受被动回复 `msg_id` 过期影响；非主动平台自动回退 `event.send`）。
   - 后台轮询**不设人工超时上限**，自适应放缓轮询频率（前 3 分钟每 12s → 3~8 分钟每 20s → 8 分钟后每 30s），遇到 WorkBuddy `429 (14003)` 或短时网络抖动自动退避重试，一直等到远端返回成片或明确失败，**不再弹出“等待超时”报错**。
2. **原生 `FunctionTool` 规范参数与结构化回传**：
   - 放弃 `@filter.llm_tool` 脆弱的 docstring 解析，改用标准 `FunctionTool[AstrAgentContext]`（Draft 2020-12 JSON Schema + 严格 `required` / `enum` / `minimum` / `maximum`）。
   - 宽容参数解析：自动兼容 `seconds` 传 `"5s"`/`"6秒"`/`5.0`、`size` 传 `"横屏"`/`"竖屏"`/`"16：9"`/`"720p"`、`model` 传 `"可灵"`/`"海螺"`/`"kling"`/`"minimax"`，并按模型约束自动校正时长（MiniMax H3 ≥ 4s，Kling v3 ≥ 3s）。
   - 并发空闲时**立即提交远端任务**，将真实 `video_id`、实际生效的 `model` / `seconds` / `size` / `image_mode` / `prompt_used` 以结构化 JSON 精确回传给 LLM（鉴权/模型错误也能即时暴露）。
3. **编剧导演级 Skill + 永不“找不到 SKILL.md”的双重保障**：
   - 内置专业目录结构 `skills/magpie-video-generation/`：
     - `SKILL.md`：直出短片 / 先写剧本分镜双模式路由、微剧本五要素（欲望+阻力+空间站位+焦点+节奏）、三细节铁律、版权 IP 自动视觉改写；
     - `references/screenplay-and-storyboard.md`：AI 短片编剧、分镜表模板、景别/运镜/布光/声音词典、多片段连续性锚点块；
     - `references/kling-v3.md`：Kling 3.0 五层结构、`[Character A: ...]` 身份锁定、15s 多镜头（最多 6 切）与 P1–P4 对白口型协议；
     - `references/minimax-h3.md`：MiniMax H3 4–15s 三段式声画一体结构与 32kHz 立体声设计。
   - **新增 `get_video_script_guide` 工具**：即使运行在未同步插件 Skill 的沙盒或关闭了本地文件读取权限的环境，LLM 也能通过工具直接读取完整的 `SKILL.md` 与 `references/*.md`，彻底消除“没找到 SKILL.md”。
4. **会话近期图片缓存 & 完整任务/模型/预设管理**：
   - 先发一张图、下一句直接说“让刚才那张图动起来”自动触发图生视频（支持单图首帧与 2–4 图多主体参考）；
   - 支持并发排队、短编号任务管理、重启中断恢复、聊天内 `/视频模型 <序号>` 切换与 `/视频预设` 管理。

## 安装与更新

在 AstrBot WebUI「插件管理 → 安装插件 → 从 GitHub 仓库安装」填入：
```text
https://github.com/x1BF52/astrbot_plugin_magpie_video
```
（已安装旧版本可直接点「更新插件」拉取 v3.0.0 并重载。）

## 常用玩法

### 自然语言（推荐）
- **让 AI 先写剧本和分镜**：
  > “帮我构思一个 12 秒赛博雨夜侦探谈判的短片剧本和分镜，用可灵拍”
- **一句话直接出片**：
  > “用海螺生成一个 6 秒竖屏视频，深夜路边面摊热气腾腾，老摊主捞面浇汤，最后说一句趁热吃”
- **连续图生视频**：
  > 先发一张图 → 下一句直接说：“把刚才那张图做成 5 秒动态视频，镜头缓慢推近，微风吹起发丝”
- **管理任务**：
  > “刚才那个视频进度怎样了？” / “取消刚才的视频” / “再发一遍刚才的视频”

### 快捷指令

| 指令 | 别名 | 说明 |
| :--- | :--- | :--- |
| `/视频 [预设] [5s] [9:16/竖屏/横屏] [--model 关键词] [--recent] <描述>` | `/video`、`/生成视频` | 文生/图生视频；未写描述时自动取引用消息文字 |
| `/视频任务 [编号或ID]` | `/video_tasks` | 查看当前会话任务列表或单个任务详情 |
| `/视频取消 [编号或ID]` | `/video_cancel` | 取消排队或渲染中的任务 |
| `/取视频 [编号或video_id]` | `/video_get` | 立即拉取/重发成片（留空默认取最近一条） |
| `/视频模型 [序号或关键词]` | `/video_models` | 查看模型列表或立即切换默认模型 |
| `/视频预设 [添加 名称:内容 \| 删除 名称]` | `/video_presets` | 查看、新增或删除视频风格/运镜预设 |
