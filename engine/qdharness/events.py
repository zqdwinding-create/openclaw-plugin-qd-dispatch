#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""events.py — 事件记录簿（真相源）。

设计依据：技术文档 §1.2（13 事件类型并集）/§3.2 写入协议三铁律（原子写/只追加/seq 校验）。
语义：
- append-only：事件只追加永不改写；状态=事件历史推导（不存独立状态字段）
- seq：task 内逐条递增（写入即按已有最大+1 计算，单行 O_APPEND 追加）
- 幂等：create 按 task_id 去重；稀疏节点事件（dispatch/deliver/verdict/failure）
  按 task+type+actor+payload 300 秒窗口去重
- 守卫：非法流转拒绝（重复认领/非受阻解除/未锚点续跑/失败缺签名等）
- 故障路径不崩溃：坏行跳过并计入 warnings
存储：data/task-events/<project>.jsonl（每行一个事件 JSON 对象）
"""
import json
import os
from datetime import datetime, timedelta

try:
    from path_constants import EVENTS_DIR
except ImportError:  # 直跑（非包导入）兜底
    EVENTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "task-events")

EVENTS_DIR = os.environ.get("HARNESS_EVENTS_DIR", EVENTS_DIR)

EVENT_TYPES = ("create", "enqueue", "dispatch", "claim", "progress", "checkpoint", "resume",
               "deliver", "verdict", "failure", "block", "unblock", "close")

STATUS_BY_LAST = {
    "create": "registered", "enqueue": "queued", "dispatch": "dispatched",
    "claim": "in_progress", "progress": None, "checkpoint": "checkpointed",
    "resume": "in_progress", "deliver": None, "verdict": None,  # verdict 按 payload 分流
    "failure": "failed", "block": "blocked", "unblock": "in_progress", "close": "archived",
}
SPARSE_IDEMPOTENT = ("dispatch", "deliver", "verdict", "failure")  # 稀疏幂等窗口覆盖的节点
IDEMPOTENT_WINDOW_SEC = 300
PRIORITIES = ("project-large", "long-mid", "short-small", "locked")


class LedgerError(Exception):
    pass


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _parse_ts(ts):
    try:
        return datetime.fromisoformat(ts)
    except Exception:
        return None


def project_path(project_id, events_dir=None):
    return os.path.join(events_dir or EVENTS_DIR, f"{project_id}.jsonl")


def load_stream(project_id, events_dir=None, with_warnings=False):
    """读全量事件流（坏行跳过；with_warnings=True 时返回 (stream, warnings)）。"""
    path = project_path(project_id, events_dir)
    stream, warnings = [], []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for i, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    stream.append(json.loads(line))
                except Exception:
                    warnings.append(f"第 {i} 行损坏已跳过")
    return (stream, warnings) if with_warnings else stream


def task_events(stream, task_id):
    return [e for e in stream if e.get("task_id") == task_id]


def derive_status(stream, task_id):
    """状态=事件历史推导；verdict 按 payload.passed 分流（done/dispatched）。"""
    status = "unknown"
    for e in task_events(stream, task_id):
        et = e.get("type")
        if et == "verdict":
            status = "done" if (e.get("payload") or {}).get("passed") else "dispatched"
            continue
        s = STATUS_BY_LAST.get(et)
        if s is not None:
            status = s
    return status


def _events_dir(events_dir):
    d = events_dir or EVENTS_DIR
    os.makedirs(d, exist_ok=True)
    return d


def _append_line(events_dir, project_id, entry):
    path = project_path(project_id, events_dir)
    with open(path, "a", encoding="utf-8") as fh:  # 单行小写入 + O_APPEND：原子追加
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _task_attributes(stream, task_id):
    for e in task_events(stream, task_id):
        if e["type"] == "create":
            return (e.get("payload") or {}).get("attributes") or {}
    return {}


def create_task(project_id, task_id, attributes, actor="system", ts=None):
    """登记工单（一次注册全程唯一）：task_id 幂等，缺 goal 拒收。

    M2 阶段子任务树属性约定（attributes 自由字典承载，本函数零改动）：
    - 母单可选键 charter（立项决议引用）/ raci（{responsible, accountable, consulted,
      informed} 四槽位，负责人唯一）；
    - 阶段子单键 phase（阶段名，默认词表随仓库词表定义）/ role（职能
      中文名，映射 role_specs.display_name）/ parent（母单 task_id）/ depends_on
      （前序子单列表，DAG 解锁语义见 is_unlocked）；
    - 母单 attributes.phases 计划可预置于 create；登记演进快照随母单 progress 事件
      payload.phases 追加（台账只追加，create 不改写），消费方取最新快照。
    """
    if not (attributes or {}).get("goal"):
        raise LedgerError("登记拒收：缺 goal（真相源最小完备属性）")
    stream = load_stream(project_id)
    if task_events(stream, task_id):
        raise LedgerError(f"工单已登记（task_id 幂等去重）: {task_id}")
    entry = {
        "event_id": f"e-{task_id}-1", "task_id": task_id, "seq": 1,
        "ts": ts or _now(), "actor": actor, "from_status": None,
        "to_status": "registered", "type": "create",
        "payload": {"attributes": dict(attributes or {})},
        "checkpoint_ref": None, "reason": None,
    }
    _append_line(None, project_id, entry)
    return entry


def append_event(project_id, task_id, etype, actor, payload=None, reason=None,
                 checkpoint_ref=None, ts=None):
    """追加事件（append-only 核心）：seq 递增+守卫+稀疏幂等+即落盘。

    ts 参数供测试注入时间（幂等窗口/时序断言）；生产缺省当前时间。
    稀疏幂等命中时返回 {"idempotent": True, ...}，不落盘。
    """
    if etype not in EVENT_TYPES:
        raise LedgerError(f"非法事件类型: {etype}")
    stream = load_stream(project_id)
    mine = task_events(stream, task_id)
    if not mine:
        raise LedgerError("工单必须先 create（空事件流只接受 create 事件）")
    status = derive_status(stream, task_id)
    now_s = ts or _now()
    # 稀疏幂等：300 秒窗口内同 task+type+actor+payload 只记一次
    if etype in SPARSE_IDEMPOTENT:
        window_start = _parse_ts(now_s) - timedelta(seconds=IDEMPOTENT_WINDOW_SEC) if _parse_ts(now_s) else None
        for e in reversed(mine):
            if e.get("type") != etype or e.get("actor") != actor:
                continue
            ets = _parse_ts(e.get("ts", ""))
            if window_start and ets and ets < window_start:
                break  # 更早的都在窗外
            if (e.get("payload") or {}) == (payload or {}):
                return dict(e, idempotent=True)
    # 守卫（状态机语义）
    if etype == "claim":
        if status in ("in_progress", "done", "archived", "resolved"):
            raise LedgerError(f"认领拒绝——当前状态 {status}（锁定防双会话覆盖/终态不可认领）")
    if etype == "unblock" and status != "blocked":
        raise LedgerError(f"非 blocked 状态不可 unblock（当前 {status}）")
    if etype == "resume" and status != "checkpointed":
        raise LedgerError(f"非 checkpointed 状态不可 resume（当前 {status}）")
    if etype == "failure":
        if status in ("done", "archived"):
            raise LedgerError(f"终态不可再登记失败（当前 {status}）")
        if not reason:
            raise LedgerError("failure 必须带 reason 失败签名（F 分类+特征）")
    if etype == "close" and status == "archived":
        raise LedgerError("已归档工单不可重复 close")
    seq = mine[-1]["seq"] + 1
    to_status = "done" if etype == "verdict" and (payload or {}).get("passed") else \
                ("dispatched" if etype == "verdict" else STATUS_BY_LAST.get(etype) or status)
    entry = {
        "event_id": f"e-{task_id}-{seq}", "task_id": task_id, "seq": seq,
        "ts": now_s, "actor": actor, "from_status": status, "to_status": to_status,
        "type": etype, "payload": dict(payload or {}),
        "checkpoint_ref": checkpoint_ref, "reason": reason,
    }
    _append_line(None, project_id, entry)
    return entry


def task_view(project_id, task_id, events_dir=None):
    """单工单重建视图（重放的原子操作）：{task_id, attributes, status, events}。"""
    stream, _ = load_stream(project_id, events_dir, with_warnings=True)
    mine = task_events(stream, task_id)
    return {"task_id": task_id, "attributes": _task_attributes(stream, task_id),
            "status": derive_status(stream, task_id), "events": mine}


def is_unlocked(project_id, task_id, events_dir=None, store=None):
    """DAG 依赖解锁：depends_on 全部到达终态（done/archived/delivered）。"""
    stream = load_stream(project_id, events_dir)
    deps = (_task_attributes(stream, task_id) or {}).get("depends_on") or []
    for dep in deps:
        dep_status = derive_status(stream, dep)
        if dep_status not in ("done", "archived", "resolved"):
            return False
    return True


def priority_rank(attributes):
    p = (attributes or {}).get("priority") or (attributes or {}).get("classification") or "short-small"
    order = {"project-large": 0, "long-mid": 1, "short-small": 2, "locked": 3}
    return order.get(p, 2)


def sort_items(items):
    """按优先级档排序（队列语义）。"""
    return sorted(items, key=lambda it: priority_rank(it.get("attributes") or it))


def all_projects(events_dir=None):
    d = events_dir or EVENTS_DIR
    if not os.path.isdir(d):
        return []
    return [f[:-6] for f in sorted(os.listdir(d)) if f.endswith(".jsonl")]
