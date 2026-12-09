#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""reconcile.py — 每日对账例检（扫描目标=事件记录簿）。

三类检查（沿 orchestration M4 口径适配新真相源）：
A 僵尸任务：in_progress 状态且最后活动 >24h；B 超时阻塞：blocked >24h；
C 损坏行：jsonl 解析失败计数。有发现→PROBLEM.md 追加（只追加不覆盖）；
无发现不写。RECONCILE_DRY_RUN=1 或 dry_run=True 空跑不写。
全程只读事件流，绝不改任务状态。
"""
import json
import os
from datetime import datetime, timedelta

try:
    import events
    from path_constants import REPO_ROOT
except ImportError:
    base = os.path.dirname(os.path.abspath(__file__))
    import sys; sys.path.insert(0, base)
    import events
    REPO_ROOT = os.path.dirname(os.path.dirname(base))

PROBLEM_PATH = os.path.join(REPO_ROOT, "PROBLEM.md")
STALE_HOURS = 24
BLOCKED_REVIEW_HOURS = 72  # 批次④：受阻停滞超此阈值出复核提醒（长期受阻单需人工复核）


def _parse(ts):
    try:
        return datetime.fromisoformat(ts)
    except Exception:
        return None


def _merge_mother(stream, task_id, attrs=None):
    """成员单→母单号解析（停滞盲区修复，工单 ）。

    规范形态二取一（优先级）：create attributes.parent（M2 阶段子单）>
    progress payload.activities_ref（migrate-v2 并入）。仅认结构化信号，
    纯注释文本不猜（历史无信号形态不在射程，如实留 PROBLEM 不吞）。
    """
    parent = (attrs or {}).get("parent")
    if parent:
        return parent
    for e in stream or []:
        if e.get("task_id") != task_id:
            continue
        ref = (e.get("payload") or {}).get("activities_ref")
        if ref:
            return ref
    return None


def _mother_closed(stream, mother_id):
    """母单生命周期已闭合（verdict done / close archived）→ 成员单随母单闭合不再报停滞。"""
    if not mother_id:
        return False
    return events.derive_status(stream, mother_id) in ("done", "archived")


def run_check(dry_run=None, now=None, unlock_dispatch=False, scan_kwargs=None):
    dry = dry_run if dry_run is not None else os.environ.get("RECONCILE_DRY_RUN") == "1"
    now = now or datetime.now()
    findings = []
    for pid in events.all_projects():
        stream, warnings = events.load_stream(pid, with_warnings=True)
        for w in warnings:
            findings.append({"project": pid, "task_id": "-", "kind": "C-corrupt-line", "detail": w})
        # D 解锁待派（M2 批2 触发链轨一，默认关）：命中阶段子单产生派单决策
        # （dispatch_stage 关→影子决策落影子日志；开→实派走全保险链）；
        # unlock_dispatch=False（缺省）保持既有只读底线，不触发派单扫描。
        if unlock_dispatch:
            try:
                import dispatch
                hits = dispatch.scan_unlocked(pid, **(scan_kwargs or {}))
                for h in hits:
                    d = h.get("decision") or {}
                    owner = (d.get("executor") or {}).get("agent_id")
                    findings.append({"project": pid, "task_id": h["task_id"],
                                     "kind": "D-unlocked-awaiting-dispatch",
                                     "detail": f"解锁待派已产生决策（mode={h['mode']}, "
                                              f"outcome={d.get('outcome')}, owner={owner}）"})
            except Exception as exc:
                findings.append({"project": pid, "task_id": "-", "kind": "D-scan-error",
                                 "detail": f"解锁扫描异常（降级不阻塞）: {type(exc).__name__}: {exc}"})
        tasks = {}
        for e in stream:
            t = tasks.setdefault(e["task_id"], {"last_ts": None, "last_event": None})
            if e.get("ts"):
                t["last_ts"] = e["ts"]
            t["last_event"] = e
        for tid, info in tasks.items():
            status = events.derive_status(stream, tid)
            last = _parse(info["last_ts"]) if info["last_ts"] else None
            age_h = (now - last).total_seconds() / 3600 if last else None
            # 停滞盲区修复：并入母单且母单已
            # done/archived 的成员单不再报 A/B（成员单状态不跟流转是已知缺陷形态，
            # 母单闭合即生命周期终点）；母单在途/缺失照常报——不扩免检面。
            if status in ("in_progress", "blocked") and age_h is not None and age_h > STALE_HOURS:
                attrs = {}
                for e in stream:
                    if e.get("task_id") == tid and e["type"] == "create":
                        attrs = (e.get("payload") or {}).get("attributes") or {}
                        break
                if _mother_closed(stream, _merge_mother(stream, tid, attrs)):
                    continue
            if status == "in_progress" and age_h is not None and age_h > STALE_HOURS:
                findings.append({"project": pid, "task_id": tid, "kind": "A-stale-progress",
                                 "detail": f"进行中停滞 {age_h:.0f}h"})
            if status == "blocked" and age_h is not None and age_h > STALE_HOURS:
                why = (info["last_event"].get("payload") or {}).get("why", "")
                findings.append({"project": pid, "task_id": tid, "kind": "B-timeout-blocker",
                                 "detail": f"阻塞超时 {age_h:.0f}h：{why}"})
            if status == "blocked" and age_h is not None and age_h > BLOCKED_REVIEW_HOURS:
                findings.append({"project": pid, "task_id": tid, "kind": "F-blocked-review-due",
                                 "detail": f"受阻停滞 {age_h:.0f}h 超 72h——请复核处置（解阻/归档/升级，长期受阻不应沉默）"})
        # E 风险触发命中（活风险登记册 2026-11-27）：触发条件 × 台账任务状态判定，
        # 命中即呈报 PROBLEM.md（只追加）；扫描异常降级不阻塞（与 D 同款旁路纪律）。
        try:
            import risk_register
            for h in risk_register.check_triggers(pid, stream, now=now):
                risk = h.get("risk") or {}
                findings.append({"project": pid, "task_id": h.get("task_id", "-"),
                                 "kind": "E-risk-trigger-hit",
                                 "detail": f"风险 {risk.get('id')} 触发命中：{h.get('matched', '')}"
                                           f"｜{str(risk.get('description', ''))[:60]}"
                                           f"（责任人 {risk.get('owner', '—')}）"})
        except Exception as exc:
            findings.append({"project": pid, "task_id": "-", "kind": "E-scan-error",
                             "detail": f"风险扫描异常（降级不阻塞）: {type(exc).__name__}: {exc}"})
    report = {"checked_at": datetime.now().isoformat(timespec="seconds"),
              "projects": len(events.all_projects()), "findings": findings, "dry_run": bool(dry)}
    if findings and not dry:
        with open(PROBLEM_PATH, "a", encoding="utf-8") as fh:  # 只追加不覆盖
            for f in findings:
                fh.write(f"- {report['checked_at']} [{f['kind']}] {f['project']}/{f['task_id']} {f['detail']}\n")
    return report


if __name__ == "__main__":
    print(json.dumps(run_check(), ensure_ascii=False, indent=1))
