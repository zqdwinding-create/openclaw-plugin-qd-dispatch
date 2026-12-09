#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""registry.py — 执行者注册表的只读入口与配置校验器。

引擎不扫描宿主 agent 目录，也不另建执行者画像。真实注册表是本地个性层；
坏条目软失败并给出警告，重复 agent_id / 坏 JSON 则整表拒载。
"""
import json
import os

from path_constants import AGENT_REGISTRY, ROLE_SPECS

CARD_FIELDS = ("agent_id", "name", "model_family", "boundary", "tools",
               "input_contract", "output_contract", "escalation")
DISPATCH_FIELDS = ("capabilities", "status")
VALID_STATUSES = ("active", "disabled")


def _default_taxonomy():
    # 延迟导入避免配置层形成循环依赖；只读一次通用词表。
    import yaml
    with open(ROLE_SPECS, encoding="utf-8") as fh:
        return (yaml.safe_load(fh) or {}).get("taxonomy") or []


def normalize_capabilities(raw, taxonomy):
    """按别名表归一能力标签；未知项由加载器另行告警，这里不静默猜测。"""
    if not raw:
        return []
    aliases = {}
    for item in taxonomy or []:
        cap_id = item.get("id")
        aliases[cap_id] = cap_id
        for alias in item.get("aliases") or []:
            aliases[str(alias).strip().lower()] = cap_id
    normalized = []
    for value in raw:
        cap_id = aliases.get(str(value).strip().lower())
        if cap_id and cap_id not in normalized:
            normalized.append(cap_id)
    return normalized


def validate_registry(registry, taxonomy):
    """返回配置错误列表；校验主键、能力词表与启用状态。"""
    errors = []
    seen = set()
    for key, entry in (registry or {}).items():
        agent_id = (entry or {}).get("agent_id")
        if not agent_id or key != agent_id:
            errors.append(f"注册表键与 agent_id 不一致: {key}")
        if agent_id in seen:
            errors.append(f"agent_id 重复: {agent_id}")
        seen.add(agent_id)
        if (entry or {}).get("status") not in VALID_STATUSES:
            errors.append(f"{agent_id}: status 必须是 active/disabled")
        known = {item.get("id") for item in taxonomy or []}
        unknown = set((entry or {}).get("capabilities") or []) - known
        if unknown:
            errors.append(f"{agent_id}: capabilities 不在词表内: {sorted(unknown)}")
    return errors


def load_registry_with_warnings(path=AGENT_REGISTRY, taxonomy=None):
    """只读注册表；返回 ({agent_id: 卡片}, warnings)，不写盘、不扫描宿主。"""
    if not os.path.exists(path):
        return {}, []
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return {}, [f"注册表无法读取，按空表运行: {type(exc).__name__}"]

    cards = data.get("executors") if isinstance(data, dict) else None
    if not isinstance(cards, list):
        return {}, ["注册表缺少 executors 列表，按空表运行"]

    raw_ids = [str((card or {}).get("agent_id") or "") for card in cards if isinstance(card, dict)]
    duplicate_ids = {agent_id for agent_id in raw_ids if raw_ids.count(agent_id) > 1}
    if duplicate_ids:
        return {}, [f"agent_id 重复，整表拒载: {sorted(duplicate_ids)}"]

    taxonomy = _default_taxonomy() if taxonomy is None else taxonomy
    registry, warnings = {}, []
    for index, card in enumerate(cards):
        if not isinstance(card, dict):
            warnings.append(f"第 {index + 1} 张卡片不是对象，已跳过")
            continue
        agent_id = str(card.get("agent_id") or "").strip()
        status = card.get("status")
        if not agent_id or status not in VALID_STATUSES:
            warnings.append(f"{agent_id or f'第 {index + 1} 张卡片'}: 缺 agent_id 或 status 非法，已跳过")
            continue
        raw_capabilities = card.get("capabilities")
        if not isinstance(raw_capabilities, list):
            warnings.append(f"{agent_id}: capabilities 必须是列表，已跳过")
            continue
        normalized = normalize_capabilities(raw_capabilities, taxonomy)
        known = {item.get("id") for item in taxonomy}
        unknown = sorted({str(value) for value in raw_capabilities
                          if str(value).strip().lower() not in {
                              str(alias).strip().lower() for item in taxonomy
                              for alias in [item.get("id")] + list(item.get("aliases") or [])}})
        if unknown:
            warnings.append(f"{agent_id}: 未知能力项未纳入匹配: {unknown}")

        model = card.get("model_family")
        model_family = str(model).split("/", 1)[0].strip().lower() if model else None
        tools = card.get("tools") if isinstance(card.get("tools"), list) else None
        normalized_card = {field: card.get(field) for field in CARD_FIELDS}
        normalized_card.update({
            "agent_id": agent_id,
            "name": card.get("name") or agent_id,
            "model_family": model_family,
            "tools": tools,
            "capabilities": normalized,
            "status": status,
        })
        registry[agent_id] = normalized_card
    return registry, warnings


def load_registry(path=AGENT_REGISTRY, taxonomy=None):
    """兼容设计签名：只返回注册表字典；需要诊断时用 with_warnings 版本。"""
    return load_registry_with_warnings(path, taxonomy)[0]
