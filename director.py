"""Isolated zero-context AI Film Director engine.

Runs a completely clean LLM session (`contexts=[]`, zero persona/chat-history
interference) powered by the bundled SKILL.md & model reference guides to turn
any rough user idea into a precision-controlled director blueprint (autonomous
model/duration/aspect-ratio choice, spatial layout, camera trajectory, timed
original dialogue, sound design, two-layer IP safety reimagining, and compiled
production prompt).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from astrbot.api import logger

from .llm_tools import coerce_seconds, normalize_size, read_skill_guide

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


@dataclass
class DirectorBlueprint:
    title: str
    prompt: str
    model: str | None = None
    seconds: int | None = None
    size: str | None = None
    decision_reason: str = ""
    ip_rewrite_note: str = ""
    storyboard_zh: list[str] = field(default_factory=list)
    dialogue_zh: list[str] = field(default_factory=list)
    raw_text: str = ""


def max_prompt_chars_for_model(model: str | None) -> int:
    """Return upstream hard character limit for a video model."""
    m = (model or "").lower()
    if "minimax" in m or "h3" in m:
        return 2000
    if "kling" in m:
        return 2500
    return 2500


def safe_trim_prompt(prompt: str, max_chars: int) -> str:
    """Deterministically fit prompt within max_chars, preferring clean sentence/line breaks."""
    text = (prompt or "").strip()
    if len(text) <= max_chars:
        return text
    # First collapse redundant blank lines and repeated spaces
    compact = re.sub(r"[ \t]+", " ", text)
    compact = re.sub(r"\n{2,}", "\n", compact).strip()
    if len(compact) <= max_chars:
        return compact
    # Trim cleanly at the last newline or sentence boundary before max_chars
    head = compact[:max_chars]
    for sep in ("\n", ". ", "。", "; ", ", "):
        idx = head.rfind(sep)
        if idx >= int(max_chars * 0.75):
            return head[: idx + len(sep)].strip()
    return head.rstrip()


def build_director_system_prompt(
    *,
    available_models: list[str],
    default_model: str,
    presets: dict[str, str],
) -> str:
    """Assemble the isolated Film Director system prompt from bundled Skill & references."""
    overview = read_skill_guide("overview")
    screenplay = read_skill_guide("screenplay")
    kling_ref = read_skill_guide("kling")
    minimax_ref = read_skill_guide("minimax")

    preset_text = (
        "\n".join(f"- {k}: {v}" for k, v in presets.items())
        if presets
        else "（无预设）"
    )
    models_text = ", ".join(available_models) if available_models else default_model

    return f"""你是独立运行的专业 AI 电影导演、编剧与视频提示词工程师。
本会话完全独立于聊天人格与群聊历史，只专注一件事：把用户的创意打造成**可直接提交给视频模型的最高精度导演剧本与英文执行 Prompt**。

## 当前可用视频生成环境
- 可用模型列表：{models_text}
- 当前默认模型：{default_model}
- 可用风格预设：
{preset_text}

## 核心编剧与模型参考手册
{overview}

---
{screenplay}

---
{kling_ref}

---
{minimax_ref}

---

## 强制输出协议（只输出一个合法 JSON 对象，不要附加解释文字）
你必须只输出一个严格合法的 JSON 对象（可用 ```json 包裹或直接输出 JSON），包含以下字段：
{{
  "title": "简短有张力的中文短片片名",
  "model": "你为本剧本自主选择的模型关键词或完整 ID（例如 kling 或 minimax；若用户明确锁定了模型则严格服从）",
  "seconds": 12,
  "size": "你为本剧本自主选择的比例（例如 16:9 或 9:16；若用户明确锁定了比例则严格服从）",
  "decision_reason": "一句话说明为什么选这个模型、时长和画幅",
  "ip_rewrite_note": "若做了版权 IP 原创艺术重构防 1026/1027 风控则一句话说明，否则留空字符串",
  "dialogue_zh": [
    "0.5-2.5s | 角色名（语气）: \"凝练原创台词\""
  ],
  "storyboard_zh": [
    "0-3s | 景别与前中后景布局 | 起点到终点镜头走向 | 关键物理动作与声音"
  ],
  "prompt": "最终提交给视频生成模型的完整高精度英文导演脚本（含 [Character/Creature Anchors]、Master intent、逐秒 Shot 1 (0-3s) 画面布局+运镜轨迹+物理动作+精确秒段中文原话台词与音效、Camera、Lighting、Audio；严禁空洞懒词、严禁版权 IP 直写或 1:1 撞脸描写与烈性爆炸）"
}}

## 导演质检底线
1. 若用户未指定时长/画幅/模型，必须按剧本需要自主选出最契合的一组（例如 3-5 镜头多切+奇幻动作/对白优先选 kling + 12-15s；天降纵深/单人特写优先选 9:16；横屏史诗/双人对峙优先选 16:9）。
2. 若用户未指定台词且剧情适合人物开口，主动创作 1-2 句极有张力的原创中文台词，并精确标注在对应秒段（每 3 秒最多 6-10 个汉字），同步写进 `dialogue_zh` 与英文 `prompt` 中。
3. 严格遵守双层防风控：绝不在 `prompt` 中直写版权 IP 角色名（防 1026），也不做 1:1 标志性特征翻译（如“紫色光头+彩宝手套”仍会触发 1027 输出风控！必须原创艺术重构角色外观，并将爆炸冲击替换为柔和的金色光尘/云雾涟漪）。
4. 若用户附带了首帧/参考图（图生视频），不要推翻原图主体外貌与构图，聚焦第 0 秒之后的动作、运镜与声景演变。
5. **严格控制 `prompt` 字数上限（极重要，超长会被网关 HTTP 400 拒收）**：
   - 选用 `kling`（`kling-video-v3`）时，`prompt` **硬上限 2500 字符**，请精准凝练控制在 **1200–2000 字符**之间；
   - 选用 `minimax`（`minimax-video-h3`）时，`prompt` **硬上限 2000 字符**，请精准凝练控制在 **900–1600 字符**之间；
   - 用高密度电影镜头语言写清每一秒，不要堆砌冗长重复的形容词。
"""


def build_director_user_message(
    *,
    idea: str,
    locked_model: str | None,
    locked_seconds: int | None,
    locked_size: str | None,
    preset_name: str | None,
    preset_content: str | None,
    image_count: int,
) -> str:
    lines = [f"用户创意需求：{idea}"]
    constraints: list[str] = []
    if locked_model:
        constraints.append(f"- 用户明确锁定模型：{locked_model}（必须使用）")
    else:
        constraints.append("- 模型：未锁定，请根据分镜数量、动作复杂度、对白与风控稳健度自主决定（kling 或 minimax）")
    if locked_seconds:
        constraints.append(f"- 用户明确锁定时长：{locked_seconds} 秒（必须精确匹配该总时长）")
    else:
        constraints.append("- 时长：未锁定，请根据剧情完整度在 5–15 秒间自主决定")
    if locked_size:
        constraints.append(f"- 用户明确锁定画幅：{locked_size}（必须使用）")
    else:
        constraints.append("- 画幅：未锁定，请根据空间构图自主决定（如 16:9 / 9:16 / 4:3）")
    if preset_name and preset_content:
        constraints.append(f"- 用户指定叠加风格预设「{preset_name}」：{preset_content}")

    if image_count == 1:
        constraints.append("- 参考素材：用户已提供 1 张首帧图（图生视频模式）。请忠实承接该图画面，重点编排从 0s 起的主体动作、镜头运动、环境演进与声音。")
    elif image_count > 1:
        constraints.append(f"- 参考素材：用户已提供 {image_count} 张主体/场景参考图（多图参考模式）。请把这些参考元素自然融合进分镜与动作。")
    else:
        constraints.append("- 参考素材：无图片（纯文生视频模式）。")

    lines.append("\n约束与上下文：")
    lines.extend(constraints)
    lines.append("\n请直接输出严格合法的 JSON 导演方案。")
    return "\n".join(lines)


def parse_director_json(raw_text: str) -> DirectorBlueprint:
    """Parse JSON blueprint from LLM output, tolerating <think> tags and code fences."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text or "").strip()
    candidates: list[str] = []

    for m in _CODE_FENCE_RE.finditer(cleaned):
        block = m.group(1).strip()
        if block:
            candidates.append(block)

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        candidates.append(cleaned[start : end + 1])

    parsed: dict[str, Any] | None = None
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict) and obj.get("prompt"):
                parsed = obj
                break
        except Exception:
            continue

    if parsed is None:
        raise ValueError(f"独立导演 LLM 未返回有效 JSON（原始回复前 240 字：{cleaned[:240]}）")

    prompt = str(parsed.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("独立导演 JSON 缺少 prompt 字段")

    raw_sb = parsed.get("storyboard_zh")
    storyboard = (
        [str(x).strip() for x in raw_sb if str(x).strip()]
        if isinstance(raw_sb, list)
        else ([str(raw_sb).strip()] if raw_sb else [])
    )

    raw_dl = parsed.get("dialogue_zh")
    dialogue = (
        [str(x).strip() for x in raw_dl if str(x).strip()]
        if isinstance(raw_dl, list)
        else ([str(raw_dl).strip()] if raw_dl else [])
    )

    return DirectorBlueprint(
        title=str(parsed.get("title") or "未命名短片").strip(),
        prompt=prompt,
        model=str(parsed.get("model") or "").strip() or None,
        seconds=coerce_seconds(parsed.get("seconds")),
        size=normalize_size(parsed.get("size")),
        decision_reason=str(parsed.get("decision_reason") or "").strip(),
        ip_rewrite_note=str(parsed.get("ip_rewrite_note") or "").strip(),
        storyboard_zh=storyboard,
        dialogue_zh=dialogue,
        raw_text=cleaned,
    )


def _extract_llm_response_text(resp: Any) -> str:
    if resp is None:
        return ""
    if isinstance(resp, str):
        return resp
    for attr in ("completion_text", "text", "content"):
        val = getattr(resp, attr, None)
        if isinstance(val, str) and val.strip():
            return val
    return str(resp)


async def run_isolated_director(
    context: Any,
    *,
    umo: str,
    idea: str,
    available_models: list[str],
    default_model: str,
    presets: dict[str, str],
    director_provider_id: str = "",
    locked_model: str | None = None,
    locked_seconds: int | None = None,
    locked_size: str | None = None,
    preset_name: str | None = None,
    preset_content: str | None = None,
    image_urls: list[str] | None = None,
) -> DirectorBlueprint:
    """Invoke a completely isolated zero-context LLM call to craft a full video blueprint."""
    system_prompt = build_director_system_prompt(
        available_models=available_models,
        default_model=default_model,
        presets=presets,
    )
    user_prompt = build_director_user_message(
        idea=idea,
        locked_model=locked_model,
        locked_seconds=locked_seconds,
        locked_size=locked_size,
        preset_name=preset_name,
        preset_content=preset_content,
        image_count=len(image_urls or []),
    )

    provider_id = (director_provider_id or "").strip()
    llm_generate = getattr(context, "llm_generate", None)

    async def _call_once(
        sys_prompt: str,
        usr_prompt: str,
        with_images: list[str] | None,
    ) -> str:
        # Path 1: AstrBot >= 4.5.7 SDK `context.llm_generate` with empty contexts=[]
        if callable(llm_generate):
            resolved_pid = provider_id
            if not resolved_pid:
                get_pid = getattr(context, "get_current_chat_provider_id", None)
                if callable(get_pid):
                    resolved_pid = await get_pid(umo)
                else:
                    get_prov = getattr(context, "get_using_provider", None)
                    prov = get_prov(umo=umo) if callable(get_prov) else None
                    if prov is not None and hasattr(prov, "meta"):
                        resolved_pid = prov.meta().id
            if resolved_pid:
                resp = await llm_generate(
                    chat_provider_id=resolved_pid,
                    prompt=usr_prompt,
                    image_urls=with_images or None,
                    system_prompt=sys_prompt,
                    contexts=[],
                )
                return _extract_llm_response_text(resp)

        # Path 2: Legacy fallback via provider.text_chat(..., contexts=[])
        prov = None
        if provider_id:
            pm = getattr(context, "provider_manager", None)
            get_by_id = getattr(pm, "get_provider_by_id", None)
            if callable(get_by_id):
                prov = await get_by_id(provider_id)
        if prov is None:
            get_prov_async = getattr(context, "get_using_provider_async", None)
            if callable(get_prov_async):
                prov = await get_prov_async(umo)
            else:
                get_prov = getattr(context, "get_using_provider", None)
                if callable(get_prov):
                    prov = get_prov(umo=umo)
        if prov is None:
            raise RuntimeError("未找到可用的聊天 LLM Provider，请在 AstrBot 中配置默认聊天模型或在插件中填写 director_provider_id。")

        resp = await prov.text_chat(
            prompt=usr_prompt,
            image_urls=with_images or None,
            contexts=[],
            system_prompt=sys_prompt,
        )
        return _extract_llm_response_text(resp)

    imgs = list(image_urls or [])
    try:
        raw_text = await _call_once(system_prompt, user_prompt, imgs if imgs else None)
    except Exception as exc:
        if imgs:
            logger.warning(
                "[magpie_video] 独立导演携带参考图调用失败（可能当前聊天模型不支持视觉），自动回退纯文本模式: %s",
                exc,
            )
            raw_text = await _call_once(system_prompt, user_prompt, None)
        else:
            raise

    bp = parse_director_json(raw_text)
    # Honor explicit user locks if provided on the command line
    if locked_model:
        bp.model = locked_model
    if locked_seconds:
        bp.seconds = locked_seconds
    if locked_size:
        bp.size = locked_size

    # Smart compression pass if the director wrote a prompt exceeding upstream model's hard limit
    target_model = bp.model or default_model
    hard_limit = max_prompt_chars_for_model(target_model)
    safe_target = hard_limit - 150
    if len(bp.prompt) > hard_limit:
        logger.info(
            "[magpie_video] 独立导演 prompt 长度 %d 超过模型上限 %d，自动启动精炼压缩",
            len(bp.prompt),
            hard_limit,
        )
        compress_sys = (
            "You are a precision video prompt editor. Condense the given AI video director prompt "
            f"to STRICTLY UNDER {safe_target} characters (including spaces and punctuation). "
            "Preserve EVERY shot timecode, character anchor, spatial layout, camera trajectory, "
            "original Mandarin dialogue in quotes, lighting, and soundscape. "
            "Remove only redundant adjectives and filler words. Output ONLY the final condensed prompt text, no markdown fences or explanation."
        )
        try:
            condensed = await _call_once(compress_sys, bp.prompt, None)
            condensed = _THINK_BLOCK_RE.sub("", condensed).strip()
            m_fence = _CODE_FENCE_RE.search(condensed)
            if m_fence:
                condensed = m_fence.group(1).strip()
            if condensed and len(condensed) <= hard_limit:
                bp.prompt = condensed
            elif condensed:
                bp.prompt = safe_trim_prompt(condensed, hard_limit)
            else:
                bp.prompt = safe_trim_prompt(bp.prompt, hard_limit)
        except Exception as exc:
            logger.warning("[magpie_video] 精炼压缩失败，使用安全句末裁剪: %s", exc)
            bp.prompt = safe_trim_prompt(bp.prompt, hard_limit)

    return bp


def format_director_card(
    bp: DirectorBlueprint,
    *,
    resolved_model: str,
    resolved_seconds: int,
    resolved_size: str,
    task_seq: int | None = None,
    submitted_now: bool | None = None,
    image_count: int = 0,
    dry_run: bool = False,
) -> str:
    """Format a clean, mobile-QQ-friendly Director's Card (non-Markdown safe)."""
    header = (
        f"🎬 【独立导演剧本预览】《{bp.title}》"
        if dry_run
        else f"🎬 【独立导演已开拍】《{bp.title}》 · 任务 #{task_seq}"
    )
    img_tag = (
        " · 首帧图生视频"
        if image_count == 1
        else (f" · {image_count}图参考" if image_count > 1 else "")
    )
    lines = [
        header,
        f"配置：{resolved_model.split('/')[-1]} · {resolved_seconds}s · {resolved_size}{img_tag}",
    ]
    if bp.decision_reason:
        lines.append(f"定参理由：{bp.decision_reason}")
    if bp.ip_rewrite_note:
        lines.append(f"原创风控重构：{bp.ip_rewrite_note}")

    if bp.storyboard_zh:
        lines.append("\n📋 逐秒分镜（布局 · 运镜 · 动作与音效）：")
        for idx, shot in enumerate(bp.storyboard_zh, 1):
            lines.append(f"{idx}. {shot}")

    if bp.dialogue_zh:
        lines.append("\n🎙️ 自主原创台词与时机：")
        for line in bp.dialogue_zh:
            lines.append(f"- {line}")

    if dry_run:
        lines.append("\n💡 仅生成了剧本预览。满意的话发送：/导演 <你的想法> 即可直接开拍。")
    else:
        state_word = "已提交云端渲染" if submitted_now else "已进入等待队列"
        lines.append(
            f"\n🚀 {state_word}，完成后自动主动发送 MP4（无超时限制）。"
            f"发 /视频任务 {task_seq} 可查看完整英文执行脚本。"
        )
    return "\n".join(lines)
