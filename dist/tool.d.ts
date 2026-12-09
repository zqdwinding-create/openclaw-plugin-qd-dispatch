/**
 * tool.ts — qd_dispatch 工具工厂（依赖注入式，便于单测与入口解耦）。
 *
 * 投递通道：宿主子智能体运行时——api.runtime.subagent.run + waitForRun + getSessionMessages。
 * 返回最小化元数据：不含 task/acceptance 全文（硬约束③，子任务文本对发起方可见，脱敏在壳侧完成）。
 */
import { Type } from "typebox";
import { type TicketExistsFn } from "./ledger.js";
export type PluginToolConfig = {
    defaultTargetAgent?: string;
    /** 台账项目流：省略=全流扫描（status_cli 自动定位工单所在流）；显式指定=固定该流。 */
    ledgerProject?: string;
    /** 数据根覆盖（指向已有台账数据目录；缺省插件内 data/ 空目录 → 闸门 fail-closed）。 */
    dataDir?: string;
    actor?: string;
    dispatchTimeoutMs?: number;
    redactPatterns?: string[];
};
export type ToolDeps = {
    config: PluginToolConfig;
    runtime: {
        subagent: {
            run(args: {
                sessionKey: string;
                message: string;
                deliver: boolean;
            }): Promise<any>;
            waitForRun(args: {
                runId: string;
                timeoutMs: number;
            }): Promise<any>;
            getSessionMessages(args: {
                sessionKey: string;
                limit: number;
            }): Promise<any>;
        };
    };
    /** 测试注入点；缺省时按 config 构造真实台账校验器。 */
    ticketExists?: TicketExistsFn;
    /** 插件根注入点（测试用）；缺省由 dist/tool.js 的 import.meta.url 推导。 */
    pluginRoot?: string;
};
/**
 * 零配置化路径解析（工单交付物②）：台账 CLI 目录=插件内 engine/qdharness；
 * 数据根=dataDir 覆盖或插件内 data/；env 注入 HARNESS_EVENTS_DIR（status_cli/events 认此覆盖）。
 * 纯函数，单测覆盖。
 */
export declare function resolveToolLedgerPaths(pluginRoot: string, configDataDir?: string): {
    paths: import("./panel-paths.js").PluginPaths;
    dataDir: string;
    ledgerCliDir: string;
    env: {
        HARNESS_EVENTS_DIR: string;
    };
};
export declare function createQdDispatchTool(deps: ToolDeps): {
    name: string;
    description: string;
    parameters: Type.TObject<{
        ticket: Type.TString;
        task: Type.TString;
        acceptance: Type.TString;
        agent: Type.TOptional<Type.TString>;
    }>;
    outputSchema: Type.TObject<{
        ok: Type.TBoolean;
        summary: Type.TString;
    }>;
    execute(_toolCallId: string, rawParams: any): Promise<{
        content: {
            type: string;
            text: string;
        }[];
        details: {
            ok: boolean;
            summary: string;
            error: "E_BAD_TICKET_FORMAT" | "E_MISSING_ACCEPTANCE" | "E_MISSING_TASK" | "E_MISSING_TICKET";
            ticket: any;
            project?: undefined;
            runId?: undefined;
            status?: undefined;
            sessionKey?: undefined;
            detail?: undefined;
        };
    } | {
        content: {
            type: string;
            text: string;
        }[];
        details: {
            ok: boolean;
            summary: string;
            error: string;
            ticket: string | undefined;
            project: string;
            runId?: undefined;
            status?: undefined;
            sessionKey?: undefined;
            detail?: undefined;
        };
    } | {
        content: {
            type: string;
            text: string;
        }[];
        details: {
            project?: undefined;
            ok: boolean;
            summary: string;
            error: string;
            ticket: string | undefined;
            runId?: undefined;
            status?: undefined;
            sessionKey?: undefined;
            detail?: undefined;
        };
    } | {
        content: {
            type: string;
            text: string;
        }[];
        details: {
            project?: undefined;
            ok: boolean;
            summary: string;
            error: string;
            ticket: string | undefined;
            sessionKey: string;
            runId: string;
            status: string;
            detail?: undefined;
        };
    } | {
        content: {
            type: string;
            text: string;
        }[];
        details: {
            ok: boolean;
            summary: string;
            ticket: string | undefined;
            sessionKey: string;
            runId: string;
            status: string;
            childReply: string;
            dispatchMs: number;
        };
    } | {
        content: {
            type: string;
            text: string;
        }[];
        details: {
            project?: undefined;
            runId?: undefined;
            status?: undefined;
            ok: boolean;
            summary: string;
            error: string;
            ticket: string | undefined;
            sessionKey: string;
            detail: string;
        };
    }>;
};
