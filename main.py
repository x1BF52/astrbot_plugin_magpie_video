"""AstrBot plugin: Magpie / OpenAI-compatible /v1/videos video generation (v3.0.0).

Architecture highlights:
- Proper FunctionTool[AstrAgentContext] subclasses with Draft 2020-12 JSON Schema,
  tolerant parameter coercion, and structured JSON parameter feedback.
- Bundled AstrBot Skill (skills/magpie-video-generation/SKILL.md + screenplay/Kling/MiniMax
  references) PLUS a built-in `get_video_script_guide` tool so the LLM never fails with
  "SKILL.md not found" regardless of sandbox sync or filesystem permissions.
- Pure proactive background delivery (`context.send_message`) with adaptive no-timeout
  polling (waits until remote job reaches completed/failed, never emits spurious timeouts).
- Immediate remote submission when concurrency permits (fast parameter/auth feedback and
  real `video_id` returned directly in tool JSON), with seamless queuing under burst load.
- Bounded per-(session, sender) recent image cache, task persistence, model switcher,
  and style/camera presets.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import Image, Plain, Reply, Video
from astrbot.api.star import Context, Star, StarTools, register

from .context_image_cache import RecentContextImageCache
from .director import (
    format_director_card,
    max_prompt_chars_for_model,
    run_isolated_director,
    safe_trim_prompt,
)
from .llm_tools import (
    GenerateVideoTool,
    GetVideoScriptGuideTool,
    ManageVideoTasksTool,
    normalize_size,
    sync_tool_schemas,
)
from .task_manager import ACTIVE_STATUSES, VideoTaskManager, VideoTaskRecord
from .video_client import (
    MagpieVideoClient,
    VideoAPIError,
    VideoGenerationFailedError,
    VideoJob,
    b64_to_data_url,
    normalize_videos_base_url,
    parse_api_keys,
)

_SIZE_TOKEN_RE = re.compile(r"^(?:\d{1,2}[:：]\d{1,2}|\d{3,4}[xX×]\d{3,4}|横屏|竖屏|方形|480p|720p|1080p)$", re.IGNORECASE)
_SECONDS_TOKEN_RE = re.compile(r"^(\d{1,2})(?:s|S|秒)$")
_CMD_PREFIX_RE = re.compile(
    r"^[!/／]?(?:video_tasks|video_cancel|video_get|video_models|video_presets|video_script|video_ai|video|"
    r"director|导演|拍片|ai视频|剧本|分镜|"
    r"视频任务|视频取消|取视频|视频模型|视频预设|生成视频|视频)(?:\s+|$)",
    re.IGNORECASE,
)

_MODEL_ALIAS_KEYWORDS: dict[str, tuple[str, ...]] = {
    "可灵": ("kling",),
    "海螺": ("minimax", "h3"),
    "hailuo": ("minimax", "h3"),
    "h3": ("minimax", "h3"),
    "minimax": ("minimax",),
    "kling": ("kling",),
}


def parse_presets_config(raw: Any) -> dict[str, str]:
    """Parse presets from list['name:content'] or dict into ordered dict."""
    result: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            name, content = str(k).strip(), str(v).strip()
            if name and content:
                result[name] = content
        return result
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        items = raw.splitlines()
    else:
        items = []
    for item in items:
        s = str(item).strip()
        if not s:
            continue
        sep_idx = -1
        for sep in (":", "："):
            idx = s.find(sep)
            if idx > 0 and (sep_idx == -1 or idx < sep_idx):
                sep_idx = idx
        if sep_idx > 0:
            name = s[:sep_idx].strip()
            content = s[sep_idx + 1 :].strip()
            if name and content:
                result[name] = content
    return result


def serialize_presets_config(presets: dict[str, str]) -> list[str]:
    return [f"{k}: {v}" for k, v in presets.items()]


def parse_video_command_args(
    raw_text: str,
    known_presets: dict[str, str] | None = None,
) -> tuple[str, int | None, str | None, str | None, str | None, bool]:
    """Parse inline options from /视频 command text.

    Returns: (prompt, seconds, size, model, preset, use_recent_cache)
    """
    text = _CMD_PREFIX_RE.sub("", (raw_text or "").strip(), count=1).strip()
    if not text:
        return "", None, None, None, None, False

    preset_lookup = {k.lower(): k for k in (known_presets or {})}
    tokens = text.split()
    seconds: int | None = None
    size: str | None = None
    model: str | None = None
    preset: str | None = None
    use_recent = False
    prompt_parts: list[str] = []

    i = 0
    parsing_flags = True
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            parsing_flags = False
            i += 1
            continue

        if parsing_flags and tok in ("--recent", "--last-image", "--ref"):
            use_recent = True
            i += 1
            continue
        if parsing_flags and tok in ("--model", "-m") and i + 1 < len(tokens):
            model = tokens[i + 1]
            i += 2
            continue
        if parsing_flags and tok.startswith("--model="):
            model = tok.split("=", 1)[1]
            i += 1
            continue
        if parsing_flags and tok in ("--preset", "-p") and i + 1 < len(tokens):
            preset = tokens[i + 1]
            i += 2
            continue
        if parsing_flags and tok.startswith("--preset="):
            preset = tok.split("=", 1)[1]
            i += 1
            continue
        if parsing_flags and tok in ("--seconds", "-t") and i + 1 < len(tokens):
            try:
                seconds = int(tokens[i + 1])
                i += 2
                continue
            except ValueError:
                pass
        if parsing_flags and tok.startswith("--seconds="):
            try:
                seconds = int(tok.split("=", 1)[1])
                i += 1
                continue
            except ValueError:
                pass
        if parsing_flags and tok in ("--size", "-s") and i + 1 < len(tokens):
            size = normalize_size(tokens[i + 1])
            i += 2
            continue
        if parsing_flags and tok.startswith("--size="):
            size = normalize_size(tok.split("=", 1)[1])
            i += 1
            continue

        # Leading shorthand tokens before prompt text (e.g. "电影叙事 5s 9:16 prompt...")
        if parsing_flags and not prompt_parts:
            sec_m = _SECONDS_TOKEN_RE.match(tok)
            if sec_m and seconds is None:
                seconds = int(sec_m.group(1))
                i += 1
                continue
            if _SIZE_TOKEN_RE.match(tok) and size is None:
                size = normalize_size(tok)
                i += 1
                continue
            if preset is None and tok.lower() in preset_lookup:
                preset = preset_lookup[tok.lower()]
                i += 1
                continue

        prompt_parts.append(tok)
        i += 1

    return " ".join(prompt_parts).strip(), seconds, size, model, preset, use_recent


def extract_quoted_text(event: AstrMessageEvent, max_chars: int = 1000) -> str:
    """Extract plain text from a quoted Reply component when user omitted prompt."""
    msg_chain = getattr(getattr(event, "message_obj", None), "message", None) or []
    parts: list[str] = []
    for seg in msg_chain:
        if isinstance(seg, Reply):
            msg_str = str(getattr(seg, "message_str", "") or "").strip()
            if msg_str:
                parts.append(msg_str)
            elif getattr(seg, "chain", None):
                for sub in seg.chain or []:
                    if isinstance(sub, Plain) and getattr(sub, "text", None):
                        t = str(sub.text).strip()
                        if t:
                            parts.append(t)
    joined = " ".join(parts).strip()
    return joined[:max_chars] if joined else ""


def format_generation_failure_hint(seq: int, err_text: str) -> str:
    """Provide clear, actionable Chinese feedback for terminal generation failures."""
    low = err_text.lower()
    if "1027" in low or "output new_sensitive" in low or "output_sensitive" in low:
        return (
            f"❌ 视频任务 #{seq} 未通过上游成片输出安全审核（{err_text}）。\n"
            "说明：输入提示词已通过，但渲染出的成片画面或音频触发了输出风控（常见于：改名后外貌仍高度撞脸知名版权 IP、爆炸/激烈战斗画面过烈，或 MiniMax 输出审核偏严）。\n"
            "建议：把角色外观进一步原创重构、把爆炸改为柔和光尘/云雾奇观，或用 /导演 --model kling 改走 Kling v3 重试。"
        )
    if any(k in low for k in ("risk control", "safety", "sensitive", "policy", "nsfw", "1026", "违禁", "审核", "风控")):
        return (
            f"❌ 视频任务 #{seq} 未通过上游输入内容安全/风控审核（{err_text}）。\n"
            "常见原因：提示词包含版权 IP 角色名/明星名/敏感词，或参考图触发风控。\n"
            "建议改用原创外观描述、更换参考图，或发 /导演 <想法> 由独立导演自动原创重构并选用合适模型。"
        )
    return f"❌ 视频任务 #{seq} 生成失败：{err_text}"


@register(
    "astrbot_plugin_magpie_video",
    "x1BF52",
    "Magpie / OpenAI /v1/videos 独立导演与视频生成插件（零上下文 /导演 指令、自主编剧定参、纯主动无超时推送、QQ 官方 Bot）",
    "3.1.1",
    "https://github.com/x1BF52/astrbot_plugin_magpie_video",
)
class MagpieVideoPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.context = context
        self.config = config

        try:
            self.data_dir = Path(StarTools.get_data_dir())
        except Exception:
            self.data_dir = Path(__file__).parent / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.persisted_video_dir = self.data_dir / "generated_videos"

        ttl_min = max(1, int(self.config.get("context_image_ttl_minutes", 30)))
        self.context_image_cache = RecentContextImageCache(ttl_seconds=ttl_min * 60)

        self.task_manager = VideoTaskManager(
            persistence_file=self.data_dir / "video_tasks.json",
            history_limit=int(self.config.get("task_history_limit", 50)),
            max_concurrent=int(self.config.get("max_concurrent_tasks", 2)),
            max_queued=int(self.config.get("max_queued_tasks", 6)),
        )
        self._client = self._build_client()

        self._generate_tool: GenerateVideoTool | None = None
        self._registered_tool_names: list[str] = []
        self._register_llm_tools()

    # ------------------------------------------------------------------
    # Tool registration
    # ------------------------------------------------------------------

    def _register_llm_tools(self) -> None:
        if not bool(self.config.get("enable_llm_tool", True)):
            return
        add_tools = getattr(self.context, "add_llm_tools", None)
        if not callable(add_tools):
            logger.warning("[magpie_video] 当前 AstrBot Context 缺少 add_llm_tools，跳过工具注册。")
            return

        gen_tool = GenerateVideoTool(plugin=self)
        sync_tool_schemas(self, gen_tool)
        manage_tool = ManageVideoTasksTool(plugin=self)
        guide_tool = GetVideoScriptGuideTool(plugin=self)

        self._generate_tool = gen_tool
        tools = [gen_tool, manage_tool, guide_tool]
        add_tools(*tools)
        self._registered_tool_names = [t.name for t in tools]
        logger.info("[magpie_video] 已注册 LLM 工具: %s", ", ".join(self._registered_tool_names))

    def _refresh_tool_schemas(self) -> None:
        if self._generate_tool is not None:
            sync_tool_schemas(self, self._generate_tool)

    def _unregister_llm_tools(self) -> None:
        pm = getattr(self.context, "provider_manager", None)
        llm_tools = getattr(pm, "llm_tools", None)
        remove_func = getattr(llm_tools, "remove_func", None)
        if callable(remove_func):
            for name in self._registered_tool_names:
                try:
                    remove_func(name)
                except Exception:
                    pass
        self._registered_tool_names.clear()

    # ------------------------------------------------------------------
    # Client & config helpers
    # ------------------------------------------------------------------

    def _build_client(self) -> MagpieVideoClient:
        return MagpieVideoClient(
            api_base=str(self.config.get("api_base", "http://127.0.0.1:3426")),
            api_key=self.config.get("api_key", ""),
            verify_ssl=bool(self.config.get("verify_ssl", True)),
            proxy=str(self.config.get("proxy", "")),
        )

    def _get_client(self) -> MagpieVideoClient:
        desired_base = str(self.config.get("api_base", "http://127.0.0.1:3426"))
        desired_ssl = bool(self.config.get("verify_ssl", True))
        desired_proxy = str(self.config.get("proxy", "")).strip() or None

        if (
            self._client.videos_url != normalize_videos_base_url(desired_base)
            or self._client.api_keys != parse_api_keys(self.config.get("api_key", ""))
            or self._client.verify_ssl != desired_ssl
            or self._client.proxy != desired_proxy
        ):
            self._client = self._build_client()
        return self._client

    def _save_config(self) -> None:
        if hasattr(self.config, "save_config"):
            try:
                self.config.save_config()
            except Exception as exc:
                logger.warning("[magpie_video] 保存插件配置失败: %s", exc)

    def _available_models(self) -> list[str]:
        raw = self.config.get("available_models", [])
        if isinstance(raw, list):
            models = [str(m).strip() for m in raw if str(m).strip()]
        elif isinstance(raw, str):
            models = [m.strip() for m in raw.splitlines() if m.strip()]
        else:
            models = []
        default_m = str(self.config.get("default_model", "mpccb/workbuddy/kling-video-v3")).strip()
        if default_m and default_m not in models:
            models.insert(0, default_m)
        return models

    def _resolve_model(self, requested: str | None) -> str:
        default_m = str(self.config.get("default_model", "mpccb/workbuddy/kling-video-v3")).strip()
        if not requested or not requested.strip():
            return default_m
        req = requested.strip()
        req_low = req.lower()
        models = self._available_models()

        # Numeric index selection ("1", "2", ...)
        if req.isdigit():
            idx = int(req) - 1
            if 0 <= idx < len(models):
                return models[idx]

        # Exact match
        for m in models:
            if m.lower() == req_low:
                return m

        # Substring match
        for m in models:
            if req_low in m.lower():
                return m

        # Chinese / friendly alias match
        for alias, needles in _MODEL_ALIAS_KEYWORDS.items():
            if alias in req_low:
                for m in models:
                    m_low = m.lower()
                    if any(n in m_low for n in needles):
                        return m

        return req

    def _resolve_seconds(self, seconds: int | None, model: str) -> int:
        if seconds is None or seconds <= 0:
            seconds = int(self.config.get("default_seconds", 5))
        val = int(seconds)
        m_low = (model or "").lower()
        if "minimax" in m_low:
            min_s = 4
        elif "kling" in m_low:
            min_s = 3
        else:
            min_s = 1
        return max(min_s, min(15, val))

    def _resolve_size(self, size: str | None) -> str:
        val = normalize_size(size)
        if not val:
            val = normalize_size(self.config.get("default_size", "16:9"))
        return val or "16:9"

    def _get_presets(self) -> dict[str, str]:
        return parse_presets_config(self.config.get("presets", []))

    def _apply_preset(self, prompt: str, preset_name: str | None) -> tuple[str, str]:
        if not preset_name or not preset_name.strip():
            return prompt, ""
        presets = self._get_presets()
        target = preset_name.strip().lower()
        for name, content in presets.items():
            if name.lower() == target:
                merged = f"{prompt}. {content}" if prompt else content
                return merged, name
        return prompt, ""

    @staticmethod
    def _session_key(event: AstrMessageEvent) -> str:
        return str(getattr(event, "unified_msg_origin", "") or getattr(event, "session_id", "default"))

    @staticmethod
    def _sender_id(event: AstrMessageEvent) -> str:
        getter = getattr(event, "get_sender_id", None)
        if callable(getter):
            try:
                return str(getter() or "")
            except Exception:
                pass
        return str(getattr(getattr(event, "message_obj", None), "sender", "") or "")

    def _image_cache_key(self, event: AstrMessageEvent) -> str:
        return f"{self._session_key(event)}::{self._sender_id(event)}"

    # ------------------------------------------------------------------
    # Image extraction & context caching
    # ------------------------------------------------------------------

    @staticmethod
    async def _images_to_data_urls(components: list[Image], limit: int = 4) -> list[str]:
        data_urls: list[str] = []
        for img in components[:limit]:
            try:
                b64 = await img.convert_to_base64()
                if b64:
                    data_urls.append(b64_to_data_url(b64))
                    continue
            except Exception as exc:
                logger.warning("[magpie_video] 图片转 base64 失败，尝试回退 URL: %s", exc)
            fallback_url = (getattr(img, "url", None) or getattr(img, "file", None) or "").strip()
            if fallback_url.startswith(("http://", "https://", "data:")):
                data_urls.append(fallback_url)
        return data_urls

    async def _extract_direct_images(self, event: AstrMessageEvent) -> list[str]:
        msg_chain = getattr(getattr(event, "message_obj", None), "message", None) or []
        direct = [seg for seg in msg_chain if isinstance(seg, Image)]
        if not direct:
            return []
        return await self._images_to_data_urls(direct)

    async def _collect_images(
        self,
        event: AstrMessageEvent,
        *,
        use_images: bool = True,
        use_context_images: bool = False,
        extra_reference_images: list[str] | None = None,
    ) -> list[str]:
        """Collect images with priority: direct > quoted reply > recent cache > explicit URLs."""
        collected: list[str] = []

        if use_images:
            msg_chain = getattr(getattr(event, "message_obj", None), "message", None) or []
            direct_imgs: list[Image] = []
            quoted_imgs: list[Image] = []
            for seg in msg_chain:
                if isinstance(seg, Image):
                    direct_imgs.append(seg)
                elif isinstance(seg, Reply) and getattr(seg, "chain", None):
                    for sub in seg.chain or []:
                        if isinstance(sub, Image):
                            quoted_imgs.append(sub)
            chosen = direct_imgs + quoted_imgs
            if chosen:
                collected.extend(await self._images_to_data_urls(chosen))

        if not collected and use_context_images:
            collected.extend(self.context_image_cache.get(self._image_cache_key(event)))

        for ref in extra_reference_images or []:
            s = ref.strip()
            if s.startswith(("http://", "https://", "data:")):
                collected.append(s)

        # Deduplicate while preserving order, max 4 images
        deduped: list[str] = []
        seen: set[str] = set()
        for item in collected:
            if item not in seen:
                seen.add(item)
                deduped.append(item)
            if len(deduped) >= 4:
                break
        return deduped

    @filter.on_llm_request(priority=230000)
    async def cache_recent_user_images(self, event: AstrMessageEvent, req: Any) -> None:
        """Cache images directly attached to current user message for later I2V reference."""
        try:
            direct_urls = await self._extract_direct_images(event)
            if not direct_urls:
                req_imgs = getattr(req, "image_urls", None) or []
                direct_urls = [
                    b64_to_data_url(str(u))
                    for u in req_imgs[:4]
                    if isinstance(u, str) and u.strip()
                ]
            if direct_urls:
                self.context_image_cache.put(self._image_cache_key(event), direct_urls)
                logger.debug(
                    "[magpie_video] 已缓存用户近期图片 (%d 张) key=%s",
                    len(direct_urls),
                    self._image_cache_key(event),
                )
        except Exception as exc:
            logger.debug("[magpie_video] 缓存近期图片时忽略异常: %s", exc)

    @filter.on_llm_request(priority=-20)
    async def inject_video_skill_context(self, event: AstrMessageEvent, req: Any) -> None:
        """Ephemerally inject director guidance, guide-tool hint, presets, and recent task status."""
        if not bool(self.config.get("enable_llm_tool", True)):
            return
        if not bool(self.config.get("inject_llm_skill_prompt", True)):
            return
        try:
            models = self._available_models()
            default_m = self._resolve_model(None)
            presets = self._get_presets()
            session_key = self._session_key(event)
            recent_tasks_line = self.task_manager.format_ephemeral_llm_context(session_key)
            cached_imgs = self.context_image_cache.get(self._image_cache_key(event))

            lines = [
                "\n[Magpie 视频导演与生成能力]",
                "- 可用工具: generate_video（提交视频生成）、manage_video_tasks（查询/取消/补发）、get_video_script_guide（读取内置编剧分镜与 Kling v3 / MiniMax H3 语法手册）。",
                "- 重要: 若文件系统无法读取 SKILL.md，请直接调用 get_video_script_guide 工具获取完整手册，不要回复用户找不到 SKILL.md。",
                f"- 当前默认模型: {default_m}；可选模型: {', '.join(models)}",
                f"- 默认参数: {self._resolve_seconds(None, default_m)}s · {self._resolve_size(None)}；发送模式: 纯主动后台推送（无超时中断）。",
            ]
            if presets:
                lines.append(f"- 可用风格预设: {', '.join(presets.keys())}")
            if cached_imgs:
                lines.append(
                    f"- 本用户近期缓存图片: {len(cached_imgs)} 张（用户提到“刚才那张图/上面那张”时传 use_context_images=true）。"
                )
            if recent_tasks_line:
                lines.append(f"- {recent_tasks_line}")
            lines.append(
                "- 自主导演法则: (1) 用户未指定时长/画幅/模型时，按剧本自主决策：单镜5-6s/二段8-10s/多镜短片12-15s；大场景16:9/天降纵深或单人近景9:16；多镜头快切或奇幻动作优先选 model='kling'，单镜细腻声景选 model='minimax'；"
                "(2) 写 prompt 必须精确到逐秒时间轴（0-3s/3-6s...）、前中后景画面布局、起点到终点镜头轨迹与音效；用户未给台词时可主动创作1-2句凝练原创台词并标明说话秒段与语气（每3秒<=8字）；"
                "(3) 双层防风控：既不直写版权IP/明星名（防1026），也不做1:1撞脸外貌翻译与烈性爆炸描写（防1027输出审核），改为原创神化/艺术化造型与光尘奇观；"
                "(4) generate_video 返回 ok=true 后简明回报编号、生效参数与逐秒分镜/台词摘要，严禁重复调用。"
            )
            block = "\n".join(lines)

            sys_prompt = getattr(req, "system_prompt", None)
            if isinstance(sys_prompt, str):
                if "[Magpie 视频导演与生成能力]" not in sys_prompt:
                    req.system_prompt = f"{sys_prompt}\n{block}" if sys_prompt else block
        except Exception as exc:
            logger.debug("[magpie_video] 注入视频上下文时忽略异常: %s", exc)

    # ------------------------------------------------------------------
    # Pure proactive delivery & local MP4 persistence
    # ------------------------------------------------------------------

    def _prune_persisted_videos(self) -> None:
        limit = max(1, int(self.config.get("persist_video_limit", 20)))
        if not self.persisted_video_dir.is_dir():
            return
        files = sorted(
            (p for p in self.persisted_video_dir.glob("*.mp4") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
        )
        while len(files) > limit:
            oldest = files.pop(0)
            try:
                oldest.unlink()
            except OSError:
                pass

    async def _deliver_chain(
        self,
        umo: str,
        chain: MessageChain,
        *,
        fallback_event: AstrMessageEvent | None = None,
    ) -> None:
        """Deliver MessageChain via pure proactive `context.send_message` (default) or reply-first."""
        mode = str(self.config.get("delivery_mode", "proactive")).strip().lower()
        ctx_send = getattr(self.context, "send_message", None)

        if mode != "reply_first" and umo and callable(ctx_send):
            try:
                ok = await ctx_send(umo, chain)
                if ok is not False:
                    return
                logger.warning("[magpie_video] context.send_message 返回 False (umo=%s)，回退 event.send", umo)
            except Exception as exc:
                if fallback_event is None:
                    raise
                logger.warning("[magpie_video] 主动推送失败 (%s)，尝试回退 event.send", exc)

        if fallback_event is not None:
            try:
                await fallback_event.send(chain)
                return
            except Exception as send_err:
                if mode == "reply_first" and umo and callable(ctx_send):
                    logger.warning("[magpie_video] event.send 失败 (%s)，回退主动推送 context.send_message", send_err)
                    await ctx_send(umo, chain)
                    return
                raise

        if umo and callable(ctx_send):
            await ctx_send(umo, chain)
            return

        raise RuntimeError("无可用的消息发送通道（缺少 unified_msg_origin 与 event）")

    async def _safe_send_text(
        self,
        umo: str,
        text: str,
        *,
        fallback_event: AstrMessageEvent | None = None,
    ) -> None:
        try:
            chain = MessageChain([Plain(text)])
            if hasattr(chain, "use_markdown_"):
                chain.use_markdown_ = False
            await self._deliver_chain(umo, chain, fallback_event=fallback_event)
        except Exception as exc:
            logger.error("[magpie_video] 发送文本提示失败: %s", exc)

    async def _download_and_deliver_video(
        self,
        rec: VideoTaskRecord,
        *,
        api_key: str = "",
        fallback_event: AstrMessageEvent | None = None,
    ) -> None:
        """Download completed MP4 (or reuse local cache) and deliver proactively."""
        umo = rec.umo or (self._session_key(fallback_event) if fallback_event else rec.session_key)
        if rec.has_local_file():
            await self._deliver_chain(
                umo,
                MessageChain([Video.fromFileSystem(rec.local_path)]),
                fallback_event=fallback_event,
            )
            return

        client = self._get_client()
        persist = bool(self.config.get("persist_videos", False))
        dest_path: Path | None = None
        if persist:
            self.persisted_video_dir.mkdir(parents=True, exist_ok=True)
            dest_path = self.persisted_video_dir / f"video_{rec.seq}_{rec.task_id}.mp4"

        file_path = await client.download_video(
            rec.video_id,
            api_key=api_key,
            dest_path=dest_path,
        )
        try:
            if persist:
                self.task_manager.update(rec, local_path=file_path)
                self._prune_persisted_videos()
            await self._deliver_chain(
                umo,
                MessageChain([Video.fromFileSystem(file_path)]),
                fallback_event=fallback_event,
            )
        finally:
            if not persist and file_path and os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except OSError:
                    pass

    # ------------------------------------------------------------------
    # Background polling & submission orchestration
    # ------------------------------------------------------------------

    async def _poll_until_done_and_deliver(
        self,
        rec: VideoTaskRecord,
        *,
        api_key: str = "",
        initial_delay: float | None = None,
        fallback_event: AstrMessageEvent | None = None,
    ) -> None:
        client = self._get_client()
        init_wait = (
            float(initial_delay)
            if initial_delay is not None
            else float(self.config.get("initial_poll_delay", 20))
        )
        poll_interval = float(self.config.get("poll_interval", 12))
        backoff = float(self.config.get("rate_limit_backoff", 15))
        umo = rec.umo or rec.session_key

        def _on_progress(cur: VideoJob) -> None:
            if cur.progress != rec.progress:
                self.task_manager.update(rec, progress=cur.progress)

        try:
            await client.wait_until_ready(
                rec.video_id,
                api_key=api_key,
                initial_delay=init_wait,
                poll_interval=poll_interval,
                rate_limit_backoff=backoff,
                on_progress=_on_progress,
            )
            if rec.status == "cancelled":
                return

            await self._download_and_deliver_video(
                rec,
                api_key=api_key,
                fallback_event=fallback_event,
            )
            self.task_manager.update(rec, status="completed", progress=100, error="")
            logger.info("[magpie_video] 任务 #%d 主动推送成功 (%s)", rec.seq, rec.video_id)
        except asyncio.CancelledError:
            if rec.status in ACTIVE_STATUSES:
                self.task_manager.update(rec, status="cancelled", error="任务已取消")
            logger.info("[magpie_video] 任务 #%d 已取消", rec.seq)
            raise
        except VideoGenerationFailedError as exc:
            self.task_manager.update(rec, status="failed", error=str(exc))
            await self._safe_send_text(
                umo,
                format_generation_failure_hint(rec.seq, str(exc)),
                fallback_event=fallback_event,
            )
        except VideoAPIError as exc:
            self.task_manager.update(rec, status="failed", error=str(exc))
            retry_tip = f"\n（若云端已完成，可尝试 /取视频 {rec.seq}）" if rec.video_id else ""
            await self._safe_send_text(
                umo,
                f"❌ 视频任务 #{rec.seq} 失败：{exc}{retry_tip}",
                fallback_event=fallback_event,
            )
        except Exception as exc:
            logger.exception("[magpie_video] 任务 #%d 发生异常: %s", rec.seq, exc)
            self.task_manager.update(rec, status="failed", error=str(exc))
            retry_tip = f"\n可尝试重新拉取：/取视频 {rec.seq}" if rec.video_id else ""
            await self._safe_send_text(
                umo,
                f"❌ 视频任务 #{rec.seq} 发送异常：{exc}{retry_tip}",
                fallback_event=fallback_event,
            )

    async def _poll_with_held_permit(
        self,
        rec: VideoTaskRecord,
        *,
        api_key: str,
        fallback_event: AstrMessageEvent | None,
    ) -> None:
        try:
            await self._poll_until_done_and_deliver(
                rec,
                api_key=api_key,
                fallback_event=fallback_event,
            )
        finally:
            self.task_manager.semaphore.release()

    async def _run_queued_task(
        self,
        rec: VideoTaskRecord,
        images: list[str],
        *,
        fallback_event: AstrMessageEvent | None,
    ) -> None:
        client = self._get_client()
        umo = rec.umo or rec.session_key
        try:
            async with self.task_manager.semaphore:
                if rec.status == "cancelled":
                    return
                self.task_manager.update(rec, status="running", progress=0)

                input_reference = images[0] if len(images) == 1 else None
                reference_images = images if len(images) > 1 else None
                job, used_key = await client.create_video(
                    prompt=rec.prompt,
                    model=rec.model,
                    seconds=rec.seconds,
                    size=rec.size,
                    input_reference=input_reference,
                    reference_images=reference_images,
                )
                self.task_manager.update(
                    rec,
                    video_id=job.video_id,
                    model=job.model or rec.model,
                    progress=job.progress,
                )
                await self._poll_until_done_and_deliver(
                    rec,
                    api_key=used_key,
                    fallback_event=fallback_event,
                )
        except asyncio.CancelledError:
            if rec.status in ACTIVE_STATUSES:
                self.task_manager.update(rec, status="cancelled", error="任务已取消")
            raise
        except Exception as exc:
            logger.error("[magpie_video] 队列任务 #%d 提交失败: %s", rec.seq, exc)
            self.task_manager.update(rec, status="failed", error=str(exc))
            await self._safe_send_text(
                umo,
                f"❌ 队列视频任务 #{rec.seq} 提交失败：{exc}",
                fallback_event=fallback_event,
            )

    async def submit_video_job(
        self,
        event: AstrMessageEvent,
        *,
        prompt: str,
        seconds: int | None = None,
        size: str | None = None,
        model: str | None = None,
        preset: str | None = None,
        use_images: bool = True,
        use_context_images: bool = False,
        extra_reference_images: list[str] | None = None,
        precollected_images: list[str] | None = None,
    ) -> tuple[VideoTaskRecord, bool]:
        """Validate, resolve parameters, and submit immediately if a slot is free (else queue).

        Returns: (VideoTaskRecord, submitted_to_remote_now)
        """
        self.task_manager.reconfigure(
            max_concurrent=int(self.config.get("max_concurrent_tasks", 2)),
            max_queued=int(self.config.get("max_queued_tasks", 6)),
            history_limit=int(self.config.get("task_history_limit", 50)),
        )
        ok, reason = self.task_manager.can_enqueue()
        if not ok:
            raise VideoAPIError(reason)

        clean_prompt = (prompt or "").strip()
        final_prompt, used_preset = self._apply_preset(clean_prompt, preset)
        if not final_prompt:
            raise VideoAPIError("请提供视频画面与动作描述（prompt）。")

        resolved_model = self._resolve_model(model)
        resolved_seconds = self._resolve_seconds(seconds, resolved_model)
        resolved_size = self._resolve_size(size)

        # Enforce upstream model character limit deterministically so HTTP 400 never happens
        prompt_limit = max_prompt_chars_for_model(resolved_model)
        if len(final_prompt) > prompt_limit:
            logger.warning(
                "[magpie_video] prompt 长度 %d 超过 %s 上限 %d，自动安全裁剪",
                len(final_prompt),
                resolved_model,
                prompt_limit,
            )
            final_prompt = safe_trim_prompt(final_prompt, prompt_limit)

        if precollected_images is not None:
            images = list(precollected_images)[:4]
        else:
            images = await self._collect_images(
                event,
                use_images=use_images,
                use_context_images=use_context_images,
                extra_reference_images=extra_reference_images,
            )

        umo = str(getattr(event, "unified_msg_origin", "") or "")
        session_key = self._session_key(event)
        sender_id = self._sender_id(event)

        # Fast path: if a concurrency slot is free right now, submit immediately so errors
        # fail fast and the real video_id is returned directly to the LLM/user.
        if not self.task_manager.semaphore.locked():
            await self.task_manager.semaphore.acquire()
            try:
                client = self._get_client()
                input_reference = images[0] if len(images) == 1 else None
                reference_images = images if len(images) > 1 else None
                job, used_key = await client.create_video(
                    prompt=final_prompt,
                    model=resolved_model,
                    seconds=resolved_seconds,
                    size=resolved_size,
                    input_reference=input_reference,
                    reference_images=reference_images,
                )
            except Exception:
                self.task_manager.semaphore.release()
                raise

            rec = self.task_manager.create_record(
                session_key=session_key,
                umo=umo,
                sender_id=sender_id,
                prompt=final_prompt,
                model=job.model or resolved_model,
                seconds=resolved_seconds,
                size=resolved_size,
                preset=used_preset,
                image_count=len(images),
                status="running",
                video_id=job.video_id,
            )
            task = asyncio.create_task(
                self._poll_with_held_permit(rec, api_key=used_key, fallback_event=event)
            )
            self.task_manager.attach_runtime_task(rec.task_id, task)
            return rec, True

        # Queued path: concurrency slots are full; enqueue and submit when a slot opens.
        rec = self.task_manager.create_record(
            session_key=session_key,
            umo=umo,
            sender_id=sender_id,
            prompt=final_prompt,
            model=resolved_model,
            seconds=resolved_seconds,
            size=resolved_size,
            preset=used_preset,
            image_count=len(images),
            status="queued",
        )
        task = asyncio.create_task(self._run_queued_task(rec, images, fallback_event=event))
        self.task_manager.attach_runtime_task(rec.task_id, task)
        return rec, False

    async def fetch_and_deliver_record(
        self,
        event: AstrMessageEvent,
        rec: VideoTaskRecord,
    ) -> tuple[bool, str]:
        """Re-send cached MP4, download completed video, or resume background polling."""
        umo = str(getattr(event, "unified_msg_origin", "") or rec.umo or rec.session_key)
        if not rec.umo and umo:
            self.task_manager.update(rec, umo=umo)

        if rec.has_local_file():
            try:
                await self._download_and_deliver_video(rec, fallback_event=event)
                return True, f"已从本地缓存重新主动发送任务 #{rec.seq} 的视频。"
            except Exception as exc:
                return False, f"重新发送本地视频失败：{exc}"

        if not rec.video_id:
            if rec.status in ACTIVE_STATUSES:
                return True, f"任务 #{rec.seq} 正在排队等待提交，完成后会自动主动发送。"
            return False, f"任务 #{rec.seq} 尚未生成远端 video_id（当前状态：{rec.status_label()}）。"

        client = self._get_client()
        try:
            job = await client.get_video(rec.video_id)
        except Exception as exc:
            return False, f"查询远端视频状态失败：{exc}"

        if job.status in ("completed", "succeeded", "done"):
            try:
                await self._download_and_deliver_video(rec, fallback_event=event)
                self.task_manager.update(rec, status="completed", progress=100, error="")
                return True, f"已拉取并主动发送视频任务 #{rec.seq}。"
            except Exception as exc:
                return False, f"下载或发送视频任务 #{rec.seq} 失败：{exc}"

        if job.status in ("failed", "cancelled", "canceled", "error"):
            err_detail = ""
            if isinstance(job.raw, dict) and job.raw.get("error"):
                raw_err = job.raw["error"]
                err_detail = str(raw_err.get("message") if isinstance(raw_err, dict) else raw_err)
            msg = format_generation_failure_hint(rec.seq, err_detail or f"status={job.status}")
            self.task_manager.update(rec, status="failed", error=err_detail or f"status={job.status}")
            return False, msg

        self.task_manager.update(rec, status="running", progress=job.progress, error="")
        if rec.task_id not in self.task_manager._runtime_tasks:
            task = asyncio.create_task(
                self._poll_until_done_and_deliver(
                    rec,
                    initial_delay=8.0,
                    fallback_event=event,
                )
            )
            self.task_manager.attach_runtime_task(rec.task_id, task)
        return True, f"任务 #{rec.seq} 仍在云端渲染中（进度 {job.progress}%），后台正在持续等待，完成后自动主动发送。"

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    @staticmethod
    def _plain_no_md(event: AstrMessageEvent, text: str) -> Any:
        res = event.plain_result(text)
        if hasattr(res, "use_markdown_"):
            res.use_markdown_ = False
        return res

    async def _execute_director_command(self, event: AstrMessageEvent, *, dry_run: bool) -> str:
        """Shared logic for isolated zero-context /导演 and /剧本 commands."""
        presets = self._get_presets()
        idea, locked_seconds, locked_size, locked_model, preset, use_recent = parse_video_command_args(
            event.message_str, known_presets=presets
        )
        if not idea:
            idea = extract_quoted_text(event)
        if not idea:
            cmd_label = "/剧本" if dry_run else "/导演"
            return (
                f"用法：{cmd_label} [可选锁定: 预设名 / 12s / 9:16 / --model kling / --recent] <你的创意想法>\n"
                f"示例：{cmd_label} 远古巨神在黄昏山巅打响指，天空裂开掉下黄金巨蟒\n"
                "说明：开启独立零上下文导演会话（不受群聊历史与人设干扰），自主决定最合适的模型、时长、画幅、逐秒画面布局、镜头走向与原创台词。"
            )

        images = await self._collect_images(
            event,
            use_images=True,
            use_context_images=use_recent,
        )
        umo = str(getattr(event, "unified_msg_origin", "") or self._session_key(event))
        preset_content = presets.get(preset, "") if preset else None

        bp = await run_isolated_director(
            self.context,
            umo=umo,
            idea=idea,
            available_models=self._available_models(),
            default_model=self._resolve_model(None),
            presets=presets,
            director_provider_id=str(self.config.get("director_provider_id", "")),
            locked_model=locked_model,
            locked_seconds=locked_seconds,
            locked_size=locked_size,
            preset_name=preset,
            preset_content=preset_content,
            image_urls=images,
        )

        resolved_model = self._resolve_model(bp.model)
        resolved_seconds = self._resolve_seconds(bp.seconds, resolved_model)
        resolved_size = self._resolve_size(bp.size)

        if dry_run:
            return format_director_card(
                bp,
                resolved_model=resolved_model,
                resolved_seconds=resolved_seconds,
                resolved_size=resolved_size,
                image_count=len(images),
                dry_run=True,
            )

        rec, submitted_now = await self.submit_video_job(
            event,
            prompt=bp.prompt,
            seconds=resolved_seconds,
            size=resolved_size,
            model=resolved_model,
            preset=None,  # Director LLM already incorporated preset guidance into prompt
            precollected_images=images,
        )
        return format_director_card(
            bp,
            resolved_model=rec.model,
            resolved_seconds=rec.seconds,
            resolved_size=rec.size,
            task_seq=rec.seq,
            submitted_now=submitted_now,
            image_count=rec.image_count,
            dry_run=False,
        )

    @filter.command("director", alias={"导演", "拍片", "ai视频", "video_ai"})
    async def cmd_director(self, event: AstrMessageEvent):
        """独立零上下文 AI 导演：自主编剧、定参、分镜并直接开拍"""
        try:
            text = await self._execute_director_command(event, dry_run=False)
        except Exception as exc:
            logger.error("[magpie_video] /导演 指令失败: %s", exc, exc_info=True)
            text = f"❌ 独立导演执行失败：{exc}"
        yield self._plain_no_md(event, text)

    @filter.command("video_script", alias={"剧本", "分镜"})
    async def cmd_video_script(self, event: AstrMessageEvent):
        """独立零上下文 AI 编剧：仅输出完整剧本、分镜与定参方案（不提交生成）"""
        try:
            text = await self._execute_director_command(event, dry_run=True)
        except Exception as exc:
            logger.error("[magpie_video] /剧本 指令失败: %s", exc, exc_info=True)
            text = f"❌ 独立编剧执行失败：{exc}"
        yield self._plain_no_md(event, text)

    @filter.command("video", alias={"视频", "生成视频"})
    async def cmd_video(self, event: AstrMessageEvent):
        """文生/图生视频：/视频 [预设名] [5s] [9:16] [--model 关键词] [--recent] <描述>"""
        presets = self._get_presets()
        prompt, seconds, size, model, preset, use_recent = parse_video_command_args(
            event.message_str, known_presets=presets
        )
        if not prompt:
            prompt = extract_quoted_text(event)
        if not prompt and not preset:
            yield event.plain_result(
                "用法：/视频 [预设名] [时长如 5s] [比例如 9:16/竖屏/横屏] [--model 关键词] [--recent] <画面与动作描述>\n"
                "示例：/视频 电影叙事 6s 9:16 一只橘猫在阳光下的木桌上缓慢伸懒腰\n"
                "提示：附带图片/引用带图自动图生视频，加 --recent 可用你刚发过的图片；\n"
                "相关指令：/视频任务、/视频取消、/取视频、/视频模型、/视频预设"
            )
            return

        try:
            rec, submitted_now = await self.submit_video_job(
                event,
                prompt=prompt,
                seconds=seconds,
                size=size,
                model=model,
                preset=preset,
                use_images=True,
                use_context_images=use_recent,
            )
        except Exception as exc:
            logger.error("[magpie_video] 指令提交任务失败: %s", exc)
            yield event.plain_result(f"❌ 视频任务提交失败：{exc}")
            return

        tags = [rec.model.split("/")[-1], f"{rec.seconds}s", rec.size]
        if rec.preset:
            tags.append(f"预设:{rec.preset}")
        if rec.image_count == 1:
            tags.append("首帧图生视频")
        elif rec.image_count > 1:
            tags.append(f"{rec.image_count}图参考")
        state_word = "已提交云端渲染" if submitted_now else "已加入等待队列"
        yield event.plain_result(
            f"🎬 任务 #{rec.seq} {state_word}（{' · '.join(tags)}）\n"
            f"生成完成后将自动主动发送，可用 /视频任务 {rec.seq} 查看进度或 /视频取消 {rec.seq} 取消。"
        )

    @filter.command("video_tasks", alias={"视频任务"})
    async def cmd_video_tasks(self, event: AstrMessageEvent):
        """查看当前会话任务列表，或 /视频任务 <编号> 看详情"""
        arg = _CMD_PREFIX_RE.sub("", (event.message_str or "").strip(), count=1).strip()
        session_key = self._session_key(event)
        if not arg:
            yield event.plain_result(self.task_manager.format_task_list(session_key))
            return
        rec = self.task_manager.resolve_task(session_key, arg)
        if not rec:
            yield event.plain_result(f"未找到视频任务：{arg}")
            return
        yield event.plain_result(self.task_manager.format_task_detail(rec))

    @filter.command("video_cancel", alias={"视频取消"})
    async def cmd_video_cancel(self, event: AstrMessageEvent):
        """取消排队或渲染中的视频任务：/视频取消 [编号]"""
        arg = _CMD_PREFIX_RE.sub("", (event.message_str or "").strip(), count=1).strip()
        session_key = self._session_key(event)
        rec = self.task_manager.resolve_task(session_key, arg)
        if not rec:
            yield event.plain_result("当前没有可取消的视频任务。")
            return
        _, msg = self.task_manager.cancel_task(rec)
        yield event.plain_result(msg)

    @filter.command("video_get", alias={"取视频"})
    async def cmd_video_get(self, event: AstrMessageEvent):
        """按短编号或 video_id 拉取/重发视频：/取视频 [编号或video_id]"""
        arg = _CMD_PREFIX_RE.sub("", (event.message_str or "").strip(), count=1).strip()
        session_key = self._session_key(event)
        rec = self.task_manager.resolve_task(session_key, arg)

        if rec:
            ok, msg = await self.fetch_and_deliver_record(event, rec)
            if not ok or "仍在云端" in msg or "排队" in msg:
                yield event.plain_result(msg)
            return

        if arg.startswith("video_"):
            temp_rec = VideoTaskRecord(
                seq=0,
                task_id="manual",
                session_key=session_key,
                umo=str(getattr(event, "unified_msg_origin", "") or session_key),
                sender_id=self._sender_id(event),
                prompt="manual fetch",
                model="unknown",
                seconds=0,
                size="",
                video_id=arg,
                status="running",
            )
            ok, msg = await self.fetch_and_deliver_record(event, temp_rec)
            if not ok or "仍在云端" in msg:
                yield event.plain_result(msg)
            return

        yield event.plain_result("用法：/取视频 [编号或video_id]（留空默认取最近一条任务）")

    @filter.command("video_models", alias={"视频模型"})
    async def cmd_video_models(self, event: AstrMessageEvent):
        """查看可用视频模型，或 /视频模型 <序号或关键词> 一键切换默认模型"""
        arg = _CMD_PREFIX_RE.sub("", (event.message_str or "").strip(), count=1).strip()
        models = self._available_models()

        if arg:
            target = self._resolve_model(arg)
            self.config["default_model"] = target
            if target not in models:
                models.append(target)
                self.config["available_models"] = models
            self._save_config()
            self._refresh_tool_schemas()
            yield event.plain_result(f"✅ 默认视频模型已切换为：{target}")
            return

        default_m = self._resolve_model(None)
        lines = [
            "🎬 Magpie 视频模型列表：",
            f"- 默认参数: {self._resolve_seconds(None, default_m)}s · {self._resolve_size(None)} | 发送模式: {self.config.get('delivery_mode', 'proactive')} | 自然语言工具: {'开' if self.config.get('enable_llm_tool', True) else '关'}",
        ]
        for idx, m in enumerate(models, 1):
            mark = " ← 当前默认" if m == default_m else ""
            lines.append(f"  {idx}. {m}{mark}")
        lines.append("提示：发送 /视频模型 <序号> 可立即切换默认模型。")
        yield event.plain_result("\n".join(lines))

    @filter.command("video_presets", alias={"视频预设"})
    async def cmd_video_presets(self, event: AstrMessageEvent):
        """管理视频风格/运镜预设：/视频预设 | /视频预设 添加 名称:内容 | /视频预设 删除 名称"""
        arg = _CMD_PREFIX_RE.sub("", (event.message_str or "").strip(), count=1).strip()
        presets = self._get_presets()

        if not arg:
            if not presets:
                yield event.plain_result("当前暂无视频预设。可用 /视频预设 添加 名称:提示词内容 新增。")
                return
            lines = ["🎨 当前视频预设列表："]
            for name, content in presets.items():
                preview = content if len(content) <= 64 else content[:63] + "…"
                lines.append(f"- {name}: {preview}")
            lines.append("用法：/视频 <预设名> <描述> | /视频预设 添加 名称:内容 | /视频预设 删除 名称")
            yield event.plain_result("\n".join(lines))
            return

        if arg.startswith(("添加 ", "add ")):
            body = arg.split(" ", 1)[1].strip()
            parsed = parse_presets_config([body])
            if not parsed:
                yield event.plain_result("格式错误，请使用：/视频预设 添加 名称:提示词内容（支持中英文冒号）")
                return
            name, content = next(iter(parsed.items()))
            presets[name] = content
            self.config["presets"] = serialize_presets_config(presets)
            self._save_config()
            self._refresh_tool_schemas()
            yield event.plain_result(f"✅ 已保存视频预设「{name}」。")
            return

        if arg.startswith(("删除 ", "del ", "rm ")):
            name = arg.split(" ", 1)[1].strip()
            if name not in presets:
                yield event.plain_result(f"未找到视频预设「{name}」。")
                return
            del presets[name]
            self.config["presets"] = serialize_presets_config(presets)
            self._save_config()
            self._refresh_tool_schemas()
            yield event.plain_result(f"🗑️ 已删除视频预设「{name}」。")
            return

        yield event.plain_result("用法：/视频预设 | /视频预设 添加 名称:内容 | /视频预设 删除 名称")

    async def terminate(self):
        """Cleanly cancel background polling tasks and unregister LLM tools on unload."""
        self._unregister_llm_tools()
        await self.task_manager.cancel_all()
        self.context_image_cache.clear()
