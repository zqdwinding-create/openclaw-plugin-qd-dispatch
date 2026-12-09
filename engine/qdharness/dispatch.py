#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dispatch.py — 自动派单引擎 S1：职能匹配、执行位解析与可审计决策。

S1 铁律：只计算推荐，不写 dispatch/block 事件，不调用宿主派发器。
决策同时保留 score（排序）与 confidence（门槛），以及每个候选的去向。
"""
import argparse
import contextlib
import copy
import hashlib
import json
import os
import re
import sys
from datetime import datetime

try:  # POSIX 文件锁；非 POSIX 平台退化为无锁
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

import yaml

import events
import llm_classify as llm_mod
import router
import tempfile
from guarded_io import guarded_write
from path_constants import CONFIG_DIR, DATA_DIR, DISPATCH_DECISION_LOG, EXECUTOR_BINDINGS, REPO_ROOT, ROLE_SPECS, ROUTING_RULES, SHADOW_DECISION_LOG
from registry import load_registry_with_warnings


def events_mod_derive_status(mine, task_id):
    """derive_status 的单工单事件入参直转（scan_unlocked 内使用，避免全流误传）。"""
    return events.derive_status(mine, task_id)

DISPATCHABLE_STATUSES = {"registered", "queued", "dispatched", "failed", "blocked"}
DEFAULT_THRESHOLDS = {
    "auto_dispatch_min_confidence": 0.60,
    "capability_coverage_min": 0.50,
    "audit_sample_rate": 0.30,
}
# 纯函数调用未提供 now 时的确定值；交互入口总由 recommend_task 注入真实时间。
PURE_TS = "1970-01-01T00:00:00"


class DispatchError(Exception):
    """派单引擎错误基类。"""


class DispatchEvidenceError(DispatchError):
    """缺创建事件或决策证据时拒收，禁止生成无源推荐。"""


class DispatchConfigError(DispatchError):
    """仓库自带职能规格损坏时硬失败。"""


class DispatchSafetyError(DispatchError):
    """决策记录试图越过 S1 只算不派边界。"""


class DispatchStageLocked(DispatchSafetyError):
    """实际派发阶段未授权，硬拒绝。"""


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _coverage(required, actual):
    required = set(required or [])
    return len(required & set(actual or [])) / len(required) if required else 1.0


def _rounded(value):
    return round(float(value), 6)


_BACKFILL_PREFIX = re.compile(r"^【补录(?:·[^】]*)?】\s*")  # 与 panel._parse_goal 同款：登记约定的补录前缀


def normalize_goal(goal):
    """归类前剥掉登记约定的【补录·…】前缀——】后才是真实任务名（panel 渲染同口径）。

    不剥会把前缀里的「原派单」当成任务内容误命中「派单」；非补录的方括号标签是用户写的
    内容，保留参与归类。
    """
    return _BACKFILL_PREFIX.sub("", str(goal or "").strip(), count=1)


def _alias_in_text(alias, text):
    """ASCII 别名按词边界匹配（避免 latest 里的 test、reviewer 里的 review 误命中）；中文按子串。"""
    if alias.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", text) is not None
    return alias in text


def _alias_spans(alias, text):
    """别名在文本中的全部出现区间 (start, end)；ASCII 按词边界，中文按子串。"""
    if alias.isascii():
        return [(m.start(), m.end()) for m in
                re.finditer(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", text)]
    spans, start = [], text.find(alias)
    while start != -1:
        spans.append((start, start + len(alias)))
        start = text.find(alias, start + 1)
    return spans


def _alias_guards(taxonomy):
    """别名守卫 {别名: [短语…]}：文本含任一守卫短语时该别名不算命中（开发票≠开发、验证码≠验证）。"""
    guards = {}
    for item in taxonomy or []:
        for alias, phrases in (item.get("guard") or {}).items():
            guards[str(alias).casefold()] = [str(phrase).casefold() for phrase in phrases or []]
    return guards


def _all_type_hits(text, rules, guards=None):
    """各规则在文本上的未遮蔽命中 {rule_id: [别名…]}。

    嵌套别名遮蔽：被更长别名完全包含的出现不算——「巡检报告」里的「报告」不再让文档规则
    命中（独立窄审 Q2：交付物名词抢占职能动词）。规则内最长优先，等长按书写顺序。
    """
    guards = guards or {}
    occurrences = []  # (start, end, rule_index, value_order, rule_id, value)
    for rule_index, rule in enumerate((rules or {}).get("rules") or []):
        cond = (rule.get("match") or {}).get("type")
        values = cond if isinstance(cond, list) else [cond]
        for order, value in enumerate(values):
            if not value:
                continue
            alias = str(value).casefold()
            if any(phrase in text for phrase in guards.get(alias, ())):
                continue
            for start, end in _alias_spans(alias, text):
                occurrences.append((start, end, rule_index, order, rule["id"], str(value)))
    kept = [occ for occ in occurrences if not any(
        other[0] <= occ[0] and occ[1] <= other[1] and (other[1] - other[0]) > (occ[1] - occ[0])
        for other in occurrences)]
    kept.sort(key=lambda occ: (occ[2], -(occ[1] - occ[0]), occ[3]))
    out = {}
    for occ in kept:
        hits = out.setdefault(occ[4], [])
        if occ[5] not in hits:
            hits.append(occ[5])
    return out


def type_candidates(goal, rules, taxonomy=None):
    """目标命中的各规则别名（归类依据留痕）；多条规则同时命中＝关键词竞争，按规则表顺序裁定。"""
    text = normalize_goal(goal).casefold()
    return _all_type_hits(text, rules, _alias_guards(taxonomy))


def classify_goal(goal, taxonomy, rules=None):
    """用能力词表别名做确定性归类；归不出返回 None，不调用模型。

    给定规则表时按规则表顺序取首个命中的 type 值（设计 §8.5：命中多个取规则表顺序
    最先出现的），保证归出来的 type 一定能被一级路由消费；被更长别名包含的出现被遮蔽
    （「巡检报告」不算「报告」）；词表里的 guard 短语出现的别名不算命中。不给规则表时
    退回词表别名最长匹配（供纯词表场景使用）。
    """
    text = normalize_goal(goal).casefold()
    if not text:
        return None
    guards = _alias_guards(taxonomy)
    if rules:
        hits = _all_type_hits(text, rules, guards)
        for rule in rules.get("rules") or []:
            if hits.get(rule["id"]):
                return hits[rule["id"]][0]
        return None
    aliases = []
    for item in taxonomy or []:
        for alias in item.get("aliases") or []:
            folded = str(alias).casefold()
            if any(phrase in text for phrase in guards.get(folded, ())):
                continue
            aliases.append(str(alias))
    for alias in sorted(aliases, key=lambda value: (-len(value), value.casefold())):
        if _alias_in_text(alias.casefold(), text):
            return alias
    return None


_LEXICON_CACHE = {"key": None, "taxonomy": None, "rules": None}


def load_type_lexicon():
    """入口归类用的（能力词表, 规则表）；按两个配置文件的 mtime 缓存，改配置无需重启。"""
    key = tuple(os.path.getmtime(path) if os.path.exists(path) else None
                for path in (ROLE_SPECS, ROUTING_RULES))
    if _LEXICON_CACHE["key"] != key:
        with open(ROLE_SPECS, encoding="utf-8") as fh:
            taxonomy = (yaml.safe_load(fh) or {}).get("taxonomy") or []
        _LEXICON_CACHE.update(key=key, taxonomy=taxonomy, rules=router.load_rules())
    return _LEXICON_CACHE["taxonomy"], _LEXICON_CACHE["rules"]


def classify_task_goal(goal, strict=False):
    """入口登记链路调用的唯一归类口（设计 §8.5 ②：归类函数只放一份）。

    归不出返回 None。配置异常时：strict=False 吞掉返回 None（旁路底线）；strict=True
    抛出，让入口把「归类失败」作为告警带回调用方，而不是静默降级成「归不出」。
    """
    try:
        taxonomy, rules = load_type_lexicon()
        return classify_goal(goal, taxonomy, rules)
    except Exception:
        if strict:
            raise
        return None


def normalize_explicit_type(value):
    """人工显式 type 归一：大小写不敏感地匹配规则表 type 值；非法/非字符串返回 None。

    路由对 type 是大小写敏感的精确相等，显式值不入词表就会落 route.unmatched——
    与其静默存一个永远路由不了的值，不如在这里判非法（入口会回退自动归类并告警）。
    """
    if not isinstance(value, str) or not value.strip():
        return None
    wanted = value.strip().casefold()
    _, rules = load_type_lexicon()
    for rule in rules.get("rules") or []:
        cond = (rule.get("match") or {}).get("type")
        for candidate in cond if isinstance(cond, list) else [cond]:
            if str(candidate).casefold() == wanted:
                return str(candidate)
    return None


def dispatchable(status, task_attributes, stream):
    """可派性检查；stream 应为该工单的事件。返回 (ok, 原因码)。"""
    attrs = task_attributes or {}
    if any(event.get("type") == "claim" for event in stream or []):
        return False, "task.already_claimed"
    if attrs.get("priority") == "locked":
        return False, "task.locked"
    if status not in DISPATCHABLE_STATUSES:
        return False, "task.not_dispatchable"
    return True, None


def score_candidate(entry, role_spec):
    """设计 §5.4：score 用于排序，confidence 只由能力覆盖与启用状态决定。"""
    required = role_spec.get("required_capabilities") or []
    preferred = role_spec.get("preferred_capabilities") or []
    required_tools = role_spec.get("required_tools") or []
    tools = entry.get("tools")
    coverage = _coverage(required, entry.get("capabilities"))
    preferred_coverage = _coverage(preferred, entry.get("capabilities")) if preferred else 0.5
    if not required_tools:
        tool_fit = 1.0
    elif tools is None:
        tool_fit = 0.5
    else:
        tool_fit = _coverage(required_tools, tools)
    availability = 1.0 if entry.get("status") == "active" else 0.0
    score = (0.55 * coverage + 0.15 * tool_fit + 0.15 * preferred_coverage
             + 0.15 * availability)
    return {
        "score": _rounded(score),
        "coverage": _rounded(coverage),
        "confidence": _rounded(coverage * availability),
        "breakdown": {
            "capability_coverage": _rounded(coverage),
            "tool_fit": _rounded(tool_fit),
            "preferred_coverage": _rounded(preferred_coverage),
            "availability": _rounded(availability),
            "penalty": 0.0,
        },
    }


def _audit_settings(role_spec, ctx, registry):
    settings = role_spec.get("audit") or {}
    if not settings:
        return None
    originals = set(ctx.get("lineage_agents") or [])
    original_family = ctx.get("original_model_family")
    if not original_family:
        original_family = next((entry.get("model_family") for agent_id, entry in registry.items()
                                if agent_id in originals and entry.get("model_family")), None)
    families = {entry.get("model_family") for entry in registry.values()
                if entry.get("status") == "active" and entry.get("model_family")}
    if original_family:
        families.add(original_family)
    multi_model = len(families) >= 2
    hint = None
    if multi_model and settings.get("family_hint"):
        hint = f"审计建议用不同模型（原执行者的模型家族：{original_family or '未知'}）"
    return {
        "independence": settings.get("independence", "hint"),
        "originals": originals,
        "original_family": original_family,
        "family_hint": multi_model,
        "hint": hint,
        "layer3_sample_rate": float(settings.get("audit_sample_rate", 0.30)),
    }


def _candidate_row(entry, role_spec, outcome, reason=None, audit=None, original_family=None):
    scored = score_candidate(entry, role_spec) if entry.get("status") == "active" else {
        "score": None, "coverage": 0.0, "confidence": 0.0,
        "breakdown": {"capability_coverage": 0.0, "tool_fit": 0.0,
                      "preferred_coverage": 0.0, "availability": 0.0, "penalty": 0.0},
    }
    row = {"agent_id": entry.get("agent_id"), "score": scored["score"],
           "coverage": scored["coverage"], "confidence": scored["confidence"],
           "outcome": outcome, "score_breakdown": scored["breakdown"]}
    if reason:
        row["reason"] = reason
    if audit is not None:
        family = entry.get("model_family")
        row["independence"] = {
            "not_original": entry.get("agent_id") not in audit["originals"],
            "different_family": bool(original_family and family and family != original_family),
        }
    return row


def _rank_audit_candidate(row):
    independence = row.get("independence") or {}
    return (-int(independence.get("not_original", False)),
            -int(independence.get("different_family", False)),
            -float(row["score"]), -float(row["coverage"]), row["agent_id"])


def _bindings_for(bindings, role_id):
    if isinstance(bindings, dict):
        items = bindings.get("bindings", bindings) if "bindings" in bindings else bindings
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict) and item.get("role") == role_id]
        if isinstance(items, dict):
            values = items.get(role_id) or []
            return [item for item in values if isinstance(item, dict)]
    return []


def _generic_for(role_spec, generic_executors):
    generic_id = role_spec.get("default_generic")
    if isinstance(generic_id, dict):
        return copy.deepcopy(generic_id)
    if generic_executors and generic_id in generic_executors:
        return copy.deepcopy(generic_executors[generic_id])
    if not generic_id:
        return None
    # 零配置兜底也必须有完整候选去向；通用卡未单独配置时从职能规格派生。
    return {"id": generic_id, "display_name": "通用" + role_spec.get("display_name", role_spec["id"]),
            "capabilities": list(dict.fromkeys((role_spec.get("required_capabilities") or [])
                                               + (role_spec.get("preferred_capabilities") or []))),
            "tools": list(role_spec.get("required_tools") or []),
            "mode": role_spec.get("mode_preference", "subagent-light")}


def hard_filter(registry, role_spec, ctx, thresholds=None):
    """停用与审计硬条件直接剔除；普通能力不足在 L1 再记 rejected，保留 L0 用户指定。"""
    thresholds = thresholds or {}
    audit = _audit_settings(role_spec, ctx, registry)
    alive, rejected = [], []
    minimum = float(thresholds.get("capability_coverage_min", 0.50))
    for agent_id in sorted(registry):
        entry = registry[agent_id]
        reason = None
        if entry.get("status") != "active":
            reason = "status.disabled"
        elif audit and audit["independence"] == "strict" and agent_id in audit["originals"]:
            reason = "audit.not_independent"
        elif audit and _coverage(role_spec.get("required_capabilities"), entry.get("capabilities")) < minimum:
            reason = "capability.coverage_below_threshold"
        if reason:
            rejected.append({"agent_id": agent_id, "reason": reason})
        else:
            alive.append(entry)
    return alive, rejected, audit


def decide_level(role_spec, candidates, rejected, bindings, ctx, thresholds,
                 generic_executors=None, audit=None):
    """L0 绑定 → L1 能力 → L2 通用 → L3 人工；逐级保留候选去向。"""
    by_id = {entry["agent_id"]: entry for entry in candidates}
    rejected_by_id = {item["agent_id"]: item for item in rejected}
    rows = []
    minimum = float(thresholds.get("capability_coverage_min", 0.50))
    auto_minimum = float(thresholds.get("auto_dispatch_min_confidence", 0.60))

    for agent_id in sorted({*by_id.keys(), *rejected_by_id.keys()}):
        if agent_id in by_id:
            rows.append(_candidate_row(by_id[agent_id], role_spec, "lower_scored", audit=audit,
                                       original_family=audit["original_family"] if audit else None))
        else:
            rows.append({"agent_id": agent_id, "score": None, "coverage": 0.0, "confidence": 0.0,
                         "outcome": "rejected", "reason": rejected_by_id[agent_id]["reason"]})

    role_id = role_spec.get("id")
    selected = None
    level = None
    fallback_reason = None
    binding_rows = sorted(_bindings_for(bindings, role_id),
                          key=lambda item: (-int(item.get("priority", 0)), str(item.get("agent", ""))))
    for binding in binding_rows:
        agent_id = binding.get("agent")
        entry = by_id.get(agent_id)
        if entry is None:
            reason = rejected_by_id.get(agent_id, {}).get("reason", "binding.agent_not_registered")
            if agent_id not in rejected_by_id:
                rejected.append({"agent_id": agent_id, "reason": "binding.agent_not_registered"})
                rejected_by_id[agent_id] = rejected[-1]
                rows.append({"agent_id": agent_id, "score": None, "coverage": 0.0,
                             "confidence": 0.0, "outcome": "rejected",
                             "reason": "binding.agent_not_registered"})
            else:
                reason = "binding.agent_not_registered"
                rejected_by_id[agent_id]["reason"] = reason
                next(row for row in rows if row["agent_id"] == agent_id)["reason"] = reason
            continue
        selected = entry
        level = "L0"
        break

    if selected is not None:
        # L0 是用户显式指定，其余候选并非"分数更低"而是"被绑定优先"，标注要如实。
        for row in rows:
            if row["agent_id"] in by_id and row["agent_id"] != selected["agent_id"]:
                row.update(outcome="not_selected", reason="binding_precedence")

    if selected is None:
        eligible = []
        for entry in candidates:
            coverage = _coverage(role_spec.get("required_capabilities"), entry.get("capabilities"))
            if coverage < minimum:
                reason = "capability.coverage_below_threshold"
                rejected.append({"agent_id": entry["agent_id"], "reason": reason})
                rejected_by_id[entry["agent_id"]] = rejected[-1]
                row = next(row for row in rows if row["agent_id"] == entry["agent_id"])
                row.update(outcome="rejected", reason=reason)
            else:
                eligible.append(entry)
        if eligible:
            scored = {entry["agent_id"]: _candidate_row(
                entry, role_spec, "lower_scored", audit=audit,
                original_family=audit["original_family"] if audit else None) for entry in eligible}
            if audit:
                ordered = sorted(eligible, key=lambda entry: _rank_audit_candidate(scored[entry["agent_id"]]))
            else:
                ordered = sorted(eligible, key=lambda entry: (
                    -scored[entry["agent_id"]]["score"], -scored[entry["agent_id"]]["coverage"],
                    entry["agent_id"]))
            selected = ordered[0]
            level = "L1"

    confidence = 0.0
    score = None
    breakdown = {"capability_coverage": 0.0, "tool_fit": 0.0, "preferred_coverage": 0.0,
                 "availability": 0.0, "penalty": 0.0}
    executor = None
    mode = role_spec.get("mode_preference", "")

    def select_row(agent_id):
        for row in rows:
            if row["agent_id"] == agent_id:
                row["outcome"] = "selected"
                return row
        return None

    if selected is not None and level == "L0":
        row = select_row(selected["agent_id"])
        score, breakdown = row["score"], row["score_breakdown"]
        confidence = 1.0  # L0 的置信度来自用户显式指定，不由工具分补偿。
        executor = {"agent_id": selected["agent_id"], "name": selected.get("name", selected["agent_id"]),
                    "model_family": selected.get("model_family")}
    elif selected is not None and level == "L1":
        row = select_row(selected["agent_id"])
        score, breakdown = row["score"], row["score_breakdown"]
        confidence = row["coverage"]
        executor = {"agent_id": selected["agent_id"], "name": selected.get("name", selected["agent_id"]),
                    "model_family": selected.get("model_family")}
        if confidence < auto_minimum:
            fallback_reason = "confidence_below_auto_threshold"
    else:
        generic = _generic_for(role_spec, generic_executors)
        if generic:
            entry = {"agent_id": generic["id"], "name": generic.get("display_name", generic["id"]),
                     "model_family": None, "capabilities": generic.get("capabilities") or [],
                     "tools": generic.get("tools"), "status": "active"}
            row = _candidate_row(entry, role_spec, "selected")
            rows.append(row)
            score, breakdown = row["score"], row["score_breakdown"]
            confidence = row["coverage"]
            executor = {"agent_id": generic["id"], "name": entry["name"], "model_family": None}
            level, fallback_reason, mode = "L2", "no_matching_local_executor", generic.get("mode", mode)
        else:
            level, fallback_reason = "L3", "unresolvable_escalate_to_human"

    would_auto = level in {"L0", "L1"} and confidence >= auto_minimum and fallback_reason is None
    return {"level": level, "executor": executor, "confidence": _rounded(confidence),
            "score": score, "score_breakdown": breakdown, "candidates": rows, "rejected": rejected,
            "fallback_reason": fallback_reason, "auto": False, "would_auto": would_auto,
            "mode": mode, "acceptance": role_spec.get("acceptance_template", "")}


def resolve_executor(role_spec, registry, bindings, ctx, thresholds, llm_hints=None,
                     generic_executors=None):
    """纯函数执行位解析；llm_hints 仅留痕，不改变确定性规则的结果。"""
    evidence = ctx.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        raise DispatchEvidenceError("决策拒收：缺 evidence（创建事件/来源指纹）")
    merged_thresholds = dict(DEFAULT_THRESHOLDS)
    merged_thresholds.update(thresholds or {})
    candidates, rejected, audit = hard_filter(registry, role_spec, ctx, merged_thresholds)
    decision = decide_level(role_spec, candidates, rejected, bindings, ctx,
                            merged_thresholds, generic_executors, audit)
    role_id = role_spec.get("id")
    decision.update({
        "task_id": ctx.get("task_id"), "stream_id": ctx.get("stream_id", "ingress"),
        "input_attributes": copy.deepcopy(ctx.get("input_attributes") or {}),
        "matched_rule": ctx.get("matched_rule"), "role": role_id,
        "role_display": role_spec.get("display_name", role_id),
        "decided_by": ctx.get("decided_by", "dispatch-engine"),
        "mode": ctx.get("mode") or decision["mode"],
        "acceptance": ctx.get("acceptance") or decision["acceptance"],
        "outcome": "shadow", "attempt": int(ctx.get("attempt", 1)),
        "ts": ctx.get("now") or PURE_TS, "evidence": copy.deepcopy(evidence),
        "llm_hints": copy.deepcopy(llm_hints),
    })
    if audit:
        decision["audit"] = {key: audit[key] for key in
                             ("independence", "family_hint", "hint", "layer3_sample_rate")}
    stable = {key: value for key, value in decision.items() if key not in {"ts"}}
    decision["decision_id"] = "dc-" + hashlib.sha256(_canonical(stable).encode("utf-8")).hexdigest()[:16]
    # A14（审计：decision_id 未能独立复现）：派生原像随档固化——任何人事后可独立复算
    # decision_id = sha256(preimage)[:16]，不再依赖当时内存态；存量单不受影响。
    decision["decision_id_preimage"] = _canonical(stable)
    return decision


def validate_role_specs(specs, routing_rules):
    """仓库配置硬校验：词表、引用、worker 认领与通用执行者完整性。"""
    errors = []
    taxonomy = specs.get("taxonomy") or []
    known = {item.get("id") for item in taxonomy}
    if len(known) != len(taxonomy):
        errors.append("taxonomy id 重复")
    generic_ids = {item.get("id") for item in specs.get("generic_executors") or []}
    role_ids = set()
    claimed = set()
    for role in specs.get("roles") or []:
        role_id = role.get("id")
        if not role_id or role_id in role_ids:
            errors.append(f"role id 缺失或重复: {role_id}")
        role_ids.add(role_id)
        claimed.update(role.get("routing_workers") or [])
        for field in ("required_capabilities", "preferred_capabilities"):
            unknown = set(role.get(field) or []) - known
            if unknown:
                errors.append(f"{role_id}: {field} 不在词表内: {sorted(unknown)}")
        if role.get("default_generic") and role["default_generic"] not in generic_ids:
            errors.append(f"{role_id}: default_generic 不存在: {role['default_generic']}")
    workers = {rule.get("worker") for rule in routing_rules.get("rules") or []}
    workers.add((routing_rules.get("fallback") or {}).get("worker"))
    for worker in sorted(workers - claimed, key=str):
        errors.append(f"worker 未被任何 role 认领: {worker}")
    return errors


def validate_bindings(bindings, registry):
    """绑定配置软校验；运行期失效绑定跳过并进入 rejected。"""
    errors = []
    items = bindings.get("bindings", []) if isinstance(bindings, dict) else (bindings or [])
    for item in items:
        if not isinstance(item, dict):
            errors.append("绑定条目不是对象")
            continue
        agent = item.get("agent")
        if agent not in registry:
            errors.append(f"绑定指向未注册执行者: {agent}")
    return errors


def load_role_specs(path=ROLE_SPECS, rules_path=ROUTING_RULES):
    with open(path, encoding="utf-8") as fh:
        specs = yaml.safe_load(fh) or {}
    errors = validate_role_specs(specs, router.load_rules(rules_path))
    if errors:
        raise DispatchConfigError("; ".join(errors))
    return specs


def load_bindings(path=None):
    """本地绑定软加载；坏文件视作空绑定并返回 warnings，不拖垮引擎。"""
    path = path or os.environ.get("HARNESS_BINDINGS") or EXECUTOR_BINDINGS
    if not os.path.exists(path):
        return {"bindings": []}
    try:
        with open(path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        if not isinstance(data, dict) or not isinstance(data.get("bindings", []), list):
            raise ValueError("bindings 必须是列表")
        return data
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return {"bindings": [], "warnings": [f"绑定表无法读取，按空绑定运行: {type(exc).__name__}"]}


def preflight(specs, registry, bindings=None):
    """启动期只读自检：每个职能的可达路径，不扫描宿主。"""
    generics = {item["id"]: item for item in specs.get("generic_executors") or []}
    thresholds = dict(DEFAULT_THRESHOLDS)
    thresholds.update(specs.get("thresholds") or {})
    result = {"ok": True, "roles": {}, "errors": []}
    for role in specs.get("roles") or []:
        paths = []
        if any(item.get("agent") in registry and registry[item["agent"]].get("status") == "active"
               for item in _bindings_for(bindings or {}, role["id"])):
            paths.append("L0")
        if any(entry.get("status") == "active" and _coverage(
                role.get("required_capabilities"), entry.get("capabilities"))
                >= thresholds["capability_coverage_min"] for entry in registry.values()):
            paths.append("L1")
        if role.get("default_generic") in generics:
            paths.append("L2")
        if not paths:
            result["errors"].append(f"职能不可达: {role['id']}")
        result["roles"][role["id"]] = {"reachable": bool(paths), "paths": paths,
                                       "unresolvable": not paths}
    result["ok"] = not result["errors"]
    return result


def _constraint_failures(rule, attrs):
    """规则里非 type 约束的不满足项；标记哪些是入口根本不产出的属性。"""
    match = rule.get("match") or {}
    failures = []
    if match.get("complexity") is not None and not router._match_value(match["complexity"], attrs.get("complexity")):
        failures.append("complexity")
    limit = match.get("max_duration_sec")
    if limit is not None:
        actual = attrs.get("duration_sec")
        if not isinstance(actual, (int, float)) or actual > limit:
            failures.append("duration_sec")
    return failures


def _route_without_logging(attrs, rules):
    """复用规则与匹配器但不调用带日志副作用的 router.route()。

    两段判定：①严格命中（全部约束满足）；②容错命中——type 命中但仅剩入口
    从不产出的属性（complexity / duration_sec）不满足（设计 §8.5 已预告的口径
    缺口）。容错命中不伪装成严格命中：route_strict_matched=false 且
    route_note=constraint_tolerated，比对报告分列两种覆盖率。
    """
    for rule in rules.get("rules") or []:
        if router.evaluate_rule(rule, attrs):
            return {"matched_rule": rule["id"], "worker": rule["worker"],
                    "mode": rule.get("mode", ""), "acceptance_template": rule.get("acceptance_template", ""),
                    "fallback": False, "strict": True, "note": None}
    actual_type = str(attrs.get("type") or "").casefold()
    for rule in rules.get("rules") or []:
        cond = (rule.get("match") or {}).get("type")
        values = cond if isinstance(cond, list) else [cond]
        if not any(value and str(value).casefold() in actual_type for value in values):
            continue
        failures = _constraint_failures(rule, attrs)
        never_produced = [name for name in failures
                          if attrs.get("complexity" if name == "complexity" else "duration_sec") is None]
        if failures and len(never_produced) == len(failures):
            return {"matched_rule": rule["id"], "worker": rule["worker"],
                    "mode": rule.get("mode", ""), "acceptance_template": rule.get("acceptance_template", ""),
                    "fallback": False, "strict": False, "note": "constraint_tolerated"}
    fallback = rules.get("fallback") or {}
    return {"matched_rule": None, "worker": fallback.get("worker", "编排者"),
            "mode": fallback.get("mode", "human-review"), "acceptance_template": "",
            "fallback": True, "strict": False, "note": None}


def _latest_goal(mine, attrs):
    """有效目标：最新一条 progress.payload.title_v2 覆盖 create 目标（v2 提炼标题口径）。"""
    goal, source = attrs.get("goal"), "create.attributes.goal"
    for event in mine:
        if event.get("type") == "progress" and (event.get("payload") or {}).get("title_v2"):
            goal = event["payload"]["title_v2"]
            source = "progress.title_v2"
    return goal, source


TYPE_SOURCE_ENGINE = "goal_fallback"   # 引擎按目标归类（只是留痕，推荐时现算）
TYPE_SOURCE_MANUAL = "manual"         # 人工指定（定论：优先于引擎归类与 create 属性）
TYPE_ANNOTATION_SOURCES = (TYPE_SOURCE_ENGINE, TYPE_SOURCE_MANUAL)


def _type_annotation(mine):
    """最后一条有效 type 标注的 (type, 元信息)；type 可为 None（撤回）。

    只认 type_source 在 TYPE_ANNOTATION_SOURCES 里的 progress（来源不明的标注不当作定论）；
    标注之后目标又被提炼标题改写则视为过期（返回 (None, None)）。
    """
    annotated, meta = None, None
    for event in mine:
        if event.get("type") != "progress":
            continue
        payload = event.get("payload") or {}
        if payload.get("title_v2"):
            annotated, meta = None, None
        elif payload.get("type_source") in TYPE_ANNOTATION_SOURCES and "type" in payload:
            value = payload.get("type")
            annotated = str(value) if isinstance(value, str) and value.strip() else None
            meta = {"event_id": event.get("event_id"), "origin": payload.get("type_origin"),
                    "source": payload.get("type_source"), "type": annotated}
    return annotated, meta


def recommend_task(task_id, stream, specs=None, registry=None, bindings=None, rules=None,
                   thresholds=None, now=None, stream_id="ingress", hybrid=None):
    """对单张工单做反事实推荐；S1 不因已完成/已认领而隐瞒计算结果。"""
    mine = events.task_events(stream or [], task_id)
    create = next((event for event in mine if event.get("type") == "create"), None)
    if not create:
        raise DispatchEvidenceError(f"决策拒收：{task_id} 缺 create 事件证据")
    attrs = copy.deepcopy((create.get("payload") or {}).get("attributes") or {})
    goal, goal_source = _latest_goal(mine, attrs)
    annotated_type, annotation_meta = _type_annotation(mine)

    specs = specs or load_role_specs()
    if registry is None:
        registry, registry_warnings = load_registry_with_warnings()
    else:
        registry_warnings = []
    bindings = bindings if bindings is not None else load_bindings()
    rules = rules or router.load_rules()
    merged_thresholds = dict(DEFAULT_THRESHOLDS)
    merged_thresholds.update(specs.get("thresholds") or {})
    merged_thresholds.update(thresholds or {})

    create_type = attrs.get("type")
    # 入口自动归类的 type 不是人工定论：目标之后被提炼标题改写，就按新目标重算；
    # 显式指定（type_source=explicit）或目标未改写的，create 属性仍然有效。
    create_type_current = bool(create_type) and (
        attrs.get("type_source") != "classified" or goal_source != "progress.title_v2")
    # type 优先级（设计 §8.5 ③ + §5.9 混合模式）：未过期的人工标注 > create 属性 >
    # 引擎兜底现算（关键词）> LLM 辅助判断（仅关键词也推不出时触发，输出必须落
    # 词表合法别名，低置信/失败→维持 L3 人工）。人工标注优先级不受混合模式影响。
    if annotation_meta and annotation_meta.get("source") == TYPE_SOURCE_MANUAL and annotated_type:
        effective_type, type_source = annotated_type, "manual.type"
    elif create_type_current:
        effective_type, type_source = create_type, "create.attributes.type"
    else:
        effective_type = classify_goal(goal, specs.get("taxonomy"), rules)
        type_source = "goal_fallback"
    # 混合模式（设计 §5.9）：仅当关键词推不出且无人工/create 定论时才调 LLM；
    # hint 不论采纳与否都入 llm_hints 留痕（原始判定可审计），采纳才改写 effective_type。
    llm_hint = None
    if effective_type is None and hybrid is not None:
        llm_hint = hybrid.classify(goal, specs.get("taxonomy"), rules)
        if llm_hint and llm_hint.get("adopted") and llm_hint.get("type"):
            effective_type = llm_hint["type"]
            type_source = "llm_hybrid"
    llm_hints = {"type_classify": llm_hint} if llm_hint is not None else None
    # capability_type＝词表能否从目标归出能力（归类能力口径）；effective_type＝实际用于路由的 type。
    capability_type = classify_goal(goal, specs.get("taxonomy"))
    route_attrs = dict(attrs, goal=goal, type=effective_type)
    route = _route_without_logging(route_attrs, rules)
    claimed_workers = {worker for role in specs.get("roles") or []
                       for worker in role.get("routing_workers") or []}
    reason = None
    if route["fallback"] or route["worker"] not in claimed_workers:
        reason = "route.type_missing" if not effective_type else "route.unmatched"
        if not route["fallback"]:
            reason = "role.unclaimed_worker"
        role_spec = {"id": None, "display_name": route["worker"], "default_generic": None,
                     "required_capabilities": [], "required_tools": [], "preferred_capabilities": [],
                     "mode_preference": route["mode"], "acceptance_template": ""}
    else:
        role_spec = next(role for role in specs["roles"] if route["worker"] in role.get("routing_workers", []))
    evidence = {
        "create_event_id": create.get("event_id"),
        "stream_id": stream_id,
        "stream_sha256": hashlib.sha256(_canonical(mine).encode("utf-8")).hexdigest(),
        "goal_source": goal_source,
        "type_source": type_source,
        "type_annotation": annotation_meta,
        "annotation_drift": bool(annotation_meta and annotated_type != effective_type
                                 and annotation_meta.get("source") == TYPE_SOURCE_ENGINE),
        "capability_type": capability_type,
        "registry_warning_count": len(registry_warnings),
        "routing_rule": route["matched_rule"],
        "role_requirements": {"required_capabilities": role_spec.get("required_capabilities"),
                              "required_tools": role_spec.get("required_tools")},
    }
    requester = next(((event.get("payload") or {}).get("sender") for event in mine
                      if event.get("type") == "progress" and (event.get("payload") or {}).get("sender")), None)
    lineage = [event.get("actor") for event in mine if event.get("type") in {"claim", "deliver"} and event.get("actor")]
    ctx = {"task_id": task_id, "stream_id": stream_id, "now": now or datetime.now().isoformat(timespec="seconds"),
           "evidence": evidence, "lineage_agents": lineage, "requester": requester,
           "input_attributes": route_attrs, "matched_rule": route["matched_rule"],
           "mode": route["mode"], "acceptance": route["acceptance_template"]}

    if role_spec.get("id") is None:
        decision = resolve_executor(role_spec, {}, {}, ctx, merged_thresholds, llm_hints=llm_hints)
        decision["fallback_reason"] = reason
    else:
        generics = {item["id"]: item for item in specs.get("generic_executors") or []}
        decision = resolve_executor(role_spec, registry, bindings, ctx, merged_thresholds,
                                    llm_hints=llm_hints, generic_executors=generics)
    decision["route_strict_matched"] = bool(route.get("strict"))
    decision["route_note"] = route.get("note")
    decision["capability_type"] = capability_type
    decision["type_candidates"] = type_candidates(goal, rules, specs.get("taxonomy"))
    ok, why = dispatchable(events.derive_status(mine, task_id), attrs, mine)
    decision["dispatchability"] = {"ok": ok, "reason": why}
    decision["shadow_only"] = True
    return decision


def _shadow_log_path(path=None, is_live=False):
    if path:
        return path
    if is_live:
        return DISPATCH_DECISION_LOG  # 批次②：live 决策落 dispatch_decisions.jsonl（设计 L762 审计面）
    return os.environ.get("HARNESS_LOG_DIR") and os.path.join(
        os.environ["HARNESS_LOG_DIR"], "shadow_decisions.jsonl") or SHADOW_DECISION_LOG


def _ensure_log_path_allowed(path):
    """影子日志属遥测追加（与 router/gates 同类），不挂关卡写盘检查器，
    避免污染 gate_triggers.jsonl；路径安全用等价的仓库根/临时目录白名单守住。"""
    real = os.path.realpath(path)
    for base in (os.path.realpath(REPO_ROOT), os.path.realpath(tempfile.gettempdir())):
        if real == base or real.startswith(base + os.sep):
            return
    raise DispatchSafetyError(f"影子日志路径越界（只允许仓库内或临时目录）: {path}")


def write_shadow_decision(decision, path=None):
    """决策遥测只追加（同 decision_id 幂等）；无证据/非合法产出拒收。

    影子阶段：outcome ∈ {shadow, skipped}；实际派发阶段（stage=live）：
    outcome ∈ {dispatched, blocked, dispatch_failed, skipped} 同样入遥测
    （两种阶段都继续攒一致率数据）。
    """
    evidence = decision.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        raise DispatchEvidenceError("决策遥测拒收：缺 evidence")
    is_live = decision.get("stage") == "live"
    allowed = {"shadow", "skipped", "dispatched", "blocked", "dispatch_failed"} if is_live \
        else {"shadow", "skipped"}
    if decision.get("outcome") not in allowed or decision.get("auto") is not False:
        raise DispatchSafetyError("决策遥测只收合法产出且 auto=false")
    if not decision.get("decision_id"):
        raise DispatchSafetyError("影子决策缺 decision_id")
    path = _shadow_log_path(path, is_live)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    if json.loads(line).get("decision_id") == decision["decision_id"]:
                        return False
                except ValueError:
                    continue  # 坏行不阻断 append-only 日志；不改写历史。
    _ensure_log_path_allowed(path)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(decision, ensure_ascii=False, sort_keys=True) + "\n")
    return True


def shadow_dispatch(project_id, task_id, stream=None, specs=None, registry=None, bindings=None,
                    rules=None, thresholds=None, log_path=None, now=None):
    """单工单影子推荐：只写 shadow_decisions.jsonl，不写任何事件。"""
    stream = events.load_stream(project_id) if stream is None else stream
    decision = recommend_task(task_id, stream, specs=specs, registry=registry, bindings=bindings,
                              rules=rules, thresholds=thresholds, now=now, stream_id=project_id)
    write_shadow_decision(decision, log_path)
    return decision


from guarded_io import guarded_write
from registry import load_registry_with_warnings

DISPATCH_STAGE_CONFIG = os.path.join(CONFIG_DIR, "dispatch_stage.yaml")

DISPATCH_ENGINE_ACTOR = "dispatch-engine"
DEFAULT_HIGH_RISK_ROLES = ["auditor"]        # S3：审计/安全类默认人工确认（设计 §9）
DEFAULT_MAX_IN_FLIGHT = 2                    # 保险：并发自动派单上限

# 宿主派发器注册点（设计 §附录 F-7：框架零宿主依赖；未注册不实际派发）
_HOST_DISPATCHER = None


def register_dispatcher(fn):
    """注册宿主派发器 fn(decision, task_brief) -> result；传 None 注销。

    未注册时 live 派发只记决策不写 dispatch 事件（设计 §附录：1110 行口径）。
    """
    global _HOST_DISPATCHER
    previous = _HOST_DISPATCHER
    _HOST_DISPATCHER = fn
    return previous


def load_stage_config(path=None, env=None):
    """阶段授权配置：config/dispatch_stage.yaml（缺省=影子铁律）+ HARNESS_DISPATCH_STAGE 覆盖。

    回退通道：config enabled 一行置 false 或 env HARNESS_DISPATCH_STAGE=shadow，
    引擎立刻回到影子行为（shadow=False 重新硬拒）。
    """
    env = env if env is not None else os.environ
    path = path or env.get("HARNESS_DISPATCH_STAGE_CONFIG") or DISPATCH_STAGE_CONFIG
    data = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
        except (OSError, yaml.YAMLError):
            data = {}  # 坏配置按禁用处理：开关问题绝不开启实际派发
    config = {
        "enabled": bool(data.get("enabled", False)),
        "max_in_flight": int(data.get("max_in_flight", DEFAULT_MAX_IN_FLIGHT)),
        "high_risk_roles": list(data.get("high_risk_roles") or DEFAULT_HIGH_RISK_ROLES),
        "claim_timeout_min": int(data.get("claim_timeout_min", 30)),
        # 批次②：扫描射程三档（默认 phase-subtask 保守兼容旧行为）
        "scan_scope": str(data.get("scan_scope") or "phase-subtask"),
    }
    stage_env = env.get("HARNESS_DISPATCH_STAGE")
    if stage_env is not None:
        config["enabled"] = stage_env.strip().lower() in {"1", "true", "yes", "on", "live"}
    scope_env = env.get("HARNESS_SCAN_SCOPE")
    if scope_env:
        config["scan_scope"] = scope_env.strip()
    return config


def _engine_in_flight_count(stream):
    """引擎派出且未进入认领/交付/判定/失败的资金占用单数（并发上限的口径）。"""
    by_task = {}
    for event in stream or []:
        tid = event.get("task_id")
        if tid:
            by_task.setdefault(tid, []).append(event)
    inflight = 0
    for events in by_task.values():
        for event in reversed(events):
            etype = event.get("type")
            if etype == "dispatch":
                if event.get("actor") == DISPATCH_ENGINE_ACTOR:
                    inflight += 1
                break
            if etype in {"claim", "deliver", "verdict", "failure", "block", "close"}:
                break
    return inflight


def _task_brief(decision, attrs):
    """任务书（设计 §5.6 run_host_dispatcher 的入参）：送达执行者的最小完整上下文。"""
    return {
        "task_id": decision["task_id"],
        "stream_id": decision["stream_id"],
        "goal": (attrs or {}).get("goal", ""),
        "owner": (decision.get("executor") or {}).get("agent_id"),
        "role": decision.get("role"),
        "level": decision.get("level"),
        "mode": decision.get("mode"),
        "acceptance": decision.get("acceptance", ""),
        "decision_id": decision["decision_id"],
        # A14：派生原像随任务书落盘（独立复算：sha256(preimage)[:16] == decision_id）
        "decision_id_preimage": decision.get("decision_id_preimage"),
        "claim_rule": "认领写 claim 事件，actor 必须等于 payload.owner",
    }


def _outbox_dispatcher(outbox_dir):
    """CLI 内置宿主适配：文件信箱送达（任务书 JSON 落 outbox，执行者/宿主认领）。

    路径白名单同影子遥测（仓库内/临时目录），避免污染 gate_triggers（遥测类写盘先例）。
    """
    def deliver(decision, brief):
        real = os.path.realpath(outbox_dir)
        for base in (os.path.realpath(REPO_ROOT), os.path.realpath(tempfile.gettempdir())):
            if real == base or real.startswith(base + os.sep):
                break
        else:
            raise DispatchSafetyError(f"outbox 路径越界: {outbox_dir}")
        os.makedirs(outbox_dir, exist_ok=True)
        path = os.path.join(outbox_dir, f"{decision['decision_id']}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(brief, fh, ensure_ascii=False, indent=1)
        return {"delivered": True, "outbox": path}
    return deliver


# 解锁→派单触发链：母单 verdict done 后的扩展钩子注册点（事件驱动准实时轨）
_UNLOCKED_SCAN_HOOKS = []


def register_unlocked_scan_hook(fn):
    """注册扩展钩子 fn(project_id, mother_task_id, scan_results)；传 None 清空。"""
    global _UNLOCKED_SCAN_HOOKS
    if fn is None:
        _UNLOCKED_SCAN_HOOKS = []
    else:
        _UNLOCKED_SCAN_HOOKS.append(fn)


def _is_phase_subtask(attrs):
    """阶段子单判定：attributes 带 phase+parent（M2 批1 登记链约定）。"""
    return bool((attrs or {}).get("phase")) and bool((attrs or {}).get("parent"))


def scan_unlocked(project_id, live=None, dispatcher=None, registry=None, bindings=None,
                  specs=None, rules=None, thresholds=None, hybrid=None, now=None,
                  log_path=None, stream=None, scan_scope=None):
    """解锁→派单扫描（触发链共用入口）：命中可派单逐单产生派单决策。

    scan_scope 三档（批次②泛化，设计 §3.4-A；配置键 scan_scope / env HARNESS_SCAN_SCOPE，
    默认 phase-subtask 保守兼容旧行为）：
    - "phase-subtask"：只扫阶段子单（M2 触发链原语义，旧行为）；
    - "all"：普通登记单亦入射程，但预筛 route_strict_matched ∧ would_auto ∧
      dispatchability.ok 三真才进派单链——fallback/below-auto 单跳过，live 下零 block 污染；
    - "shadow"：射程同 all 但强制影子（stage enabled=true 也不 live——首周上线档）。

    - live=None：按 dispatch_stage 开关∧scope 分流（enabled∧scope≠shadow→实派）；
      显式 True/False 覆盖；实派请求遇开关关自动降级影子（绝不阻塞、绝不硬拒批量扫描）；
    - 影子决策写影子日志（继续攒一致率）；实派走 dispatch_task 全保险链；
    - 返回 [{task_id, mode: live|shadow, decision}]；不可派/预筛不过的单不命中。
    """
    if stream is None:
        stream = events.load_stream(project_id)
    stage = load_stage_config()
    scope = scan_scope or stage.get("scan_scope") or "phase-subtask"
    if live is None:
        live = bool(stage["enabled"]) and scope != "shadow"
    elif scope == "shadow":
        live = False  # shadow 档强制影子：显式 live 参数不可击穿（防真实滞留单误派，批次②红线）
    results = []
    for task_id in list(dict.fromkeys(e.get("task_id") for e in stream
                                      if e.get("type") == "create" and e.get("task_id"))):
        mine = events.task_events(stream, task_id)
        attrs = (next((e for e in mine if e["type"] == "create"), {}).get("payload") or {}).get("attributes") or {}
        if _is_phase_subtask(attrs):
            if events_mod_derive_status(mine, task_id) not in {"registered", "queued"}:
                continue  # 已派/已认领/已完结/被阻塞的不重复命中
            if not events.is_unlocked(project_id, task_id):
                continue  # depends_on 前序未全解锁（接力语义）
        else:
            # 泛化射程（批次②）：phase-subtask 档普通单不进射程（旧行为回归守卫）
            if scope == "phase-subtask":
                continue
            # all/shadow 档预筛（纯计算零写面）：strict ∧ would_auto ∧ dispatchable
            try:
                decision = recommend_task(task_id, stream, specs=specs, registry=registry,
                                          bindings=bindings, rules=rules, thresholds=thresholds,
                                          now=now, stream_id=project_id, hybrid=hybrid)
            except DispatchEvidenceError:
                continue  # 缺 create 证据的坏单跳过（绝不阻塞整轮扫描）
            pre_ok = (decision.get("route_strict_matched") and decision.get("would_auto")
                      and (decision.get("dispatchability") or {}).get("ok"))
            if not pre_ok:
                continue  # fallback/below-auto/不可派单跳过——live 下零 block 污染（§3.4-A）
        try:
            decision = dispatch_task(project_id, task_id, shadow=not live,
                                     dispatcher=dispatcher, registry=registry, bindings=bindings,
                                     specs=specs, rules=rules, thresholds=thresholds,
                                     hybrid=hybrid, now=now, log_path=log_path)
        except DispatchStageLocked:
            live = False  # 开关被并发改回：本轮余量降级影子（绝不阻塞扫描）
            decision = dispatch_task(project_id, task_id, shadow=True,
                                     registry=registry, bindings=bindings,
                                     specs=specs, rules=rules, thresholds=thresholds,
                                     hybrid=hybrid, now=now, log_path=log_path)
        results.append({"task_id": task_id, "mode": "live" if live else "shadow",
                        "decision": decision})
    return results


def notify_mother_done(project_id, mother_task_id, **scan_kwargs):
    """母单 verdict done 钩子入口（事件驱动准实时轨）：触发一次解锁派单扫描。

    由宿主/编排流程在母单 verdict done 后调用；扩展钩子（register_unlocked_scan_hook）
    逐个触发，异常降级记录 PROBLEM，绝不抛出、绝不阻塞验收流程。
    """
    results = scan_unlocked(project_id, **scan_kwargs)
    for hook in _UNLOCKED_SCAN_HOOKS:
        try:
            hook(project_id, mother_task_id, results)
        except Exception as exc:
            try:
                from reconcile import _record_problem
                _record_problem(f"unlocked_scan_hook 异常（降级不阻塞）: {type(exc).__name__}: {exc}")
            except Exception:
                pass
    return results


GATE_DECISIONS = ("通过", "需返工", "终止")


def record_gate_verdict(project_id, task_id, gate_decision, actor="main", note=None):
    """阶段关口判定（编排者一次动作落台账）。

    - 通过：verdict {passed: True, gate_decision: 通过} → done；
    - 需返工：verdict {passed: False, gate_decision: 需返工} → 回待派（现有分流零改动）；
    - 终止：verdict {passed: False, gate_decision: 终止} + block 事件（reason_code=
      gate-killed）→ blocked（复用既有态呈现，铁律 EVENT_TYPES len==13 零扩）。
    非法判定硬拒（DispatchError，台账零变化）；台账只追加。
    """
    if gate_decision not in GATE_DECISIONS:
        raise DispatchError(f"非法关口判定: {gate_decision!r}（必须是 {GATE_DECISIONS}）")
    passed = gate_decision == "通过"
    events.append_event(project_id, task_id, "verdict", actor=actor,
                        payload={"passed": passed, "gate_decision": gate_decision,
                                 "note": note or f"阶段关口判定：{gate_decision}"})
    if gate_decision == "终止":
        events.append_event(project_id, task_id, "block", actor=actor,
                            payload={"why": "阶段关口否决（终止）：本阶段不再执行，待编排者处置",
                                     "reason_code": "gate-killed",
                                     "gate_decision": gate_decision},
                            reason="gate-killed")
    return {"task_id": task_id, "gate_decision": gate_decision, "passed": passed}


def dispatch_task(project_id, task_id, shadow=True, **kwargs):
    """派单入口：shadow=True 只算不派（写影子遥测）；shadow=False 走实际派发阶段。

    阶段授权：config/dispatch_stage.yaml enabled（默认 false）。开关关闭时 shadow=False
    硬拒 DispatchStageLocked（与 S1 影子铁律行为一致）；开启后按设计 v1.2 §5.6 执行：
    决策 → 资格保险（would_auto/高风险/并发上限）→ 写 dispatch 事件（台账只追加，
    结构零改造）→ 宿主派发器送达 → 失败写 failure（F4 签名）转人工，绝不阻塞、绝不抛出。
    影子遥测两种阶段都写（继续攒一致率数据）。
    """
    if shadow is not True:
        stage = load_stage_config()
        if not stage["enabled"]:
            raise DispatchStageLocked("实际派发阶段未授权（dispatch_stage.enabled=false）；实际派发须显式开放")
        return _dispatch_task_live(project_id, task_id, stage=stage, **kwargs)
    stream = kwargs.pop("stream", None)
    log_path = kwargs.pop("log_path", None)
    kwargs.pop("dispatcher", None)  # 影子模式无送达环节（触发链扫描共用入参，剥离后再透传）
    if stream is None:
        stream = events.load_stream(project_id)
    decision = recommend_task(task_id, stream, stream_id=project_id, **kwargs)
    if not decision["dispatchability"]["ok"]:
        decision["outcome"] = "skipped"
        decision["auto"] = False
        decision["would_auto"] = False
        decision["fallback_reason"] = decision["dispatchability"]["reason"]
    write_shadow_decision(decision, log_path)
    return decision


def _dispatch_task_live(project_id, task_id, stage=None, hybrid=None, log_path=None, now=None,
                        dispatcher=None, stream=None, registry=None, bindings=None, specs=None,
                        rules=None, thresholds=None):
    """实际派发执行路径（开关开启后才可达）：决策 → 保险闸门 → dispatch 事件 → 送达。"""
    if stream is None:
        stream = events.load_stream(project_id)
    decision = recommend_task(task_id, stream, specs=specs, registry=registry, bindings=bindings,
                              rules=rules, thresholds=thresholds, now=now, stream_id=project_id,
                              hybrid=hybrid)
    decision["stage"] = "live"

    def finish(outcome=None, extra=None):
        if outcome:
            decision["outcome"] = outcome
        if extra:
            decision.update(extra)
        decision["auto"] = False
        decision["shadow_only"] = True
        write_shadow_decision(decision, log_path)
        return decision

    if not decision["dispatchability"]["ok"]:
        return finish("skipped", {"fallback_reason": decision["dispatchability"]["reason"],
                                  "would_auto": False})
    if not decision.get("would_auto"):
        # 保险 ①：置信度低于门槛/资格不足（L2/L3）→ 不派，转人工（block 进入待办视野，R-6）
        reason = decision.get("fallback_reason") or "live.below_auto_threshold"
        events.append_event(project_id, task_id, "block", actor=DISPATCH_ENGINE_ACTOR,
                            payload={"why": f"未达自动派单资格，转人工确认（{reason}）",
                                     "reason_code": "dispatch-below-auto-threshold",
                                     "decision_id": decision["decision_id"]},
                            reason="dispatch-below-auto-threshold")
        return finish("blocked", {"fallback_reason": reason})
    if decision.get("role") in (stage or {}).get("high_risk_roles") or []:
        # 保险 ②：高风险职能（审计/安全/写生产）→ 人工确认（设计 §9 S3）
        events.append_event(project_id, task_id, "block", actor=DISPATCH_ENGINE_ACTOR,
                            payload={"why": f"高风险职能 {decision.get('role')} 默认人工确认",
                                     "reason_code": "dispatch-high-risk-manual-confirm",
                                     "decision_id": decision["decision_id"]},
                            reason="dispatch-high-risk-manual-confirm")
        return finish("blocked", {"fallback_reason": "live.high_risk_manual_confirm"})
    host_dispatcher = dispatcher if dispatcher is not None else _HOST_DISPATCHER
    if host_dispatcher is None:
        # 注册点未注册：只记录决策，不写 dispatch 事件（设计附录口径），不阻塞
        return finish("blocked", {"fallback_reason": "live.dispatcher_not_registered"})
    if _engine_in_flight_count(events.load_stream(project_id)) >= stage["max_in_flight"]:
        # 保险 ③：并发自动派单上限（上限=2）
        return finish("skipped", {"fallback_reason": "live.concurrency_cap", "would_auto": False})
    attrs = decision.get("input_attributes") or {}
    # 写事件前再查一次可派性（防竞态，设计 §5.6；fresh 流取该单事件）
    fresh = events.load_stream(project_id)
    mine = events.task_events(fresh, task_id)
    ok, why = dispatchable(events.derive_status(mine, task_id), attrs, mine)
    if not ok:
        return finish("skipped", {"fallback_reason": why, "would_auto": False})
    owner = (decision.get("executor") or {}).get("agent_id")
    event = events.append_event(project_id, task_id, "dispatch", actor=DISPATCH_ENGINE_ACTOR,
                                payload={"owner": owner, "role": decision.get("role"),
                                         "level": decision.get("level"),
                                         "decision_id": decision["decision_id"],
                                         "decided_by": DISPATCH_ENGINE_ACTOR,
                                         "confidence": decision.get("confidence"),
                                         "fallback_reason": None, "mode": decision.get("mode"),
                                         "acceptance": decision.get("acceptance", ""),
                                         "attempt": int(decision.get("attempt", 1))})
    try:
        deliver_result = host_dispatcher(decision, _task_brief(decision, attrs))
    except Exception as exc:  # 保险 ④：送达失败 → failure（F4 宿主/spawn 类）→ 转人工，绝不阻塞
        events.append_event(project_id, task_id, "failure", actor=DISPATCH_ENGINE_ACTOR,
                            payload={"reason_code": "F4:dispatcher-error",
                                     "detail": f"宿主派发器异常: {type(exc).__name__}",
                                     "decision_id": decision["decision_id"],
                                     "dispatch_event_id": event["event_id"]},
                            reason="F4:dispatcher-error")
        return finish("dispatch_failed", {"fallback_to": "manual",
                                          "dispatch_event_id": event["event_id"]})
    return finish("dispatched", {"dispatch_event_id": event["event_id"],
                                 "deliver_result": deliver_result if isinstance(deliver_result,
                                                                             (dict, str, int, float,
                                                                              bool, type(None))) else str(deliver_result)})


TYPE_BACKFILL_ACTOR = "dispatch-engine"


def ledger_lock_path(project_id):
    """同一事件流上 type 标注的跨进程互斥锁文件（放系统临时目录，不落台账目录）。"""
    key = hashlib.sha256(os.path.abspath(events.project_path(project_id)).encode("utf-8")).hexdigest()[:16]
    return os.path.join(tempfile.gettempdir(), f"qd-type-annotation-{key}.lock")


@contextlib.contextmanager
def _ledger_lock(project_id):
    """跨进程串行化「判重→追加」。

    progress 不在稀疏幂等范围内，两个写者同时补齐同一张单会写出重复 seq / event_id
    （独立窄审 Q1 沙箱实证）。锁内重新读流，保证判重基于最新台账。
    """
    fh = open(ledger_lock_path(project_id), "a+")
    try:
        if fcntl is not None:
            fcntl.flock(fh, fcntl.LOCK_EX)
        yield fh
    finally:
        try:
            if fcntl is not None:
                fcntl.flock(fh, fcntl.LOCK_UN)
        finally:
            fh.close()


def _annotation_payload(type_value, goal_source, rules, **extra):
    payload = {
        "type": type_value,
        "type_source": TYPE_SOURCE_ENGINE,
        "type_origin": "backfill",
        "classifier": "dispatch.classify_goal",
        "goal_source": goal_source,
        "rules_updated": (rules or {}).get("updated"),
        "backfilled_at": datetime.now().isoformat(timespec="seconds"),
    }
    payload.update(extra)
    return payload


def _rule_id_for_type(value, rules):
    """某个 type 值会被哪条规则消费（精确相等，与 router.evaluate_rule 的列表分支一致）。"""
    for rule in (rules or {}).get("rules") or []:
        cond = (rule.get("match") or {}).get("type")
        if value and value in [str(v) for v in (cond if isinstance(cond, list) else [cond])]:
            return rule["id"]
    return None


def _same_route(current, new_type, rules):
    """两个 type 值是否走同一条规则：同规则内只是别名值变化（验证→TEST）不算变化。"""
    if current == new_type:
        return True
    return bool(current and new_type and
                _rule_id_for_type(current, rules) == _rule_id_for_type(new_type, rules))


def annotate_task_type(project_id, task_id, apply=True, rules=None, taxonomy=None):
    """给一张工单补 type 标注（只追加 progress 事件，不改 create）。

    action ∈ exists / unclassifiable / dry_run / annotated / reannotated / retracted /
    would_reannotate / would_retract / missing_create。
    - 人工标注（manual）永不改写；引擎标注随词表刷新（归类变了就追加新标注，归不出就追加撤回）。
    - 补齐不是活动：事件 ts 取该单既有最后一条事件的时间——reconcile 按文件序取最后事件判
      「进行中停滞」，用当前时间会让停滞单假装有活动；真实写入时间记在 payload.backfilled_at。
    - 最后一条是 block 时把 why 带进标注：reconcile 从最后一条事件取阻塞原因。
    """
    with _ledger_lock(project_id):
        mine = events.task_events(events.load_stream(project_id), task_id)
        create = next((event for event in mine if event.get("type") == "create"), None)
        if not create:
            return {"task_id": task_id, "action": "missing_create", "type": None}
        attrs = (create.get("payload") or {}).get("attributes") or {}
        goal, goal_source = _latest_goal(mine, attrs)
        if taxonomy is None or rules is None:
            lex_taxonomy, lex_rules = load_type_lexicon()
            taxonomy, rules = taxonomy or lex_taxonomy, rules or lex_rules
        task_type = classify_goal(goal, taxonomy, rules)
        current, meta = _type_annotation(mine)
        why = (mine[-1].get("payload") or {}).get("why") if mine[-1].get("type") == "block" else None

        def append(action, type_value, **extra):
            if why:
                extra["why"] = why
            events.append_event(
                project_id, task_id, "progress", actor=TYPE_BACKFILL_ACTOR,
                payload=_annotation_payload(type_value, goal_source, rules, **extra),
                ts=mine[-1].get("ts"))
            return {"task_id": task_id, "action": action, "type": type_value}

        if meta is not None:
            if meta.get("source") == TYPE_SOURCE_MANUAL:
                return {"task_id": task_id, "action": "exists", "type": current}
            if _same_route(current, task_type, rules):
                return {"task_id": task_id, "action": "exists", "type": current}
            if not apply:
                return {"task_id": task_id,
                        "action": "would_reannotate" if task_type else "would_retract", "type": task_type}
            if task_type:
                return append("reannotated", task_type, supersedes=current,
                              note=f"type 刷新：{current} → {task_type}（词表更新后重算；旧引擎标注作废）")
            return append("retracted", None, retracts=current,
                          note=f"type 撤回：{current}（词表更新后已无法归类；此前引擎标注作废，create 未改）")
        create_type_current = bool(attrs.get("type")) and (
            attrs.get("type_source") != "classified" or goal_source != "progress.title_v2")
        if create_type_current:
            return {"task_id": task_id, "action": "exists", "type": attrs.get("type")}
        if not task_type:
            return {"task_id": task_id, "action": "unclassifiable", "type": None}
        if not apply:
            return {"task_id": task_id, "action": "dry_run", "type": task_type}
        return append("annotated", task_type,
                      note=f"type 补齐：{task_type}（入口未产出 type，引擎按目标归类补齐；create 未改）")


_BACKFILL_COUNTERS = {"annotated": "annotated", "reannotated": "reannotated", "retracted": "retracted",
                      "dry_run": "would_annotate", "would_reannotate": "would_reannotate",
                      "would_retract": "would_retract", "exists": "already_typed",
                      "unclassifiable": "unclassifiable"}


def backfill_types(projects=None, apply=False, rules=None, taxonomy=None):
    """历史工单 type 补齐（设计 §8.5 ③）：缺省 dry-run，apply=True 才追加 progress 事件。

    对「create 无有效 type 且无有效标注」的单，按当前有效目标归类后只追加一条 progress 标注；
    已有引擎标注的随词表刷新；归不出的保持原状（留给人工 annotate-type）。汇总不含目标原文。
    """
    summary = {"apply": bool(apply), "scanned": 0, "annotated": 0, "reannotated": 0, "retracted": 0,
               "would_annotate": 0, "would_reannotate": 0, "would_retract": 0,
               "already_typed": 0, "unclassifiable": 0, "errors": [], "items": []}
    for project_id in (projects or events.all_projects()):
        try:
            task_ids = list(dict.fromkeys(event.get("task_id") for event in events.load_stream(project_id)
                                          if event.get("type") == "create" and event.get("task_id")))
        except Exception as exc:
            summary["errors"].append({"project": project_id, "error": f"{type(exc).__name__}: {exc}"[:200]})
            continue
        for task_id in task_ids:
            summary["scanned"] += 1
            try:
                item = annotate_task_type(project_id, task_id, apply=apply, rules=rules, taxonomy=taxonomy)
            except Exception as exc:  # 记入 errors 并继续，不静默吞掉
                summary["errors"].append({"task_id": task_id, "error": f"{type(exc).__name__}: {exc}"[:200]})
                continue
            summary["items"].append(dict(item, project=project_id))
            counter = _BACKFILL_COUNTERS.get(item["action"])
            if counter:
                summary[counter] += 1
    return summary


def annotate_type_manual(project_id, task_id, type_value, actor="manual"):
    """人工纠错：给已登记的单追加一条 manual 标注（只追加；优先于引擎归类与 create 属性）。

    type 必须是规则表/能力词表里的别名——存一个路由不了的值只会让这单永远落 L3。
    """
    normalized = normalize_explicit_type(type_value)
    if not normalized:
        raise DispatchSafetyError(f"type 非法：必须是规则表/能力词表里的别名: {type_value!r}")
    with _ledger_lock(project_id):
        mine = events.task_events(events.load_stream(project_id), task_id)
        if not mine:
            raise DispatchEvidenceError(f"标注拒收：{task_id} 不存在（无 create 事件）")
        events.append_event(project_id, task_id, "progress", actor=actor,
                            payload={"type": normalized, "type_source": TYPE_SOURCE_MANUAL,
                                     "type_origin": "cli", "note": f"type 人工指定：{normalized}"},
                            ts=mine[-1].get("ts"))
    return {"task_id": task_id, "action": "annotated", "type": normalized}


def manual_decision(stream):
    """历史人工选择只认 dispatch.owner 或 claim.actor；不把路由建议冒充人工事实。"""
    dispatches = [event for event in stream if event.get("type") == "dispatch"]
    if dispatches:
        latest = dispatches[-1]
        owner = (latest.get("payload") or {}).get("owner")
        return {"manual_executor": owner, "manual_source": "dispatch.payload.owner" if owner else None,
                "manual_role": (latest.get("payload") or {}).get("role")}
    claims = [event for event in stream if event.get("type") == "claim" and event.get("actor")]
    if claims:
        return {"manual_executor": claims[-1]["actor"], "manual_source": "claim.actor",
                "manual_role": None}
    return {"manual_executor": None, "manual_source": None, "manual_role": None}


def _rate(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def compare_shadow(streams=None, specs=None, registry=None, bindings=None, rules=None,
                   thresholds=None, write_shadow=False, log_path=None, now=None, hybrid=None):
    """批量反事实推荐并对照人工事实；无人工样本时一致率为 null，不伪报 0%。"""
    if streams is None:
        streams = {project_id: events.load_stream(project_id) for project_id in events.all_projects()}
    specs = specs or load_role_specs()
    results, errors = [], []
    for stream_id, stream in streams.items():
        task_ids = list(dict.fromkeys(event.get("task_id") for event in stream
                                      if event.get("type") == "create" and event.get("task_id")))
        for task_id in task_ids:
            try:
                decision = recommend_task(
                    task_id, stream, specs=specs, registry=registry, bindings=bindings,
                    rules=rules, thresholds=thresholds, now=now, stream_id=stream_id,
                    hybrid=hybrid)
            except DispatchError as exc:
                errors.append({"task_id": task_id, "stream_id": stream_id, "reason": str(exc)})
                continue
            mine = events.task_events(stream, task_id)
            manual = manual_decision(mine)
            if not manual["manual_role"] and manual["manual_executor"]:
                manual["manual_role"] = next((
                    role["id"] for role in specs.get("roles") or []
                    if manual["manual_executor"] == role.get("display_name")
                    or manual["manual_executor"] in role.get("routing_workers", [])), None)
            results.append({"task_id": task_id, "stream_id": stream_id,
                            "decision": decision, "manual": manual})
            if write_shadow:
                write_shadow_decision(decision, log_path)

    total = len(results)
    role_covered = sum(item["decision"].get("matched_rule") is not None for item in results)
    strict_covered = sum(bool(item["decision"].get("route_strict_matched")) for item in results)
    tolerated = sum(item["decision"].get("route_note") == "constraint_tolerated" for item in results)
    type_covered = sum(bool(item["decision"].get("input_attributes", {}).get("type")) for item in results)
    classifiable = sum(bool(item["decision"].get("capability_type")) for item in results)
    manual_samples = [item for item in results if item["manual"]["manual_executor"]]
    agreement = sum(bool(item["decision"].get("executor")) and
                    item["decision"]["executor"].get("agent_id") == item["manual"]["manual_executor"]
                    for item in manual_samples)
    role_samples = [item for item in results if item["manual"]["manual_role"]]
    role_agreement = sum(item["decision"].get("role") == item["manual"]["manual_role"]
                         for item in role_samples)
    levels = {}
    fallbacks = {}
    for item in results:
        level = item["decision"].get("level")
        levels[level] = levels.get(level, 0) + 1
        reason = item["decision"].get("fallback_reason")
        if reason:
            fallbacks[reason] = fallbacks.get(reason, 0) + 1
    type_sources = {}
    for item in results:
        source = (item["decision"].get("evidence") or {}).get("type_source")
        type_sources[source] = type_sources.get(source, 0) + 1
    competing = sum(len(item["decision"].get("type_candidates") or {}) >= 2 for item in results)
    annotated_tasks = sum(bool(((item["decision"].get("evidence") or {}).get("type_annotation") or {}).get("type"))
                          for item in results)  # 撤回标注（type=None）不计入
    metrics = {
        "total_tasks": total,
        "recommendations": total,
        "role_covered_count": role_covered,
        "role_coverage": _rate(role_covered, total),
        "role_coverage_strict": _rate(strict_covered, total),
        "route_constraint_tolerated_count": tolerated,
        "type_source_counts": type_sources,
        "competing_rules_tasks": competing,
        "type_annotated_tasks": annotated_tasks,
        "type_covered_count": type_covered,
        "type_coverage": _rate(type_covered, total),
        "type_classifiable_count": classifiable,
        "type_classifiable_coverage": _rate(classifiable, total),
        "manual_executor_samples": len(manual_samples),
        "manual_ground_truth_coverage": _rate(len(manual_samples), total),
        "executor_agreement_count": agreement,
        "executor_agreement": _rate(agreement, len(manual_samples)),
        "manual_role_samples": len(role_samples),
        "role_agreement": _rate(role_agreement, len(role_samples)),
        "levels": levels,
        "fallback_reasons": fallbacks,
        "would_auto_count": sum(bool(item["decision"].get("would_auto")) for item in results),
        "rejected_total": sum(len(item["decision"].get("rejected") or []) for item in results),
        "shadow_only": True,
        "errors": errors,
    }
    hybrid_detail = None
    if hybrid is not None:
        # 混合模式增量口径：触发/采纳/回落走 stats，逐单留痕走 llm_hints（含负判定）
        hybrid_detail = []
        for item in results:
            hint = (item["decision"].get("llm_hints") or {}).get("type_classify")
            if hint is None:
                continue
            hybrid_detail.append({
                "task_id": item["task_id"],
                "stream_id": item["stream_id"],
                "type": hint.get("type"),
                "confidence": hint.get("confidence"),
                "reason": hint.get("reason"),
                "error": hint.get("error"),
                "adopted": bool(hint.get("adopted")),
                "type_source": (item["decision"].get("evidence") or {}).get("type_source"),
                "level": item["decision"].get("level"),
            })
        stats = dict(hybrid.stats)
        metrics["hybrid"] = {
            "enabled": bool(getattr(hybrid.config, "enabled", False)),
            "provider": getattr(hybrid.config, "provider", None),
            "model": getattr(hybrid.config, "model", None),
            "min_confidence": getattr(hybrid.config, "min_confidence", None),
            "triggered": stats.get("triggered", 0),
            "adopted": stats.get("adopted", 0),
            "kept_l3": stats.get("triggered", 0) - stats.get("adopted", 0),
            "llm_negative": stats.get("llm_negative", 0),
            "stats": stats,
        }
        metrics["type_source_counts"] = type_sources
    return {"metrics": metrics, "results": results,
            **({"hybrid_detail": hybrid_detail} if hybrid is not None else {})}


def render_comparison_markdown(metrics, title="自动派单引擎 S1 影子比对报告"):
    """只输出聚合数字，不把本机 agent 标识或工单原文写进可提交报告。"""
    def percent(value):
        return "N/A（无 ground truth）" if value is None else f"{value * 100:.2f}%"

    hybrid = metrics.get("hybrid") or {}
    if hybrid:
        stats = hybrid.get("stats") or {}
        hybrid_section = f"""
## 混合模式（LLM 辅助归类）

- 提供方/模型：{hybrid.get('provider')} / {hybrid.get('model')}；采纳阈值：{hybrid.get('min_confidence')}
- 触发：{hybrid.get('triggered')}；采纳：{hybrid.get('adopted')}；维持 L3：{hybrid.get('kept_l3')}；其中模型明确判「归不出」：{hybrid.get('llm_negative')}
- 联网调用：{stats.get('network_calls')}（缓存命中 {stats.get('cache_hits')}）；非法/词表外输出：{stats.get('invalid_outputs')}；超时/传输失败：{stats.get('transport_errors')}；预算跳过：{stats.get('budget_skipped')}
- 规则能判定的单未调模型（确定性优先）；模型输出必须落在规则表合法别名内，词表外/低置信/失败一律回落 L3 人工
"""
    else:
        hybrid_section = "\n"

    return f"""# {title}

> 只算不派；一致率与覆盖率分母分列，无人工 ground truth 时为 N/A。

## 指标

- 工单/推荐数：{metrics['total_tasks']} / {metrics['recommendations']}
- 职能覆盖率（路由命中）：{percent(metrics['role_coverage'])}（{metrics['role_covered_count']}/{metrics['total_tasks']}）
- 其中严格命中：{percent(metrics.get('role_coverage_strict'))}；容错命中（入口不产出的约束）：{metrics.get('route_constraint_tolerated_count', 0)}
- type 可路由覆盖率：{percent(metrics['type_coverage'])}（{metrics['type_covered_count']}/{metrics['total_tasks']}）
- 能力可归类覆盖率：{percent(metrics.get('type_classifiable_coverage'))}（{metrics.get('type_classifiable_count', 0)}/{metrics['total_tasks']}）
- type 来源分布：`{json.dumps(metrics.get('type_source_counts', {}), ensure_ascii=False, sort_keys=True)}`
- 关键词多规则竞争：{metrics.get('competing_rules_tasks', 0)} 单（同一目标命中多条规则的别名，按规则表顺序裁定）
- 带 type 标注的单：{metrics.get('type_annotated_tasks', 0)}（引擎补齐与人工指定合计）
- 人工执行者样本：{metrics['manual_executor_samples']}；ground truth 覆盖率：{percent(metrics['manual_ground_truth_coverage'])}
- 执行者一致率：{percent(metrics['executor_agreement'])}（{metrics['executor_agreement_count']}/{metrics['manual_executor_samples']}）
- 职能一致率：{percent(metrics['role_agreement'])}（样本 {metrics['manual_role_samples']}）
- would_auto（仅资格，不派发）：{metrics['would_auto_count']}
- rejected 总数：{metrics['rejected_total']}

## 回落级别与原因

- 级别分布：`{json.dumps(metrics['levels'], ensure_ascii=False, sort_keys=True)}`
- 原因分布：`{json.dumps(metrics['fallback_reasons'], ensure_ascii=False, sort_keys=True)}`
- 错误数：{len(metrics['errors'])}
{hybrid_section}## 解释边界

- S1 未写 dispatch/block 事件，未调用 spawn 或宿主 dispatcher。
- `claim.actor` 仅作为历史人工执行者证据；没有 dispatch/claim 的工单不计入一致率分母。
- 职能覆盖率按一级路由是否命中的反事实推荐计算；低数字用于暴露路由/配置缺口，不修饰。
- 「能力可归类」按能力词表能否归出能力项统计；「type 可路由」要求归出的 type 能被一级路由消费。两者分列，不合并成单一漂亮数字。
- 严格命中＝规则全部约束满足；容错命中＝仅剩入口从不产出的属性（complexity/duration_sec）不满足，决策记录以 route_note=constraint_tolerated 标注，不伪装成严格命中。
"""


def build_parser():
    parser = argparse.ArgumentParser(prog="dispatch", description="自动派单引擎 S1（只算不派）")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("recommend", "shadow"):
        command = commands.add_parser(name)
        command.add_argument("task_id")
        command.add_argument("--stream", default="ingress")
        if name == "shadow":
            command.add_argument("--log-path", default=None)
    command = commands.add_parser("compare")
    command.add_argument("--write-shadow", action="store_true")
    command.add_argument("--log-path", default=None)
    command.add_argument("--title", default="自动派单引擎 S1 影子比对报告", help="报告标题（JSON 与 Markdown）")
    command.add_argument("--output", default=None, help="聚合报告路径前缀（写 .json/.md）")
    command.add_argument("--hybrid", action="store_true",
                         help="启用混合模式（LLM 辅助归类，读 config/llm_hybrid.yaml + 环境变量）")
    command = commands.add_parser("backfill-type", help="历史工单 type 补齐（缺省 dry-run；--apply 才追加 progress 事件）")
    command.add_argument("--project", action="append", help="事件流，可重复；缺省全部")
    command.add_argument("--apply", action="store_true")
    command = commands.add_parser("annotate-type", help="人工纠错：给已登记工单追加 type 标注（只追加，优先于引擎归类）")
    command.add_argument("--project", default="ingress")
    command.add_argument("--task", required=True)
    command.add_argument("--type", required=True, help="必须是能力词表/规则表里的别名")
    command.add_argument("--actor", default="manual", help="动作主体（谁指定的 type）")
    command = commands.add_parser("auto", help="自动派单（实际派发阶段；需 dispatch_stage.enabled=true）")
    command.add_argument("task_id")
    command.add_argument("--stream", default="ingress")
    command.add_argument("--log-path", default=None)
    command.add_argument("--outbox-dir", default=os.path.join(DATA_DIR, "dispatch-outbox"),
                         help="宿主送达信箱（写任务书 JSON）")
    command = commands.add_parser("scan-unlocked", help="解锁→派单扫描（M2 批2 触发链；默认按 dispatch_stage 分流影子/实派）")
    command.add_argument("--project", default="ingress")
    command.add_argument("--live", dest="live", action="store_true", default=None)
    command.add_argument("--shadow", dest="live", action="store_false")
    command.add_argument("--outbox-dir", default=os.path.join(DATA_DIR, "dispatch-outbox"))
    command = commands.add_parser("gate-verdict", help="阶段关口判定（通过/需返工/终止；终止追加 block 落账）")
    command.add_argument("--project", default="ingress")
    command.add_argument("--task", required=True)
    command.add_argument("--decision", required=True, choices=list(GATE_DECISIONS))
    command.add_argument("--actor", default="main")
    command.add_argument("--note", default=None)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "recommend":
            stream = events.load_stream(args.stream)
            output = recommend_task(args.task_id, stream, stream_id=args.stream)
        elif args.command == "shadow":
            output = shadow_dispatch(args.stream, args.task_id, log_path=args.log_path)
        elif args.command == "auto":
            stage = load_stage_config()
            if not stage["enabled"]:
                raise DispatchStageLocked("实际派发阶段未授权（dispatch_stage.enabled=false）")
            output = dispatch_task(args.stream, args.task_id, shadow=False,
                                   log_path=getattr(args, "log_path", None),
                                   dispatcher=_outbox_dispatcher(args.outbox_dir))
        elif args.command == "scan-unlocked":
            output = {"results": scan_unlocked(args.project, live=args.live,
                                               dispatcher=_outbox_dispatcher(args.outbox_dir))}
        elif args.command == "gate-verdict":
            output = record_gate_verdict(args.project, args.task, args.decision,
                                         actor=args.actor, note=args.note)
        elif args.command == "backfill-type":
            output = backfill_types(projects=args.project, apply=args.apply)
        elif args.command == "annotate-type":
            output = annotate_type_manual(args.project, args.task, args.type, actor=args.actor)
        else:
            hybrid = llm_mod.hybrid_from_config() if getattr(args, "hybrid", False) else None
            if getattr(args, "hybrid", False) and hybrid is None:
                raise DispatchConfigError("混合模式不可用：config 禁用或提供方配置不齐（enabled/base_url/model）")
            result = compare_shadow(write_shadow=args.write_shadow, log_path=args.log_path, hybrid=hybrid)
            report = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                      "title": args.title, "metrics": result["metrics"], "s1_shadow_only": True}
            if hybrid is not None:
                report["hybrid_detail"] = result.get("hybrid_detail") or []
            outputs = []
            if args.output:
                os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
                json_path, md_path = args.output + ".json", args.output + ".md"
                json_result = guarded_write(json_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
                md_result = guarded_write(md_path, render_comparison_markdown(result["metrics"], title=args.title))
                if not json_result.get("written") or not md_result.get("written"):
                    raise DispatchSafetyError("聚合报告被写盘关卡拒绝")
                outputs = [json_path, md_path]
            output = dict(report, outputs=outputs)
        print(json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    except (DispatchError, OSError, yaml.YAMLError) as exc:
        print(f"S1 拒绝/失败即停: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
