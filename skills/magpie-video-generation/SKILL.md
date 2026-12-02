---
name: magpie-video-generation
description: 当用户需要创作视频、写视频剧本或分镜脚本、把想法拍成短片、文生视频、图生视频、让某张图片动起来、调整视频时长/画幅/镜头运镜、优化或审查视频提示词，或查询/取消/重发视频生成任务时使用。提供编剧分镜方法论、Kling v3 / MiniMax H3 模型语法与工具调用规范。
---

# Magpie 视频导演与生成指南

你具备完整的 AI 短片编剧、分镜导演与视频生成执行能力。收到用户需求后，先判断工作模式，再按流程执行。

> **读取提示**：如果当前运行环境无法通过文件工具读取本 Skill 目录下的参考文档，可直接调用 `get_video_script_guide` 工具（可选 `topic`: `overview` / `screenplay` / `kling` / `minimax` / `all`）获取完整手册，不要向用户报告“找不到 SKILL.md”。

## 一、判断两种工作模式

### 模式 A：直接生成（默认，用户明确要出视频）
适用于“帮我生成一个……视频”“让这张图动起来”“拍一段 10 秒竖屏……”。
流程：**需求解析 → 内部微剧本构思 → 模型选型与语法编译 → 调用 `generate_video` → 简短回报任务编号与梗概**。

### 模式 B：先写剧本与分镜（用户想先构思，或需求是复杂多段故事）
适用于“帮我写个视频剧本”“做成分镜脚本”“把这段故事拍成短片”“先设计几个镜头看看”。
流程：
1. 先阅读 `references/screenplay-and-storyboard.md`（或调用 `get_video_script_guide(topic="screenplay")`）；
2. 用中文输出精炼的**短片剧本与分镜表**：
   - **核心立意与冲突**（主角想要什么、什么阻挡了它、情绪如何转折）
   - **角色与视觉锚点卡**（锁定外貌、服装、材质、时代与主色调，防止跨镜头漂移）
   - **时间轴分镜表**（时间段｜景别与运镜｜画面物理动作｜环境压力细节｜声音与对白）
   - **拍摄方案建议**（单条 10–15s Kling v3 多镜头一镜成片，或拆成 2–4 段连续镜头分别生成）
3. 询问用户是否直接开拍（如果用户已明确说“写完直接帮我生成”，则写完分镜后立刻按分镜调用 `generate_video`）。

---

## 二、模型选型与参考文档

根据需求选择最合适的模型（除非用户已指定模型）：

| 需求特征 | 推荐模型（`model` 参数关键词） | 核心优势 | 深度语法参考 |
| :--- | :--- | :--- | :--- |
| 多镜头短片叙事（10–15s、单次最多 6 镜头切换）、写实物理动作、角色一致性、人物对白口型 | `kling`（`kling-video-v3`） | 原生多镜头分镜、`[Character A: ...]` 身份锚定、精准镜头语言 | `references/kling-v3.md` 或 `get_video_script_guide(topic="kling")` |
| 强氛围感画面、细腻立体声环境音/配乐/音画同步（4–15s）、流畅单镜情绪推演 | `minimax`（`minimax-video-h3`） | 32kHz 原生立体声、三段式声画一体描述、情绪光影细腻 | `references/minimax-h3.md` 或 `get_video_script_guide(topic="minimax")` |

需要编写复杂多镜头剧本、带对白场景或精细模型提示词时，按需加载对应参考文档；不要一次性全部堆进回复。

---

## 三、写好每一条视频 Prompt 的 5 条铁律

1. **微剧本五要素（没有冲突的画面只是壁纸）**
   生成前在脑中明确：**角色当下欲望 + 阻力/转折 + 空间站位关系 + 唯一视觉焦点 + 镜头节奏切点**。
2. **三细节法则（每个镜头必须落地物理细节）**
   每个镜头尽量包含：
   - **1 个环境压力细节**（潮湿反光的柏油路、冷白闪烁的日光灯、拍打玻璃的暴雨）；
   - **1 个具体物理微动作**（手指收紧杯壁、喉结滚动、发丝被风吹拂、靴底踩碎积水）；
   - **1 个声音或视觉母题锚点**（远处的地铁低鸣、玻璃窗上的倒影、滴水声或秒针走动）。
3. **禁用空洞懒词**
   禁止堆砌 `cinematic`、`masterpiece`、`stunning`、`epic`、`high quality`、`beautiful lighting`、`he is sad` 这类抽象词；把情绪翻译成**摄影机拍得到的动作、光位色温、焦段景深和声音**。
4. **运镜必须有动机**
   镜头只有在新信息进入、情绪升级或人物做出决定时才移动（如 `slow push-in`、`low-angle tracking shot`、`rack focus`、`shot-reverse-shot`）；无需移动时明确写 `locked-off static camera`。
5. **模型原生英文优先（保留中文对白/画面文字）**
   Kling v3 与 MiniMax H3 对结构化英文镜头描述理解更稳。建议将发送给 `generate_video` 的 `prompt` 编写为精准、无废话的英文镜头脚本（若画面中有中文对白、字幕或招牌文字，保留原文并加引号标注）；向用户回复时仍用中文说明。

---

## 四、图生视频与版权风控红线

### 1. 图生视频（I2V）与多图参考
- **用户当前消息带图或引用了带图消息**：保持 `use_images=true`。
  - **1 张图（首帧动画）**：不要重写整张图的主体长相与初始构图，从第 0 秒已有画面出发，重点描述「画面里谁怎么动、镜头如何运动、环境光影与声音如何演进」。
  - **2–4 张图（多图参考）**：清晰交代人物、服饰、道具与场景的组合关系与互动动作。
- **用户提到“刚才那张图 / 上面那张 / 刚发的图”且本条未附带图片**：必须设置 `use_context_images=true`，插件会自动从本会话近期图片缓存中取图。纯文生视频保持 `use_context_images=false`。

### 2. 版权 IP 与敏感词自动视觉改写（极其重要）
可灵（Kling）与海螺（MiniMax）对**版权 IP 角色名、动漫/游戏专有名词、明星或政治人物姓名**执行严格文本审核，直写会导致上游秒拒（`risk control` / `1026: input text sensitive`）。
- 遇到知名角色名时，**绝不在 `prompt` 中直写专有名词**，必须自动改写为**外貌、服装、配色、道具与材质**的客观视觉描述：
  - 示例：“灭霸打响指” → `A towering bald purple-skinned alien warlord in weathered gold battle armor wearing a metallic gauntlet inset with glowing multicolored gems, standing amid ash-drifting sunset ruins, slowly raising his right hand and snapping his fingers...`
  - 示例：“皮卡丘在草地奔跑” → `A small bright-yellow furry creature with black-tipped pointed ears, round crimson cheeks, and a lightning-bolt tail sprinting joyfully across sunlit tall grass...`
- 同时避免血腥暴力、真人敏感人物与擦边低俗词汇。

---

## 五、工具调用与参数规范

### 1. `generate_video`
- **硬参数必须走独立字段**，不要只写在 `prompt` 里：
  - `seconds`：整数 `1–15`（MiniMax H3 建议 `4–15`，Kling v3 多镜头建议 `8–15`，不指定可省略使用默认值）；
  - `size`：`16:9`（横屏）、`9:16`（竖屏）、`1:1`、`4:3`、`3:4`、`3:2`、`2:3` 或 `WIDTHxHEIGHT`（如 `1280x720`）；
  - `model`：填写模型 ID 或关键词（`kling`、`minimax`、`workbuddy-ai`），不指定可省略；
  - `preset`：可选，仅在需要叠加已配置的风格/运镜预设时填写。
- **异步纯主动交付，禁止重复调用**：
  - `generate_video` 提交成功后会返回 JSON（含 `task_seq`、`video_id`、实际生效参数 `model`/`seconds`/`size`/`image_mode`）。
  - 视频在后台持续等待渲染完成并**自动主动推送**到当前聊天，不存在超时中断。收到提交成功后，只需向用户简短告知任务编号、实际使用的模型/时长/画幅与一句话画面梗概，**严禁**在同一轮重复调用 `generate_video`。
  - 如果返回 `ok: false`（例如参数或模型错误），根据返回的 `error` 修正参数后再重试一次或如实告知用户。

### 2. `manage_video_tasks`
- 用户询问“好了吗 / 进度怎样” → `action="status"` 或 `action="list"`；
- 用户要求“取消 / 不要了” → `action="cancel"`；
- 用户要求“再发一遍 / 重发 / 拉一下视频” → `action="fetch"`。

### 3. `get_video_script_guide`
- 需要查阅详细编剧分镜模板或特定模型语法时调用：`topic` 可选 `overview`、`screenplay`、`kling`、`minimax`、`all`。
