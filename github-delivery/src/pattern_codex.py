"""Translate a strategy prompt to a bounded list of B-line parameter trials."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from market import LOCAL
from patterns import BOUNDS, DEFAULT_PATTERN, normalize
from strategy_codex import provider_args

PATTERN_FIELDS = {
    **{k: {"type":"integer" if k == "days" else "number"} for k in BOUNDS},
    "entry":{"type":"boolean"}, "exit":{"type":"boolean"},
}
SCHEMA = {"type":"object","additionalProperties":False,"required":["reply","candidates"],
    "properties":{"reply":{"type":"string"},"candidates":{"type":"array","items":{
        "type":"object","additionalProperties":False,"required":list(PATTERN_FIELDS),
        "properties":PATTERN_FIELDS}}}}


def propose(message, current):
    command = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if not command:
        raise ValueError("未找到 Codex CLI，请检查桌面 Codex 安装与 PATH")
    current = normalize(current)
    instruction = (
        "你是本地股票回测的参数表单助手。只输出中文简述和 1 至 3 组不同的探索参数。"
        "模糊策略给出明确假设，并在 reply 标明。无法用这些字段表达则返回空 candidates。"
        "entry 控制 MA5/10/20 连续缠绕买入，days 是连续日数，spread 是最大均线差百分比。"
        "exit 控制放量、滞涨、长上影同时触发卖出，volume 是相较前五日均量倍数，"
        "change_min/change_max 是当日收盘涨幅百分比区间，wick 是上影占整根K线振幅百分比。"
        "保留用户已指定的条件，只变化用户要探索的阈值。只生成参数，不调用工具。\n"
        + "取值范围：" + json.dumps(BOUNDS) + "\n当前参数：" + json.dumps(current)
        + "\n用户消息：" + message)
    with tempfile.TemporaryDirectory(prefix="codex-pattern-",dir=LOCAL) as temp:
        folder = Path(temp)
        schema, output = folder/"schema.json", folder/"answer.json"
        schema.write_text(json.dumps(SCHEMA),encoding="utf-8")
        result = subprocess.run(
            [command,"-a","never","exec","--ephemeral","--ignore-user-config","--ignore-rules",
             "--skip-git-repo-check","--sandbox","read-only","--no-subagents","--disable","shell_tool",
             "--disable","hooks","-c",'web_search="disabled"', "--output-schema",str(schema),
             "-o",str(output),*provider_args(),"-"],
            cwd=folder,input=instruction,encoding="utf-8",errors="replace",
            capture_output=True,timeout=120,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if result.returncode or not output.is_file():
            raise ValueError(f"Codex CLI 未返回参数（退出码 {result.returncode}），请检查 CLI 登录或连接")
        answer = json.loads(output.read_text(encoding="utf-8-sig"))
    if not isinstance(answer["reply"],str) or not isinstance(answer["candidates"],list) or len(answer["candidates"])>3:
        raise ValueError("Codex 参数结果格式不符")
    candidates=[]
    for row in answer["candidates"]:
        if set(row)!=set(DEFAULT_PATTERN):
            raise ValueError("Codex 返回了未知或不完整的参数")
        pattern=normalize(row)
        if pattern not in candidates and (pattern["entry"] or pattern["exit"]):
            candidates.append(pattern)
    return {"reply":answer["reply"][:1600],"candidates":candidates}
