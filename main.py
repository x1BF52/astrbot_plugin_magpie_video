"""AstrBot plugin: Magpie / OpenAI-compatible /v1/videos video generation.

Designed for natural-language LLM tool calling and slash commands, with native
QQ Official Bot video delivery (Video.fromFileSystem -> QQ media upload) and
429-aware background polling.
"""

from __future__ import annotations

import asyncio
import os
import re
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import Image, Plain, Reply, Video
from astrbot.api.star import Context, Star, register

from .video_client import (
    MagpieVideoClient,
    VideoAPIError,
    VideoTimeoutError,
    b64_to_data_url,
)

_SIZE_RE = re.compile(r"^(?:\d{1,2}:\d{1,2}|\d{3,4}[xX]\d{3,4})$")
_SECONDS_RE = re.compile(r"^(\d{1,2})(?:s|S|秒)$")
_CMD_PREFIX_RE = re.compile(r"^[!/／]?(?:video_get|video_models|video|取视频|生成视频|视频)\b\s*", re.IGNORECASE)


def parse_video_command_args(raw_text: str) -> tuple[str, int | None, str | None, str | None]:
    """Parse casual inline options from /video command text.

    Supports forms like:
      /video 5s 9:16 一只橘猫伸懒腰
      /video --model minimax --seconds 6 --size 9:16 一只橘猫伸懒腰
    """
    text = _CMD_PREFIX_RE.sub("", (raw_text or "").strip(), count=1).strip()
    if not text:
        return "", None, None, None

    tokens = text.split()
    seconds: int | None = None
    size: str | None = None
    model: str | None = None
    prompt_parts: list[str] = []

    i = 0
    parsing_flags = True
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            parsing_flags = False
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

        # Leading shorthand tokens before prompt text (e.g. "5s 9:16 prompt...")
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

        prompt_parts.append(tok)
        i += 1

    return " ".join(prompt_parts).strip(), seconds, size, model


@register(
    "astrbot_plugin_magpie_video",
    "x1BF52",
    "接入 Magpie / OpenAI /v1/videos 视频生成（支持自然语言调用、图生视频与 QQ 官方 Bot）",
    "1.0.0",
    "https://github.com/x1BF52/astrbot_plugin_magpie_video",
)
class MagpieVideoPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def _build_client(self) -> MagpieVideoClient:
        return MagpieVideoClient(
            api_base=str(self.config.get("api_base", "http://127.0.0.1:3426")),
            api_key=str(self.config.get("api_key", "")),
            verify_ssl=bool(self.config.get("verify_ssl", True)),
        )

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
        # 1. Exact match
        for m in models:
            if m.lower() == req.lower():
                return m
        # 2. Substring match (e.g. "minimax", "kling", "workbuddy-ai")
        for m in models:
            if req.lower() in m.lower():
                return m
        # 3. Direct passthrough if user gave a full provider/model id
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

    async def _extract_images(self, event: AstrMessageEvent) -> list[str]:
        """Extract images from current message and quoted Reply chain as data URLs."""
        components: list[Image] = []
        msg_chain = getattr(getattr(event, "message_obj", None), "message", None) or []

        for seg in msg_chain:
            if isinstance(seg, Image):
                components.append(seg)
            elif isinstance(seg, Reply) and getattr(seg, "chain", None):
                for sub in seg.chain or []:
                    if isinstance(sub, Image):
                        components.append(sub)

        data_urls: list[str] = []
        for img in components[:4]:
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

    def _spawn_task(self, coro) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    async def _poll_and_deliver(
        self,
        event: AstrMessageEvent,
        video_id: str,
        model: str,
        initial_delay: float | None = None,
    ) -> None:
        """Poll video status in background, download MP4, and send natively."""
        client = self._build_client()
        if initial_delay is None:
            initial_delay = float(self.config.get("initial_poll_delay", 25))
        poll_interval = float(self.config.get("poll_interval", 12))
        backoff = float(self.config.get("rate_limit_backoff", 15))
        max_wait = float(self.config.get("max_wait_seconds", 265))

        tmp_path: str | None = None
        try:
            await client.wait_until_ready(
                video_id=video_id,
                initial_delay=initial_delay,
                poll_interval=poll_interval,
                rate_limit_backoff=backoff,
                max_wait_seconds=max_wait,
            )
            tmp_path = await client.download_video_to_temp(video_id)
            logger.info("[magpie_video] 视频已就绪并下载到 %s，准备发送", tmp_path)
            await event.send(MessageChain([Video.fromFileSystem(tmp_path)]))
        except VideoTimeoutError:
            await self._safe_send_text(
                event,
                f"⏳ 视频仍在云端渲染中，本次等待已到上限（模型: {model}）。\n"
                f"请约 1 分钟后发送以下指令取回成片：\n/video_get {video_id}",
            )
        except VideoAPIError as exc:
            await self._safe_send_text(
                event,
                f"❌ 视频生成/下载失败：{exc}\n"
                f"（若任务已在云端完成，可稍后尝试 /video_get {video_id}）",
            )
        except asyncio.CancelledError:
            logger.info("[magpie_video] 后台视频任务已取消: %s", video_id)
            raise
        except Exception as exc:
            logger.exception("[magpie_video] 发送视频时发生异常: %s", exc)
            await self._safe_send_text(
                event,
                f"❌ 视频已生成但发送失败：{exc}\n可尝试重新拉取：/video_get {video_id}",
            )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    @staticmethod
    async def _safe_send_text(event: AstrMessageEvent, text: str) -> None:
        try:
            await event.send(MessageChain([Plain(text)]))
        except Exception as exc:
            logger.error("[magpie_video] 发送状态提示失败: %s", exc)

    async def _submit_video_job(
        self,
        event: AstrMessageEvent,
        prompt: str,
        seconds: int | None = None,
        size: str | None = None,
        model: str | None = None,
        use_images: bool = True,
    ) -> tuple[str, str, int, str, int]:
        """Submit video generation task and launch background poller."""
        max_concurrent = max(1, int(self.config.get("max_concurrent_tasks", 2)))
        if len(self._bg_tasks) >= max_concurrent:
            raise VideoAPIError(
                f"当前已有 {len(self._bg_tasks)} 个视频任务在生成中（上限 {max_concurrent}），请稍候再试。"
            )

        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise VideoAPIError("请提供视频画面与动作描述（prompt）。")

        resolved_model = self._resolve_model(model)
        resolved_seconds = self._resolve_seconds(seconds)
        resolved_size = self._resolve_size(size)

        images = await self._extract_images(event) if use_images else []
        input_reference = images[0] if len(images) == 1 else None
        reference_images = images if len(images) > 1 else None

        client = self._build_client()
        job = await client.create_video(
            prompt=clean_prompt,
            model=resolved_model,
            seconds=resolved_seconds,
            size=resolved_size,
            input_reference=input_reference,
            reference_images=reference_images,
        )

        self._spawn_task(self._poll_and_deliver(event, job.video_id, job.model))
        return job.video_id, job.model, resolved_seconds, resolved_size, len(images)

    @filter.llm_tool(name="generate_video")
    async def tool_generate_video(
        self,
        event: AstrMessageEvent,
        prompt: str,
        seconds: int = 0,
        size: str = "",
        model: str = "",
        use_images: bool = True,
    ) -> str:
        """根据文字描述（及用户消息中附带或引用的图片）生成短视频，完成后自动发送视频到当前聊天。

        Args:
            prompt(string): 详细的视频画面、主体动作与镜头运镜描述（必填）。
            seconds(number): 视频时长（秒，1-15），不填或填 0 时使用默认配置。
            size(string): 画面比例或分辨率，如 16:9、9:16、1:1、4:3、3:4 或 1280x720，不填使用默认配置。
            model(string): 指定视频模型 ID 或关键词（如 kling、minimax、workbuddy-ai），不填使用默认模型。
            use_images(boolean): 是否自动使用用户附带或引用的图片做图生视频，默认 true。
        """
        if not bool(self.config.get("enable_llm_tool", True)):
            return "管理员已关闭自然语言视频生成工具，请提示用户使用 /video 指令。"

        try:
            video_id, used_model, used_sec, used_size, img_count = await self._submit_video_job(
                event=event,
                prompt=prompt,
                seconds=seconds if seconds > 0 else None,
                size=size or None,
                model=model or None,
                use_images=use_images,
            )
        except Exception as exc:
            logger.error("[magpie_video] LLM 工具提交视频任务失败: %s", exc)
            return f"视频任务提交失败：{exc}"

        img_note = f"，参考图 {img_count} 张" if img_count > 0 else ""
        return (
            f"视频生成任务已提交（模型: {used_model}，时长: {used_sec}s，尺寸: {used_size}{img_note}，"
            f"任务ID: {video_id}）。通常需要 1~2 分钟，生成完成后插件会自动发送视频到当前聊天。"
            "请简短告知用户正在生成并耐心等待即可，不要重复调用本工具。"
        )

    @filter.command("video", alias={"视频", "生成视频"})
    async def cmd_video(self, event: AstrMessageEvent):
        """文生视频 / 图生视频指令：/video [5s] [9:16] [--model minimax] <提示词>"""
        prompt, seconds, size, model = parse_video_command_args(event.message_str)
        if not prompt:
            yield event.plain_result(
                "用法：/video [时长如 5s] [比例如 9:16] [--model 关键词] <画面与动作描述>\n"
                "示例：/video 5s 9:16 一只橘猫在木桌上伸懒腰，慢动作，固定镜头\n"
                "提示：附带图片或引用带图消息即可自动图生视频；查看模型请发 /video_models"
            )
            return

        try:
            video_id, used_model, used_sec, used_size, img_count = await self._submit_video_job(
                event=event,
                prompt=prompt,
                seconds=seconds,
                size=size,
                model=model,
                use_images=True,
            )
        except Exception as exc:
            logger.error("[magpie_video] 指令提交视频任务失败: %s", exc)
            yield event.plain_result(f"❌ 视频任务提交失败：{exc}")
            return

        img_note = f" · 图生视频({img_count}张)" if img_count > 0 else ""
        yield event.plain_result(
            f"🎬 视频任务已提交（{used_model} · {used_sec}s · {used_size}{img_note}）\n"
            f"预计 1~2 分钟生成完成后自动发送。\n"
            f"任务 ID: {video_id}"
        )

    @filter.command("video_get", alias={"取视频"})
    async def cmd_video_get(self, event: AstrMessageEvent):
        """按任务 ID 手动查询并发送视频：/video_get <video_id>"""
        video_id = _CMD_PREFIX_RE.sub("", (event.message_str or "").strip(), count=1).strip()
        if not video_id:
            yield event.plain_result("用法：/video_get <video_id>")
            return

        client = self._build_client()
        try:
            job = await client.get_video(video_id)
        except Exception as exc:
            yield event.plain_result(f"❌ 查询视频状态失败：{exc}")
            return

        if job.status in ("completed", "succeeded", "done"):
            tmp_path: str | None = None
            try:
                tmp_path = await client.download_video_to_temp(video_id)
                await event.send(MessageChain([Video.fromFileSystem(tmp_path)]))
            except Exception as exc:
                yield event.plain_result(f"❌ 下载/发送视频失败：{exc}")
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
            return

        if job.status in ("failed", "cancelled", "canceled", "error"):
            yield event.plain_result(f"❌ 该任务已失败（status={job.status}）。")
            return

        self._spawn_task(self._poll_and_deliver(event, video_id, job.model or "unknown", initial_delay=8.0))
        yield event.plain_result(
            f"⏳ 任务仍在生成中（状态: {job.status}，进度: {job.progress}%），已继续后台等待，完成后自动发送。"
        )

    @filter.command("video_models")
    async def cmd_video_models(self, event: AstrMessageEvent):
        """查看已配置的视频模型和默认参数"""
        models = self._available_models()
        default_m = self._resolve_model(None)
        lines = [
            "🎬 Magpie 视频生成配置：",
            f"- 默认模型: {default_m}",
            f"- 默认时长: {self._resolve_seconds(None)}s | 默认尺寸: {self._resolve_size(None)}",
            f"- 自然语言调用: {'开启' if self.config.get('enable_llm_tool', True) else '关闭'}",
            "- 可用模型列表：",
        ]
        for m in models:
            mark = " (默认)" if m == default_m else ""
            lines.append(f"  • {m}{mark}")
        yield event.plain_result("\n".join(lines))

    async def terminate(self):
        """Cleanly cancel background polling tasks when plugin unloads."""
        for task in list(self._bg_tasks):
            task.cancel()
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)
        self._bg_tasks.clear()
