# Kling v3 (`kling-video-v3`) 提示词实战指南

适用模型：`mpccb/workbuddy/kling-video-v3`、`mpccb/workbuddy-ai/kling-video-v3`。

---

## 一、核心能力与边界

- **时长**：支持 `3–15s`（在 `seconds` 参数里传整数，单镜建议 `5s`，多镜头短片建议 `10–15s`）。
- **多镜头原生叙事**：单次生成支持 **最多 6 个镜头切换**，能理解 `shot-reverse-shot`、`macro insert`、`tracking shot`、`POV` 等电影剪辑语言。
- **身份锁定**：支持在 Prompt 开头用 `[Character A: ...]`、`[Character B: ...]` 锚定角色外貌，后续分镜中直接称呼 `Character A`，避免换镜头变脸。
- **原生音频与对白口型**：支持环境音、音效与人物台词口型同步。

---

## 二、五层 Prompt 结构（单镜与多镜通用）

```text
Anchors (角色/关键道具) → Master Intent (场景基调) → Shots (时间轴分镜) → Camera & Lighting (摄影与布光) → Audio (声景与对白)
```

### 1. 多镜头短片写法示范（12–15s）

```text
[Character A: Tired detective in his late 30s, damp charcoal trench coat, stubble, dark circles under his eyes]
[Character B: Calm archivist in her 30s, round tortoiseshell glasses, cream turtleneck]

Master intent: quiet late-night confrontation in a rain-streaked glass office.

Shot 1 (0-3s). Wide side tracking shot. Rain slides down floor-to-ceiling windows as Character A crosses the dim room and stops opposite the desk.
Shot 2 (3-6s). Close-up on Character A's hand sliding a worn manila folder across the wooden surface; water droplets darken the paper edge.
Shot 3 (6-9s). Shot-reverse-shot, medium close-up on Character B. She looks down at the folder, pauses, then lifts her gaze without blinking.
Shot 4 (9-12s). Tight macro insert of her fingers tightening around a brass fountain pen as a ceiling fluorescent tube gives a faint flicker.
Shot 5 (12-15s). Low-angle two-shot reflected in the dark window glass behind them, slow push-in holding the silence.

Camera: Deliberate 35mm and 85mm cinema lenses, shallow depth of field, natural motion blur.
Lighting: Cold blue rainlight from the window against one warm amber desk lamp.
Audio: Steady rain on glass, soft wet footsteps, crisp paper slide across wood, distant city hum, no music.
```

### 2. 单镜头写法示范（5–8s）

当只需要一个丝滑长镜头时，不必强行切分多镜，聚焦单一连贯动作与运镜：

```text
A plump orange tabby cat resting on a sun-warmed oak table beside a steaming ceramic mug. Dust motes drift through slanted golden afternoon sunlight. The cat slowly arches its back in a full languid stretch, front paws extending forward and claws gently flexing against the wood grain, then lets out a quiet yawn and settles its chin onto the table. Locked-off 85mm close-up shot with shallow depth of field, warm natural sunlight catching whiskers and fur texture. Audio: quiet room ambience, soft wooden creak, faint birdsong outside.
```

---

## 三、对白与口型规范（P1–P4）

当镜头里有人说话时：
1. **明确说话人标签**：始终用已定义的 `Character A` / `Character B` 指代，不用模糊的 `he/she`。
2. **标明语态与情绪动作**：写出语气与微表情（如 `speaks in a low, steady voice, eyes never leaving the paper`）。
3. **控制字数适配时长**：3 秒镜头最多放 6–10 个中文字或 6–9 个英文词，防止语速失真。
4. **保留原语言台词**：中文台词直接写中文并加引号，其余镜头描述用英文，例如：`Character A says quietly in Mandarin: "你早就知道结果了。"`。

---

## 四、图生视频（I2V）与常见崩坏修复

- **首帧图生视频**：严禁重新编造与首帧冲突的背景或服装；直接写从当前画面出发的运动轨迹、镜头移动和光影/声音演变。
- **手部/人脸防崩坏**：单镜控制在 1–2 个清晰的身体动作，避免快速甩头、多人剧烈混战或高速旋转镜头。
- **空镜退化修复**：每个 `Shot` 必须写明「景别 + 主体 + 具体动作」，不能只写“氛围空镜”。
- **版权 IP 规避**：切勿出现漫威、迪士尼、知名动漫/游戏角色名或明星名（否则触发 `Failure to pass the risk control system`），一律转为外貌服饰视觉描写。
