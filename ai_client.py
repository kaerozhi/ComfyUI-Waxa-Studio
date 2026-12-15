"""AI API client & settings manager for Waxa Studio (v0.8.0).

Supports any OpenAI-compatible ``/chat/completions`` endpoint (OpenAI, DeepSeek,
Qwen/DashScope, OpenRouter, Ollama, LM Studio, vLLM, etc.) with API keys stored
in ``<user_dir>/default/comfyui-waxa-tools/ai_settings.json`` (never sent back
to the browser).
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import aiohttp

try:
    from . import studio_db, waxa_common
except ImportError:  # standalone / tests
    import studio_db  # type: ignore
    import waxa_common  # type: ignore


SETTINGS_FILENAME = "ai_settings.json"

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    "qwen": {"label": "通义千问 (DashScope)", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
    "ollama": {"label": "Ollama (本地)", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b"},
    "custom": {"label": "自定义 OpenAI 兼容", "base_url": "", "model": ""},
}

DEFAULT_SYSTEM_PROMPT = (
    "你是 Waxa Studio 的 AI 创作助手，服务于短剧、动画、分镜与多媒体创作。"
    "根据用户的灵感描述与参考附件，判断其创作意图（image 生图 / video 生视频 / audio 配音音效 / script 分镜脚本 / note 灵感记录），"
    "并给出直接可用的创作方案：若偏向分镜脚本，请输出精炼的幕/场/镜结构；若偏向生图/生视频，请输出中英文对照的高质量提示词；"
    "回答保持简洁、可执行，不要空泛客套。"
)


def _settings_dir() -> str:
    return os.path.join(waxa_common.user_dir(), "default", "comfyui-waxa-tools")


def _settings_path() -> str:
    return os.path.join(_settings_dir(), SETTINGS_FILENAME)


def _mask_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:4]}…{k[-4:]}"


def load_settings() -> dict[str, Any]:
    data: dict[str, Any] = {
        "provider": "openai",
        "base_url": os.environ.get("WAXA_AI_BASE_URL", "").strip() or PROVIDER_PRESETS["openai"]["base_url"],
        "api_key": os.environ.get("WAXA_AI_API_KEY", "").strip() or os.environ.get("OPENAI_API_KEY", "").strip(),
        "model": os.environ.get("WAXA_AI_MODEL", "").strip() or PROVIDER_PRESETS["openai"]["model"],
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
    }
    path = _settings_path()
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                for k in ("provider", "base_url", "api_key", "model", "system_prompt"):
                    val = raw.get(k)
                    if isinstance(val, str) and val.strip():
                        data[k] = val.strip()
        except Exception:  # noqa: BLE001
            pass
    return data


def public_settings() -> dict[str, Any]:
    s = load_settings()
    key = s.get("api_key") or ""
    provider = s.get("provider") or "openai"
    base_url = s.get("base_url") or ""
    # Local Ollama doesn't require an API key
    is_configured = bool(base_url and s.get("model") and (key or provider == "ollama" or "127.0.0.1" in base_url or "localhost" in base_url))
    return {
        "provider": provider,
        "base_url": base_url,
        "model": s.get("model") or "",
        "has_key": bool(key),
        "key_hint": _mask_key(key),
        "configured": is_configured,
        "system_prompt": s.get("system_prompt") or DEFAULT_SYSTEM_PROMPT,
        "presets": PROVIDER_PRESETS,
    }


def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    cur = load_settings()
    provider = str(payload.get("provider") or cur.get("provider") or "custom").strip()
    base_url = str(payload.get("base_url") if "base_url" in payload else cur.get("base_url") or "").strip().rstrip("/")
    model = str(payload.get("model") if "model" in payload else cur.get("model") or "").strip()
    system_prompt = str(payload.get("system_prompt") if "system_prompt" in payload else cur.get("system_prompt") or DEFAULT_SYSTEM_PROMPT).strip()

    api_key = cur.get("api_key") or ""
    if payload.get("clear_key"):
        api_key = ""
    elif isinstance(payload.get("api_key"), str) and payload["api_key"].strip():
        api_key = payload["api_key"].strip()

    out = {
        "provider": provider,
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "system_prompt": system_prompt or DEFAULT_SYSTEM_PROMPT,
    }
    os.makedirs(_settings_dir(), exist_ok=True)
    with open(_settings_path(), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
    return public_settings()


def _build_project_context(project_id: str) -> str:
    """Build a compact, token-efficient summary of a project's episodes, assets, and docs."""
    try:
        proj = studio_db.get_project_full(project_id)
    except Exception:  # noqa: BLE001
        return ""
    if not proj:
        return ""

    lines = [
        f"当前关联项目：《{proj.get('title', '')}》（画幅 {proj.get('aspect_ratio', '16:9')}）",
    ]
    if proj.get("style"):
        lines.append(f"- 风格设定：{str(proj['style'])[:120]}")
    if proj.get("description"):
        lines.append(f"- 项目简介：{str(proj['description'])[:200]}")

    eps = proj.get("episodes") or []
    if eps:
        ep_txt = "、".join(f"{e.get('code', '')} {e.get('title', '')}".strip() for e in eps[:6])
        lines.append(f"- 已有单集（共{len(eps)}集）：{ep_txt}")

    assets = proj.get("assets") or []
    if assets:
        asset_txt = "、".join(f"[{a.get('type', 'asset')}] {a.get('name', '')}" for a in assets[:10])
        lines.append(f"- 已有项目资产/设定（共{len(assets)}项）：{asset_txt}")

    docs = proj.get("documents") or []
    if docs:
        doc_txt = "、".join(f"《{d.get('title', '')}》" for d in docs[:5])
        lines.append(f"- 已有文档/脚本：{doc_txt}")

    return "\n".join(lines)


async def chat_complete(
    prompt: str,
    *,
    attachments: list[dict[str, Any]] | None = None,
    history: list[dict[str, str]] | None = None,
    project_id: str = "",
    model_override: str = "",
    thinking: bool = False,
) -> dict[str, Any]:
    """Call the configured OpenAI-compatible chat endpoint and return structured reply."""
    settings = load_settings()
    pub = public_settings()
    parsed = studio_db.interpret_creation_intent(prompt, attachments)

    if not pub["configured"]:
        return {
            "ok": False,
            "configured": False,
            "error": "ai_not_configured",
            "message": "尚未配置 AI API（请在左侧 Settings 或 Tools 中填入 Base URL、API Key 与模型名称）。",
            **parsed,
        }

    base_url = settings["base_url"].rstrip("/")
    endpoint = f"{base_url}/chat/completions" if not base_url.endswith("/chat/completions") else base_url

    user_parts = [prompt.strip()]
    if attachments:
        att_lines = [f"- [{a.get('kind', 'file')}] {a.get('name', 'unnamed')}" for a in attachments if isinstance(a, dict)]
        if att_lines:
            user_parts.append("附带参考素材：\n" + "\n".join(att_lines))
    if project_id:
        ctx = _build_project_context(project_id)
        if ctx:
            user_parts.append(ctx)

    chosen_model = (model_override or settings["model"] or "").strip()
    sys_prompt = settings.get("system_prompt") or DEFAULT_SYSTEM_PROMPT
    if thinking:
        sys_prompt += "\n请先进行充分的创作推演与结构拆解，再给出完整、细致的最终方案。"

    messages: list[dict[str, str]] = [
        {"role": "system", "content": sys_prompt},
    ]
    for h in (history or [])[-8:]:
        if isinstance(h, dict) and h.get("role") in ("user", "assistant") and h.get("content"):
            messages.append({"role": h["role"], "content": str(h["content"])})
    messages.append({"role": "user", "content": "\n\n".join(p for p in user_parts if p)})

    headers = {"Content-Type": "application/json"}
    if settings.get("api_key"):
        headers["Authorization"] = f"Bearer {settings['api_key']}"

    body = {
        "model": chosen_model,
        "messages": messages,
        "temperature": 0.5 if thinking else 0.7,
    }

    timeout = aiohttp.ClientTimeout(total=60)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(endpoint, headers=headers, json=body) as resp:
                raw_text = await resp.text()
                if resp.status >= 400:
                    return {
                        "ok": False,
                        "configured": True,
                        "error": f"http_{resp.status}",
                        "message": f"AI 接口返回错误 ({resp.status})：{raw_text[:300]}",
                        **parsed,
                    }
                data = json.loads(raw_text)
    except Exception as err:  # noqa: BLE001
        return {
            "ok": False,
            "configured": True,
            "error": "request_failed",
            "message": f"请求 AI 接口失败：{err}",
            **parsed,
        }

    reply = ""
    try:
        reply = str(data["choices"][0]["message"]["content"] or "").strip()
    except Exception:  # noqa: BLE001
        reply = ""

    # Clean up optional <think> blocks from reasoning models
    reply_clean = re.sub(r"<think>[\s\S]*?</think>", "", reply).strip() or reply

    return {
        "ok": True,
        "configured": True,
        "model": settings["model"],
        "reply": reply_clean,
        **parsed,
    }


async def test_connection() -> dict[str, Any]:
    res = await chat_complete("请回复 OK，不要输出其他内容。")
    if not res.get("ok"):
        return res
    return {"ok": True, "configured": True, "model": res.get("model"), "reply": res.get("reply", "")[:80]}
