/**
 * tool.ts — qd_dispatch 工具工厂（依赖注入式，便于单测与入口解耦）。
 *
 * 投递通道：宿主子智能体运行时——api.runtime.subagent.run + waitForRun + getSessionMessages。
 * 返回最小化元数据：不含 task/acceptance 全文（硬约束③，子任务文本对发起方可见，脱敏在壳侧完成）。
 */
import { Type } from "typebox";
import path from "node:path";
import {
  validateParams,
  buildSessionKey,
  redact,
  composeChildMessage,
  type DispatchParams,
} from "./core.js";
import { makeLedgerChecker, type TicketExistsFn } from "./ledger.js";
import { resolvePluginPaths, resolveDataDir, resolvePluginRoot } from "./panel-paths.js";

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
      run(args: { sessionKey: string; message: string; deliver: boolean }): Promise<any>;
      waitForRun(args: { runId: string; timeoutMs: number }): Promise<any>;
      getSessionMessages(args: { sessionKey: string; limit: number }): Promise<any>;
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
export function resolveToolLedgerPaths(pluginRoot: string, configDataDir?: string) {
  const paths = resolvePluginPaths(pluginRoot);
  const dataDir = resolveDataDir(paths, configDataDir);
  return {
    paths,
    dataDir,
    ledgerCliDir: paths.qdharnessDir,
    env: { HARNESS_EVENTS_DIR: path.join(dataDir, "task-events") },
  };
}

const CHILD_REPLY_PREVIEW_MAX = 200;

function textOfMessage(m: any): string {
  if (!m) return "";
  const c = m.content ?? m.text ?? "";
  if (typeof c === "string") return c;
  if (Array.isArray(c)) {
    return c.map((b: any) => (typeof b === "string" ? b : b?.text ?? "")).join("");
  }
  try {
    return JSON.stringify(c);
  } catch {
    return String(c);
  }
}

export function createQdDispatchTool(deps: ToolDeps) {
  const cfg = deps.config ?? {};
  // 零配置化：ledgerCliDir 缺省=插件内 engine/qdharness（自包含）；dataDir 决定台账数据定位（env 注入）。
  // 校验逻辑与 fail-closed 语义不变（退出码 0=在账；python3 不可用/异常=不在账拒派）。
  const toolPaths = resolveToolLedgerPaths(deps.pluginRoot ?? resolvePluginRoot(), cfg.dataDir);
  const ticketExists =
    deps.ticketExists ??
    makeLedgerChecker({
      pythonBin: "python3",
      ledgerCliDir: toolPaths.ledgerCliDir,
      actor: cfg.actor,
      env: toolPaths.env,
    });

  return {
    name: "qd_dispatch",
    description:
      "登记制派单工具：校验工单存在性与任务书要素后，派发子任务并回传执行元数据。" +
      "ticket/task/acceptance 三参必填；无有效工单号拒绝派发。",
    parameters: Type.Object({
      ticket: Type.String({ description: "工单号（ING-… 正式单 / TEST-… 测试单，必填）" }),
      task: Type.String({ description: "任务书全文（必填）" }),
      acceptance: Type.String({ description: "验收标准（必填，可含多条）" }),
      agent: Type.Optional(
        Type.String({ description: "目标执行者 agent id；缺省用插件配置 defaultTargetAgent" }),
      ),
    }),
    outputSchema: Type.Object(
      {
        ok: Type.Boolean(),
        summary: Type.String(),
      },
      { additionalProperties: true },
    ),
    async execute(_toolCallId: string, rawParams: any) {
      const params: Partial<DispatchParams> = {
        ticket: rawParams?.ticket,
        task: rawParams?.task,
        acceptance: rawParams?.acceptance,
        agent: rawParams?.agent,
      };

      // 1) 参数门（schema 之外的代码级双保险：catalog 直调也可能绕过 schema 校验）
      const v = validateParams(params);
      if (!v.ok) {
        return {
          content: [{ type: "text", text: `拒绝派发：${v.code}` }],
          details: { ok: false, summary: `拒绝派发：${v.code}`, error: v.code, ticket: rawParams?.ticket ?? null },
        };
      }

      // 2) 台账校验（fail-closed：不在账即拒）。
      //    ledgerProject 省略 → 空串透传，status_cli 全流扫描定位工单；
      //    显式配置仍固定该流（原行为不变）。兼容签名：ticketExists(ticket, project)。
      const project = cfg.ledgerProject ?? "";
      const exists = await ticketExists(params.ticket!, project);
      if (!exists) {
        const where = project.trim() ? `台账 ${project} 流` : "台账全部分流";
        return {
          content: [{ type: "text", text: `拒绝派发：E_TICKET_NOT_FOUND（${params.ticket} 不在${where}）` }],
          details: { ok: false, summary: `拒绝派发：工单不在台账（${params.ticket}/${project || "全流扫描未命中"}）`, error: "E_TICKET_NOT_FOUND", ticket: params.ticket, project },
        };
      }

      // 3) 组装子任务消息（脱敏在壳侧完成——硬约束③）
      const message = redact(composeChildMessage(params as DispatchParams), cfg.redactPatterns);
      const target = (params.agent ?? cfg.defaultTargetAgent ?? "").trim();
      if (!target) {
        return {
          content: [{ type: "text", text: "拒绝派发：E_NO_TARGET（未指定 agent 参数，且插件配置 defaultTargetAgent 未设置）" }],
          details: {
            ok: false,
            summary: "拒绝派发：未指定目标执行者（agent 参数与 defaultTargetAgent 配置均缺省）",
            error: "E_NO_TARGET",
            ticket: params.ticket,
          },
        };
      }
      const sessionKey = buildSessionKey(target, params.ticket!, Date.now());

      // 4) 派发
      const t0 = Date.now();
      try {
        const run = await deps.runtime.subagent.run({ sessionKey, message, deliver: false });
        const runId = String(run?.runId ?? "");
        const wait = await deps.runtime.subagent.waitForRun({
          runId,
          timeoutMs: cfg.dispatchTimeoutMs ?? 180_000,
        });
        const status = String((wait as any)?.status ?? "unknown");
        if (status !== "ok") {
          return {
            content: [{ type: "text", text: `派发未正常完成：${status}（runId=${runId}）` }],
            details: {
              ok: false,
              summary: `派发未正常完成：${status}`,
              error: "E_DISPATCH_FAILED",
              ticket: params.ticket,
              sessionKey,
              runId,
              status,
            },
          };
        }
        const msgs = (await deps.runtime.subagent.getSessionMessages({ sessionKey, limit: 20 }))?.messages ?? [];
        const lastAssistant = [...msgs].reverse().find((m: any) => String(m?.role ?? "").includes("assistant"));
        const childReply = textOfMessage(lastAssistant).slice(0, CHILD_REPLY_PREVIEW_MAX);
        const summary =
          `派发完成：ticket=${params.ticket} runId=${runId} status=${status} ` +
          `childReply预览=${childReply.slice(0, 60)}`;
        const details = {
          ok: true,
          summary,
          ticket: params.ticket,
          sessionKey,
          runId,
          status,
          childReply,
          dispatchMs: Date.now() - t0,
        };
        return { content: [{ type: "text", text: summary }], details };
      } catch (err) {
        return {
          content: [{ type: "text", text: `派发失败：E_DISPATCH_FAILED（${(err as Error)?.message ?? err}）` }],
          details: {
            ok: false,
            summary: `派发失败：E_DISPATCH_FAILED`,
            error: "E_DISPATCH_FAILED",
            ticket: params.ticket,
            sessionKey,
            detail: String((err as Error)?.message ?? err),
          },
        };
      }
    },
  };
}
