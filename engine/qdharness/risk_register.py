#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""risk_register.py — 活风险登记册：data/risk-register/<project>.jsonl。

复用台账三铁律：只追加（append-only jsonl）/守卫拒非法条目（RiskError 不落盘）/
幂等（同 id 同内容幂等返回；同 id 异内容拒收——append-only 不改写，修订=新增条目）。
条目字段：ID/描述/概率×影响（高/中/低）/应对/责任人/触发条件。
触发条件（最小可用两档，结构化可扩展）：{"task_status": "<状态>"} / {"stale_hours_gt": N}。
reconcile 集成：run_check(check_risks=True 默认)——触发命中即呈报 PROBLEM.md（E 类）。
"""
import json
import os
import sys
from datetime import datetime

try:
    import events
    from path_constants import DATA_DIR, REPO_ROOT
except ImportError:
    base = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, base)
    import events
    REPO_ROOT = os.path.dirname(os.path.dirname(base))
    DATA_DIR = os.path.join(REPO_ROOT, "data")

RISK_REGISTER_DIR = os.path.join(DATA_DIR, "risk-register")
LEVELS = ("高", "中", "低")
REQUIRED = ("id", "description", "probability", "impact", "mitigation", "owner", "trigger")


class RiskError(Exception):
    """风险条目非法（守卫拒收不落盘）。"""


def _risk_path(project, data_dir=None):
    d = data_dir or RISK_REGISTER_DIR
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{project}.jsonl")


def _validate(entry):
    for field in REQUIRED:
        if field not in entry or entry[field] in (None, "", {}):
            raise RiskError(f"风险条目缺必填字段: {field}")
    for level_field in ("probability", "impact"):
        if entry[level_field] not in LEVELS:
            raise RiskError(f"{level_field} 必须是 {'/'.join(LEVELS)}: {entry[level_field]!r}")
    trigger = entry["trigger"]
    if not isinstance(trigger, dict) or not trigger:
        raise RiskError("trigger 必须是非空对象（如 {\"task_status\": \"failed\"} / {\"stale_hours_gt\": 24}）")
    for key, value in trigger.items():
        if key == "task_status" and not isinstance(value, str):
            raise RiskError("trigger.task_status 必须是字符串（状态名）")
        if key == "stale_hours_gt" and not isinstance(value, (int, float)):
            raise RiskError("trigger.stale_hours_gt 必须是数字（小时）")


def add_risk(project, entry, data_dir=None):
    """登记风险条目（append-only+幂等）。返回 {"status": "added"|"idempotent"}。"""
    entry = dict(entry or {})
    _validate(entry)
    path = _risk_path(project, data_dir)
    existing = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            try:
                item = json.loads(line)
                existing.setdefault(item["id"], item)
            except ValueError:
                continue  # 坏行跳过（与事件流同款纪律）
    rid = entry["id"]
    if rid in existing:
        if existing[rid] == entry:
            return {"status": "idempotent", "id": rid}  # 同 id 同内容：幂等不追加
        raise RiskError(f"风险 id 冲突（append-only 不改写，修订请新增条目）: {rid}")
    with open(path, "a", encoding="utf-8") as fh:  # 只追加不覆盖
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return {"status": "added", "id": rid}


def list_risks(project, data_dir=None):
    path = _risk_path(project, data_dir)
    if not os.path.exists(path):
        return []
    out = []
    for line in open(path, encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def check_triggers(project, stream=None, now=None, data_dir=None):
    """风险触发条件检查：逐条目 × 台账任务判定命中。

    支持：task_status（任务当前状态等于触发值）；stale_hours_gt（最后活动距今超过 N 小时）。
    返回命中清单 [{"risk": 条目, "task_id": ..., "matched": 触发说明}]。
    """
    now = now or datetime.now()
    stream = stream if stream is not None else events.load_stream(project)
    tasks = {}
    for e in stream:
        t = tasks.setdefault(e.get("task_id"), {"events": [], "last_ts": None})
        t["events"].append(e)
        if e.get("ts"):
            t["last_ts"] = e["ts"]
    hits = []
    for risk in list_risks(project, data_dir):
        trigger = risk.get("trigger") or {}
        status_want = trigger.get("task_status")
        stale_gt = trigger.get("stale_hours_gt")
        for tid, info in tasks.items():
            if not tid:
                continue
            status = events.derive_status(stream, tid)
            if status_want is not None and status == status_want:
                hits.append({"risk": risk, "task_id": tid,
                             "matched": f"任务状态={status_want}"})
                continue
            if stale_gt is not None and info["last_ts"]:
                try:
                    age_h = (now - datetime.fromisoformat(info["last_ts"])).total_seconds() / 3600
                except ValueError:
                    continue
                if age_h > stale_gt:
                    hits.append({"risk": risk, "task_id": tid,
                                 "matched": f"最后活动距今 {age_h:.0f}h > {stale_gt}h"})
    return hits
