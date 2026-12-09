#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""llm_classify.py — 混合模式归类：关键词推不出时的 LLM 辅助判断。

设计依据：自动派单引擎设计 v1.2 §5.9 + 附录 D-2。
铁律（§5.9）：
1. 确定性规则优先——规则能判定的，本模块不被调用（省成本、可复现）；
2. 只在规则推不出 type 时触发；LLM 输出必须落在规则表/能力词表合法别名内，
   词表外/非法输出/超时/低置信 → 一律回落 L3 人工，绝不阻塞、绝不越词表；
3. 本模块不写任何事件、不派发、不 spawn；结果只作为 llm_hints 入参交给
   dispatch.resolve_executor（解析函数保持纯函数）。

实现细节（设计文档未覆盖，交付说明逐条披露）：
- 提供方：HTTP 客户端两种——openai 兼容 chat/completions 与 ollama /api/chat，
  均 stdlib urllib 实现，零第三方依赖，无 subprocess；
- 超时：per-call timeout_sec（默认 8s），传输异常统一折算 LLMError 后回落；
- 降级链：超时/传输失败/非法 JSON/词表外/缺置信度/低置信 → classify 返回 None
  或 adopted=false 的留痕 hint，调用方维持原 L3 路径，任何异常不外抛；
- 成本护栏：enabled 默认 False；max_calls_per_run 限每次批量运行的联网调用数；
  prompt_max_chars 截断超长目标；
- 缓存：data/cache/llm_classify_cache.json，键=目标+词表版本+模型；成功判定与
  显式 null 判定入缓存，传输失败不缓存（瞬态）；缓存损坏按空表处理；
  词表 updated 变更自动失效。
"""
import hashlib
import json
import os
import re
import tempfile
from urllib.error import URLError
from urllib.request import Request, urlopen

import yaml

from path_constants import CONFIG_DIR, REPO_ROOT

LLM_CONFIG_PATH = os.path.join(CONFIG_DIR, "llm_hybrid.yaml")


class LLMError(Exception):
    """LLM 调用失败（传输/HTTP/解析响应结构）。"""


class HybridConfig:
    """混合模式配置；全部字段可被环境变量覆盖（env 键见 load_hybrid_config）。"""

    def __init__(self, enabled=False, provider="openai", base_url="", api_key="", model="",
                 timeout_sec=8.0, min_confidence=0.75, max_calls_per_run=16,
                 cache_path=None, prompt_max_chars=1200):
        self.enabled = bool(enabled)
        self.provider = str(provider or "openai")
        self.base_url = str(base_url or "")
        self.api_key = str(api_key or "")
        self.model = str(model or "")
        self.timeout_sec = float(timeout_sec)
        self.min_confidence = float(min_confidence)
        self.max_calls_per_run = int(max_calls_per_run)
        self.cache_path = cache_path or os.path.join(REPO_ROOT, "data", "cache", "llm_classify_cache.json")
        self.prompt_max_chars = int(prompt_max_chars)

    @property
    def callable(self):
        """具备发起真实调用的完整配置（enabled 且提供方信息齐全）。"""
        return self.enabled and bool(self.base_url) and bool(self.model)


def _env_float(env, key, default):
    try:
        return float(env[key])
    except (KeyError, ValueError):
        return default


def _env_int(env, key, default):
    try:
        return int(env[key])
    except (KeyError, ValueError):
        return default


def load_hybrid_config(path=None, env=None):
    """加载混合模式配置：config/llm_hybrid.yaml（可缺省=禁用）+ 环境变量覆盖。

    env 显式给出 HARNESS_LLM_ENABLED=true/false 时压过文件取值（便于重测脚本
    不改仓库配置即切换）。
    """
    env = env if env is not None else os.environ
    path = path or os.environ.get("HARNESS_LLM_CONFIG") or LLM_CONFIG_PATH
    data = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
        except (OSError, yaml.YAMLError):
            data = {}  # 坏配置按缺省禁用处理，绝不因配置问题阻塞归类
    config = HybridConfig(
        enabled=bool(data.get("enabled", False)),
        provider=data.get("provider", "openai"),
        base_url=data.get("base_url", ""),
        model=data.get("model", ""),
        timeout_sec=_env_float(env, "HARNESS_LLM_TIMEOUT_SEC", float(data.get("timeout_sec", 8.0))),
        min_confidence=_env_float(env, "HARNESS_LLM_MIN_CONFIDENCE", float(data.get("min_confidence", 0.75))),
        max_calls_per_run=_env_int(env, "HARNESS_LLM_MAX_CALLS", int(data.get("max_calls_per_run", 16))),
        cache_path=data.get("cache_path"),
        prompt_max_chars=_env_int(env, "HARNESS_LLM_PROMPT_MAX_CHARS", int(data.get("prompt_max_chars", 1200))),
    )
    if env.get("HARNESS_LLM_ENABLED") is not None:
        config.enabled = env["HARNESS_LLM_ENABLED"].strip().lower() in {"1", "true", "yes", "on"}
    config.provider = env.get("HARNESS_LLM_PROVIDER", config.provider)
    config.base_url = env.get("HARNESS_LLM_BASE_URL", config.base_url)
    config.model = env.get("HARNESS_LLM_MODEL", config.model)
    # 密钥只从环境读，绝不落配置文件/日志/决策记录
    config.api_key = env.get("HARNESS_LLM_API_KEY", "")
    return config


def build_client(config):
    """按 provider 构造客户端；缺 base_url/model 返回 None（enabled 但配不齐=不调用）。"""
    if not config.callable:
        return None
    if config.provider == "ollama":
        return OllamaClient(base_url=config.base_url, model=config.model)
    return OpenAICompatClient(base_url=config.base_url, api_key=config.api_key, model=config.model)


def _rule_type_values(rules):
    """规则表全部合法 type 值（书写原样）；归类结果的唯一合法域。"""
    values = []
    for rule in (rules or {}).get("rules") or []:
        cond = (rule.get("match") or {}).get("type")
        values.extend(str(v) for v in (cond if isinstance(cond, list) else [cond]) if v)
    return values


def normalize_llm_type(value, rules):
    """LLM 输出的 type 归一：大小写/首尾空白不敏感地匹配规则表 type 值。

    返回规则表书写原样的别名（保证路由可消费）；词表外返回 None——绝不越词表。
    """
    if not isinstance(value, str) or not value.strip():
        return None
    wanted = value.strip().casefold()
    for candidate in _rule_type_values(rules):
        if candidate.casefold() == wanted:
            return candidate
    return None


def build_prompt(goal, taxonomy, rules, max_chars=1200):
    """确定性构建归类提示词：只呈现合法别名，要求只出 JSON；超长目标截断。

    截断是成本护栏：目标文本超过 max_chars 时掐尾（归类依据在前半段的场景占绝大多数）。
    """
    text = str(goal or "").strip()
    if len(text) > max_chars:
        text = text[:max_chars]
    lines = [
        "你是任务工单归类助手。根据任务目标，从下面的合法类型清单中选出最贴切的一个别名。",
        "只输出 JSON，不要输出任何解释、前后缀或代码块标记。",
        f"任务目标：{text}",
        "合法类型清单（type 必须逐字取自其中的别名）：",
    ]
    for item in taxonomy or []:
        aliases = [str(a) for a in item.get("aliases") or []]
        if aliases:
            lines.append(f"- {item.get('id')}: {', '.join(aliases)}")
    lines += [
        "输出格式：{\"type\": \"<别名>\", \"confidence\": <0到1的小数>, \"reason\": \"<一句话依据>\"}",
        "规则：没有贴切别名时 type 填 null（宁 null 勿猜）；confidence 只反映你的把握。",
    ]
    return "\n".join(lines)


_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def parse_llm_verdict(raw, rules):
    """解析 LLM 原始输出为判定；任何不合法都返回 None（fail-closed）。

    返回 {"type": 别名或 None, "confidence": float, "reason": str}：
    - type=None 且解析成功＝模型显式判「归不出」（可缓存，避免重复花费）；
    - 解析失败/词表外/缺置信度/置信度越界 → None（不缓存，不采纳）。
    """
    if not isinstance(raw, str):
        return None
    text = _FENCE.sub("", raw.strip()).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    confidence = data.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) \
            or not 0.0 <= float(confidence) <= 1.0:
        return None
    type_value = normalize_llm_type(data.get("type"), rules)
    if data.get("type") is not None and type_value is None:
        return None  # 明确给了 type 但越词表：拒绝，不当作 null 判定
    reason = str(data.get("reason") or "")[:200]
    return {"type": type_value, "confidence": round(float(confidence), 4), "reason": reason}


class OpenAICompatClient:
    """openai 兼容 chat/completions 客户端（stdlib urllib，无第三方依赖）。"""

    def __init__(self, base_url, api_key="", model="", timeout_sec=8.0):
        self.base_url = str(base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model
        self.timeout_sec = float(timeout_sec)

    def complete(self, messages, timeout_sec=None):
        url = f"{self.base_url}/chat/completions"
        body = json.dumps({"model": self.model, "messages": messages, "temperature": 0,
                           "max_tokens": 300, "stream": False}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = Request(url, data=body, headers=headers, method="POST")
        return self._post(req, timeout_sec)

    def _post(self, req, timeout_sec):
        try:
            with urlopen(req, timeout=timeout_sec or self.timeout_sec) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (URLError, OSError, ValueError) as exc:
            raise LLMError(f"transport: {type(exc).__name__}") from exc
        try:
            return payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"schema: {type(exc).__name__}") from exc


class OllamaClient:
    """ollama /api/chat 客户端（本地推理场景，同样零依赖）。"""

    def __init__(self, base_url, model, timeout_sec=8.0):
        self.base_url = str(base_url or "").rstrip("/")
        self.model = model
        self.timeout_sec = float(timeout_sec)

    def complete(self, messages, timeout_sec=None):
        url = f"{self.base_url}/api/chat"
        body = json.dumps({"model": self.model, "messages": messages, "stream": False}).encode("utf-8")
        req = Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(req, timeout=timeout_sec or self.timeout_sec) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (URLError, OSError, ValueError) as exc:
            raise LLMError(f"transport: {type(exc).__name__}") from exc
        try:
            return payload["message"]["content"]
        except (KeyError, TypeError) as exc:
            raise LLMError(f"schema: {type(exc).__name__}") from exc


class ClassifyCache:
    """判定缓存：JSON 文件 {key: verdict}；损坏按空表；写失败静默降级（缓存只是优化）。"""

    def __init__(self, path):
        self.path = path
        self._data = None

    def _load(self):
        if self._data is None:
            data = {}
            try:
                with open(self.path, encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, ValueError):
                data = {}
            self._data = data
        return self._data

    def get(self, key):
        entry = self._load().get(key)
        # 条目级损坏（非 dict）视为未命中（P1-1）：缓存只优化，绝不因坏条目崩溃
        if not isinstance(entry, dict):
            return None
        # 剥离缓存簿记字段：命中与首决判定内容逐字节一致（decision_id 稳定性）
        return {k: v for k, v in entry.items() if k != "cached_at"}

    def put(self, key, verdict):
        if not isinstance(verdict, dict):
            return
        real = os.path.realpath(self.path)
        for base in (os.path.realpath(REPO_ROOT), os.path.realpath(tempfile.gettempdir())):
            if real == base or real.startswith(base + os.sep):
                break
        else:
            return  # 路径白名单（同影子日志）：缓存只允许仓库内或临时目录
        for protected in ("engineering", "config", "docs", "data/task-events"):
            if real.startswith(os.path.realpath(os.path.join(REPO_ROOT, protected)) + os.sep):
                return  # P2-6：缓存不落源码/配置/文档/事件流目录
        data = self._load()
        data[key] = dict(verdict, cached_at=verdict.get("cached_at") or _now_iso())
        self._data = data
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, sort_keys=True)
            os.replace(tmp, self.path)
        except OSError:
            pass  # 缓存写失败不影响归类结果本身


def _now_iso():
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")


def cache_key(goal, rules, config):
    """缓存键：目标 + 词表版本 + 词表内容 + 端点 + 模型。

    词表内容哈希（P2-3）：别名改动而忘 bump updated 也自动失效，不依赖人工纪律；
    base_url 入键（P2-2）：免费端点与付费端点不共享判定缓存。
    """
    material = _canonical([str(goal or ""), (rules or {}).get("updated"),
                           sorted(_rule_type_values(rules)),
                           config.base_url, config.model, config.provider])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class HybridClassifier:
    """混合模式归类器：一次实例服务一次批量运行（预算按实例计）。

    classify() 返回 None（未触发/失败/禁用）或留痕 hint：
    {"type", "confidence", "reason", "provider", "model", "adopted", "trigger"}
    adopted 才会被 dispatch 采纳为 type；其余情况仅入 llm_hints 留痕。
    """

    def __init__(self, config, client=None, cache=None):
        self.config = config
        self.client = client if client is not None else build_client(config)
        self.cache = cache if cache is not None else ClassifyCache(config.cache_path)
        self.stats = {"triggered": 0, "network_calls": 0, "cache_hits": 0, "adopted": 0,
                      "below_threshold": 0, "invalid_outputs": 0, "transport_errors": 0,
                      "llm_negative": 0, "budget_skipped": 0, "disabled": 0}

    def classify(self, goal, taxonomy, rules):
        stats = self.stats
        if not self.config.enabled:
            stats["disabled"] += 1
            return None
        if self.client is None:
            # enabled 但提供方配置不齐：按禁用处理，绝不阻塞（如实计入 disabled）
            stats["disabled"] += 1
            return None
        stats["triggered"] += 1
        key = cache_key(goal, rules, self.config)
        cached = self.cache.get(key)
        if cached is not None:
            stats["cache_hits"] += 1
            return self._finish(dict(cached), trigger="type_missing")
        if stats["network_calls"] >= self.config.max_calls_per_run:
            stats["budget_skipped"] += 1
            # 预算跳过同样逐单留痕（P2-4，§5.9 全程留痕口径）：不采纳、维持 L3
            return self._error_hint("budget_skipped")
        prompt = build_prompt(goal, taxonomy, rules, max_chars=self.config.prompt_max_chars)
        messages = [{"role": "system", "content": "你是严谨的任务归类助手，只输出 JSON。"},
                    {"role": "user", "content": prompt}]
        stats["network_calls"] += 1
        try:
            raw = self.client.complete(messages, timeout_sec=self.config.timeout_sec)
            verdict = parse_llm_verdict(raw, rules)
        except LLMError:
            stats["transport_errors"] += 1
            # 失败尝试同样留痕（§5.9 判断过程全程留痕）：回落行为不变，审计可见
            return self._error_hint("transport_error")
        except Exception:
            stats["transport_errors"] += 1
            return self._error_hint("transport_error")  # 任何意外都不外抛——归类辅助绝不阻塞主流程
        if verdict is None:
            stats["invalid_outputs"] += 1
            return self._error_hint("invalid_output")  # 非法/词表外输出不缓存，重跑可重试
        return self._finish(verdict, trigger="type_missing", cache_slot=key)

    def _error_hint(self, error):
        """失败尝试的留痕 hint：adopted 恒 False，调用方维持 L3；决策记录可审计。"""
        return {"type": None, "confidence": None, "reason": None, "error": error,
                "provider": self.config.provider, "model": self.config.model,
                "trigger": "type_missing", "adopted": False}

    def _finish(self, verdict, trigger, cache_slot=None):
        stats = self.stats
        verdict = dict(verdict)
        verdict.update({"provider": self.config.provider, "model": self.config.model,
                        "trigger": trigger, "adopted": False})
        if verdict.get("type") is None:
            stats["llm_negative"] += 1          # 模型显式判「归不出」→ 维持 L3
        elif float(verdict.get("confidence") or 0) >= self.config.min_confidence:
            verdict["adopted"] = True
            stats["adopted"] += 1
        else:
            stats["below_threshold"] += 1        # 低置信 fail-closed → 维持 L3
        if cache_slot:
            # 成功判定与低置信/负判定都入缓存：同目标重跑不重复花费，结论一致
            self.cache.put(cache_slot, {k: verdict[k] for k in ("type", "confidence", "reason")})
        return verdict


def hybrid_from_config(config=None):
    """从配置构造可用分类器；配置禁用或提供方不齐返回 None（调用方按无混合模式运行）。"""
    config = config or load_hybrid_config()
    if not config.enabled:
        return None
    classifier = HybridClassifier(config)
    return classifier if classifier.client is not None else None
