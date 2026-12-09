#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""panel_entry.py — qd-dispatch 插件自包含面板启动器（工单 ）。

职责：以 --data-dir 为唯一数据根事实源，在 import 任何 qdharness 模块**之前**
1) 设覆盖环境变量（events/views/panel/workitems 的模块级 env 读取点）；
2) patch path_constants 模块常量（CONSOLE_LOG_DIR/AGENT_REGISTRY 等无 env 覆盖点的值拷贝来源）；
3) patch replay.TEAM_TASKS_DIR（模块级自算、无 env 覆盖点）；
然后 import panel 并转发 panel.main(rest_argv)。

不复用 path_constants.repo_root()：其算法向上找 .git 定位仓库根，
插件安装形态下指向不稳定（插件仓有/无 .git 结果不同），故本启动器显式传参、路径完全确定。

用法：python3 panel_entry.py --data-dir <D> [--config-dir <C>] -- <panel.py 参数…>
示例：python3 panel_entry.py --data-dir ./data -- html-stdout
"""
import argparse
import os
import sys


def resolve_config_dir(data_dir, explicit):
    """config 根：--config-dir 显式优先；缺省探测数据根兄弟目录 config/。"""
    if explicit:
        return explicit
    sibling = os.path.join(os.path.dirname(os.path.abspath(data_dir)), "config")
    return sibling


def apply_data_dir(data_dir, config_dir=None):
    """设 env + patch 模块常量。必须在 import panel/events/views 之前调用。"""
    data_dir = os.path.abspath(data_dir)
    events_dir = os.path.join(data_dir, "task-events")
    snapshot_path = os.path.join(data_dir, "board-snapshot.json")

    # ⓪ 只读子目录自动建档：缺省空数据根（新机器/目录被清）也渲染空面板而非异常
    for sub in ("task-events", "console-logs", "feedback", "team-tasks",
                os.path.join("legacy", "workitems"), "checkpoints", "ingress"):
        os.makedirs(os.path.join(data_dir, sub), exist_ok=True)

    # ① 模块级 env 覆盖点（import 时读取）
    os.environ["HARNESS_EVENTS_DIR"] = events_dir          # events.py / status_cli.py
    os.environ["BOARD_SNAPSHOT_PATH"] = snapshot_path      # views.py
    os.environ.setdefault("WORKER_SCORES_PATH", os.path.join(data_dir, "feedback", "worker_scores.json"))  # panel.py
    os.environ.setdefault("WORKITEMS_DIR", os.path.join(data_dir, "legacy", "workitems"))                  # workitems.py
    os.environ.setdefault("HARNESS_CHECKPOINTS_DIR", os.path.join(data_dir, "checkpoints"))

    # ② path_constants patch（panel.py `from path_constants import …` 值拷贝的源头）
    pkg_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qdharness")
    if pkg_dir not in sys.path:
        sys.path.insert(0, pkg_dir)
    import path_constants as pc

    pc.DATA_DIR = data_dir
    pc.EVENTS_DIR = events_dir
    pc.SNAPSHOT_PATH = snapshot_path
    pc.TEAM_TASKS_DIR = os.path.join(data_dir, "team-tasks")
    pc.LEGACY_ITEMS_DIR = os.path.join(data_dir, "legacy", "workitems")
    pc.CHECKPOINTS_DIR = os.path.join(data_dir, "checkpoints")
    pc.INGRESS_DIR = os.path.join(data_dir, "ingress")
    pc.CONSOLE_LOG_DIR = os.path.join(data_dir, "console-logs")
    pc.DISPATCH_DECISION_LOG = os.path.join(pc.CONSOLE_LOG_DIR, "dispatch_decisions.jsonl")
    pc.SHADOW_DECISION_LOG = os.path.join(pc.CONSOLE_LOG_DIR, "shadow_decisions.jsonl")

    cfg_dir = resolve_config_dir(data_dir, config_dir)
    pc.CONFIG_DIR = cfg_dir
    pc.AGENT_REGISTRY = os.path.join(cfg_dir, "agent-registry.json")
    pc.ROUTING_RULES = os.path.join(cfg_dir, "routing_rules.yaml")
    pc.ROLE_SPECS = os.path.join(cfg_dir, "role_specs.yaml")

    # ③ 自算常量模块 patch（import 后 setattr：panel→views→replay 共享同一模块对象）
    import replay
    replay.TEAM_TASKS_DIR = pc.TEAM_TASKS_DIR
    import workitems
    workitems.WORKITEMS_DIR = pc.LEGACY_ITEMS_DIR

    return data_dir


def main(argv=None):
    ap = argparse.ArgumentParser(description="qd-dispatch 插件自包含面板启动器")
    ap.add_argument("--data-dir", required=True, help="数据根目录（task-events/console-logs 等的父目录）")
    ap.add_argument("--config-dir", default=None, help="config 根覆盖（缺省探测数据根兄弟目录 config/）")
    ap.add_argument("rest", nargs=argparse.REMAINDER, help="-- 之后的参数透传 panel.main")
    args = ap.parse_args(argv)

    rest = list(args.rest)
    if rest and rest[0] == "--":
        rest = rest[1:]
    if not rest:
        ap.error("缺少 panel.py 参数（如：-- html-stdout / snapshot-stdout / task-detail --task <id>）")
        return 2

    apply_data_dir(args.data_dir, args.config_dir)
    import panel
    panel.main(rest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
