# astrbot_plugin_magpie_video

为 **AstrBot** 开发的轻量视频生成插件，直连 **Magpie** 网关暴露的标准 OpenAI `/v1/videos` 异步视频接口，专门针对 **QQ 官方 Bot**（也兼容 OneBot 等其他平台）和 WorkBuddy 上游限流场景做了适配。

## 核心特性

- **自然语言直接调用**：注册了 LLM Function Tool（`generate_video`），在 QQ 里直接聊天就能生视频（例如“帮我生成一个 5 秒竖屏视频，橘猫在阳光下伸懒腰”）。
- **指令兜底**：支持 `/video`（别名 `/视频`、`/生成视频`）、`/video_get`（别名 `/取视频`）、`/video_models`。
- **自动图生视频**：消息里带图，或**引用回复**一条带图消息时，自动提取图片转成 `data:image/...;base64,...` 传入（1 张走 `input_reference` 首帧动画，2~4 张走 `reference_images` 多图参考）。
- **QQ 官方 Bot 原生视频发送**：下载成片到临时 MP4 后，通过 `Video.fromFileSystem(...)` 走 AstrBot 内置的 QQ 官方富媒体上传（含大图分片上传），直接在 QQ 里发原生视频气泡，发完自动清理临时文件。
- **429 温和退避轮询**：提交后默认先等 25 秒、每 12 秒查一次，遇到 WorkBuddy `429 (14003)` 自动退避重试不中断任务；最大等待默认 265 秒（贴合 QQ 官方 Bot 被动回复 `msg_id` 300 秒有效期），超时时返回 `video_id`，可随时用 `/video_get <video_id>` 补发。

## 安装步骤

1. **导入插件**（任选其一）：
   - 在 AstrBot WebUI「插件管理 → 安装插件 → 从本地 ZIP 上传」上传 `astrbot_plugin_magpie_video.zip`；
   - 或直接把 `astrbot_plugin_magpie_video/` 文件夹复制到 AstrBot 的 `data/plugins/` 目录并重载插件。
2. **为 AstrBot 签发 Magpie Gateway Key**（跨机或公网访问时）：
   ```bash
   magpie gateway-key add astrbot
   # 可选：限制该 Key 仅可调用视频模型
   magpie gateway-key models astrbot mpccb/workbuddy/kling-video-v3 mpccb/workbuddy/minimax-video-h3 mpccb/workbuddy-ai/kling-video-v3
   ```
3. **在 AstrBot 面板配置插件**：
   - `api_base`：填写你的 Magpie 网关地址（同机填 `http://127.0.0.1:3426`，远程填你的反代域名或 `https://<IP>:3431`）
   - `api_key`：填入上一步签发的 Gateway Key（本地 `127.0.0.1` 可留空）
   - `verify_ssl`：如果直连 Magpie 自签 `:3431` 证书请改为 `false`

## 使用示例

- **自然语言（直接 @ 机器人或私聊）**：
  - “生成一段 5 秒竖屏视频，一只橘猫在木桌上伸懒腰，慢动作，柔和午后阳光”
  - 发一张图 / 引用一张图：“用 minimax 把这张图做成 5 秒动态视频，镜头缓慢推近，头发随风轻摆”
- **快捷指令**：
  - `/video 5s 9:16 一只橘猫在木桌上伸懒腰，慢动作`
  - `/视频 --model minimax 5s 海边日落海浪拍打沙滩，电影感`
  - `/video_get <video_id>`（超时后手动取回成片）
  - `/video_models`（查看可用模型与默认参数）
