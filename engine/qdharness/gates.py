#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gates.py — H3 强制关卡框架（Harness v2 第五层：防止「自觉失效」的门卫）。

设计依据：内部关卡框架设计（固定生命周期节点自动触发检查；事项六门
matter_gate 是「物理关卡>自觉纪律」的已验证范本——本框架纳入而非重做）。

分级语义：
- hard  硬拒绝：不过关事情物理上无法继续（写盘/交付/收工）
- soft  软提醒：输出 warnings 供提醒，不阻塞（立项/派单）

依赖倒置（项目分离 2026-11-19）：本框架零 deepassist 硬依赖——
kind=matter 的事项校验器由 deepassist 侧通过 register_matter_validator(fn)
注册（未注册时 kind=matter 写盘给 soft 提示不硬拦——框架中立）。

返回结构统一：{"gate": 关卡名, "level": "hard"|"soft", "ok": bool,
               "failures": [{"id": 门号, "detail": 说明}]}

集成点：
- 写盘关卡 kind=matter → 复用 matter_gate.gate_report（事项六门）
- 交付关卡 critic_review → 跨模型互审（独立评审者交叉复核，防共同盲区）
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 三级向上回溯至仓库根

# 六属性（任务登记簿 facet）：来源/目标/关联/判断分级/依赖/记忆索引
CHARTER_REQUIRED_ATTRS = ["source", "goal", "classification", "dependencies", "memory_index"]
CHARTER_SOFT_ATTRS = ["related"]

WAL_INPUT_KINDS = ("纠正", "决策", "数值")

# 依赖倒置注册点（项目分离 2026-11-19）：kind=matter 的校验器由宿主项目注册
MATTER_VALIDATORS = {}


DELIVER_HOOKS = []
from path_constants import CONSOLE_LOG_DIR  # 触发日志目录（单一事实源）


def register_deliver_hook(fn):
    """宿主项目注册交付钩子（fn(task, evidence)——未过互审时自动触发）。"""
    DELIVER_HOOKS.append(fn)


def register_matter_validator(fn):
    """宿主项目注册 matter 校验器（fn(path, content) → {ok, failures:[{id, detail}]}）。"""
    MATTER_VALIDATORS["matter"] = fn


def _log_trigger(gate: str, task_ref: str, level: str, ok: bool, failures: list) -> None:
    """触发日志（控制台原型 2026-11-20）：每关判定追加一行 JSONL（含门号）。
    故障降级：日志失败绝不影响关卡判定；HARNESS_LOG_DIR 可重定向（测试隔离）。"""
    try:
        import json as _json
        from datetime import datetime as _dt
        log_dir = os.environ.get("HARNESS_LOG_DIR") or CONSOLE_LOG_DIR
        os.makedirs(log_dir, exist_ok=True)
        entry = {
            "ts": _dt.now().isoformat(timespec="seconds"),
            "gate": gate,
            "task_ref": str(task_ref or "")[:40],
            "level": level,
            "ok": bool(ok),
            "failure_ids": [f.get("id", "") for f in (failures or [])],
        }
        with open(os.path.join(log_dir, "gate_triggers.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(_json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass  # 日志失败降级（不阻塞关卡）


def _result(gate: str, level: str, ok: bool, failures: list, task=None, task_ref=None) -> dict:
    res = {"gate": gate, "level": level, "ok": ok, "failures": failures}
    ref = task_ref or ((task or {}).get("task_id") or (task or {}).get("goal") or (task or {}).get("path") or "")
    _log_trigger(gate, ref, level, ok, failures)
    return res


def gate_charter(task_attributes: dict) -> dict:
    """关卡1 立项（soft 软提醒）：六属性齐全性检查——缺属性输出提醒不拒收。"""
    attrs = task_attributes or {}
    failures = []
    for k in CHARTER_REQUIRED_ATTRS:
        v = attrs.get(k)
        if v is None or (isinstance(v, str) and not v.strip()):
            failures.append({"id": f"charter/{k}", "detail": f"六属性缺失: {k}"})
    soft_missing = [k for k in CHARTER_SOFT_ATTRS if not attrs.get(k)]
    if soft_missing:
        failures.append({"id": "charter/related", "detail": f"软属性未填（提醒）: {', '.join(soft_missing)}"})
    return _result("charter", "soft", len(failures) == 0, failures, task=attrs)


def gate_dispatch(task_attributes: dict, route_decision: dict = None) -> dict:
    """关卡2 派单（soft 软提醒）：路由命中+验收标准已写——未命中/无验收输出提醒。"""
    attrs = task_attributes or {}
    failures = []
    rd = route_decision or {}
    if rd.get("fallback"):
        failures.append({"id": "dispatch/route-fallback",
                         "detail": f"路由未命中（fallback={rd.get('worker')}）——人工确认派单并考虑补规则表"})
    acceptance = attrs.get("acceptance") or rd.get("acceptance_template")
    if not acceptance:
        failures.append({"id": "dispatch/no-acceptance", "detail": "无验收标准——派单前应写验收标准（提醒）"})
    return _result("dispatch", "soft", len(failures) == 0, failures, task=task_attributes)


def gate_write_file(path: str, content: str, kind: str = "generic") -> dict:
    """关卡3 写盘（hard 硬拒绝）：按文件类型过对应门禁——不合格拒写报门号。"""
    failures = []
    # 路径安全（通用）：越界/敏感目录
    rp = os.path.realpath(path)
    import tempfile as _tempfile
    allowed = {os.path.realpath(ROOT), os.path.realpath(_tempfile.gettempdir())}  # 仓库根+系统临时目录（测试/工具沙箱）
    if not any(rp.startswith(a) for a in allowed):
        failures.append({"id": "write/path-escape", "detail": "写盘路径越出仓库根与临时沙箱"})
    if kind == "matter":
        # 事项写盘 → 宿主注册的校验器（依赖倒置：框架零宿主硬依赖）
        validator = MATTER_VALIDATORS.get("matter")
        if validator is None:
            failures.append({"id": "matter/validator-unregistered",
                             "detail": "matter 校验器未注册（宿主项目经 register_matter_validator 注册；"
                                       "未注册时软提示不硬拦——框架中立）"})
        else:
            try:
                rep = validator(path, content or "")
                for f in (rep.get("failures") or []):
                    failures.append({"id": f"matter/{f.get('id', 'unknown')}",
                                     "detail": str(f.get("detail", ""))[:100]})
            except Exception as e:
                failures.append({"id": "matter/gate-error", "detail": f"校验器执行异常: {str(e)[:100]}"})
    elif kind == "ticket":
        # 任务文件结构（H2 载体）：ticket_id+events 数组（事件流不可变由 tickets_v2 保证）
        if '"ticket_id"' not in (content or "") and "ticket_id" not in (content or ""):
            failures.append({"id": "ticket/structure", "detail": "任务文件缺 ticket_id"})
        if '"events"' not in (content or ""):
            failures.append({"id": "ticket/no-events", "detail": "任务文件缺 events 数组（事件流不完整）"})
    ok = len(failures) == 0
    return _result("write_file", "hard", ok, failures, task_ref=path)


def gate_deliver(task: dict, evidence: dict = None) -> dict:
    """关卡4 交付（hard 硬拒绝）：验证未跑拒收；验收标准逐条核；跨模型互审钩子。

    evidence 结构：
      {"validation_run": bool,                        # 验证跑过（碰撞/单测/playwright 任一）
       "validation_detail": str,                      # 验证说明
       "acceptance_checked": bool,                    # 验收标准逐条核过
       "critic_review": {"passed": bool, "reviewer": "reviewer-agent", "notes": str}  # 跨模型互审
      }
    """
    ev = evidence or {}
    failures = []
    if not ev.get("validation_run"):
        failures.append({"id": "deliver/no-validation",
                         "detail": "验证未跑（碰撞/单测/playwright 任一未执行）——未验证拒收"})
    if (task or {}).get("acceptance") and not ev.get("acceptance_checked"):
        failures.append({"id": "deliver/acceptance-unchecked",
                         "detail": "验收标准未逐条核对"})
    critic = ev.get("critic_review")
    if (task or {}).get("critic_required") and (not critic or not critic.get("passed")):
        failures.append({"id": "deliver/critic-not-passed",
                         "detail": "跨模型互审未通过或缺失（评审方≠执行方，防同源盲区）"})
        # H5 交付钩子（项目分离 2026-11-19 改注册点）：宿主项目经 register_deliver_hook(fn)
        # 注册交付后处理（如宿主项目的评审队列自动入队）——框架本体零宿主依赖。
        for hook in DELIVER_HOOKS:
            try:
                hook(task, ev)
            except Exception:
                pass  # 钩子异常降级（不阻塞关卡判定）
    ok = len(failures) == 0
    return _result("deliver", "hard", ok, failures, task=task)


def gate_close(task: dict, evidence: dict = None) -> dict:
    """关卡5 收工（hard 硬拒绝）：沉淀未写不许关单；台账销账核对。"""
    ev = evidence or {}
    failures = []
    t = task or {}
    sediment = t.get("sediment") or ev.get("sediment")
    if not sediment or (isinstance(sediment, str) and not sediment.strip()):
        failures.append({"id": "close/no-sediment",
                         "detail": "沉淀未写（经验/教训/可复用流程）——缺沉淀不许关单"})
    if t.get("ledger_open") and not ev.get("ledger_settled"):
        failures.append({"id": "close/ledger-unsettled", "detail": "台账未销账"})
    # 施工项：生产接线③——WAL 铁律结构化挂载（纠正/决策/数值类输入未落盘→阻断收工）
    wal = wal_check(t.get("input_kind") or ev.get("input_kind") or "",
                    bool(ev.get("wal_complied")))
    if wal["is_wal_kind"] and not wal["ok"]:
        failures.append({"id": "close/wal-unwritten",
                         "detail": "WAL 铁律：纠正/决策/数值类输入未落盘先回复——先写文件再收工"})
    ok = len(failures) == 0
    return _result("close", "hard", ok, failures, task=t)


def wal_check(input_kind: str, written_before_reply: bool) -> dict:
    """WAL 铁律结构化（贯穿层）：纠正/决策/数值类输入必须先落盘再回复。

    铁律原文：这类输入靠记忆回复会失真/丢失——先写文件是唯一合规路径。
    返回 {"input_kind", "ok", "detail"}；ok=False 时调用方应先落盘再继续。
    """
    is_wal_kind = any(k in str(input_kind or "") for k in WAL_INPUT_KINDS)
    ok = (not is_wal_kind) or bool(written_before_reply)
    detail = ("非 WAL 类输入，无需强制落盘" if not is_wal_kind
              else ("✅ 已先落盘再回复" if written_before_reply
                    else "纠正/决策/数值类输入未落盘先回复——违反 WAL 铁律，先写文件"))
    return {"input_kind": input_kind, "is_wal_kind": is_wal_kind, "ok": ok, "detail": detail}


def run_all_gates(task: dict, route_decision: dict = None, evidence: dict = None,
                  write_path: str = None, write_content: str = None, write_kind: str = None) -> dict:
    """五关卡一键巡检（调试/总报告用）：返回五关结果汇总。"""
    return {
        "charter": gate_charter((task or {}).get("attributes") or task),
        "dispatch": gate_dispatch(task, route_decision),
        "write_file": (gate_write_file(write_path, write_content, write_kind)
                       if write_path else {"gate": "write_file", "level": "hard", "ok": None,
                                           "failures": [], "skipped": True}),
        "deliver": gate_deliver(task, evidence),
        "close": gate_close(task, evidence),
    }
