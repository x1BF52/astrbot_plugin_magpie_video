# AI 短片编剧、分镜与台词控制手册

当你需要把用户的一句话脑洞展开为**精确到秒的画面布局、镜头走向、原创台词与声音设计**，或先向用户展示完整剧本分镜时，按本手册执行。

---

## 一、五要素微剧本公式

```text
场景 = 主角当下欲望 (Desire) + 阻力/转折 (Obstacle/Shift) + 空间站位 (Staging) + 视觉焦点 (Gaze) + 剪辑节奏 (Rhythm)
```

每条镜头同时必须过两道审查：
1. **三作用法则**：要么改变情绪、要么推进动作、要么加码压力；三者皆无就删掉。
2. **三细节法则**：每镜落地「1 个环境压力细节 + 1 个身体/物理微动作 + 1 个声音或视觉母题」。
3. **禁用空词**：绝不写 `cinematic / epic / masterpiece / stunning / beautiful lighting / dynamic camera`，全部换成焦段、光位色温、物理材质与具体动作。

---

## 二、自主原创台词与说话时机规范（用户未给台词时）

当用户没有指定台词，但镜头里有具备叙事张力的角色时，导演应**主动设计 1–2 句短促有力的台词或独白**来锚定情绪高点：

1. **绑定具体时间窗**：把台词写进对应 `Shot` 的准确秒段，例如 `(0.5–2.8s)`，不要笼统写在段末。
2. **写清说话人 + 语态 + 伴随动作**：
   - 坏写法：`He speaks dramatically.`
   - 好写法：`At 0.5–2.8s, Character A tilts his chin slightly upward, eyes locked on the storm clouds, and speaks in a low, calm Mandarin voice: "天门已开，降临吧。"`
3. **严格按秒控字**：
   - 2–3 秒镜头：最多 **5–8 个汉字**（或 5–7 个英文词）；
   - 4–5 秒镜头：最多 **10–14 个汉字**；
   - 留出 0.5–1 秒余韵给音效/动作爆发（如响指声、雷鸣、推门声），不要让台词塞满最后一毫秒。
4. **何时不加台词**：纯动物、风景、产品微距或强调窒息静默的场景，主动选择无台词，强化拟音（Foley）与环境底噪。

---

## 三、画面布局（Composition）与镜头走向（Camera Trajectory）写法

把抽象的“拍好看点”写成摄影指导能直接执行的指令：

- **空间三层布局**：明确交代 `Foreground（前景遮挡/引导）` + `Midground（核心主体与站位）` + `Background（环境压力与景深）`；
- **屏幕方位与运动方向**：明确 `enters from frame left`、`centered in lower third`、`descending diagonally from upper-right sky toward lower-left cliff`；
- **完整镜头轨迹**：写成「起点 → 路径 → 终点」，例如：
  - `Starts in a tight low-angle close-up on his raised right hand in the lower-left foreground; on the finger snap, rapidly tilts upward past his bronze shoulder toward the splitting storm clouds above.`

---

## 四、完整自主导演实战范例（原创避风控 + 自主定参 + 逐秒分镜与原创台词）

> **用户原话**：“调用 skill，生成关于灭霸打响指，天上掉下来黄金巨蟒的视频”
> **导演自主决策**：
> - **版权双层规避**：避免“灭霸”直写（防 `1026`），同时避免“紫色光头 + 彩宝手套”1:1 撞脸与破坏性爆炸（防 `1027` 输出审核）→ 原创重构为**身披古铜星纹战甲、面戴半截鎏金面具的远古苍穹巨神**，响指触发**金色星环裂空**与**盘旋落地的祥瑞黄金巨蟒**，扬起金色光尘涟漪而非毁灭爆炸。
> - **参数选择**：天降巨蟒纵深感极强，且包含 4 个紧凑镜头切换 + 原创台词 → 选 **`model="kling"`（`kling-video-v3`）**、**`seconds=12`**、**`size="9:16"`**（竖屏极大增强从天而降的压迫纵深）。

**编译后传入 `generate_video` 的完整英文 Prompt 示例**：

```text
[Character A: Towering ancient celestial sovereign in his 40s, weathered obsidian-and-bronze engraved armor, half-face gilded ritual mask, glowing amber eyes, wearing a sculpted gold celestial signet ring on his right hand]
[Creature B: Colossal luminous golden python with intricately overlapping burnished-gold scales, translucent amber fins along its spine, eyes glowing warm white]

Master intent: mythic sky-summoning ritual atop a wind-swept stone ridge at twilight.

Shot 1 (0-3s). Layout: Low-angle medium close-up, Character A positioned on the right third against brooding indigo storm clouds, tattered crimson cape snapping in the foreground wind. Camera starts tight on his jawline and pushes slowly inward. At 0.5-2.5s, Character A looks up at the darkening sky and speaks in a deep, resonant Mandarin voice: "云开之际，听我号令。" Sound: howling ridge wind, armor plates clinking faintly.

Shot 2 (3-5.5s). Layout: Extreme close-up centered on Character A's right hand raised in the foreground, golden runes flaring along the signet ring as thumb and middle finger press together and snap sharply at 3.5s. Camera holds locked on the snap, then tilts rapidly upward along a rising beam of warm golden light piercing the clouds. Sound: crisp metallic finger snap followed by a deep sub-bass chime echoing across the sky.

Shot 3 (5.5-9s). Layout: High-contrast vertical wide shot looking straight up at a circular halo of parted storm clouds bursting with golden mist; Creature B emerges from the upper-center rift, coiling gracefully downward in a wide spiral through shafts of amber twilight. Camera tracks smoothly downward, keeping the descending golden serpent framed from head to shimmering tail. Sound: swirling wind rush, resonant low celestial hum, dry golden scales gliding through air.

Shot 4 (9-12s). Layout: Wide low-angle hero frame; Creature B lands effortlessly onto the ancient stone plaza behind Character A, coiling around the ridge in a protective arc as ripples of glowing golden dust and wind sweep across the wet flagstones toward the foreground lens. Camera slowly pulls back to hold both sovereign and towering golden serpent in a symmetrical vertical silhouette. Sound: heavy rhythmic stone thud, shimmering sand-like dust cascade, calm echoing wind, no harsh explosion.

Camera: 28mm and 85mm anamorphic cinema lenses, crisp scale detail, shallow depth of field on close-ups, natural motion blur.
Lighting: Cool slate-blue twilight sky contrasted against intense warm amber rim light radiating from the cloud rift and golden scales.
Audio: Grounded natural wind, crisp snap foley, deep mythic resonance, minimal low cello swell in the final two seconds.
```

---

## 五、给用户看的分镜汇报卡片模板

- **模式 B（先写剧本等确认）**：输出完整中文「片名 + 冲突 + 角色锚点 + 推荐模型/时长/画幅 + 逐秒分镜表（含原创台词）」，询问是否开拍。
- **模式 A（直接开拍后汇报）**：提交 `generate_video` 拿到 `ok: true` 后，简明展示：
  - 任务编号、实际模型、时长、画幅（及自主选择理由）；
  - 逐秒分镜摘要（每段写清：画面布局 + 镜头走向 + 原创台词与时机）；
  - 如做了版权 IP 原创重构，一句话说明调整方式。
