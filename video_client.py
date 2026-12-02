"""Async client for OpenAI-compatible /v1/videos API (Magpie gateway).

Features:
- Multi-key round-robin rotation + optional HTTP proxy + verify_ssl toggle.
- Automatic retry on transient 429 rate-limits during task submission.
- Adaptive no-timeout background polling (waits until remote reaches a terminal
  state by default, gently backing off on 429 and transient network glitches).
- Atomic MP4 download to persistent file or temporary file.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)


class VideoAPIError(Exception):
    """Error returned by /v1/videos gateway."""

    def __init__(self, message: str, status: int | None = None, video_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.video_id = video_id


class VideoRateLimitError(VideoAPIError):
    """Transient 429 rate-limit error while submitting or polling."""


class VideoGenerationFailedError(VideoAPIError):
    """Remote video generation task terminated with failed/cancelled status."""


@dataclass
class VideoJob:
    video_id: str
    model: str
    status: str = "queued"
    progress: int = 0
    raw: dict[str, Any] | None = None


def normalize_videos_base_url(api_base: str) -> str:
    """Normalize base URL to end with /v1/videos."""
    base = (api_base or "http://127.0.0.1:3426").strip().rstrip("/")
    if base.endswith("/v1/videos"):
        return base
    if base.endswith("/v1"):
        return f"{base}/videos"
    return f"{base}/v1/videos"


def parse_api_keys(raw_keys: str | list[str] | None) -> list[str]:
    """Parse one or multiple API keys separated by comma or newline."""
    if not raw_keys:
        return []
    if isinstance(raw_keys, list):
        items = [str(x).strip() for x in raw_keys]
    else:
        items = []
        for line in str(raw_keys).replace("，", ",").splitlines():
            for part in line.split(","):
                items.append(part.strip())
    return [k for k in items if k]


def guess_image_mime(raw_bytes: bytes) -> str:
    """Sniff image MIME type from magic bytes."""
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith(b"RIFF") and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return "image/jpeg"


def b64_to_data_url(b64_data: str) -> str:
    """Convert raw base64 string (or existing data/http URL) into a valid data:image/... URL."""
    s = b64_data.strip()
    if s.startswith(("data:", "http://", "https://")):
        return s
    if s.startswith("base64://"):
        s = s[len("base64://") :]
    try:
        head = base64.b64decode(s[:64] + "===", validate=False)
        mime = guess_image_mime(head)
    except Exception:
        mime = "image/jpeg"
    return f"data:{mime};base64,{s}"


def _is_rate_limited(status: int, body_text: str) -> bool:
    if status == 429:
        return True
    lower = body_text.lower()
    return "429" in lower or "too many requests" in lower or "(14003)" in lower


def _extract_error_message(body_text: str) -> str:
    try:
        data = json.loads(body_text)
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if isinstance(err, str) and err:
                return err
            if data.get("message"):
                return str(data["message"])
    except Exception:
        pass
    return body_text.strip()[:300] or "unknown error"


class MagpieVideoClient:
    """Async client for Magpie /v1/videos endpoints with gentle 429-aware polling."""

    def __init__(
        self,
        api_base: str,
        api_key: str | list[str] = "",
        verify_ssl: bool = True,
        proxy: str = "",
        request_timeout: float = 60.0,
        download_timeout: float = 180.0,
    ) -> None:
        self.videos_url = normalize_videos_base_url(api_base)
        self.api_keys = parse_api_keys(api_key)
        self._key_idx = 0
        self.verify_ssl = verify_ssl
        self.proxy = (proxy or "").strip() or None
        self.request_timeout = request_timeout
        self.download_timeout = download_timeout

    def _pick_key(self) -> str:
        if not self.api_keys:
            return ""
        key = self.api_keys[self._key_idx % len(self.api_keys)]
        self._key_idx = (self._key_idx + 1) % len(self.api_keys)
        return key

    def _headers(self, *, api_key: str = "", json_body: bool = False) -> dict[str, str]:
        headers: dict[str, str] = {}
        key = api_key or self._pick_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _ssl_param(self) -> bool | None:
        return None if self.verify_ssl else False

    async def create_video(
        self,
        prompt: str,
        model: str,
        seconds: int | None = None,
        size: str | None = None,
        input_reference: str | None = None,
        reference_images: list[str] | None = None,
        max_submit_retries: int = 3,
    ) -> tuple[VideoJob, str]:
        """Submit video generation task with transient 429 retry. Returns (VideoJob, used_api_key)."""
        payload: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
        }
        if seconds is not None:
            payload["seconds"] = str(max(1, min(15, int(seconds))))
        if size:
            payload["size"] = size.strip()
        if input_reference:
            payload["input_reference"] = input_reference
        if reference_images:
            payload["reference_images"] = reference_images

        last_exc: Exception | None = None
        for attempt in range(max(1, max_submit_retries)):
            used_key = self._pick_key()
            timeout = aiohttp.ClientTimeout(total=self.request_timeout)
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.post(
                        self.videos_url,
                        headers=self._headers(api_key=used_key, json_body=True),
                        json=payload,
                        ssl=self._ssl_param(),
                        proxy=self.proxy,
                    ) as resp:
                        text = await resp.text()
                        if _is_rate_limited(resp.status, text):
                            last_exc = VideoRateLimitError(
                                f"上游限流 (429): {_extract_error_message(text)}",
                                status=resp.status,
                            )
                            if attempt + 1 < max_submit_retries:
                                delay = 6.0 * (attempt + 1)
                                logger.warning(
                                    "[magpie_video] 提交触发 429 (%d/%d)，%.0fs 后重试: %s",
                                    attempt + 1,
                                    max_submit_retries,
                                    delay,
                                    last_exc,
                                )
                                await asyncio.sleep(delay)
                                continue
                            raise last_exc
                        if resp.status >= 400:
                            raise VideoAPIError(
                                f"创建视频任务失败 (HTTP {resp.status}): {_extract_error_message(text)}",
                                status=resp.status,
                            )
                        try:
                            data = json.loads(text)
                        except json.JSONDecodeError as exc:
                            raise VideoAPIError(f"网关返回非 JSON 响应: {text[:200]}") from exc
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                last_exc = VideoAPIError(f"提交视频任务网络异常: {exc}")
                if attempt + 1 < max_submit_retries:
                    await asyncio.sleep(4.0 * (attempt + 1))
                    continue
                raise last_exc from exc

            video_id = str(data.get("id") or "").strip()
            if not video_id:
                raise VideoAPIError(f"响应缺少视频任务 ID: {text[:200]}")

            job = VideoJob(
                video_id=video_id,
                model=str(data.get("model") or model),
                status=str(data.get("status") or "queued").lower(),
                progress=int(data.get("progress") or 0),
                raw=data,
            )
            return job, used_key

        assert last_exc is not None
        raise last_exc

    async def get_video(self, video_id: str, *, api_key: str = "") -> VideoJob:
        url = f"{self.videos_url}/{video_id}"
        timeout = aiohttp.ClientTimeout(total=self.request_timeout)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                url,
                headers=self._headers(api_key=api_key),
                ssl=self._ssl_param(),
                proxy=self.proxy,
            ) as resp:
                text = await resp.text()
                if _is_rate_limited(resp.status, text):
                    raise VideoRateLimitError(
                        f"查询限流 (429): {_extract_error_message(text)}",
                        status=resp.status,
                        video_id=video_id,
                    )
                if resp.status >= 400:
                    raise VideoAPIError(
                        f"查询视频状态失败 (HTTP {resp.status}): {_extract_error_message(text)}",
                        status=resp.status,
                        video_id=video_id,
                    )
                try:
                    data = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise VideoAPIError(
                        f"查询状态返回非 JSON: {text[:200]}",
                        video_id=video_id,
                    ) from exc

        return VideoJob(
            video_id=str(data.get("id") or video_id),
            model=str(data.get("model") or ""),
            status=str(data.get("status") or "unknown").lower(),
            progress=int(data.get("progress") or 0),
            raw=data,
        )

    async def wait_until_ready(
        self,
        video_id: str,
        *,
        api_key: str = "",
        initial_delay: float = 20.0,
        poll_interval: float = 12.0,
        rate_limit_backoff: float = 15.0,
        max_consecutive_net_errors: int = 8,
        on_progress: Callable[[VideoJob], None] | None = None,
    ) -> VideoJob:
        """Poll until the remote video reaches a terminal status (no artificial timeout).

        Uses adaptive intervals so long renders never hammer the upstream gateway:
        - 0..3 min: `poll_interval` (default 12s)
        - 3..8 min: `max(poll_interval, 20s)`
        - 8+ min:   `max(poll_interval, 30s)`
        """
        started_at = time.monotonic()
        if initial_delay > 0:
            await asyncio.sleep(initial_delay)

        consecutive_net_errors = 0
        consecutive_429 = 0

        while True:
            try:
                job = await self.get_video(video_id, api_key=api_key)
                consecutive_net_errors = 0
                consecutive_429 = 0
            except VideoRateLimitError as exc:
                consecutive_429 += 1
                delay = min(45.0, max(5.0, rate_limit_backoff) + 5.0 * (consecutive_429 - 1))
                logger.warning(
                    "[magpie_video] 轮询 %s 触发限流 (#%d)，退避 %.0fs 后继续: %s",
                    video_id,
                    consecutive_429,
                    delay,
                    exc,
                )
                await asyncio.sleep(delay)
                continue
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                consecutive_net_errors += 1
                delay = min(30.0, 5.0 * consecutive_net_errors)
                logger.warning(
                    "[magpie_video] 轮询 %s 网络抖动 (%d/%d)，%.0fs 后重试: %s",
                    video_id,
                    consecutive_net_errors,
                    max_consecutive_net_errors,
                    delay,
                    exc,
                )
                if consecutive_net_errors >= max_consecutive_net_errors:
                    raise VideoAPIError(
                        f"轮询网络连续失败 ({consecutive_net_errors} 次): {exc}",
                        video_id=video_id,
                    ) from exc
                await asyncio.sleep(delay)
                continue

            if on_progress is not None:
                try:
                    on_progress(job)
                except Exception:
                    pass

            if job.status in ("completed", "succeeded", "done"):
                return job

            if job.status in ("failed", "cancelled", "canceled", "error"):
                err_detail = ""
                if isinstance(job.raw, dict):
                    raw_err = job.raw.get("error")
                    if isinstance(raw_err, dict):
                        err_detail = str(raw_err.get("message") or raw_err)
                    elif raw_err:
                        err_detail = str(raw_err)
                raise VideoGenerationFailedError(
                    f"视频生成失败 (status={job.status}){': ' + err_detail if err_detail else ''}",
                    video_id=video_id,
                )

            elapsed = time.monotonic() - started_at
            base_interval = max(4.0, poll_interval)
            if elapsed >= 480:
                sleep_for = max(base_interval, 30.0)
            elif elapsed >= 180:
                sleep_for = max(base_interval, 20.0)
            else:
                sleep_for = base_interval
            await asyncio.sleep(sleep_for)

    async def download_video(
        self,
        video_id: str,
        *,
        api_key: str = "",
        dest_path: Path | None = None,
    ) -> str:
        """Download completed MP4 to dest_path (or a temp file) and return its path."""
        url = f"{self.videos_url}/{video_id}/content"
        timeout = aiohttp.ClientTimeout(total=self.download_timeout)

        if dest_path is not None:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = str(dest_path.with_suffix(".mp4.part"))
            final_path = str(dest_path)
        else:
            fd, tmp_path = tempfile.mkstemp(prefix="astrbot_magpie_video_", suffix=".mp4")
            os.close(fd)
            final_path = tmp_path

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    url,
                    headers=self._headers(api_key=api_key),
                    ssl=self._ssl_param(),
                    proxy=self.proxy,
                ) as resp:
                    if resp.status >= 400:
                        text = await resp.text()
                        raise VideoAPIError(
                            f"下载视频失败 (HTTP {resp.status}): {_extract_error_message(text)}",
                            status=resp.status,
                            video_id=video_id,
                        )
                    total_bytes = 0
                    with open(tmp_path, "wb") as fp:
                        async for chunk in resp.content.iter_chunked(65536):
                            if chunk:
                                fp.write(chunk)
                                total_bytes += len(chunk)
                    if total_bytes < 1024:
                        raise VideoAPIError(
                            f"下载的视频文件异常偏小 ({total_bytes} bytes)",
                            video_id=video_id,
                        )
            if tmp_path != final_path:
                os.replace(tmp_path, final_path)
            return final_path
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
