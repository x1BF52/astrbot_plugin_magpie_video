# astrbot_plugin_magpie_video (v2.0.1)

为 **AstrBot** 开发的视频生成插件，直连 **Magpie** 网关暴露的标准 OpenAI `/v1/videos` 异步视频接口；参考了 [astrbot_plugin_image_generation](https://github.com/Railgun19457/astrbot_plugin_image_generation) 的核心交互与任务架构，专门针对 **QQ 官方 Bot** 与 WorkBuddy 上游限流场景做了优化，并**随插件附带原生 AstrBot Skill**。

## 核心特性

- **随插件附带原生 AstrBot Skill + 轻量动态注入**：
  - 内置 `skills/magpie-video-generation/SKILL.md`，AstrBot 的 `SkillManager` 会自动发现并注册为插件 Skill，指导 LLM 按「主体场景 + 动作 + 运镜 + 光影」扩写提示词、自动将版权 IP 角色名转为外貌视觉描述规避风控，并规范调用 `generate_video` / `manage_video_tasks`；
  - 同时提供可开关的 `inject_llm_skill_prompt`（默认开启），通过 `on_llm_request` 动态注入当前可用模型、预设、近期图片缓存与活跃任务状态（不污染对话历史），即使未启用沙盒 Skills 也能丝滑调用。
- **双 LLM 工具（自然语言全流程）**：
  - `generate_video`：自然语言文生视频 / 图生视频 / 多图参考 / 预设风格；
  - `manage_video_tasks`：直接问机器人“刚才那个视频好了吗”“取消刚才的视频”“再发一次”即可自动查询、取消或补发。
- **会话近期图片缓存（参考 `RecentContextImageCache`）**：
  - 自动按会话 + 发送者缓存最近发过的图片（默认 30 分钟 TTL、有界内存），在 QQ 里发完一张图后，下一句不用点引用回复，直接说“把刚才那张图做成 5 秒竖屏视频”即可自动图生视频；
  - 同时支持当前消息附带图片、引用消息图片（1 张走 `input_reference` 首帧，2~4 张走 `reference_images` 多图参考）及引用文字取词。
- **完整任务队列、短编号与历史持久化**：
  - 支持并发控制 + 队列排队（超出并发自动排队不报错）、短编号管理（`#1`、`#2`）、任务持久化与取消；
  - 支持 `/视频模型 <序号>` 聊天内一键切换默认模型，以及 `/视频预设` 管理常用运镜/画风预设。
- **QQ 官方 Bot 专属适配 & 429 温和轮询**：
  - 通过 `Video.fromFileSystem(...)` 走 AstrBot 内置 QQ 官方富媒体上传（含大图分片上传），无需公网暴露视频地址；
  - 提示文本关闭 QQ Markdown 解析避免下划线被吞，且明确区分“上游风控审核拒绝”与“超时可补发”；
  - 针对 WorkBuddy `429 (14003)` 限流做了首次延迟 + 温和间隔 + 429 退避；默认等待上限 **600 秒（10 分钟）**，支持 AstrBot 被动回复失败时自动降级为主动消息发送，超时后仍可用 `/取视频 <编号>` 补发；
  - 支持多 API Key 逗号/换行轮询、HTTP 代理与可选本地 MP4 持久化缓存。

## 安装与更新

1. **从 GitHub 一键安装 / 更新**：
   在 AstrBot WebUI「插件管理 → 安装插件 → 从 GitHub 仓库安装」填入：
   ```text
   https://github.com/x1BF52/astrbot_plugin_magpie_video
   ```
   （已安装旧版本可直接点「更新插件」拉取 v2.0.0）
2. **为 AstrBot 签发 Magpie Gateway Key**（跨机或公网访问时）：
   ```bash
   magpie gateway-key add astrbot
   ```
3. **在 AstrBot 面板配置插件**：
   - `api_base`：同机填 `http://127.0.0.1:3426`，跨机填反代域名或 `https://<IP>:3431`
   - `api_key`：填入 Gateway Key（支持多个 Key 逗号/换行轮询；本地 `127.0.0.1` 可留空）
   - `verify_ssl`：直连 Magpie 自签 `:3431` 证书时改为 `false`

## 指令与用法

| 指令 | 别名 | 说明 |
| :--- | :--- | :--- |
| `/视频 [预设] [5s] [9:16] [--model 关键词] [--recent] <描述>` | `/video`、`/生成视频` | 文生/图生视频；未写描述时自动取引用消息文字；加 `--recent` 自动用刚发过的图片 |
| `/视频任务 [编号或ID]` | `/video_tasks` | 查看当前会话任务列表（带 `#编号`）或单个任务详情 |
| `/视频取消 [编号或ID]` | `/video_cancel` | 取消排队或轮询中的任务 |
| `/取视频 [编号或video_id]` | `/video_get` | 立即拉取并发送成片（留空默认取最近一条） |
| `/视频模型 [序号或关键词]` | `/video_models` | 查看模型列表，带参数可立即切换默认模型 |
| `/视频预设 [添加 名称:内容 \| 删除 名称]` | `/video_presets` | 查看、新增或删除视频风格/运镜预设 |

### 自然语言示例（QQ 直接聊）

- “生成一个 5 秒竖屏电影感视频，一只橘猫在木桌上伸懒腰，慢动作”
- 先发一张图，下一句直接说：“把刚才那张图做成 5 秒视频，人物微微转头微笑，风吹动头发，用 minimax”
- “刚才那个视频生成好了吗？” / “把刚才那个视频取消吧” / “再发一遍刚才的视频”
