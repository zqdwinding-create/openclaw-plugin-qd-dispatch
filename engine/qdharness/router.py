#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""router.py — H1 路由层（Harness v2 第二层：规则表驱动的纯函数路由）。

设计依据：内部关卡框架设计（第二层：规则表驱动路由）。
- 路由规则是配置文件（config/routing_rules.yaml）——改派单逻辑=改配置
- 每条规则可单独测试——改规则后跑 test_router.py 知道有没有改坏
- 纯函数：route(task_attributes) → 路由决定；未命中 fallback 回人工兑底
"""
import os

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 三级向上回溯至仓库根
RULES_PATH = os.path.join(ROOT, "config", "routing_rules.yaml")
from path_constants import CONSOLE_LOG_DIR  # 决策日志目录（单一事实源）


class RuleValidationError(Exception):
    """规则表结构校验失败。"""


def load_rules(path: str = RULES_PATH) -> dict:
    """加载并校验规则表：id 唯一/worker 非空/fallback 存在。"""
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    rules = data.get("rules") or []
    ids = [r.get("id") for r in rules]
    if len(ids) != len(set(ids)):
        raise RuleValidationError("规则 id 重复: %s" % ids)
    for r in rules:
        if not r.get("id"):
            raise RuleValidationError("存在无 id 规则")
        if not r.get("worker"):
            raise RuleValidationError("规则 %s 缺 worker" % r["id"])
        if not (r.get("match") or {}).get("type"):
            raise RuleValidationError("规则 %s 缺 match.type" % r["id"])
    fb = data.get("fallback") or {}
    if not fb.get("worker"):
        raise RuleValidationError("缺 fallback.worker")
    return data


def _match_value(cond, actual) -> bool:
    """单条件匹配：cond 为 None=无条件恒真；list=actual 须等于任一项；
    str=双向包含（'文案' 命中 '文案创意'）。actual 缺失=不满足。"""
    if cond is None:
        return True
    if actual is None or str(actual).strip() == "":
        return False
    a = str(actual)
    if isinstance(cond, list):
        return a in [str(c) for c in cond]
    c = str(cond)
    return a == c or c in a or a in c


def evaluate_rule(rule: dict, attrs: dict) -> bool:
    """单规则匹配评估：type 必须命中；complexity/duration 为明确约束（缺失不满足）。"""
    m = rule.get("match") or {}
    if not _match_value(m.get("type"), (attrs or {}).get("type")):
        return False
    if m.get("complexity") is not None:
        if not _match_value(m["complexity"], (attrs or {}).get("complexity")):
            return False
    dur = m.get("max_duration_sec")
    if dur is not None:
        d = (attrs or {}).get("duration_sec")
        if not isinstance(d, (int, float)) or d > dur:
            return False
    return True


def _log_decision(decision: dict) -> None:
    """决策日志（控制台原型 2026-11-20）：每次路由决定追加一行 JSONL。
    故障降级：日志失败绝不影响路由结果本身；HARNESS_LOG_DIR 可重定向（测试隔离）。"""
    try:
        import json as _json
        from datetime import datetime as _dt
        log_dir = os.environ.get("HARNESS_LOG_DIR") or CONSOLE_LOG_DIR
        os.makedirs(log_dir, exist_ok=True)
        attrs = decision.get("task_attributes") or {}
        entry = {
            "ts": _dt.now().isoformat(timespec="seconds"),
            "task_ref": str(attrs.get("task_id") or attrs.get("goal") or "")[:40],
            "matched_rule": decision.get("matched_rule"),
            "worker": decision.get("worker"),
            "mode": decision.get("mode"),
            "fallback": bool(decision.get("fallback")),
        }
        with open(os.path.join(log_dir, "router_decisions.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(_json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass  # 日志失败降级（不阻塞路由）


def route(task_attributes: dict, rules_path: str = RULES_PATH) -> dict:
    """纯函数路由：task_attributes → 路由决定。按规则顺序取首个命中；未命中 fallback。
    副作用（2026-11-20 控制台原型）：每次调用追加决策日志（故障降级，见 _log_decision）。"""
    data = load_rules(rules_path)
    attrs = task_attributes or {}
    for rule in data.get("rules") or []:
        if evaluate_rule(rule, attrs):
            decision = {
                "matched_rule": rule["id"],
                "description": rule.get("description", ""),
                "worker": rule["worker"],
                "mode": rule.get("mode", ""),
                "acceptance_template": rule.get("acceptance_template", ""),
                "fallback": False,
                "task_attributes": attrs,
            }
            _log_decision(decision)
            return decision
    fb = data.get("fallback") or {}
    decision = {
        "matched_rule": None,
        "worker": fb.get("worker", "human-operator"),
        "mode": fb.get("mode", "human-review"),
        "reason": fb.get("reason", ""),
        "acceptance_template": "",
        "fallback": True,
        "task_attributes": attrs,
    }
    _log_decision(decision)
    return decision
