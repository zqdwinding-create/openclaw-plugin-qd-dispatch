/**
 * core.ts — qd_dispatch 纯函数层（零 SDK 依赖，单测直接覆盖）。
 *
 * 设计依据：登记制派单闸门设计（先领工单号再派活的登记制约束）
 */

export type DispatchParams = {
  ticket: string;
  task: string;
  acceptance: string;
  agent?: string;
};

export type ValidationFailure = {
  ok: false;
  code: "E_MISSING_TICKET" | "E_BAD_TICKET_FORMAT" | "E_MISSING_TASK" | "E_MISSING_ACCEPTANCE";
};

export type ValidationOk = { ok: true };

/** 工单号格式门：台账正式单 ING- 前缀；测试单 TEST- 前缀（红线：台账只许 TEST- 实验写入）。 */
const TICKET_FORMAT = /^(ING|TEST)-/i;

export function validateParams(p: Partial<DispatchParams>): ValidationOk | ValidationFailure {
  const ticket = typeof p.ticket === "string" ? p.ticket.trim() : "";
  if (!ticket) return { ok: false, code: "E_MISSING_TICKET" };
  if (!TICKET_FORMAT.test(ticket)) return { ok: false, code: "E_BAD_TICKET_FORMAT" };
  const task = typeof p.task === "string" ? p.task.trim() : "";
  if (!task) return { ok: false, code: "E_MISSING_TASK" };
  const acceptance = typeof p.acceptance === "string" ? p.acceptance.trim() : "";
  if (!acceptance) return { ok: false, code: "E_MISSING_ACCEPTANCE" };
  return { ok: true };
}

/** 会话键片段清洗：仅保留小写字母/数字/连字符（硬约束①：大小写归一化 + 非法字符剔除）。 */
function cleanFragment(s: string): string {
  return s
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^-+|-+$/g, "");
}

/**
 * 派单子会话键。全部小写化——实测：run() 不归一化传入键的大小写，
 * 返回值与实际落盘键可能不一致，故壳内先归一化，不等网关。
 */
export function buildSessionKey(targetAgent: string, ticket: string, nowMs: number): string {
  const agent = cleanFragment(targetAgent);
  const frag = cleanFragment(`${ticket}-${nowMs}`);
  return `agent:${agent}:subagent:qd-${frag}`;
}

/** 默认脱敏：掩码长 token 形字符串（API key/签名串一类），中文任务书不受影响。 */
const DEFAULT_REDACT_PATTERNS = ["[A-Za-z0-9_\\-]{32,}"];

/**
 * 脱敏（硬约束③）。patterns 为正则 source 字符串（来自 pluginConfig.redactPatterns），
 * 命中统一替换为掩码，保留长度信息但不保留内容。
 */
export function redact(text: string, patterns?: string[]): string {
  let out = text;
  const all = [...DEFAULT_REDACT_PATTERNS, ...(patterns ?? [])];
  for (const src of all) {
    try {
      out = out.replace(new RegExp(src, "g"), (m) => `***${"*".repeat(Math.min(m.length, 6))}`);
    } catch {
      // 非法正则按配置错误忽略该条（fail-open 仅限脱敏增量，默认掩码始终生效）
    }
  }
  return out;
}

/** 子任务消息组装：三要素齐带（工单号/任务书/验收标准），由调用方先经 redact。 */
export function composeChildMessage(p: DispatchParams): string {
  return [
    `【派单·${p.ticket}】`,
    `任务书：${p.task.trim()}`,
    `验收标准：${p.acceptance.trim()}`,
    "完成后按任务书要求回传结果与证据。",
  ].join("\n");
}
