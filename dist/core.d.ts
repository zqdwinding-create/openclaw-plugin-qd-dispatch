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
export type ValidationOk = {
    ok: true;
};
export declare function validateParams(p: Partial<DispatchParams>): ValidationOk | ValidationFailure;
/**
 * 派单子会话键。全部小写化——实测：run() 不归一化传入键的大小写，
 * 返回值与实际落盘键可能不一致，故壳内先归一化，不等网关。
 */
export declare function buildSessionKey(targetAgent: string, ticket: string, nowMs: number): string;
/**
 * 脱敏（硬约束③）。patterns 为正则 source 字符串（来自 pluginConfig.redactPatterns），
 * 命中统一替换为掩码，保留长度信息但不保留内容。
 */
export declare function redact(text: string, patterns?: string[]): string;
/** 子任务消息组装：三要素齐带（工单号/任务书/验收标准），由调用方先经 redact。 */
export declare function composeChildMessage(p: DispatchParams): string;
