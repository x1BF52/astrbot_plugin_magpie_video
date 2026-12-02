"""LLM callable FunctionTool definitions for Magpie video generation.

Uses proper AstrBot FunctionTool[AstrAgentContext] subclasses with Draft 2020-12
JSON Schemas, tolerant parameter coercion, structured JSON return payloads, and
a built-in skill guide reader so the LLM can always load screenplay & model
prompt instructions regardless of sandbox/filesystem permissions.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import FunctionTool, ToolExecResult
from astrbot.core.astr_agent_context import AstrAgentContext
from pydantic import Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

SKILL_DIR = Path(__file__).parent / "skills" / "magpie-video-generation"

_SIZE_ALIAS_MAP: dict[str, str] = {
    "横屏": "16:9",
    "宽屏": "16:9",
    "横向": "16:9",
    "landscape": "16:9",
    "horizontal": "16:9",
    "widescreen": "16:9",
    "竖屏": "9:16",
    "竖向": "9:16",
    "短视频": "9:16",
    "抖音": "9:16",
    "portrait": "9:16",
    "vertical": "9:16",
    "方图": "1:1",
    "方形": "1:1",
    "正方形": "1:1",
    "square": "1:1",
    "480p": "854x480",
    "720p": "1280x720",
    "1080p": "1920x1080",
}

_RATIO_OR_RES_RE = re.compile(r"^(?:\d{1,2}:\d{1,2}|\d{3,4}[xX×\*]\d{3,4})$")
_SECONDS_EXTRACT_RE = re.compile(r"(\d+(?:\.\d+)?)")


def extract_event(context: ContextWrapper[AstrAgentContext] | dict[str, Any] | Any) -> Any:
    """Extract AstrMessageEvent from different AstrBot tool context wrappers."""
    wrapped = getattr(context, "context", None)
    if event := getattr(wrapped, "event", None):
        return event
    if event := getattr(context, "event", None):
        return event
    if isinstance(context, dict):
        return context.get("event")
    return None


def coerce_bool(raw: Any, default: bool = False) -> bool:
    """Safely coerce loose LLM boolean representations."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return raw != 0
    s = str(raw).strip().lower()
    if s in {"true", "1", "yes", "y", "on", "是"}:
        return True
    if s in {"false", "0", "no", "n", "off", "否", ""}:
        return False
    return default


def coerce_seconds(raw: Any) -> int | None:
    """Coerce integer/float/'5s'/'6秒'/None into an int or None."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = int(round(raw))
        return val if val > 0 else None
    s = str(raw).strip()
    if not s or s.lower() in {"default", "auto", "none", "null", "不指定"}:
        return None
    m = _SECONDS_EXTRACT_RE.search(s)
    if not m:
        return None
    val = int(round(float(m.group(1))))
    return val if val > 0 else None


def normalize_size(raw: Any) -> str | None:
    """Normalize aspect ratio, resolution, or Chinese/English orientation alias."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() in {"default", "auto", "none", "null", "不指定"}:
        return None
    s = s.replace("：", ":").replace("×", "x").replace("*", "x").replace("X", "x")
    low = s.lower()
    if low in _SIZE_ALIAS_MAP:
        return _SIZE_ALIAS_MAP[low]
    if _RATIO_OR_RES_RE.match(s):
        return s.lower()
    return s


def normalize_string_items(raw: Any) -> list[str]:
    """Normalize a string or list of strings into clean non-empty items."""
    if raw is None:
        return []
    if isinstance(raw, str):
        s = raw.strip()
        return [s] if s else []
    if isinstance(raw, (list, tuple, set)):
        return [str(x).strip() for x in raw if x is not None and str(x).strip()]
    return []


def _json_result(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def read_skill_guide(topic: str = "overview") -> str:
    """Read bundled SKILL.md and reference guides directly from the plugin directory."""
    clean = (topic or "overview").strip().lower()
    files_map = {
        "overview": [SKILL_DIR / "SKILL.md"],
        "skill": [SKILL_DIR / "SKILL.md"],
        "screenplay": [SKILL_DIR / "references" / "screenplay-and-storyboard.md"],
        "storyboard": [SKILL_DIR / "references" / "screenplay-and-storyboard.md"],
        "kling": [SKILL_DIR / "references" / "kling-v3.md"],
        "kling-v3": [SKILL_DIR / "references" / "kling-v3.md"],
        "minimax": [SKILL_DIR / "references" / "minimax-h3.md"],
        "minimax-h3": [SKILL_DIR / "references" / "minimax-h3.md"],
        "h3": [SKILL_DIR / "references" / "minimax-h3.md"],
        "all": [
            SKILL_DIR / "SKILL.md",
            SKILL_DIR / "references" / "screenplay-and-storyboard.md",
            SKILL_DIR / "references" / "kling-v3.md",
            SKILL_DIR / "references" / "minimax-h3.md",
        ],
    }
    targets = files_map.get(clean)
    if not targets:
        return _json_result(
            {
                "ok": False,
                "error": f"不支持的 topic: {topic}",
                "available_topics": ["overview", "screenplay", "kling", "minimax", "all"],
            }
        )

    sections: list[str] = []
    for path in targets:
        if path.is_file():
            sections.append(path.read_text(encoding="utf-8").strip())
        else:
            sections.append(f"[缺失文件: {path.name}]")
    return "\n\n---\n\n".join(sections)


@pydantic_dataclass
class GenerateVideoTool(FunctionTool[AstrAgentContext]):
    """Submit a text-to-video or image-to-video generation job to Magpie /v1/videos."""

    name: str = "generate_video"
    description: str = (
        "提交异步视频生成任务（支持文生视频、首帧图生视频、多图参考与多镜头短片）。"
        "调用前应先像导演一样自主规划逐秒分镜、画面布局、镜头走向、原创台词时机与音效，"
        "并在用户未指定时按剧本内容自主选择最合适的 model、seconds 和 size。"
        "注意双层防风控：既不直写版权 IP/明星名（防 1026），也不做 1:1 撞脸描写（防 1027 输出审核），应做原创视觉重构。"
        "后台纯主动推送无超时，返回 ok=true 后简短汇报编号、参数与分镜摘要即可，严禁重复调用。"
    )
    parameters: dict[str, Any] = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": (
                        "必填。高精度导演级视频脚本（推荐英文镜头描述，中文台词保留原文加引号）。"
                        "必须写清：[角色/物体视觉锚点] + 按秒切片分镜（如 Shot 1 (0-3s) / Shot 2 (3-6s)...，每镜含前中后景画面布局、完整运镜轨迹、物理微动作、精确到秒的台词/语气及同步音效）+ 光影与整体声景。"
                        "严格控制长度：Kling v3 不超 2500 字符（建议 1200-2000），MiniMax H3 不超 2000 字符（建议 900-1600）。禁止空洞懒词与版权 IP 直写/撞脸。"
                    ),
                },
                "seconds": {
                    "type": "integer",
                    "description": (
                        "视频时长（整数秒，1-15）。用户未指定时，请根据你设计的剧本主动选择："
                        "单镜微动 5-6s、二段式反转 8-10s、完整 3-5 镜头短片/含台词 12-15s（MiniMax H3 需 4-15s，Kling v3 需 3-15s）。"
                    ),
                    "minimum": 1,
                    "maximum": 15,
                },
                "size": {
                    "type": "string",
                    "description": (
                        "画面比例或分辨率（16:9、9:16、1:1、4:3、3:4、3:2、2:3、1280x720，亦支持 横屏/竖屏/方形）。"
                        "用户未指定时，按剧本构图主动选择：宏大场景/双人对峙选 16:9，天降纵深/单人近景/短视频选 9:16。"
                    ),
                },
                "model": {
                    "type": "string",
                    "description": (
                        "视频模型 ID 或关键词（kling、minimax、workbuddy-ai、可灵、海螺）。"
                        "用户未指定时按剧本主动选择：多镜头快切/奇幻动作/多句对白优先选 kling，单镜氛围/细腻声景选 minimax。"
                    ),
                },
                "preset": {
                    "type": "string",
                    "description": "可选。已配置的风格/运镜预设名称，不指定可省略。",
                },
                "use_images": {
                    "type": "boolean",
                    "description": "是否自动读取当前消息附带或引用消息中的图片用于图生视频，默认 true。",
                    "default": True,
                },
                "use_context_images": {
                    "type": "boolean",
                    "description": "当用户提到“刚才那张图/上面那张图”且本条未附带图片时设为 true，自动从会话近期图片缓存取图；纯文生视频保持 false。",
                    "default": False,
                },
                "reference_images": {
                    "type": "array",
                    "description": "可选。显式传入的外部参考图 http(s) 或 data: URL 列表。",
                    "items": {"type": "string"},
                },
            },
            "required": ["prompt"],
        }
    )

    plugin: Any = None

    async def call(
        self, context: ContextWrapper[AstrAgentContext], **kwargs: Any
    ) -> ToolExecResult:
        plugin = self.plugin
        if not plugin:
            return _json_result({"ok": False, "error": "插件未初始化"})

        if not bool(plugin.config.get("enable_llm_tool", True)):
            return _json_result(
                {
                    "ok": False,
                    "error": "管理员已关闭自然语言视频生成工具，请提示用户使用 /视频 指令。",
                }
            )

        event = extract_event(context)
        if not event:
            return _json_result({"ok": False, "error": "无法从工具上下文获取当前消息事件"})

        prompt = str(kwargs.get("prompt") or "").strip()
        seconds = coerce_seconds(kwargs.get("seconds"))
        size = normalize_size(kwargs.get("size"))
        model = str(kwargs.get("model") or "").strip() or None
        preset = str(kwargs.get("preset") or "").strip() or None
        use_images = coerce_bool(kwargs.get("use_images"), default=True)
        use_context_images = coerce_bool(kwargs.get("use_context_images"), default=False)
        extra_refs = normalize_string_items(kwargs.get("reference_images"))

        try:
            rec, submitted_now = await plugin.submit_video_job(
                event,
                prompt=prompt,
                seconds=seconds,
                size=size,
                model=model,
                preset=preset,
                use_images=use_images,
                use_context_images=use_context_images,
                extra_reference_images=extra_refs,
            )
        except Exception as exc:
            logger.error("[magpie_video] LLM 工具 generate_video 失败: %s", exc)
            return _json_result(
                {
                    "ok": False,
                    "error": str(exc),
                    "received_params": {
                        "seconds": seconds,
                        "size": size,
                        "model": model,
                        "preset": preset,
                    },
                }
            )

        return _json_result(
            {
                "ok": True,
                "status": rec.status,
                "submitted_to_remote": submitted_now,
                "task_seq": rec.seq,
                "task_id": rec.task_id,
                "video_id": rec.video_id,
                "effective_params": {
                    "model": rec.model,
                    "seconds": rec.seconds,
                    "size": rec.size,
                    "preset": rec.preset,
                    "image_count": rec.image_count,
                    "image_mode": rec.image_mode(),
                },
                "prompt_used": rec.prompt[:800] + ("…" if len(rec.prompt) > 800 else ""),
                "delivery_mode": "proactive",
                "instruction": (
                    "视频任务已受理，后台将持续等待直到生成完成并主动发送 MP4 到当前聊天（不会超时中断）。"
                    "请简明回报任务编号、实际生效的模型/时长/画幅，以及你设计的逐秒镜头布局、运镜与台词摘要；严禁重复调用 generate_video。"
                ),
            }
        )


@pydantic_dataclass
class ManageVideoTasksTool(FunctionTool[AstrAgentContext]):
    """Inspect, cancel, or re-send video generation tasks in the current session."""

    name: str = "manage_video_tasks"
    description: str = (
        "查询、取消或补发当前聊天的视频生成任务。"
        "用户询问视频进度、要求取消或要求再发一遍时调用，不要重新提交 generate_video。"
    )
    parameters: dict[str, Any] = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "status", "cancel", "fetch"],
                    "description": "操作类型：list（列出近期任务）、status（查单个任务详情）、cancel（取消任务）、fetch（立即拉取/重发视频）。",
                    "default": "list",
                },
                "task_ref": {
                    "type": "string",
                    "description": "可选。任务短编号（如 '1'）、内部 ID 或 video_id；留空默认操作本会话最近一条任务。",
                    "default": "",
                },
            },
            "required": ["action"],
        }
    )

    plugin: Any = None

    async def call(
        self, context: ContextWrapper[AstrAgentContext], **kwargs: Any
    ) -> ToolExecResult:
        plugin = self.plugin
        if not plugin:
            return _json_result({"ok": False, "error": "插件未初始化"})

        event = extract_event(context)
        if not event:
            return _json_result({"ok": False, "error": "无法获取当前消息事件"})

        action = str(kwargs.get("action") or "list").strip().lower()
        task_ref = str(kwargs.get("task_ref") or "").strip()
        session_key = plugin._session_key(event)

        if action == "list":
            items = plugin.task_manager.list_session_tasks(session_key, limit=8)
            return _json_result(
                {
                    "ok": True,
                    "action": "list",
                    "count": len(items),
                    "tasks": [r.to_summary_dict() for r in items],
                }
            )

        rec = plugin.task_manager.resolve_task(session_key, task_ref)
        if not rec:
            return _json_result(
                {
                    "ok": False,
                    "action": action,
                    "error": f"未找到匹配的视频任务（参考标识: {task_ref or '最近一条'}）。",
                }
            )

        if action == "status":
            return _json_result(
                {
                    "ok": True,
                    "action": "status",
                    "task": rec.to_summary_dict(),
                }
            )

        if action == "cancel":
            ok, msg = plugin.task_manager.cancel_task(rec)
            return _json_result(
                {
                    "ok": ok,
                    "action": "cancel",
                    "task_seq": rec.seq,
                    "message": msg,
                }
            )

        if action == "fetch":
            ok, msg = await plugin.fetch_and_deliver_record(event, rec)
            return _json_result(
                {
                    "ok": ok,
                    "action": "fetch",
                    "task_seq": rec.seq,
                    "status": rec.status,
                    "message": msg,
                }
            )

        return _json_result(
            {
                "ok": False,
                "error": f"不支持的 action: {action}，请使用 list / status / cancel / fetch。",
            }
        )


@pydantic_dataclass
class GetVideoScriptGuideTool(FunctionTool[AstrAgentContext]):
    """Load bundled video screenplay, storyboard, and Kling v3 / MiniMax H3 prompt guides."""

    name: str = "get_video_script_guide"
    description: str = (
        "读取本插件内置的视频编剧、分镜设计与模型专属提示词手册（SKILL.md 与 references）。"
        "当需要写视频剧本/分镜脚本、编写 Kling v3 多镜头或 MiniMax H3 声画同步提示词、"
        "或文件系统无法直接读取 SKILL.md 时调用本工具。"
    )
    parameters: dict[str, Any] = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "enum": ["overview", "screenplay", "kling", "minimax", "all"],
                    "description": (
                        "要读取的手册主题：overview（总览 SKILL.md）、screenplay（短片编剧与分镜设计）、"
                        "kling（Kling v3 多镜头与对白语法）、minimax（MiniMax H3 声画语法）、all（全部）。"
                    ),
                    "default": "overview",
                }
            },
            "required": [],
        }
    )

    plugin: Any = None

    async def call(
        self, context: ContextWrapper[AstrAgentContext], **kwargs: Any
    ) -> ToolExecResult:
        del context
        topic = str(kwargs.get("topic") or "overview").strip().lower()
        return read_skill_guide(topic)


def sync_tool_schemas(plugin: Any, generate_tool: GenerateVideoTool) -> None:
    """Enrich generate_video tool parameter descriptions with current configured models and presets."""
    props = generate_tool.parameters.get("properties", {})
    models = plugin._available_models()
    default_m = plugin._resolve_model(None)
    if "model" in props and models:
        props["model"]["description"] = (
            f"可选。视频模型 ID 或关键词（如 kling、minimax、workbuddy-ai、可灵、海螺）。"
            f"当前默认: {default_m}；可用列表: {', '.join(models)}。"
        )
    presets = plugin._get_presets()
    if "preset" in props:
        if presets:
            props["preset"]["description"] = (
                f"可选。已配置的风格/运镜预设名称。当前可用预设: {', '.join(presets.keys())}。"
            )
        else:
            props["preset"]["description"] = "可选。视频风格/运镜预设名称（当前未配置预设，可留空）。"
