"""Amazon Bedrock Runtime client wrapper.

Supports both:
- Standard AWS IAM credentials (AWS_ACCESS_KEY_ID + AWS_SECRET_ACCESS_KEY)
- Amazon Bedrock API Keys (AWS_BEARER_TOKEN_BEDROCK / BEDROCK_API_KEY)
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import Any

import boto3
from botocore.config import Config as BotoConfig

import app.config as cfg

_BEDROCK_BOTO = BotoConfig(retries={"max_attempts": 2}, connect_timeout=10, read_timeout=60)


class BedrockConfigError(RuntimeError):
    """Raised when Bedrock model ID or AWS credentials are not configured."""


def _is_placeholder(value: str | None) -> bool:
    return not value or value.strip() in {"", "REPLACE_ME"}


def build_bedrock_client():
    """Create a configured boto3 bedrock-runtime client."""
    model_id = cfg.BEDROCK_MODEL_ID
    region = cfg.BEDROCK_REGION or cfg.AWS_REGION

    if _is_placeholder(model_id):
        raise BedrockConfigError("BEDROCK_MODEL_ID is missing. Set it in .env.")
    if _is_placeholder(region):
        raise BedrockConfigError("BEDROCK_REGION / AWS_REGION is missing. Set it in .env.")

    # Option B: Bedrock API Key (bearer token)
    if not _is_placeholder(cfg.AWS_BEARER_TOKEN_BEDROCK):
        os.environ["AWS_BEARER_TOKEN_BEDROCK"] = cfg.AWS_BEARER_TOKEN_BEDROCK
        return boto3.client("bedrock-runtime", region_name=region, config=_BEDROCK_BOTO)

    # Option A: IAM Access Key + Secret Key
    if _is_placeholder(cfg.AWS_ACCESS_KEY_ID) or _is_placeholder(cfg.AWS_SECRET_ACCESS_KEY):
        raise BedrockConfigError(
            "Bedrock credentials not configured. Set AWS_ACCESS_KEY_ID + AWS_SECRET_ACCESS_KEY "
            "(or AWS_BEARER_TOKEN_BEDROCK) in .env."
        )

    session = boto3.Session(
        aws_access_key_id=cfg.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=cfg.AWS_SECRET_ACCESS_KEY,
        aws_session_token=cfg.AWS_SESSION_TOKEN,
        region_name=region,
    )
    return session.client("bedrock-runtime", region_name=region, config=_BEDROCK_BOTO)


def _fallback_tool_config_from_messages(messages: list[dict]) -> dict | None:
    """Build minimal toolConfig if messages contain toolUse/toolResult and caller passed tool_config=None."""
    has_tool_blocks = False
    names: list[str] = []
    for msg in messages:
        for block in (msg.get("content") or []):
            if not isinstance(block, dict):
                continue
            if "toolUse" in block:
                has_tool_blocks = True
                name = str((block["toolUse"] or {}).get("name") or "").strip()
                if name and name not in names:
                    names.append(name)
            elif "toolResult" in block:
                has_tool_blocks = True
    if not has_tool_blocks:
        return None
    if not names:
        names = ["kubectl_inspect"]
    return {
        "tools": [
            {"toolSpec": {"name": n, "description": "Read-only tool", "inputSchema": {"json": {"type": "object"}}}}
            for n in names
        ]
    }


def _build_converse_kwargs(
    messages: list[dict],
    system_prompt: str,
    tool_config: dict | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "modelId": cfg.BEDROCK_MODEL_ID,
        "messages": messages,
        "system": [{"text": system_prompt}],
        "inferenceConfig": {
            "maxTokens": max(cfg.BEDROCK_MAX_TOKENS, 4096),
            "temperature": 1.0,
        },
        "additionalModelRequestFields": {
            "thinking": {"type": "enabled", "budget_tokens": 1024}
        },
    }
    effective_tc = tool_config or _fallback_tool_config_from_messages(messages)
    if effective_tc:
        kwargs["toolConfig"] = effective_tc
    return kwargs


def converse(
    client: Any,
    messages: list[dict],
    system_prompt: str,
    tool_config: dict | None = None,
) -> dict:
    """Call Amazon Bedrock Converse API."""
    return client.converse(**_build_converse_kwargs(messages, system_prompt, tool_config))


def converse_stream(
    client: Any,
    messages: list[dict],
    system_prompt: str,
    tool_config: dict | None = None,
    on_text_delta: Callable[[str], None] | None = None,
) -> dict:
    """Stream Bedrock ConverseStream deltas live and return a normalized converse() response."""
    if on_text_delta is None or not hasattr(client, "converse_stream"):
        return converse(client, messages, system_prompt, tool_config=tool_config)

    kwargs = _build_converse_kwargs(messages, system_prompt, tool_config)

    resp = client.converse_stream(**kwargs)
    event_stream = resp.get("stream") if isinstance(resp, dict) else None
    if event_stream is None:
        return converse(client, messages, system_prompt, tool_config=tool_config)

    content_blocks: list[dict] = []
    open_blocks: dict[int, dict] = {}
    stop_reason = "end_turn"

    for ev in event_stream:
        if "contentBlockStart" in ev:
            blk = ev["contentBlockStart"]
            idx = int(blk.get("contentBlockIndex", 0))
            start = blk.get("start") or {}
            if "toolUse" in start:
                tu = start["toolUse"]
                open_blocks[idx] = {
                    "type": "toolUse",
                    "toolUseId": tu.get("toolUseId", ""),
                    "name": tu.get("name", ""),
                    "input_buf": "",
                }
            else:
                open_blocks[idx] = {"type": "text", "text": ""}
        elif "contentBlockDelta" in ev:
            blk = ev["contentBlockDelta"]
            idx = int(blk.get("contentBlockIndex", 0))
            delta = blk.get("delta") or {}
            cur = open_blocks.setdefault(idx, {"type": "text", "text": ""})
            if "text" in delta:
                chunk = str(delta["text"])
                cur["text"] = cur.get("text", "") + chunk
                if chunk:
                    on_text_delta(chunk)
            elif "toolUse" in delta:
                cur["input_buf"] = cur.get("input_buf", "") + str(delta["toolUse"].get("input", ""))
        elif "contentBlockStop" in ev:
            idx = int(ev["contentBlockStop"].get("contentBlockIndex", 0))
            cur = open_blocks.pop(idx, None)
            if not cur:
                continue
            if cur["type"] == "toolUse":
                raw_in = cur.get("input_buf", "").strip()
                try:
                    parsed_in = json.loads(raw_in) if raw_in else {}
                except json.JSONDecodeError:
                    parsed_in = {}
                content_blocks.append(
                    {
                        "toolUse": {
                            "toolUseId": cur["toolUseId"],
                            "name": cur["name"],
                            "input": parsed_in,
                        }
                    }
                )
            elif cur.get("text"):
                content_blocks.append({"text": cur["text"]})
        elif "messageStop" in ev:
            stop_reason = str(ev["messageStop"].get("stopReason") or "end_turn")

    # Flush any block without an explicit stop event
    for idx in sorted(open_blocks):
        cur = open_blocks[idx]
        if cur["type"] == "text" and cur.get("text"):
            content_blocks.append({"text": cur["text"]})

    return {
        "output": {"message": {"role": "assistant", "content": content_blocks}},
        "stopReason": stop_reason,
    }
