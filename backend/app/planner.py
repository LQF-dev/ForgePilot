"""Legacy serial plan format. New chat requests use command_router."""

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app import forms
from app.inputs.schemas import Kind
from app.tools.demo import WORDS


class Proposal(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    source: int
    depends_on: int
    op: Literal["query", "navigate", "edit", "unsupported"]
    kind: Kind


class Plan(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    steps: list[Proposal] = Field(min_length=2, max_length=8)


READ = "查询|查一下|查一查|查看|查找|查|回查|复查|看看|核实|核对一下"
PAGE = "打开|切换|切到|进入|跳转|定位|高亮|选中|筛选|过滤|只看|找到|清除筛选|选择月份"
EDIT = "预填|填写|填入|填成|填为|填上|填|编辑|改为|改成|调到|设为|调整为|修改"
VERB = f"{READ}|{PAGE}|{EDIT}"


def split(q: str) -> list[str]:
    if not re.search(VERB, q) or re.search("如何|怎么|为什么|是否|能否解释", q):
        return []
    # Combine the open-editor instruction with its values into one human decision.
    q = re.sub(r"确认(?:保存|修改)?后(?:再)?", "再", q)
    q = re.sub(r"再+", "再", q)
    chunks = re.split(
        rf"(?:[，,；;。\n]\s*)?(?:然后|接下来|接着|随后|最后|之后|再(?!次)|并且)\s*[，,]?\s*|[；;\n]+|[，,。]\s*(?=(?:请|帮我)?(?:{READ}|打开|切换|切到|进入|定位|高亮|筛选|预填|填写|填入|编辑|把(?=[^，,。；;]*(?:填|改|调到|设为))))|并(?=(?:{READ}|打开|切换|预填|填入|填\s*\d))",
        q.strip(" ，,。；;\n"),
    )
    parts = [s.strip(" ，,。") for s in chunks if s.strip(" ，,。")]
    merged: list[str] = []
    for part in parts:
        if (
            merged
            and re.search("编辑窗口|编辑框|编辑表单", merged[-1])
            and not re.search("填|修改为|改成|改为", merged[-1])
            and operation(part) == "edit"
            and not re.search("打开|编辑", part)
        ):
            merged[-1] += "，" + part
        else:
            merged.append(part)
    parts = merged
    if len(parts) < 2:
        return []
    if (
        len(parts) == 2
        and forms.intent(q)
        and re.search("编辑窗口|编辑框|编辑表单", parts[0])
        and not re.search(READ + "|" + PAGE, parts[1])
        and "再" not in q
        and "然后" not in q
    ):
        return []
    return parts


def operation(part: str) -> str:
    if forms.intent(part) or re.search(EDIT, part):
        return "edit"
    if re.search(PAGE, part):
        return "navigate"
    if re.search(READ, part):
        return "query"
    return "unsupported"


def infer(part: str, previous: str | None) -> str:
    kinds = [k for k, pattern in WORDS.items() if re.search(pattern, part)]
    if len(kinds) > 1:
        raise ValueError("请把不同页签的操作分开写。")
    if kinds:
        return kinds[0]
    if re.search(r"(?i)L\d+|支持产品", part):
        return "capacity"
    if not previous:
        raise ValueError("请说明要操作的业务页签。")
    return previous


def offline(parts: list[str], ctx: dict[str, Any] | None) -> dict[str, Any]:
    previous = (ctx or {}).get("kind")
    steps = []
    for i, part in enumerate(parts, 1):
        previous = infer(part, previous)
        steps.append({"source": i, "depends_on": i - 1, "op": operation(part), "kind": previous})
    return {"steps": steps}
