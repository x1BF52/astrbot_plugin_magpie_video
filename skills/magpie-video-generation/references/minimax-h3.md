# MiniMax H3 (`minimax-video-h3`) 提示词实战指南

适用模型：`mpccb/workbuddy/minimax-video-h3`。

---

## 一、核心能力与硬约束

- **时长硬约束**：**4–15 秒**（切勿请求 1–3 秒或超过 15 秒；推荐 `5s` / `6s` / `10s`）。
- **原生立体声**：视频与 32kHz 立体声同步生成，因此 Prompt 中**务必明确声音设计**（对白、动作音效、环境声景、是否需要配乐）。
- **画幅支持**：`16:9`、`9:16`、`4:3`、`3:4`、`1:1`、`21:9` 等（通过 `size` 参数传递）。
- **强项场景**：情绪光影、流畅运镜、氛围叙事、自然环境声与细腻的声画融合。

---

## 二、标准三段式结构（基于 MiniMax H3 官方语法）

MiniMax H3 对结构化的声画一体描述响应极佳。文本生视频与首帧图生视频推荐采用清晰的三部分组织：

1. **（仅首帧图生视频加首行衔接）**：
   `Starting seamlessly from the provided first frame, keep the subject identity, wardrobe, and composition consistent as the scene unfolds:`
2. **主体声画时间线（Integrated Multimodal Description）**：
   按时间顺序描写景别、主体外观、环境细节、具体物理动作、镜头运动，以及每个动作对应的同步音效/对白。
3. **整体环境音与配乐（Overall Soundscape & Music）**：
   明确背景底噪、空间混响，以及是否需要非剧情背景音乐（无配乐时明确写 `No non-diegetic background music.`）。

### 1. 文生视频示范（6–10s）

```text
Integrated visual and audio timeline:
(0-3s) Medium wide shot inside a rain-washed nocturnal noodle stall under a flickering warm tungsten bulb. Steam rises thickly from a simmering broth pot while neon reflections shimmer on the wet street outside. An elderly chef in a faded indigo apron lifts a bamboo strainer, shaking glistening noodles dry with crisp rhythmic splashes.
(3-6s) Slow push-in to a close-up as he pours rich golden broth into a ceramic bowl; scallions and chili oil swirl across the surface, accompanied by the clear liquid pour and gentle sizzle.
(6-8s) Subtle tilt up to his weathered face catching the warm amber steam; he slides the bowl forward across the worn wooden counter and says warmly in Mandarin: "趁热吃。"

Overall soundscape: Steady rain tapping on the corrugated awning, simmering pot hum, distant passing tires on wet asphalt, intimate stall ambience.
Non-diegetic music: No background music.
```

### 2. 首帧图生视频示范（5–6s）

```text
Starting seamlessly from the provided first frame, keep the character's face, clothing, and lighting intact as the motion begins:
(0-2.5s) A gentle breeze lifts loose strands of hair and lightly ripples the sleeve fabric while soft sunlight shifts across the scene. The camera begins a very slow, steady push-in.
(2.5-5s) The subject blinks naturally, turns their gaze slightly toward the camera, and breaks into a subtle, genuine smile as warm dust motes drift across the shallow-focus background.

Overall soundscape: Soft outdoor breeze rustling nearby leaves, quiet afternoon air, natural breath.
Non-diegetic music: Subtle warm solo acoustic piano chord fading in gently.
```

---

## 三、编写要点与避坑

- **时间线必须严丝合缝匹配 `seconds`**：请求 `6s` 就把动作节奏精确安排在 `0–6s`，不要写 15 秒的剧情塞进 5 秒。
- **保留原始语言对白**：整体用英文描述镜头与声画结构，但中文台词或牌匾文字保持中文原样。
- **避免堆叠过多镜头切换**：MiniMax H3 在 1–2 个顺滑镜头内表现最稳；若需要 4–6 个快速电影切镜，优先选用 `kling-video-v3`。
- **风控敏感词规避**：MiniMax 对版权 IP 角色名（如漫威/迪士尼角色）与敏感词检查极严（报错 `1026: input new_sensitive, input text sensitive`），绝不直写角色专有名词，一律改写为外貌、服饰与色彩描述。
