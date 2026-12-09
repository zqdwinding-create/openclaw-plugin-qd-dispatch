#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""views.py — 只读视图组 / 快照（board 视图组适配：读侧走 events.replay L2）。

同源采集：overview/failures/snapshot 共用 collect_overview()（同口径承诺）；
只读红线：视图函数零写入事件记录簿（shasum 级字节比对实证于单测）；
快照原子写：tmp + os.replace，读方永远见不到半截 JSON。
"""
import json
import os
from datetime import datetime

try:
    import events
    import replay
    from path_constants import SNAPSHOT_PATH
except ImportError:
    base = os.path.dirname(os.path.abspath(__file__))
    import sys; sys.path.insert(0, base)
    import events, replay
    SNAPSHOT_PATH = os.path.join(os.path.dirname(os.path.dirname(base)), "data", "board-snapshot.json")

SNAPSHOT_PATH = os.environ.get("BOARD_SNAPSHOT_PATH", SNAPSHOT_PATH)
ACTIVE = ("registered", "queued", "dispatched", "in_progress", "checkpointed")
WHY_CHAIN = ("reason", "verdict note", "block why")  # 失败原因口径：失败签名→验收备注→阻塞原因


def _why(tk):
    """失败/阻塞原因（why）：失败签名 reason → 验收备注 → 最后一条阻塞 why。"""
    if tk.get("last_reason"):
        return tk["last_reason"]
    for e in reversed(tk.get("events", [])):
        p = e.get("payload") or {}
        if e["type"] == "verdict" and p.get("note"):
            return p["note"]
        if e["type"] == "block" and p.get("why"):
            return p["why"]
    return tk["attributes"].get("goal", "")


def collect_overview(events_dir=None):
    """跨项目一屏（同源数据）：summary 计数+项目表+全任务明细（零写入）。"""
    projects = events.all_projects(events_dir)
    summary = {"projects": len(projects), "tasks": 0}
    p_rows, task_rows, failures = [], [], []
    for pid in projects:
        stream, _ = events.load_stream(pid, events_dir, with_warnings=True)
        l2 = replay.replay(pid, events_dir)
        p_rows.append({"name": pid, "tasks": len(l2["tasks"]), "summary": dict(l2["summary"])})
        for tid, tk in l2["tasks"].items():
            tk = dict(tk, events=events.task_events(stream, tid))
            summary["tasks"] += 1
            st = tk["status"]
            summary[st] = summary.get(st, 0) + 1
            task_rows.append({"project": pid, "task_id": tid,
                              "title": tk["attributes"].get("goal", tid), "status": st,
                              "priority": tk["attributes"].get("priority", "short-small"),
                              "source": tk["attributes"].get("source", "—"),  # F7 来源渠道列
                              "depends_on": tk["attributes"].get("depends_on", [])})
            if st in ("failed", "blocked"):
                failures.append({"project": pid, "task_id": tid, "status": st, "why": _why(tk)})
    return {"summary": summary, "projects": p_rows, "tasks": task_rows,
            "failures": sorted(failures, key=lambda f: f["task_id"])}


def failures_view(events_dir=None):
    """失败/阻塞聚合（why 口径：失败签名→验收备注→阻塞原因）。"""
    return collect_overview(events_dir)["failures"]


def write_snapshot(path=None, events_dir=None):
    """快照：collect_overview 同源 → JSON 原子落盘（tmp+os.replace）。"""
    path = path or SNAPSHOT_PATH
    ov = collect_overview(events_dir)
    data = {"generatedAt": datetime.now().isoformat(timespec="seconds"),
            "source": "views.collect_overview(events.replay L2)",
            "summary": ov["summary"], "recentFailures": ov["failures"][:5],
            "projects": ov["projects"], "tasks": ov["tasks"]}
    try:
        import guarded_io
        result = guarded_io.guarded_write(path, json.dumps(data, ensure_ascii=False, indent=1), kind="generic")
        if not result.get("ok"):
            raise RuntimeError(f"快照写盘被关卡拒收: {result.get('failures')}")
    except ImportError:  # 直跑兜底（保留原子写语义）
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    return path


def refresh_snapshot_safe(path=None, events_dir=None):
    """快照旁路刷新（回写/登记链挂点专用，批次①方案A-②）：任何异常吞掉，绝不阻塞主操作。

    返回 {"ok": bool, "path"/"error": ...}；调用方无需判断返回值（失败静默降级，
    与 router/gates 的日志降级同款纪律；快照写盘经 guarded_write 会留 gate_triggers 行）。
    """
    try:
        return {"ok": True, "path": write_snapshot(path, events_dir)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


if __name__ == "__main__":
    import sys
    print(json.dumps(collect_overview(), ensure_ascii=False, indent=1))
