"""AstrBot plugin: Magpie / OpenAI-compatible /v1/videos video generation (v2).

Highlights:
- Bundled AstrBot Skill (skills/magpie-video-generation/SKILL.md) + optional ephemeral
  LLM context injection for reliable natural-language tool invocation.
- Two LLM tools: generate_video & manage_video_tasks (list/status/cancel/fetch).
- Bounded recent conversation image cache ("animate the image I just sent").
- Task queue, short sequence numbers (#1/#2), persistence, cancellation, model switching,
  and reusable style/camera presets.
- Native QQ Official Bot MP4 upload (Video.fromFileSystem) with 429 backoff polling
  and QQ-Markdown-safe user messages.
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
from .task_manager import ACTIVE_STATUSES, VideoTaskManager, VideoTaskRecord
from .video_client import (
    MagpieVideoClient,
    VideoAPIError,
    VideoGenerationFailedError,
    VideoJob,
    VideoTimeoutError,
    b64_to_data_url,
    normalize_videos_base_url,
    parse_api_keys,
)

_SIZE_RE = re.compile(r"^(?:\d{1,2}:\d{1,2}|\d{3,4}[xX]\d{3,4})$")
_SECONDS_RE = re.compile(r"^(\d{1,2})(?:s|S|秒)$")
_CMD_PREFIX_RE = re.compile(
    r"^[!/／]?(?:video_tasks|video_cancel|video_get|video_models|video_presets|video|"
    r"视频任务|视频取消|取视频|视频模型|视频预设|生成视频|视频)(?:\s+|$)",
    re.IGNORECASE,
)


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
    """Parse inline options from /video command text.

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
            size = tokens[i + 1]
            i += 2
            continue
        if parsing_flags and tok.startswith("--size="):
            size = tok.split("=", 1)[1]
            i += 1
            continue

        # Leading shorthand tokens before prompt text (e.g. "电影感 5s 9:16 prompt...")
        if parsing_flags and not prompt_parts:
            sec_m = _SECONDS_RE.match(tok)
            if sec_m and seconds is None:
                seconds = int(sec_m.group(1))
                i += 1
                continue
            if _SIZE_RE.match(tok) and size is None:
                size = tok.lower()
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
    if any(k in low for k in ("risk control", "safety", "sensitive", "policy", "nsfw", "违禁", "审核", "风控")):
        return (
            f"❌ 视频任务 #{seq} 未通过上游内容安全/风控审核（{err_text}）。\n"
            "建议调整画面描述词、更换参考图，或发送 /视频模型 2 切换模型后重试。"
        )
    return f"❌ 视频任务 #{seq} 生成失败：{err_text}"


@register(
    "astrbot_plugin_magpie_video",
    "x1BF52",
    "接入 Magpie / OpenAI /v1/videos 视频生成（自带 Skill、自然语言工具、图片缓存、任务队列与 QQ 官方 Bot）",
    "2.0.1",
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

    def _build_client(self) -> MagpieVideoClient:
        return MagpieVideoClient(
            api_base=str(self.config.get("api_base", "http://127.0.0.1:3426")),
            api_key=self.config.get("api_key", ""),
            verify_ssl=bool(self.config.get("verify_ssl", True)),
            proxy=str(self.config.get("proxy", "")),
        )

    def _get_client(self) -> MagpieVideoClient:
        """Return client, rebuilding if gateway settings changed in WebUI."""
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
        models = self._available_models()
        if req.isdigit():
            idx = int(req) - 1
            if 0 <= idx < len(models):
                return models[idx]
        for m in models:
            if m.lower() == req.lower():
                return m
        for m in models:
            if req.lower() in m.lower():
                return m
        return req

    def _resolve_seconds(self, seconds: int | None) -> int:
        if seconds is None or seconds <= 0:
            seconds = int(self.config.get("default_seconds", 5))
        return max(1, min(15, int(seconds)))

    def _resolve_size(self, size: str | None) -> str:
        val = (size or "").strip()
        if not val:
            val = str(self.config.get("default_size", "16:9")).strip()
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
                merged = f"{prompt}, {content}" if prompt else content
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
        """Extract only directly attached images (excluding Reply chains)."""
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
    ) -> list[str]:
        """Collect images with priority: direct attachment > quoted reply > recent cache."""
        if not use_images and not use_context_images:
            return []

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
                return await self._images_to_data_urls(chosen)

        if use_context_images:
            return self.context_image_cache.get(self._image_cache_key(event))

        return []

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
        """Inject lightweight ephemeral video skill guidance & recent task context."""
        if not bool(self.config.get("enable_llm_tool", True)):
            return
        if not bool(self.config.get("inject_llm_skill_prompt", True)):
            return

        models = self._available_models()
        default_m = self._resolve_model(None)
        presets = self._get_presets()
        session_key = self._session_key(event)
        recent_tasks = self.task_manager.format_ephemeral_llm_context(session_key, limit=3)
        cached_imgs = self.context_image_cache.get(self._image_cache_key(event))

        lines = [
            "\n[Magpie 视频生成能力]",
            "- 可用工具: generate_video（文生/图生视频，异步完成后自动推送MP4）、manage_video_tasks（查询/取消/补发任务）。",
            f"- 默认模型: {default_m}（可选: {', '.join(models)}）；默认 {self._resolve_seconds(None)}s / {self._resolve_size(None)}。",
        ]
        if presets:
            lines.append(f"- 可用视频预设: {', '.join(presets.keys())}。")
        if cached_imgs:
            lines.append(
                f"- 当前用户近期缓存有 {len(cached_imgs)} 张图片；若用户说“把刚才那张图动起来”，请设 use_context_images=true。"
            )
        if recent_tasks:
            lines.append(f"- {recent_tasks}")
        lines.append(
            "- 调用要点: 将口语扩写为「主体场景+1~2个连贯动作+镜头运镜+光影」；遇版权IP角色名或明星名（如灭霸、钢铁侠等）勿直写专有名词，改写为外貌服饰等视觉描述以通过风控；提交后简短告知等待，切勿重复调用 generate_video。"
        )
        block = "\n".join(lines)

        current_sys = getattr(req, "system_prompt", None)
        if isinstance(current_sys, str):
            if "[Magpie 视频生成能力]" not in current_sys:
                req.system_prompt = (current_sys + "\n" + block).strip()
        elif hasattr(req, "system_prompt"):
            req.system_prompt = block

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

    async def _send_chain_with_proactive_fallback(
        self,
        event: AstrMessageEvent,
        chain: MessageChain,
    ) -> None:
        """Send via event.send first, falling back to proactive context.send_message if needed."""
        try:
            await event.send(chain)
        except Exception as send_err:
            umo = getattr(event, "unified_msg_origin", None)
            ctx_send = getattr(self.context, "send_message", None)
            if umo and callable(ctx_send):
                logger.warning(
                    "[magpie_video] event.send 失败（%s），尝试通过 context.send_message 主动推送",
                    send_err,
                )
                await ctx_send(umo, chain)
            else:
                raise

    async def _download_and_send_video(
        self,
        event: AstrMessageEvent,
        rec: VideoTaskRecord,
        *,
        api_key: str = "",
    ) -> None:
        """Download video (or reuse persisted local copy) and push via Video.fromFileSystem."""
        if rec.has_local_file():
            await self._send_chain_with_proactive_fallback(
                event, MessageChain([Video.fromFileSystem(rec.local_path)])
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
            await self._send_chain_with_proactive_fallback(
                event, MessageChain([Video.fromFileSystem(file_path)])
            )
        finally:
            if not persist and file_path and os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except OSError:
                    pass

    async def _run_video_task(
        self,
        event: AstrMessageEvent,
        rec: VideoTaskRecord,
        images: list[str],
    ) -> None:
        """Background worker: wait for concurrency slot -> create -> poll -> send."""
        client = self._get_client()
        initial_delay = float(self.config.get("initial_poll_delay", 25))
        poll_interval = float(self.config.get("poll_interval", 12))
        backoff = float(self.config.get("rate_limit_backoff", 15))
        max_wait = float(self.config.get("max_wait_seconds", 600))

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

                def _on_progress(cur: VideoJob) -> None:
                    if cur.progress != rec.progress:
                        self.task_manager.update(rec, progress=cur.progress)

                await client.wait_until_ready(
                    job.video_id,
                    api_key=used_key,
                    initial_delay=initial_delay,
                    poll_interval=poll_interval,
                    rate_limit_backoff=backoff,
                    max_wait_seconds=max_wait,
                    on_progress=_on_progress,
                )

                if rec.status == "cancelled":
                    return

                await self._download_and_send_video(event, rec, api_key=used_key)
                self.task_manager.update(rec, status="completed", progress=100, error="")
                logger.info("[magpie_video] 任务 #%d 发送成功 (%s)", rec.seq, rec.video_id)

        except asyncio.CancelledError:
            if rec.status in ACTIVE_STATUSES:
                self.task_manager.update(rec, status="cancelled", error="任务已取消")
            logger.info("[magpie_video] 任务 #%d 已取消", rec.seq)
            raise
        except VideoGenerationFailedError as exc:
            self.task_manager.update(rec, status="failed", error=str(exc))
            await self._safe_send_text(event, format_generation_failure_hint(rec.seq, str(exc)))
        except VideoTimeoutError as exc:
            self.task_manager.update(rec, status="timeout", error=str(exc))
            await self._safe_send_text(
                event,
                f"⏳ 视频任务 #{rec.seq} 仍在云端渲染中，已达本次等待上限（模型: {rec.model}）。\n"
                f"请约 1 分钟后发送：/取视频 {rec.seq}",
            )
        except VideoAPIError as exc:
            self.task_manager.update(rec, status="failed", error=str(exc))
            retry_tip = f"\n（若云端已完成，可尝试 /取视频 {rec.seq}）" if rec.video_id else ""
            await self._safe_send_text(event, f"❌ 视频任务 #{rec.seq} 失败：{exc}{retry_tip}")
        except Exception as exc:
            logger.exception("[magpie_video] 任务 #%d 发生异常: %s", rec.seq, exc)
            self.task_manager.update(rec, status="failed", error=str(exc))
            retry_tip = f"\n可尝试重新拉取：/取视频 {rec.seq}" if rec.video_id else ""
            await self._safe_send_text(event, f"❌ 视频任务 #{rec.seq} 发送异常：{exc}{retry_tip}")

    async def _safe_send_text(self, event: AstrMessageEvent, text: str) -> None:
        try:
            chain = MessageChain([Plain(text)])
            if hasattr(chain, "use_markdown_"):
                chain.use_markdown_ = False
            await self._send_chain_with_proactive_fallback(event, chain)
        except Exception as exc:
            logger.error("[magpie_video] 发送文本提示失败: %s", exc)

    async def _enqueue_video_job(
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
    ) -> VideoTaskRecord:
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
        resolved_seconds = self._resolve_seconds(seconds)
        resolved_size = self._resolve_size(size)

        images = await self._collect_images(
            event,
            use_images=use_images,
            use_context_images=use_context_images,
        )

        rec = self.task_manager.create_record(
            session_key=self._session_key(event),
            sender_id=self._sender_id(event),
            prompt=final_prompt,
            model=resolved_model,
            seconds=resolved_seconds,
            size=resolved_size,
            preset=used_preset,
            image_count=len(images),
        )
        task = asyncio.create_task(self._run_video_task(event, rec, images))
        self.task_manager.attach_runtime_task(rec.task_id, task)
        return rec

    # ------------------------------------------------------------------
    # LLM Tools
    # ------------------------------------------------------------------

    @filter.llm_tool(name="generate_video")
    async def tool_generate_video(
        self,
        event: AstrMessageEvent,
        prompt: str,
        seconds: int = 0,
        size: str = "",
        model: str = "",
        preset: str = "",
        use_images: bool = True,
        use_context_images: bool = False,
    ) -> str:
        """提交异步视频生成任务（文生视频或图生视频），生成完成后自动发送视频到当前聊天。

        Args:
            prompt(string): 详细的视频画面、主体动作与镜头运镜描述（必填）。
            seconds(number): 视频时长（秒，1-15），不指定传 0 使用默认值。
            size(string): 画面比例或分辨率（如 16:9、9:16、1:1、4:3、3:4、1280x720），不指定留空。
            model(string): 指定视频模型 ID 或关键词（如 kling、minimax、workbuddy-ai），不指定留空。
            preset(string): 可选视频预设名称，不指定留空。
            use_images(boolean): 是否使用当前消息附带或引用的图片进行图生视频，默认 true。
            use_context_images(boolean): 当用户提及“刚才那张图”但未附带/引用图片时设为 true，从会话近期图片缓存取图，默认 false。
        """
        if not bool(self.config.get("enable_llm_tool", True)):
            return "管理员已关闭自然语言视频生成工具，请提示用户使用 /视频 指令。"

        try:
            rec = await self._enqueue_video_job(
                event,
                prompt=prompt,
                seconds=seconds if seconds > 0 else None,
                size=size or None,
                model=model or None,
                preset=preset or None,
                use_images=use_images,
                use_context_images=use_context_images,
            )
        except Exception as exc:
            logger.error("[magpie_video] LLM 工具提交任务失败: %s", exc)
            return f"视频任务提交失败：{exc}"

        extras = []
        if rec.preset:
            extras.append(f"预设: {rec.preset}")
        if rec.image_count > 0:
            mode = "首帧图生视频" if rec.image_count == 1 else f"{rec.image_count}图参考"
            extras.append(mode)
        extra_text = f"（{' · '.join(extras)}）" if extras else ""
        queue_note = (
            f"当前排第 {self.task_manager.active_count()} 位，"
            if self.task_manager.active_count() > self.task_manager.max_concurrent
            else ""
        )
        return (
            f"视频任务 #{rec.seq} 已加入队列{extra_text}：{queue_note}"
            f"模型 {rec.model}，{rec.seconds}s，{rec.size}。"
            "生成通常需要 1~2 分钟，完成后会自动发送到当前对话。"
            "请简短告知用户任务编号并耐心等待，不要重复调用 generate_video。"
        )

    @filter.llm_tool(name="manage_video_tasks")
    async def tool_manage_video_tasks(
        self,
        event: AstrMessageEvent,
        action: str = "list",
        task_ref: str = "",
    ) -> str:
        """查询、取消或补发当前聊天的视频生成任务。

        Args:
            action(string): 操作类型，可选 list（列出近期任务）、status（查单个任务详情）、cancel（取消任务）、fetch（拉取并发送视频）。
            task_ref(string): 任务编号（如 1）、内部ID 或 video_id；留空默认操作本会话最近一条任务。
        """
        if not bool(self.config.get("enable_llm_tool", True)):
            return "管理员已关闭自然语言视频工具，请使用 /视频任务、/视频取消 或 /取视频 指令。"

        act = (action or "list").strip().lower()
        session_key = self._session_key(event)

        if act in ("list", "ls"):
            return self.task_manager.format_session_summary(session_key)

        rec = self.task_manager.resolve_task(session_key, task_ref)
        if not rec:
            return f"未找到匹配的视频任务（参考: {task_ref or '最新'}）。"

        if act in ("status", "detail", "get"):
            return self.task_manager.format_task_detail(rec)

        if act in ("cancel", "stop", "abort"):
            _, msg = self.task_manager.cancel_task(rec)
            return msg

        if act in ("fetch", "send", "retry", "download"):
            return await self._fetch_and_deliver_record(event, rec)

        return f"不支持的操作 action={action}，请使用 list、status、cancel 或 fetch。"

    async def _fetch_and_deliver_record(
        self,
        event: AstrMessageEvent,
        rec: VideoTaskRecord,
    ) -> str:
        if rec.has_local_file():
            try:
                await event.send(MessageChain([Video.fromFileSystem(rec.local_path)]))
                return f"已从本地缓存重新发送视频任务 #{rec.seq}。"
            except Exception as exc:
                return f"发送本地缓存视频失败：{exc}"

        if not rec.video_id:
            return f"任务 #{rec.seq} 尚未获得远端 video_id（当前状态: {rec.status_label()}）。"

        client = self._get_client()
        try:
            job = await client.get_video(rec.video_id)
        except Exception as exc:
            return f"查询任务 #{rec.seq} 远端状态失败：{exc}"

        if job.status in ("completed", "succeeded", "done"):
            try:
                await self._download_and_send_video(event, rec)
                self.task_manager.update(rec, status="completed", progress=100, error="")
                return f"已拉取并发送视频任务 #{rec.seq}。"
            except Exception as exc:
                return f"下载或发送视频任务 #{rec.seq} 失败：{exc}"

        if job.status in ("failed", "cancelled", "canceled", "error"):
            err_detail = ""
            if isinstance(job.raw, dict) and job.raw.get("error"):
                raw_err = job.raw["error"]
                err_detail = str(raw_err.get("message") if isinstance(raw_err, dict) else raw_err)
            msg = format_generation_failure_hint(rec.seq, err_detail or f"status={job.status}")
            self.task_manager.update(rec, status="failed", error=err_detail or f"status={job.status}")
            return msg

        self.task_manager.update(rec, status="running", progress=job.progress)
        task = asyncio.create_task(self._resume_polling_record(event, rec))
        self.task_manager.attach_runtime_task(rec.task_id, task)
        return f"任务 #{rec.seq} 仍在云端生成中（进度 {job.progress}%），已继续后台等待，完成后自动发送。"

    async def _resume_polling_record(self, event: AstrMessageEvent, rec: VideoTaskRecord) -> None:
        client = self._get_client()
        try:
            await client.wait_until_ready(
                rec.video_id,
                initial_delay=8.0,
                poll_interval=float(self.config.get("poll_interval", 12)),
                rate_limit_backoff=float(self.config.get("rate_limit_backoff", 15)),
                max_wait_seconds=float(self.config.get("max_wait_seconds", 600)),
                on_progress=lambda j: self.task_manager.update(rec, progress=j.progress),
            )
            await self._download_and_send_video(event, rec)
            self.task_manager.update(rec, status="completed", progress=100, error="")
        except asyncio.CancelledError:
            self.task_manager.update(rec, status="cancelled", error="用户手动取消")
            raise
        except VideoGenerationFailedError as exc:
            self.task_manager.update(rec, status="failed", error=str(exc))
            await self._safe_send_text(event, format_generation_failure_hint(rec.seq, str(exc)))
        except VideoTimeoutError as exc:
            self.task_manager.update(rec, status="timeout", error=str(exc))
            await self._safe_send_text(
                event,
                f"⏳ 任务 #{rec.seq} 仍未完成，请稍后再发 /取视频 {rec.seq}",
            )
        except Exception as exc:
            self.task_manager.update(rec, status="failed", error=str(exc))
            await self._safe_send_text(event, f"❌ 任务 #{rec.seq} 拉取失败：{exc}")

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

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
                "用法：/视频 [预设名] [时长如 5s] [比例如 9:16] [--model 关键词] [--recent] <画面与动作描述>\n"
                "示例：/视频 电影感 5s 9:16 一只橘猫在木桌上伸懒腰，慢动作\n"
                "提示：附带图片/引用带图自动图生视频，加 --recent 可用你刚发过的图片；\n"
                "相关指令：/视频任务、/视频取消、/取视频、/视频模型、/视频预设"
            )
            return

        try:
            rec = await self._enqueue_video_job(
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
        yield event.plain_result(
            f"🎬 任务 #{rec.seq} 已提交（{' · '.join(tags)}）\n"
            f"预计 1~2 分钟完成后自动发送，可用 /视频任务 {rec.seq} 查看进度或 /视频取消 {rec.seq} 取消。"
        )

    @filter.command("video_tasks", alias={"视频任务"})
    async def cmd_video_tasks(self, event: AstrMessageEvent):
        """查看当前会话任务列表或单个任务详情"""
        arg = _CMD_PREFIX_RE.sub("", (event.message_str or "").strip(), count=1).strip()
        session_key = self._session_key(event)
        if not arg:
            yield event.plain_result(self.task_manager.format_session_summary(session_key))
            return
        rec = self.task_manager.resolve_task(session_key, arg)
        if not rec:
            yield event.plain_result(f"未找到视频任务：{arg}")
            return
        yield event.plain_result(self.task_manager.format_task_detail(rec))

    @filter.command("video_cancel", alias={"视频取消"})
    async def cmd_video_cancel(self, event: AstrMessageEvent):
        """取消排队或运行中的视频任务"""
        arg = _CMD_PREFIX_RE.sub("", (event.message_str or "").strip(), count=1).strip()
        rec = self.task_manager.resolve_task(self._session_key(event), arg)
        if not rec:
            yield event.plain_result("未找到可取消的视频任务，请先用 /视频任务 查看编号。")
            return
        _, msg = self.task_manager.cancel_task(rec)
        yield event.plain_result(msg)

    @filter.command("video_get", alias={"取视频"})
    async def cmd_video_get(self, event: AstrMessageEvent):
        """按短编号或远端 video_id 拉取并发送视频"""
        arg = _CMD_PREFIX_RE.sub("", (event.message_str or "").strip(), count=1).strip()
        session_key = self._session_key(event)
        rec = self.task_manager.resolve_task(session_key, arg)

        if rec:
            msg = await self._fetch_and_deliver_record(event, rec)
            if not msg.startswith(("已拉取并发送", "已从本地缓存重新发送")):
                yield event.plain_result(msg)
            return

        if arg.startswith("video_"):
            temp_rec = VideoTaskRecord(
                seq=0,
                task_id="manual",
                session_key=session_key,
                sender_id=self._sender_id(event),
                prompt="manual fetch",
                model="unknown",
                seconds=0,
                size="",
                video_id=arg,
                status="running",
            )
            msg = await self._fetch_and_deliver_record(event, temp_rec)
            if not msg.startswith("已拉取并发送"):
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
            yield event.plain_result(f"✅ 默认视频模型已切换为：{target}")
            return

        default_m = self._resolve_model(None)
        lines = [
            "🎬 Magpie 视频模型列表：",
            f"- 默认参数: {self._resolve_seconds(None)}s · {self._resolve_size(None)} | 自然语言工具: {'开' if self.config.get('enable_llm_tool', True) else '关'}",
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
                preview = content if len(content) <= 60 else content[:59] + "…"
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
            yield event.plain_result(f"🗑️ 已删除视频预设「{name}」。")
            return

        yield event.plain_result("用法：/视频预设 | /视频预设 添加 名称:内容 | /视频预设 删除 名称")

    async def terminate(self):
        """Cleanly cancel background polling tasks when plugin unloads."""
        await self.task_manager.cancel_all()
        self.context_image_cache.clear()
