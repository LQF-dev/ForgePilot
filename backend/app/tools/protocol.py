"""Reassemble fragmented tool requests and pair results with upstream call IDs."""

import json
from typing import Any
from uuid import UUID

from app.tools.executor import execute
from app.tools.registry import REGISTRY


class Round:
    def __init__(self, claude: bool) -> None:
        self.claude = claude
        self.calls: dict[int, dict[str, Any]] = {}
        self.content = ""
        self.reasoning = ""

    def collect(self, event: dict[str, Any]) -> None:
        if self.claude:
            if event["type"] == "content_block_start":
                block = event["content_block"]
                if block["type"] == "tool_use":
                    self.calls[event["index"]] = {
                        "id": block["id"],
                        "name": block["name"],
                        "args": "",
                    }
            elif (
                event["type"] == "content_block_delta"
                and event["delta"]["type"] == "input_json_delta"
            ):
                self.calls[event["index"]]["args"] += event["delta"]["partial_json"]
        else:
            for choice in event.get("choices", []):
                delta = choice["delta"]
                self.reasoning += delta.get("reasoning_content") or ""
                for part in delta.get("tool_calls") or []:
                    call = self.calls.setdefault(part["index"], {"args": ""})
                    if part.get("id"):
                        call["id"] = part["id"]
                    if part.get("extra_content"):
                        call["extra_content"] = part["extra_content"]
                    function = part.get("function") or {}
                    if function.get("name"):
                        call["name"] = function["name"]
                    call["args"] += function.get("arguments") or ""
        if len(self.calls) > 8 or any(len(c["args"]) > 2048 for c in self.calls.values()):
            raise ValueError("工具请求过大")

    def followup(self, tid: UUID) -> list[dict[str, Any]]:
        calls = list(self.calls.values())
        ids = [c["id"] for c in calls]
        if not all(isinstance(i, str) and i for i in ids) or len(ids) != len(set(ids)):
            raise ValueError("工具调用 ID 无效")
        requests = [(c["name"], json.loads(c["args"])) for c in calls]
        # Enforce the same read-only boundary even for unsolicited model tool calls.
        if any(name not in REGISTRY for name, _ in requests):
            raise ValueError("通用对话仅允许查询工具")
        results = execute(tid, requests)
        outputs = [json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in results]
        if self.claude:
            blocks: list[dict[str, Any]] = []
            if self.content:
                blocks.append({"type": "text", "text": self.content})
            blocks.extend(
                {"type": "tool_use", "id": c["id"], "name": name, "input": args}
                for c, (name, args) in zip(calls, requests, strict=True)
            )
            return [
                {"role": "assistant", "content": blocks},
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": i, "content": out}
                        for i, out in zip(ids, outputs, strict=True)
                    ],
                },
            ]
        assistant: dict[str, Any] = {
            "role": "assistant",
            "content": self.content or None,
            "tool_calls": [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": c["name"], "arguments": c["args"]},
                    **({"extra_content": c["extra_content"]} if "extra_content" in c else {}),
                }
                for c in calls
            ],
        }
        if self.reasoning:
            assistant["reasoning_content"] = self.reasoning
        return [
            assistant,
            *[
                {"role": "tool", "tool_call_id": i, "content": out}
                for i, out in zip(ids, outputs, strict=True)
            ],
        ]
