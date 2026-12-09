import { describe, it, expect, vi } from "vitest";
import { execFile } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  validateParams,
  buildSessionKey,
  redact,
  composeChildMessage,
} from "./core.js";
import { makeLedgerChecker, mergeEnv } from "./ledger.js";
import { createQdDispatchTool, resolveToolLedgerPaths, type PluginToolConfig, type ToolDeps } from "./tool.js";

const GOOD_PARAMS = {
  ticket: "ING-DEMO-0001",
  task: "完成某功能开发并回传",
  acceptance: "1) 单测全绿 2) 报告落盘",
};

describe("core.validateParams", () => {
  it("缺 ticket → E_MISSING_TICKET", () => {
    const r = validateParams({ ...GOOD_PARAMS, ticket: "" });
    expect(r).toEqual({ ok: false, code: "E_MISSING_TICKET" });
  });

  it("ticket 非法格式 → E_BAD_TICKET_FORMAT", () => {
    const r = validateParams({ ...GOOD_PARAMS, ticket: "随便写个号" });
    expect(r).toEqual({ ok: false, code: "E_BAD_TICKET_FORMAT" });
  });

  it("缺 acceptance → E_MISSING_ACCEPTANCE", () => {
    const r = validateParams({ ...GOOD_PARAMS, acceptance: "  " });
    expect(r).toEqual({ ok: false, code: "E_MISSING_ACCEPTANCE" });
  });

  it("缺 task → E_MISSING_TASK", () => {
    const r = validateParams({ ...GOOD_PARAMS, task: undefined as unknown as string });
    expect(r).toEqual({ ok: false, code: "E_MISSING_TASK" });
  });

  it("合法 ING- 与 TEST- 前缀均通过", () => {
    expect(validateParams(GOOD_PARAMS).ok).toBe(true);
    expect(validateParams({ ...GOOD_PARAMS, ticket: "TEST-P1B-冒烟" }).ok).toBe(true);
  });
});

describe("core.buildSessionKey", () => {
  it("输出全小写（硬约束①：大小写归一化在壳内做）", () => {
    const key = buildSessionKey("Demo-Agent", "TEST-Demo-Case-001", 1796635235168);
    expect(key).toBe(key.toLowerCase());
    expect(key).toMatch(/^agent:demo-agent:subagent:qd-test-demo-case-001-1796635235168$/);
  });

  it("剔除空格等非法字符", () => {
    const key = buildSessionKey("agentX", "TEST-有 空格/斜杠", 1);
    expect(key).not.toMatch(/\s|\//);
  });
});

describe("core.redact", () => {
  it("默认掩码长 token 形字符串（硬约束③）", () => {
    const out = redact("密钥 sk-test-abcd1234abcd1234abcd1234abcd1234 请勿外传");
    expect(out).not.toContain("sk-test-abcd1234");
    expect(out).toContain("请勿外传");
  });

  it("自定义正则模式生效", () => {
    const out = redact("内部代号 Project-QDH-Alpha 需要 redact", ["Project-QDH-\\w+"]);
    expect(out).not.toContain("Project-QDH-Alpha");
  });

  it("普通中文任务书原样保留", () => {
    const text = "完成派单工具骨架开发并回传单测结果";
    expect(redact(text)).toBe(text);
  });
});

describe("core.composeChildMessage", () => {
  it("包含任务书/验收标准/工单号三要素", () => {
    const msg = composeChildMessage(GOOD_PARAMS);
    expect(msg).toContain(GOOD_PARAMS.ticket);
    expect(msg).toContain(GOOD_PARAMS.task);
    expect(msg).toContain(GOOD_PARAMS.acceptance);
  });
});

describe("ledger.makeLedgerChecker", () => {
  const baseDeps = { pythonBin: "python3", ledgerCliDir: "/opt/qdh/cli" };

  it("退出码 0 → 工单存在", async () => {
    const run = vi.fn().mockResolvedValue({ code: 0, stdout: "查询", stderr: "" });
    const check = makeLedgerChecker({ ...baseDeps, run });
    expect(await check("ING-DEMO-0001", "demo-project")).toBe(true);
    expect(run).toHaveBeenCalledWith("python3", [
      "/opt/qdh/cli/status_cli.py",
      "--task",
      "ING-DEMO-0001",
      "--status",
      "查询",
      "--actor",
      "qd-dispatch-plugin",
      "--project",
      "demo-project",
    ]);
  });

  it("退出码非 0 → 工单不存在", async () => {
    const run = vi.fn().mockResolvedValue({ code: 1, stdout: "", stderr: "工单不存在" });
    const check = makeLedgerChecker({ ...baseDeps, run });
    expect(await check("ING-99999999-none", "demo-project")).toBe(false);
  });

  it("子进程异常按不存在处理且不抛出", async () => {
    const run = vi.fn().mockRejectedValue(new Error("spawn boom"));
    const check = makeLedgerChecker({ ...baseDeps, run });
    await expect(check("ING-x", "demo-project")).resolves.toBe(false);
  });

  it("参数数组形式调用（不经 shell，防注入）", async () => {
    const run = vi.fn().mockResolvedValue({ code: 0, stdout: "", stderr: "" });
    const check = makeLedgerChecker({ ...baseDeps, run });
    await check("ING-1'; rm -rf /", "demo-project");
    const args = run.mock.calls[0][1] as string[];
    expect(args).toContain("ING-1'; rm -rf /");
    expect(String(run.mock.calls[0])).not.toMatch(/sh -c|bash -c/);
  });

  it("project 为空串 → 省略 --project（status_cli 全流扫描）", async () => {
    const run = vi.fn().mockResolvedValue({ code: 0, stdout: "", stderr: "" });
    const check = makeLedgerChecker({ ...baseDeps, run });
    expect(await check("ING-DEMO-0002", "")).toBe(true);
    const args = run.mock.calls[0][1] as string[];
    expect(args).not.toContain("--project");
  });

  it("project 仅空白 → 同样省略 --project（全流扫描）", async () => {
    const run = vi.fn().mockResolvedValue({ code: 0, stdout: "", stderr: "" });
    const check = makeLedgerChecker({ ...baseDeps, run });
    expect(await check("ING-DEMO-0002", "  ")).toBe(true);
    const args = run.mock.calls[0][1] as string[];
    expect(args).not.toContain("--project");
  });
});

describe("tool.createQdDispatchTool", () => {
  function makeDeps(overrides: Partial<ToolDeps> = {}): ToolDeps & { runSpy: ReturnType<typeof vi.fn> } {
    const runSpy = vi.fn().mockResolvedValue({
      runId: "run-123",
      sessionKey: "agent:demo-agent:subagent:qd-test-1",
    });
    const deps: ToolDeps = {
      config: {
        defaultTargetAgent: "demo-agent",
        ledgerProject: "demo-project",
        ledgerCliDir: "/opt/qdh/cli",
        pythonBin: "python3",
        dispatchTimeoutMs: 5000,
      },
      runtime: {
        subagent: {
          run: runSpy,
          waitForRun: vi.fn().mockResolvedValue({ status: "ok", stopReason: "stop" }),
          getSessionMessages: vi
            .fn()
            .mockResolvedValue({
              messages: [
                { role: "user", content: "指令" },
                { role: "assistant", content: "已完成，单测 9 绿" },
              ],
            }),
        },
      },
      ticketExists: vi.fn().mockResolvedValue(true),
      ...overrides,
    };
    return { ...(deps as ToolDeps & { runSpy: ReturnType<typeof vi.fn> }), runSpy };
  }

  it("schema：ticket/task/acceptance 三必填（缺一在目录层即拒）", () => {
    const tool = createQdDispatchTool(makeDeps());
    const required = (tool.parameters as { required?: string[] }).required ?? [];
    expect(required).toEqual(expect.arrayContaining(["ticket", "task", "acceptance"]));
    expect(tool.name).toBe("qd_dispatch");
  });

  it("正常派发：ok=true，sessionKey 小写，返回不含任务书全文，childReply 截断≤200", async () => {
    const deps = makeDeps();
    const tool = createQdDispatchTool(deps);
    const res: any = await tool.execute("call-1", {
      ...GOOD_PARAMS,
      task: "x".repeat(500) + "结尾",
    });
    expect(res.details.ok).toBe(true);
    expect(res.details.summary).toBeTruthy();
    expect(res.details.sessionKey).toBe(res.details.sessionKey.toLowerCase());
    expect(JSON.stringify(res.details)).not.toContain("结尾");
    expect((res.details.childReply as string).length).toBeLessThanOrEqual(200);
    expect(res.details.childReply).toContain("已完成");
    // 子消息经过脱敏组装，包含三要素
    const childMsg = deps.runSpy.mock.calls[0][0].message as string;
    expect(childMsg).toContain(GOOD_PARAMS.ticket);
    expect(childMsg).toContain(GOOD_PARAMS.acceptance);
  });

  it("工单不存在 → E_TICKET_NOT_FOUND，且不发起派发", async () => {
    const deps = makeDeps({ ticketExists: vi.fn().mockResolvedValue(false) });
    const tool = createQdDispatchTool(deps);
    const res: any = await tool.execute("call-2", GOOD_PARAMS);
    expect(res.details.ok).toBe(false);
    expect(res.details.error).toBe("E_TICKET_NOT_FOUND");
    expect(deps.runSpy).not.toHaveBeenCalled();
  });

  it("按项目分流的工单可被识别：ledgerProject 省略 → 空串透传（全流扫描）", async () => {
    const deps = makeDeps();
    (deps.config as PluginToolConfig).ledgerProject = undefined;
    const ticketExists = deps.ticketExists as ReturnType<typeof vi.fn>;
    const tool = createQdDispatchTool(deps);
    const res: any = await tool.execute("call-div-1", GOOD_PARAMS);
    expect(res.details.ok).toBe(true);
    expect(ticketExists).toHaveBeenCalledWith(GOOD_PARAMS.ticket, "");
  });

  it("按项目分流的工单不在任何流 → 仍 E_TICKET_NOT_FOUND（fail-closed 不变）", async () => {
    const deps = makeDeps();
    (deps.config as PluginToolConfig).ledgerProject = undefined;
    (deps.ticketExists as ReturnType<typeof vi.fn>).mockResolvedValue(false);
    const tool = createQdDispatchTool(deps);
    const res: any = await tool.execute("call-div-2", GOOD_PARAMS);
    expect(res.details.ok).toBe(false);
    expect(res.details.error).toBe("E_TICKET_NOT_FOUND");
    expect(deps.runSpy).not.toHaveBeenCalled();
  });

  it("参数缺验收标准（直调目录）→ E_MISSING_ACCEPTANCE，不派发", async () => {
    const deps = makeDeps();
    const tool = createQdDispatchTool(deps);
    const res: any = await tool.execute("call-3", { ...GOOD_PARAMS, acceptance: "" });
    expect(res.details.error).toBe("E_MISSING_ACCEPTANCE");
    expect(deps.runSpy).not.toHaveBeenCalled();
  });

  it("run 抛异常 → E_DISPATCH_FAILED", async () => {
    const deps = makeDeps();
    deps.runtime.subagent.run = vi.fn().mockRejectedValue(new Error("queue full"));
    const tool = createQdDispatchTool(deps);
    const res: any = await tool.execute("call-4", GOOD_PARAMS);
    expect(res.details.ok).toBe(false);
    expect(res.details.error).toBe("E_DISPATCH_FAILED");
  });

  it("waitForRun 超时（status=timeout）→ E_DISPATCH_FAILED", async () => {
    const deps = makeDeps();
    deps.runtime.subagent.waitForRun = vi.fn().mockResolvedValue({ status: "timeout" });
    const tool = createQdDispatchTool(deps);
    const res: any = await tool.execute("call-5", GOOD_PARAMS);
    expect(res.details.ok).toBe(false);
    expect(res.details.error).toBe("E_DISPATCH_FAILED");
  });
});

describe("tool.resolveToolLedgerPaths（零配置化路径解析）", () => {
  it("缺省：ledgerCliDir=插件内 engine/qdharness；env 指向插件内 data/task-events", () => {
    const r = resolveToolLedgerPaths("/plugins/qd");
    expect(r.ledgerCliDir).toBe("/plugins/qd/engine/qdharness");
    expect(r.env.HARNESS_EVENTS_DIR).toBe("/plugins/qd/data/task-events");
    expect(r.dataDir).toBe("/plugins/qd/data");
  });

  it("dataDir 覆盖（本机兼容真实台账）：env 指向覆盖值 task-events", () => {
    const r = resolveToolLedgerPaths("/plugins/qd", "/home/demo/ledger-data");
    expect(r.ledgerCliDir).toBe("/plugins/qd/engine/qdharness");
    expect(r.env.HARNESS_EVENTS_DIR).toBe("/home/demo/ledger-data/task-events");
  });
});

describe("ledger.env 透传（零配置化数据定位）", () => {
  it("mergeEnv：显式 env 叠加进程环境；空/未设返回 undefined", () => {
    const merged = mergeEnv({ HARNESS_EVENTS_DIR: "/e" });
    expect(merged).toMatchObject({ HARNESS_EVENTS_DIR: "/e" });
    expect(merged!.PATH).toBe(process.env.PATH);
    expect(mergeEnv()).toBeUndefined();
    expect(mergeEnv({})).toBeUndefined();
  });

  it("真实执行器集成：插件内 status_cli + env 指空数据目录 → 无单 fail-closed", async () => {
    const hasPy = await new Promise<boolean>((res) => execFile("python3", ["--version"], (e) => res(!e)));
    if (!hasPy) return;
    const check = makeLedgerChecker({
      pythonBin: "python3",
      ledgerCliDir: path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "engine", "qdharness"),
      env: { HARNESS_EVENTS_DIR: mkdtempSync(path.join(tmpdir(), "qd-gate-empty-")) },
    });
    expect(await check("TEST-零配置-无此单", "")).toBe(false);
  }, 30_000);
});
