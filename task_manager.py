"""Lightweight video task queue, status tracking, cancellation, and history persistence."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = {"queued", "running"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "interrupted"}

STATUS_LABELS = {
    "queued": "排队中",
    "running": "生成中",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "interrupted": "重启中断(可恢复)",
}


@dataclass
class VideoTaskRecord:
    seq: int
    task_id: str
    session_key: str
    sender_id: str
    prompt: str
    model: str
    seconds: int
    size: str
    umo: str = ""
    preset: str = ""
    image_count: int = 0
    video_id: str = ""
    status: str = "queued"
    progress: int = 0
    local_path: str = ""
    error: str = ""
    created_at: float = field(default_factory=time.time)
    finished_at: float = 0.0

    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)

    def short_prompt(self, limit: int = 36) -> str:
        text = " ".join(self.prompt.split())
        return text if len(text) <= limit else text[: limit - 1] + "…"

    def elapsed_seconds(self) -> int:
        end = self.finished_at if self.finished_at > 0 else time.time()
        return max(0, int(end - self.created_at))

    def has_local_file(self) -> bool:
        return bool(self.local_path) and os.path.isfile(self.local_path)

    def image_mode(self) -> str:
        if self.image_count <= 0:
            return "text_to_video"
        if self.image_count == 1:
            return "first_frame_i2v"
        return f"multi_ref_{self.image_count}"

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "task_seq": self.seq,
            "task_id": self.task_id,
            "video_id": self.video_id,
            "status": self.status,
            "status_label": self.status_label(),
            "progress": self.progress,
            "model": self.model,
            "seconds": self.seconds,
            "size": self.size,
            "preset": self.preset,
            "image_count": self.image_count,
            "image_mode": self.image_mode(),
            "prompt": self.short_prompt(160),
            "elapsed_seconds": self.elapsed_seconds(),
            "has_local_cache": self.has_local_file(),
            "error": self.error,
        }

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VideoTaskRecord":
        valid_fields = cls.__dataclass_fields__.keys()
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        # Migrate legacy "timeout" status cleanly
        if filtered.get("status") == "timeout":
            filtered["status"] = "interrupted"
        return cls(**filtered)


class VideoTaskManager:
    """Manages video generation task records, queue limits, cancellation, and JSON persistence."""

    def __init__(
        self,
        persistence_file: Path | None = None,
        *,
        history_limit: int = 50,
        max_concurrent: int = 2,
        max_queued: int = 6,
    ) -> None:
        self.persistence_file = persistence_file
        self.history_limit = max(10, int(history_limit))
        self.max_concurrent = max(1, int(max_concurrent))
        self.max_queued = max(1, int(max_queued))

        self._semaphore = asyncio.Semaphore(self.max_concurrent)
        self._records: list[VideoTaskRecord] = []
        self._next_seq = 1
        self._runtime_tasks: dict[str, asyncio.Task[Any]] = {}

        self._load()

    def reconfigure(self, *, max_concurrent: int, max_queued: int, history_limit: int) -> None:
        new_conc = max(1, int(max_concurrent))
        if new_conc != self.max_concurrent and not self._runtime_tasks:
            self.max_concurrent = new_conc
            self._semaphore = asyncio.Semaphore(new_conc)
        self.max_queued = max(1, int(max_queued))
        self.history_limit = max(10, int(history_limit))

    @property
    def semaphore(self) -> asyncio.Semaphore:
        return self._semaphore

    def active_count(self) -> int:
        return sum(1 for r in self._records if r.status in ACTIVE_STATUSES)

    def running_count(self) -> int:
        return sum(1 for r in self._records if r.status == "running")

    def queued_count(self) -> int:
        return sum(1 for r in self._records if r.status == "queued")

    def can_enqueue(self) -> tuple[bool, str]:
        if self.active_count() >= self.max_concurrent + self.max_queued:
            return (
                False,
                f"当前已有 {self.active_count()} 个视频任务在运行/排队（并发上限 {self.max_concurrent}，队列上限 {self.max_queued}），请稍候再试。",
            )
        return True, ""

    def create_record(
        self,
        *,
        session_key: str,
        umo: str,
        sender_id: str,
        prompt: str,
        model: str,
        seconds: int,
        size: str,
        preset: str = "",
        image_count: int = 0,
        status: str = "queued",
        video_id: str = "",
    ) -> VideoTaskRecord:
        rec = VideoTaskRecord(
            seq=self._next_seq,
            task_id=uuid.uuid4().hex[:8],
            session_key=session_key,
            umo=umo or session_key,
            sender_id=sender_id,
            prompt=prompt,
            model=model,
            seconds=seconds,
            size=size,
            preset=preset,
            image_count=image_count,
            video_id=video_id,
            status=status,
        )
        self._next_seq += 1
        self._records.append(rec)
        self._trim()
        self._save()
        return rec

    def attach_runtime_task(self, task_id: str, task: asyncio.Task[Any]) -> None:
        self._runtime_tasks[task_id] = task

        def _cleanup(_t: asyncio.Task[Any]) -> None:
            self._runtime_tasks.pop(task_id, None)

        task.add_done_callback(_cleanup)

    def update(self, record: VideoTaskRecord, **fields: Any) -> None:
        for k, v in fields.items():
            if hasattr(record, k):
                setattr(record, k, v)
        if record.status in TERMINAL_STATUSES and record.finished_at <= 0:
            record.finished_at = time.time()
        elif record.status in ACTIVE_STATUSES:
            record.finished_at = 0.0
        self._save()

    def list_session_tasks(self, session_key: str, limit: int = 10) -> list[VideoTaskRecord]:
        matched = [r for r in self._records if r.session_key == session_key]
        return list(reversed(matched[-limit:]))

    def list_active_tasks(self, session_key: str) -> list[VideoTaskRecord]:
        return [
            r
            for r in reversed(self._records)
            if r.session_key == session_key and r.status in ACTIVE_STATUSES
        ]

    def resolve_task(self, session_key: str, ref: str | None = None) -> VideoTaskRecord | None:
        """Resolve a task by #seq, task_id, video_id, or latest task in session when ref is empty."""
        clean = (ref or "").strip().lstrip("#")
        session_records = [r for r in self._records if r.session_key == session_key]

        if not clean:
            return session_records[-1] if session_records else None

        if clean.isdigit():
            seq_num = int(clean)
            for r in reversed(session_records):
                if r.seq == seq_num:
                    return r
            for r in reversed(self._records):
                if r.seq == seq_num:
                    return r

        for pool in (session_records, self._records):
            for r in reversed(pool):
                if r.task_id == clean or r.video_id == clean:
                    return r
        return None

    def cancel_task(self, record: VideoTaskRecord) -> tuple[bool, str]:
        if record.status not in ACTIVE_STATUSES:
            return False, f"任务 #{record.seq} 当前状态为「{record.status_label()}」，无需取消。"
        self.update(record, status="cancelled", error="用户手动取消")
        runtime_task = self._runtime_tasks.get(record.task_id)
        if runtime_task and not runtime_task.done():
            runtime_task.cancel()
        return True, f"已取消视频任务 #{record.seq}。"

    def format_task_list(self, session_key: str, limit: int = 8) -> str:
        items = self.list_session_tasks(session_key, limit=limit)
        if not items:
            return "当前会话暂无视频生成任务记录。"
        lines = ["🎬 当前会话视频任务："]
        for r in items:
            prog = f" {r.progress}%" if r.status == "running" and r.progress > 0 else ""
            lines.append(
                f"- #{r.seq} [{r.status_label()}{prog}] {r.model.split('/')[-1]} · {r.seconds}s · {r.size} | {r.short_prompt(26)}"
            )
        lines.append("提示：/视频任务 <编号> 看详情 · /视频取消 <编号> 取消 · /取视频 <编号> 重发。")
        return "\n".join(lines)

    def format_task_detail(self, r: VideoTaskRecord) -> str:
        prompt_preview = r.prompt.strip()
        if len(prompt_preview) > 1500:
            prompt_preview = prompt_preview[:1499] + "…"
        lines = [
            f"🎬 视频任务 #{r.seq}（内部ID: {r.task_id}）",
            f"- 状态: {r.status_label()}" + (f" ({r.progress}%)" if r.progress > 0 else ""),
            f"- 模型: {r.model}",
            f"- 参数: {r.seconds}s · {r.size}"
            + (f" · 预设:{r.preset}" if r.preset else "")
            + (f" · 参考图:{r.image_count}张" if r.image_count > 0 else ""),
            f"- 耗时: {r.elapsed_seconds()}s",
            f"- 完整提示词:\n{prompt_preview}",
        ]
        if r.video_id:
            lines.append(f"- 远端 ID: {r.video_id}")
        if r.has_local_file():
            lines.append("- 本地缓存: 已保留（/取视频 可秒发）")
        if r.error:
            lines.append(f"- 备注/错误: {r.error}")
        return "\n".join(lines)

    def format_ephemeral_llm_context(self, session_key: str, limit: int = 3) -> str:
        """Compact recent task status for ephemeral injection into LLM system prompt."""
        items = self.list_session_tasks(session_key, limit=limit)
        if not items:
            return ""
        parts = []
        for r in items:
            prog = f"({r.progress}%)" if r.status == "running" and r.progress > 0 else ""
            parts.append(
                f"#{r.seq}[{r.status_label()}{prog} {r.model.split('/')[-1]} {r.seconds}s {r.size}: {r.short_prompt(24)}]"
            )
        return "最近视频任务: " + "；".join(parts)

    async def cancel_all(self) -> None:
        tasks = list(self._runtime_tasks.values())
        for t in tasks:
            if not t.done():
                t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._runtime_tasks.clear()

    def _trim(self) -> None:
        if len(self._records) <= self.history_limit:
            return
        active = [r for r in self._records if r.status in ACTIVE_STATUSES]
        terminal = [r for r in self._records if r.status not in ACTIVE_STATUSES]
        keep_terminal = max(0, self.history_limit - len(active))
        kept = terminal[-keep_terminal:] + active
        kept.sort(key=lambda r: r.seq)
        self._records = kept

    def _load(self) -> None:
        if not self.persistence_file or not self.persistence_file.is_file():
            return
        try:
            raw = json.loads(self.persistence_file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            self._next_seq = max(1, int(raw.get("next_seq", 1)))
            loaded: list[VideoTaskRecord] = []
            for item in raw.get("records", []):
                if not isinstance(item, dict):
                    continue
                rec = VideoTaskRecord.from_dict(item)
                if rec.status in ACTIVE_STATUSES:
                    rec.status = "interrupted" if rec.video_id else "failed"
                    rec.error = (
                        "AstrBot 重启中断了后台等待，可发 /取视频 恢复"
                        if rec.video_id
                        else "AstrBot 重启中断"
                    )
                loaded.append(rec)
            self._records = loaded[-self.history_limit :]
            if self._records:
                self._next_seq = max(self._next_seq, max(r.seq for r in self._records) + 1)
        except Exception as exc:
            logger.warning("[magpie_video] 加载历史视频任务失败（将忽略）: %s", exc)

    def _save(self) -> None:
        if not self.persistence_file:
            return
        try:
            self.persistence_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "next_seq": self._next_seq,
                "records": [r.to_dict() for r in self._records],
            }
            tmp_path = self.persistence_file.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_path.replace(self.persistence_file)
        except Exception as exc:
            logger.warning("[magpie_video] 持久化视频任务失败: %s", exc)
