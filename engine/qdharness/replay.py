#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""replay.py — 重放重建器（L1→L2，幂等纯函数）。

设计依据：技术文档 §2.2 规格——同输入同输出、无 IO 副作用（读文件在
load_stream）、坏行跳过计 warnings、L2 结构兼容台账语义（stages 别名）。
"""
import os

TEAM_TASKS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "team-tasks")

try:
    import events
except ImportError:  # 直跑兜底
    sys_path = os.path.dirname(os.path.abspath(__file__))
    import sys
    sys.path.insert(0, sys_path)
    import events

NODE_TIMELINE = {"create": "registered", "dispatch": "dispatched", "claim": "started",
                 "deliver": "delivered", "verdict": "verdict", "checkpoint": "checkpointed"}


def replay(project_id, events_dir=None):
    """事件流 → L2 物化视图数据（幂等纯函数：调用方可重放两次自校验 diff=0）。"""
    stream, warnings = events.load_stream(project_id, events_dir, with_warnings=True)
    tasks = {}
    for e in stream:
        tid = e.get("task_id")
        tk = tasks.setdefault(tid, {"task_id": tid, "attributes": {}, "status": "unknown",
                                    "timeline": {}, "event_count": 0, "last_reason": None})
        tk["event_count"] += 1
        et = e.get("type")
        if et == "create":
            tk["attributes"] = (e.get("payload") or {}).get("attributes") or {}
        node = NODE_TIMELINE.get(et)
        if node and node not in tk["timeline"]:
            tk["timeline"][node] = e.get("ts")
        if e.get("reason"):
            tk["last_reason"] = e["reason"]
    for tid, tk in tasks.items():
        tk["status"] = events.derive_status(stream, tid)
    summary = {}
    for tk in tasks.values():
        summary[tk["status"]] = summary.get(tk["status"], 0) + 1
    stages = {tid: {"status": tk["status"], "title": tk["attributes"].get("goal", tid),
                    "acceptance": tk["attributes"].get("acceptance", "")}
              for tid, tk in tasks.items()}  # L2 兼容别名（读方零改动承诺）
    return {"project": project_id, "source": "events.replay(L1)",
            "tasks": tasks, "stages": stages, "summary": summary,
            "replay_warnings": warnings}


def persist_l2(project_id, events_dir=None, team_tasks_dir=None):
    """L2 台账持久化：重放产出落盘 data/team-tasks/<project>.json（原子写，幂等）。"""
    import tempfile
    l2 = replay(project_id, events_dir)
    d = team_tasks_dir or TEAM_TASKS_DIR
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{project_id}.json")
    payload = {"project": project_id, "generatedAt": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
               "source": l2["source"], "summary": l2["summary"],
               "stages": l2["stages"], "tasks": l2["tasks"]}
    import guarded_io
    result = guarded_io.guarded_write_json(path, payload, kind="generic")  # 关卡3 受检写盘（Q3 覆盖）
    if not result.get("ok"):
        raise RuntimeError(f"台账落盘被关卡拒收: {result.get('failures')}")
    return path


def replay_diff(a, b):
    """两份 L2 差异路径列表（FR-04 ③ 自动比对；相同 → []）。"""
    diffs = []
    for key in set(a) | set(b):
        if a.get(key) != b.get(key):
            diffs.append(key)
    return sorted(diffs)


if __name__ == "__main__":
    import sys, json
    print(json.dumps(replay(sys.argv[1] if len(sys.argv) > 1 else "ingress"), ensure_ascii=False, indent=1))
