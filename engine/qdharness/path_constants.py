#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""path_constants.py — 路径常量清单（单一事实源）。

ROOT 算法：repo_root(anchor) 从 anchor 向上找含 .git 的祖先=仓库根；
目录常量一律派生，禁止手写层数（11 次同错的根治）。
"""
import os


def repo_root(anchor=None) -> str:
    start = os.path.dirname(os.path.abspath(anchor or __file__))
    cur = start
    for _ in range(8):
        if os.path.isdir(os.path.join(cur, ".git")):
            return cur
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    return os.path.dirname(os.path.abspath(__file__))


def eng_root() -> str:
    return os.path.join(repo_root(__file__), "engineering")


def sub_dir(*parts) -> str:
    return os.path.join(eng_root(), *parts)


REPO_ROOT = repo_root(__file__)
ENG_ROOT = eng_root()
MODULE_DIR = sub_dir("qdharness")
TESTS_DIR = sub_dir("tests")
DATA_DIR = os.path.join(REPO_ROOT, "data")
EVENTS_DIR = os.path.join(DATA_DIR, "task-events")            # 事件记录簿（真相源）
TEAM_TASKS_DIR = os.path.join(DATA_DIR, "team-tasks")         # L2 台账（重放产出/兼容读）
LEGACY_ITEMS_DIR = os.path.join(DATA_DIR, "legacy", "workitems")  # 存量任务索引导入目录
CHECKPOINTS_DIR = os.path.join(DATA_DIR, "checkpoints")       # 断点锚点
INGRESS_DIR = os.path.join(DATA_DIR, "ingress")               # 入口消息登记
SNAPSHOT_PATH = os.path.join(DATA_DIR, "board-snapshot.json") # 快照
CONSOLE_LOG_DIR = os.path.join(DATA_DIR, "console-logs")      # 路由决策/关卡触发日志
CONFIG_DIR = os.path.join(REPO_ROOT, "config")
ROUTING_RULES = os.path.join(CONFIG_DIR, "routing_rules.yaml")
ROLE_SPECS = os.path.join(CONFIG_DIR, "role_specs.yaml")                # 职能规格（通用层）
AGENT_REGISTRY = os.path.join(CONFIG_DIR, "agent-registry.json")       # 执行者注册表（本地）
EXECUTOR_BINDINGS = os.path.join(CONFIG_DIR, "executor_bindings.local.yaml")  # 本地显式绑定
DISPATCH_DECISION_LOG = os.path.join(CONSOLE_LOG_DIR, "dispatch_decisions.jsonl")
SHADOW_DECISION_LOG = os.path.join(CONSOLE_LOG_DIR, "shadow_decisions.jsonl")
