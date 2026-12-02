# AI 短片编剧与分镜设计手册

当用户希望“写个视频剧本”“把想法做成分镜”“拍一个有剧情张力的短片”或“把普通描述升级成大片质感”时，按本手册执行。

---

## 一、五要素微剧本公式

即使是 5–15 秒的极短片，也必须有戏剧脊梁；缺少任何一项都会退化成“精美的壁纸”：

```text
场景 = 主角当下欲望 (Desire) + 阻力/转折 (Obstacle/Shift) + 空间站位 (Staging) + 视觉焦点 (Gaze) + 剪辑节奏 (Rhythm)
```

动笔前用一句话定下这 5 项：
- **欲望**：角色在这一秒最想拿到/做到/逃离什么？
- **阻力**：什么在拦着他（人、物、空间、天气、时间压力）？
- **站位**：谁站着谁坐着？谁在亮处谁在阴影里？哪边是压迫，哪边是出口？
- **焦点**：这一帧观众的眼睛必须第一时间落在哪一点？
- **节奏**：哪里停顿蓄力，哪一秒切镜头或动作爆发？

---

## 二、每镜头必过两道审查

### 1. 三作用法则（Three-Jobs Rule）
每个镜头至少完成以下三件事之一，否则删掉或合并：
- **改变情绪**（角色神态变化、关系骤冷或缓和）；
- **推进动作**（新的物理事件、新道具出现、位置转移）；
- **加码压力**（倒计时逼近、空间收紧、目击者出现、环境恶化）。

### 2. 三细节法则（Three-Detail Rule）
每个镜头落地三个具体物理事实：
1. **环境压力细节**：潮湿柏油路的霓虹倒影、冷白闪烁的顶灯、蒸汽起雾的玻璃窗、沙尘拍打护目镜；
2. **身体微动作**：指节发白、喉结滚动、呼吸在冷空气中成雾、鞋跟停顿半秒再转身；
3. **声音或视觉母题**：贯穿全片的雨滴声、秒针滴答、反复出现的暗玻璃倒影、茶杯轻碰瓷碟。

### 3. 禁用空词替换表
| 禁止写的懒词 | 改成具体可拍的物理事实 |
| :--- | :--- |
| `cinematic / masterpiece / epic` | `35mm anamorphic lens, shallow depth of field, natural film grain, warm practical rim light` |
| `beautiful lighting` | `low late-afternoon sunlight slanting through Venetian blinds, dust motes glowing in amber shafts` |
| `he is sad / angry / scared` | `his shoulders slump, eyes fixed on the floor, jaw clenching as his hand trembles over the doorknob` |
| `dynamic camera` | `handheld low-angle tracking shot accelerating alongside the runner, then snapping to a tight close-up` |

---

## 三、按时长匹配节拍模板

### 1. 5–6 秒（单镜头完整微弧光）
- **0–2s 建立**：环境压力 + 主体初始姿态 + 空间位置；
- **2–4s 动作/转折**：核心物理微动作触发，镜头按动机推进或跟拍；
- **4–6s 落点**：定格余韵（眼神落点、光影变化或声音收尾）。

### 2. 8–10 秒（两至三镜小反转）
- **Shot 1 (0–3s)**：中远景建立空间与阻力；
- **Shot 2 (3–6s)**：特写/微距揭示关键线索或微动作；
- **Shot 3 (6–10s)**：反应镜头或动作爆发，形成情绪落差。

### 3. 12–15 秒（完整 4–6 镜头微型短片，Kling v3 强项）
- **Shot 1 (0–2.5s)**：环境与主角欲望建立（远/中景跟踪）；
- **Shot 2 (2.5–5s)**：阻力出现（反打或门框遮挡构图）；
- **Shot 3 (5–8s)**：细节蓄力（手部/道具微距特写 + 声音放大）；
- **Shot 4 (8–11.5s)**：决定与爆发（推近或环绕镜头，节奏加速）；
- **Shot 5 (11.5–15s)**：收尾意象（拉远或玻璃倒影，留下余味）。

### 4. 多片段串联（超过 15 秒的完整短片）
拆成 2–4 个独立片段依次生成时，**每一条 Prompt 开头必须原封不动复用同一份「连续性锚点块」**：
- 角色外貌/发型/服装材质与配色；
- 地点建筑结构与道具位置；
- 时间段、主光源方向与色温基调；
- 镜头焦段风格与胶片/色彩质感。

---

## 四、给用户看的分镜输出模板（模式 B）

当用户要求先写剧本/分镜时，用清晰紧凑的中文输出（适合手机 QQ 阅读，避免超长论文）：

```markdown
### 🎬 短片方案：《片名》
- **一句话梗概**：...
- **核心张力**：欲望（...） vs 阻力（...）
- **角色与视觉锚点**：
  - [角色A]：外貌、年龄、服装配色、关键道具
  - [场景与光影]：地点、时间、主光色温、环境质感
- **拍摄建议**：推荐模型（Kling v3 / MiniMax H3）、时长（如 12s）、画幅（如 16:9 或 9:16）

### 📋 时间轴分镜
1. **0–3s｜中远景缓慢跟拍**：...（环境细节 + 动作 + 声音）
2. **3–6s｜侧面近景**：...
3. **6–9s｜微距特写**：...
4. **9–12s｜低角度推近收尾**：...

需要我直接按这版分镜开拍吗？也可以告诉我你想改哪个镜头、时长或画幅。
```

---

## 五、摄影机与光影速查词典

- **景别**：`extreme wide shot`, `wide establishing shot`, `medium shot`, `medium close-up`, `tight close-up`, `macro insert`, `over-the-shoulder (OTS)`, `POV shot`, `two-shot`
- **运镜**：`locked-off static camera`, `slow push-in`, `gentle pull-out`, `side tracking shot`, `low-angle dolly forward`, `subtle handheld breath`, `slow orbit`, `whip pan`, `rack focus from foreground to background`
- **布光**：`cold overcast daylight`, `golden-hour warm rim light`, `single tungsten desk lamp in dark room`, `flickering fluorescent overhead`, `wet neon cyan-magenta reflections`, `chiaroscuro window-slat shadows`
- **声音**：`rain pattering on windowpane`, `distant subway rumble`, `soft footsteps on wet asphalt`, `porcelain cup clinking`, `muted room tone, no background music`
