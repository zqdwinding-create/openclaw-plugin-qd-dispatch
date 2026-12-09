#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""status_cli.py — 状态更新 CLI（第三批 #14：状态流转接线）。

形态：python3 engine/qdharness/status_cli.py --task <工单号> --status <进行中|已完成|阻塞|暂停> --actor <执行者> [--note <说明>] [--project <流名>]
project：省略时自动扫 data/task-events/ 全部 *.jsonl 分流定位工单
（命中流即查询与回写目标，append-only 语义不变；多流同号 fail-closed 拒收）；
显式指定时固定该流，行为不变。
映射（按当前状态取合法流转，events 层守卫为硬闸门）：
- 进行中：registered/dispatched → claim；blocked → unblock；checkpointed → resume；in_progress → no-op（已是）
- 已完成：任意非终态 → verdict(passed=True)（验收通过）
- 阻塞：非终态 → block（note 进 payload.why）
- 暂停：in_progress → checkpoint（Q16 断点锚点联动入口，checkpoint_ref 可后续补）
非法流转：events.LedgerError → 非零退出+stderr 原因（硬闸门：非法跳变必须拒收）。
台账只追加；events 层只调用不改造。
"""
import argparse
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))) if False else None
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import events
import gates
import views
from events import LedgerError

STATUS_ALIASES = {"进行中": "in_progress", "已完成": "done", "阻塞": "blocked", "暂停": "checkpointed",
                  "已交付": "delivered", "查询": "query"}
TERMINAL = ("done", "archived", "resolved")


def _missing_task_error(project_id, task_id):
    """工单不存在（附诊断）：实际账本路径+环境覆盖状态+该流工单数——报错现场可回源（批次①）。

    project_id 为 None（省略 --project）时诊断改为全流扫描口径：
    已扫流数与流名清单可见，不再报单一 ingress.jsonl 造成误判。
    """
    env = os.environ.get("HARNESS_EVENTS_DIR")
    if project_id:
        try:
            stream = events.load_stream(project_id)
            n = len({e.get("task_id") for e in stream})
            ledger = events.project_path(project_id)
        except Exception:
            stream, n, ledger = [], 0, "?"
        return LedgerError(
            f"工单不存在: {task_id}"
            f"（账本目录: {ledger}｜HARNESS_EVENTS_DIR: {env or '未设置'}｜该流工单数: {n}）")
    names = _scan_all_streams()
    events_dir = events.EVENTS_DIR
    return LedgerError(
        f"工单不存在: {task_id}"
        # 诊断字样兼容双口径：分流扫描/全流扫描同义并存，
        # 附账本目录+环境覆盖——报错现场可回源。
        f"（账本目录: {events_dir}"
        f"｜分流扫描（全流扫描）{len(names)} 个流: {'、'.join(names) or '无'}"
        f"｜HARNESS_EVENTS_DIR: {env or '未设置'}）")


def _scan_all_streams():
    """全流扫描：EVENTS_DIR 下全部 *.jsonl 流名（<name>.jsonl → name）。"""
    events_dir = events.EVENTS_DIR
    try:
        entries = os.listdir(events_dir)
    except OSError:
        return []
    return sorted(e[:-6] for e in entries if e.endswith(".jsonl"))


def _resolve_project(project_id, task_id):
    """工单流定位：显式 --project 原样返回（行为不变）；

    省略时扫全部分流定位工单：唯一命中→用所在流（回写仍落该流，append-only 不变）；
    多流同号→拒收（fail-closed，不静默选流）；零命中→全扫口径的不存在诊断。
    """
    if project_id:
        return project_id
    hits = [pid for pid in _scan_all_streams()
            if events.task_events(events.load_stream(pid), task_id)]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise LedgerError(
            f"工单 {task_id} 在多个流命中（{'、'.join(hits)}）：省略 --project 拒绝歧义定位，请显式指定 --project")
    raise _missing_task_error(project_id, task_id)


def _transition(project_id, task_id, target, actor, note, validation_run=False,
                validation_detail=None, artifacts=None, acceptance_checked=False):
    project_id = _resolve_project(project_id, task_id)
    stream = events.load_stream(project_id)
    if not events.task_events(stream, task_id):
        raise _missing_task_error(project_id, task_id)
    status = events.derive_status(stream, task_id)
    if target == "query":
        my_events = events.task_events(stream, task_id)
        actors = [str(e.get("actor") or "?") for e in my_events][-5:]  # 近5条写事件 actor 链（批次③身份加固：代签可审计）
        return {"__query__": True, "task_id": task_id, "status": status,
                "events": len(my_events),
                "ledger": events.project_path(project_id),
                "harness_events_dir_env": os.environ.get("HARNESS_EVENTS_DIR") or "未设置",
                "actor_chain": "→".join(actors) if actors else "无"}
    note_payload = {"note": note} if note else {}
    if target == "in_progress":
        if status == "in_progress":
            return "已在进行中（无操作）"
        if status == "blocked":
            return events.append_event(project_id, task_id, "unblock", actor, payload=note_payload)
        if status == "checkpointed":
            return events.append_event(project_id, task_id, "resume", actor, payload=note_payload)
        if status in ("registered", "queued", "dispatched"):
            return events.append_event(project_id, task_id, "claim", actor, payload=note_payload)
        raise LedgerError(f"非法流转: {status} → in_progress")
    if target == "done":
        if status in TERMINAL or status == "done":
            raise LedgerError(f"非法流转: {status} → done（终态不可重复验收）")
        return events.append_event(project_id, task_id, "verdict", actor,
                                   payload=dict(note_payload, passed=True))
    if target == "blocked":
        if status == "blocked":
            return "已处于阻塞（无操作）"
        if status in ("done", "archived"):
            raise LedgerError(f"非法流转: {status} → blocked")
        return events.append_event(project_id, task_id, "block", actor,
                                   payload=dict(note_payload, why=note or "未说明"))
    if target == "delivered":
        if status != "in_progress":
            raise LedgerError(f"非法流转: {status} → 已交付（仅进行中可交付；未认领先走「进行中」）")
        attrs = events.task_view(project_id, task_id).get("attributes") or {}
        evidence = {"validation_run": bool(validation_run),
                    "validation_detail": validation_detail or "",
                    "acceptance_checked": bool(acceptance_checked)}
        gate = gates.gate_deliver({"task_id": task_id, "acceptance": attrs.get("acceptance") or ""},
                                  evidence)
        if not gate.get("ok"):
            ids = "; ".join(str(f.get("id")) for f in gate.get("failures") or [])
            raise LedgerError(f"交付关卡未过（hard，已记 gate_triggers）: {ids or 'deliver/gate'}")
        return events.append_event(project_id, task_id, "deliver", actor,
                                   payload=dict(note_payload, artifacts=artifacts or [],
                                                gate="deliver/hard ok", note=note or "执行者交付"))
    if target == "checkpointed":
        if status != "in_progress":
            raise LedgerError(f"非法流转: {status} → checkpointed（仅进行中可暂停）")
        return events.append_event(project_id, task_id, "checkpoint", actor,
                                   payload=note_payload,
                                   checkpoint_ref=f"checkpoints/{task_id}.manual.json")
    raise LedgerError(f"未知目标状态: {target}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="status_cli", description="工单状态更新（事件流转硬闸门）")
    ap.add_argument("--task", required=True)
    ap.add_argument("--status", required=True, help="进行中/已交付/已完成/阻塞/暂停/查询")
    ap.add_argument("--actor", required=True)
    ap.add_argument("--note", default=None)
    ap.add_argument("--project", default=None,
                    help="项目流名（省略=自动扫全部分流定位工单；显式指定则固定该流）")
    ap.add_argument("--validation-run", action="store_true", help="已交付：验证已跑（交付关卡 hard 必需）")
    ap.add_argument("--validation-detail", default=None, help="已交付：验证说明")
    ap.add_argument("--artifact", action="append", help="已交付：产物路径，可重复")
    ap.add_argument("--acceptance-checked", action="store_true", help="已交付：验收标准已逐条核对")
    args = ap.parse_args(argv)
    target = STATUS_ALIASES.get(args.status)
    if target is None:
        print(f"未知状态: {args.status}（合法：{'/'.join(STATUS_ALIASES)}）", file=sys.stderr)
        return 1
    try:
        result = _transition(args.project, args.task, target, args.actor, args.note,
                             validation_run=args.validation_run,
                             validation_detail=args.validation_detail,
                             artifacts=args.artifact,
                             acceptance_checked=args.acceptance_checked)
    except LedgerError as exc:
        print(f"状态流转被拒收：{exc}", file=sys.stderr)  # 硬闸门：非法跳变必须拒收
        return 1
    except Exception as exc:
        print(f"状态更新异常：{exc}", file=sys.stderr)
        return 2
    if isinstance(result, dict) and result.get("__query__"):
        print(f"{result['task_id']} 状态={result['status']} 事件数={result['events']}"
              f" actor链={result['actor_chain']}"
              f" 账本={result['ledger']} HARNESS_EVENTS_DIR={result['harness_events_dir_env']}")
        return 0
    views.refresh_snapshot_safe()  # 旁路降级：快照刷新失败绝不阻塞回写主操作（批次①挂点）
    tid = result.get("task_id", args.task) if isinstance(result, dict) else args.task
    detail = result if isinstance(result, str) else result.get("type", target)
    print(f"{args.task} → {detail}（{args.status}）")
    return 0


def cli():
    sys.exit(main())


if __name__ == "__main__":
    cli()
