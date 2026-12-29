"""Translate strategy language into a validated local configuration with Codex CLI."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
from urllib.parse import urlsplit

from market import FEATURES, LOCAL, OPS, SENTIMENT
from patterns import BOUNDS
from strategy_inspector import STRATEGY_KEYS, strategy


def obj(fields):
    return {"type":"object","additionalProperties":False,"required":list(fields),"properties":fields}


TEXT={"type":"string"}
NUMBER={"type":"number"}
CHOICE=lambda values: {"type":"string","enum":list(values)}
PATTERN=obj({**{k:{"type":"integer" if k=="days" else "number"} for k in BOUNDS},
             "entry":{"type":"boolean"},"exit":{"type":"boolean"}})
RULE=obj({"field":CHOICE(FEATURES),"op":CHOICE(OPS),"value":NUMBER})
SCHEMA=obj({"decision":CHOICE(("apply","clarify")),"reply":TEXT,
            "strategy":obj({"rules":{"type":"array","items":RULE},"rule_match":CHOICE(("all","any")),
                            "pattern":PATTERN,"switch":CHOICE(SENTIMENT),"switch_op":CHOICE(OPS),
                            "threshold":NUMBER,"exposure":NUMBER})})


def provider_args():
    # Keep the desktop's first-party transport without enabling configured hooks,
    # MCP servers or unrelated tool integrations for this restricted invocation.
    config_path=Path(os.environ.get("CODEX_HOME",str(Path.home()/".codex")))/"config.toml"
    if not config_path.is_file():
        return []
    with config_path.open("rb") as f:
        config=tomllib.load(f)
    provider=config.get("model_providers",{}).get(config.get("model_provider"),{})
    endpoint=urlsplit(provider.get("base_url",""))
    if (endpoint.scheme!="https" or endpoint.hostname not in ("chatgpt.com","api.openai.com")
            or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
            or endpoint.port not in (None,443) or not provider.get("requires_openai_auth")
            or provider.get("wire_api")!="responses"):
        return []
    options={"name":"Codex desktop transport","base_url":endpoint.geturl(),"wire_api":"responses",
             "requires_openai_auth":True,"supports_websockets":provider.get("supports_websockets",False)}
    args=["-c",'model_provider="dashboard_openai"']
    for key,value in options.items():
        args.extend(["-c",f"model_providers.dashboard_openai.{key}={json.dumps(value)}"])
    if isinstance(config.get("model"),str):
        args.extend(["-m",config["model"]])
    return args


def translate(message,current,history=()):
    command=shutil.which("codex.exe" if os.name=="nt" else "codex")
    if not command:
        raise ValueError("未找到 Codex CLI，请检查本机安装与 PATH")
    current=strategy(current)
    if (not isinstance(history,(list,tuple)) or len(history)>6 or
        any(not isinstance(turn,dict) or set(turn)!={"role","text"} or
            turn["role"] not in ("user","assistant") or not isinstance(turn["text"],str) or len(turn["text"])>1600
            for turn in history)):
        raise ValueError("聊天历史格式无效")
    instruction=(
        "你是 Kronos 看板的 B 线规则翻译助手。输出结构化结果，只修改本句明确要求的字段，保留其他规则。"
        "检测歧义或不支持的规则时用 clarify，中文说明缺什么，策略填原值。清楚且可表达时用 apply，中文复述精确操作。"
        "请勿将不支持的规则近似成别的条件，勿把卖出条件变成买入条件。只输出结果，不使用工具。"
        "通用规则只用于买入筛选，可选 all 或 any；与已启用的均线买入条件并用时仍需通过均线。"
        "成交额用元、成交量用股、百分数用百分点单位，例如 2% 填 2；量比是相对前5日。"
        "pattern.entry 是 MA5/10/20 缠绕，days 是连续天数，spread 是均线间距上限百分数。"
        "pattern.exit 是仅持仓放量滞涨长上影卖出，volume 是前5日均量倍数，change_min 和 change_max 是涨幅区间，"
        "wick 是上影占高低价差百分数。离开目标名单的常规调仓仍有效。"
        "市场开关在指标满足 switch_op 与 threshold 的比较时关闭 B 线目标。明确区分大于、至少、小于、至多，off 为不启用。"
        "exposure 是 B 线目标仓位比例。资金、名额、日期、排序、成本与模型参数不属于可修改字段。"
        + "\n指标：" + json.dumps(FEATURES,ensure_ascii=False)
        + "\n情绪指标与单位：" + json.dumps(SENTIMENT,ensure_ascii=False)
        + "\n形态取值：" + json.dumps(BOUNDS)
        + "\n当前配置：" + json.dumps(current,ensure_ascii=False)
        + "\n最近对话：" + json.dumps(history,ensure_ascii=False)
        + "\n本轮用户消息：" + message)
    with tempfile.TemporaryDirectory(prefix="codex-strategy-",dir=LOCAL) as temp:
        folder=Path(temp)
        schema, output=folder/"schema.json",folder/"answer.json"
        schema.write_text(json.dumps(SCHEMA),encoding="utf-8")
        result=subprocess.run(
            [command,"-a","never","exec","--ephemeral","--ignore-user-config","--ignore-rules",
             "--skip-git-repo-check","--sandbox","read-only","--no-subagents","--disable","shell_tool",
             "--disable","hooks","-c",'web_search="disabled"', "--output-schema",str(schema),
             "-o",str(output),*provider_args(),"-"],cwd=folder,input=instruction,encoding="utf-8",errors="replace",
            capture_output=True,timeout=90,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if result.returncode or not output.is_file():
            raise ValueError(f"Codex CLI 未返回配置（退出码 {result.returncode}），请检查本机 CLI 连接")
        answer=json.loads(output.read_text(encoding="utf-8-sig"))
    if answer["decision"] not in ("apply","clarify") or not isinstance(answer["reply"],str):
        raise ValueError("Codex 返回了无效答复")
    if answer["decision"]=="clarify":
        return {"reply":answer["reply"][:1600],"changes":{}}
    proposed=answer["strategy"]
    if set(proposed)!=set(STRATEGY_KEYS) or set(proposed["pattern"])!=set(BOUNDS)|{"entry","exit"}:
        raise ValueError("Codex 返回了不完整的策略")
    validated=strategy(proposed)
    return dict(reply=answer["reply"][:1600],changes={k:v for k,v in validated.items() if current[k]!=v})
