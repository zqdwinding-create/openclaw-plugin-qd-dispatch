#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""trajectory_cli.py — 编排落账 CLI（P2 轨迹模型 v2.1：编排行为落账）。

形态：python3 engine/qdharness/trajectory_cli.py \
    --task <工单号> --actor-type <主体五类> --actor <主体> \
    --action-type <动作六类> --summary <摘要> --evidence <提交号或引用> \
    [--project <项目id>]

行为：追加 progress 事件（payload.trajectory = 节点四元组）→ stdout 确认 → exit 0。
硬闸门：未知工单/缺 summary/缺 evidence → 非零退出+stderr（证据链不完整=不合格轨迹节点）。
旁路设计：失败仅 stderr+PROBLEM.md，不阻塞调用方对话。

主体五类：用户指令★/编排决策●/执行交付▶/质量关卡■/状态流转○
动作六类：诞生/理解/执行/检验/状态/修正
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import events
from events import LedgerError

ACTOR_TYPES = ("用户指令", "编排决策", "执行交付", "质量关卡", "状态流转")
ACTION_TYPES = ("诞生", "理解", "执行", "检验", "状态", "修正")

ACTOR_ICON = {"用户指令": "★", "编排决策": "●", "执行交付": "▶",
              "质量关卡": "■", "状态流转": "○"}


def build_parser():
    ap = argparse.ArgumentParser(prog="trajectory_cli", description="编排行为落账 CLI（轨迹模型 v2.1）")
    ap.add_argument("--task", required=True, help="工单号")
    ap.add_argument("--actor-type", required=True,
                    help="主体五类（★用户指令/●编排决策/▶执行交付/■质量关卡/○状态流转）")
    ap.add_argument("--actor", required=True, help="主体标识")
    ap.add_argument("--action-type", required=True,
                    help="动作六类（诞生/理解/执行/检验/状态/修正）")
    ap.add_argument("--summary", default=None, help="摘要")
    ap.add_argument("--evidence", default=None, help="证据引用（提交号/截图路径/结论引用）")
    ap.add_argument("--project", default="ingress", help="项目 id（缺省 ingress）")
    return ap


def trajectory_count(project_id, task_id, events_dir=None):
    """轨迹节点计数。"""
    stream = events.load_stream(project_id, events_dir)
    return sum(1 for e in events.task_events(stream, task_id)
               if e.get("payload", {}).get("trajectory"))


def trajectory_timeline(project_id, task_id, events_dir=None):
    """轨迹时间轴（按时间正序）。

    里程碑标记：progress.payload.milestone={"name": X} → 「里程碑」徽标节点
    （零事件结构变更，只读派生；无 milestone 输入零节点，与 panel 层同口径）。
    """
    stream = events.load_stream(project_id, events_dir)
    nodes = []
    for e in events.task_events(stream, task_id):
        payload = e.get("payload") or {}
        traj = payload.get("trajectory")
        if traj:
            nodes.append({"ts": e.get("ts", ""), "actor_type": traj.get("actor_type", ""),
                          "actor": traj.get("actor", ""), "action_type": traj.get("action_type", ""),
                          "summary": traj.get("summary", ""), "evidence_ref": traj.get("evidence_ref", "")})
        # 里程碑徽标节点：progress 事件 payload.milestone 约定（与轨迹节点互斥并存，同事件可兼有）
        ms = payload.get("milestone") if e.get("type") == "progress" else None
        if isinstance(ms, dict) and str(ms.get("name") or "").strip():
            note = str(payload.get("note") or "").strip()
            nodes.append({"ts": e.get("ts", ""), "actor_type": "里程碑",
                          "actor": e.get("actor", ""), "action_type": "里程碑",
                          "summary": str(ms["name"]).strip() + (f"：{note}" if note else ""),
                          "evidence_ref": ""})
    return sorted(nodes, key=lambda n: n["ts"])


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.actor_type not in ACTOR_TYPES:
        print(f"轨迹节点拒收：非法主体类型 {args.actor_type}（合法：{'/'.join(ACTOR_TYPES)}）", file=sys.stderr)
        return 1
    if args.action_type not in ACTION_TYPES:
        print(f"轨迹节点拒收：非法动作类型 {args.action_type}（合法：{'/'.join(ACTION_TYPES)}）", file=sys.stderr)
        return 1
    if not args.summary or not args.summary.strip():
        print("轨迹节点拒收：缺 summary（证据链不完整=不合格轨迹节点）", file=sys.stderr)
        return 1
    if not args.evidence or not args.evidence.strip():
        print("轨迹节点拒收：缺 evidence 证据引用（硬闸门：无证据不算合格轨迹节点）", file=sys.stderr)
        return 1
    try:
        events.append_event(args.project, args.task, "progress", actor=args.actor,
                            payload={"trajectory": {
                                "actor_type": args.actor_type,
                                "action_type": args.action_type,
                                "summary": args.summary,
                                "evidence_ref": args.evidence,
                            }})
    except LedgerError as exc:
        print(f"轨迹节点拒收：{exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"轨迹节点异常：{exc}", file=sys.stderr)
        return 2
    print(f"轨迹节点已落账：{args.task} [{args.actor_type}] {args.summary[:30]}")
    return 0


def cli():
    sys.exit(main())


if __name__ == "__main__":
    cli()
