import { afterAll, describe, expect, it, vi } from "vitest";
import net from "node:net";
import http from "node:http";
import { once } from "node:events";
import { resolvePluginPaths } from "./panel-paths.js";
import { createPanelServer, type PanelRunner, type PanelServerDeps, type PanelLog } from "./panel-server.js";

const ROOT = "/plugins/qd";
const paths = resolvePluginPaths(ROOT);

function fakeRunner(overrides: Partial<Record<string, string>> = {}): PanelRunner & { calls: string[][] } {
  const state = { calls: [] as string[][] };
  const fn = (async (args: string[]) => {
    state.calls.push(args);
    const key = args.join(" ");
    if (key.startsWith("html-stdout")) {
      return { kind: "ok", stdout: overrides["html"] ?? "<!DOCTYPE html><html><body>列表页</body></html>" };
    }
    if (key.startsWith("snapshot-stdout")) {
      return { kind: "ok", stdout: overrides["snap"] ?? '{"summary":{"active":3}}' };
    }
    if (key.startsWith("task-detail")) {
      return { kind: "ok", stdout: overrides["detail"] ?? "<!DOCTYPE html><html><body>详情页</body></html>" };
    }
    return { kind: "failed", code: 2, stderr: "unknown args" };
  }) as PanelRunner & { calls: string[][] };
  fn.calls = state.calls;
  return fn;
}

function makeDeps(runner: PanelRunner, extra: Partial<PanelServerDeps> = {}): PanelServerDeps {
  return {
    paths,
    dataDir: "/tmp/qd-data",
    runner,
    logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn() } as unknown as PanelLog,
    ...extra,
  };
}

async function get(port: number, path: string): Promise<{ status: number; body: string; type: string }> {
  const res = await fetch(`http://127.0.0.1:${port}${path}`);
  const body = await res.text();
  return { status: res.status, body, type: res.headers.get("content-type") ?? "" };
}

// 随机基端口，避免并行测试互踩
const BASE = 45000 + Math.floor(Math.random() * 900) * 2 + 100; // 非整百
let holder: net.Server | null = null;

function hold(port: number): Promise<net.Server> {
  const s = net.createServer();
  return new Promise((resolve, reject) => {
    s.once("error", reject);
    s.listen(port, "127.0.0.1", () => resolve(s));
  });
}

afterAll(() => { holder?.close(); });

describe("panel-server 三路由", () => {
  it("GET /board-panel → 列表页 html", async () => {
    const runner = fakeRunner();
    const srv = createPanelServer(makeDeps(runner, { port: BASE }));
    const started = await srv.start();
    expect(started.ok).toBe(true);
    const r = await get(started.port!, "/board-panel");
    expect(r.status).toBe(200);
    expect(r.type).toContain("text/html");
    expect(r.body).toContain("列表页");
    expect(runner.calls[0][0]).toBe("html-stdout");
    await srv.close();
  });

  it("GET /board-panel/task/:id → 详情页（合法工单号透传）", async () => {
    const srv = createPanelServer(makeDeps(fakeRunner(), { port: BASE + 2 }));
    const started = await srv.start();
    const r = await get(started.port!, "/board-panel/task/ING-DEMO-0003");
    expect(r.status).toBe(200);
    expect(r.body).toContain("详情页");
    await srv.close();
  });

  it("GET /api/board-panel → JSON 快照", async () => {
    const srv = createPanelServer(makeDeps(fakeRunner(), { port: BASE + 4 }));
    const started = await srv.start();
    const r = await get(started.port!, "/api/board-panel");
    expect(r.status).toBe(200);
    expect(r.type).toContain("application/json");
    expect(JSON.parse(r.body)).toEqual({ summary: { active: 3 } });
    await srv.close();
  });

  it("未知路径 404；恶意 task id 400（换行/空格/路径穿越）", async () => {
    const runner = fakeRunner();
    const srv = createPanelServer(makeDeps(runner, { port: BASE + 6 }));
    const started = await srv.start();
    expect((await get(started.port!, "/nope")).status).toBe(404);
    for (const bad of ["a%20b", "x%0Ay", "..%2Fetc", "TEST%20单"]) {
      expect((await get(started.port!, `/board-panel/task/${bad}`)).status).toBe(400);
    }
    expect(runner.calls.filter((c) => c[0] === "task-detail").length).toBe(0);
    await srv.close();
  });
});

describe("panel-server 缓存与降级", () => {
  it("列表页 10s TTL：两次请求 runner 只 fork 一次；详情页不受缓存影响", async () => {
    const runner = fakeRunner();
    const srv = createPanelServer(makeDeps(runner, { port: BASE + 8 }));
    const started = await srv.start();
    await get(started.port!, "/board-panel");
    await get(started.port!, "/board-panel");
    expect(runner.calls.filter((c) => c[0] === "html-stdout").length).toBe(1);
    await get(started.port!, "/board-panel/task/TEST-1");
    expect(runner.calls.filter((c) => c[0] === "task-detail").length).toBe(1);
    await srv.close();
  });

  it("python 缺失（ENOENT）→ 503 中文降级页含安装指引", async () => {
    const runner = fakeRunner();
    const enoent = (async () => ({ kind: "python-missing" as const })) as unknown as PanelRunner;
    const srv = createPanelServer(makeDeps(enoent, { port: BASE + 10 }));
    const started = await srv.start();
    const r = await get(started.port!, "/board-panel");
    expect(r.status).toBe(503);
    expect(r.body).toContain("python3");
    expect(r.body).toContain("brew install python3");
    await srv.close();
  });

  it("渲染失败（非零退出）→ 503 错误页含 stderr 摘要且转义", async () => {
    const runner = (async () => ({ kind: "failed" as const, code: 1, stderr: "<boom>&" })) as PanelRunner;
    const srv = createPanelServer(makeDeps(runner, { port: BASE + 12 }));
    const started = await srv.start();
    const r = await get(started.port!, "/board-panel");
    expect(r.status).toBe(503);
    expect(r.body).not.toContain("<boom>");
    expect(r.body).toContain("&lt;boom&gt;&amp;");
    await srv.close();
  });

  it("/api 渲染失败 → 503 JSON error", async () => {
    const runner = (async () => ({ kind: "failed" as const, code: 1, stderr: "x" })) as PanelRunner;
    const srv = createPanelServer(makeDeps(runner, { port: BASE + 14 }));
    const started = await srv.start();
    const r = await get(started.port!, "/api/board-panel");
    expect(r.status).toBe(503);
    expect(JSON.parse(r.body).error).toBeTruthy();
    await srv.close();
  });

  it("启动时 python 探测失败 → 降级态日志 + 页面仍响应（503 降级页）", async () => {
    const runner = fakeRunner();
    const probe = async () => false;
    const logger = { info: vi.fn(), warn: vi.fn(), error: vi.fn() } as unknown as PanelLog;
    const srv = createPanelServer(makeDeps(runner, { port: BASE + 16, pythonProbe: probe, logger }));
    const started = await srv.start();
    expect(started.ok).toBe(true); // 服务起（页面可答），仅渲染降级
    expect(logger.error).toHaveBeenCalled();
    const r = await get(started.port!, "/board-panel");
    expect(r.status).toBe(503);
    expect(r.body).toContain("python3");
    await srv.close();
  });
});

describe("panel-server 端口试探", () => {
  it("默认端口被占 → +1 落位并日志记录实际端口", async () => {
    holder = await hold(BASE + 20);
    const logger = { info: vi.fn(), warn: vi.fn(), error: vi.fn() } as unknown as PanelLog;
    const srv = createPanelServer(makeDeps(fakeRunner(), { port: BASE + 20, logger }));
    const started = await srv.start();
    expect(started.ok).toBe(true);
    expect(started.port).toBe(BASE + 21);
    expect(logger.warn).toHaveBeenCalled();
    expect(JSON.stringify(vi.mocked(logger.warn).mock.calls)).toContain(String(BASE + 21));
    await srv.close();
  });

  it("连续 5 个端口全占 → start 失败态不抛错（页面不可用不拖死闸门）", async () => {
    const holders: net.Server[] = [];
    for (let i = 0; i < 5; i++) holders.push(await hold(BASE + 30 + i));
    const logger = { info: vi.fn(), warn: vi.fn(), error: vi.fn() } as unknown as PanelLog;
    const srv = createPanelServer(makeDeps(fakeRunner(), { port: BASE + 30, logger }));
    const started = await srv.start();
    expect(started.ok).toBe(false);
    expect(logger.error).toHaveBeenCalled();
    for (const h of holders) h.close();
    await srv.close();
  });

  it("close() 后端口完全释放（可立即重占）", async () => {
    const srv = createPanelServer(makeDeps(fakeRunner(), { port: BASE + 40 }));
    const started = await srv.start();
    expect(started.ok).toBe(true);
    await srv.close();
    const again = await hold(started.port!);
    again.close();
    expect(true).toBe(true);
  });
});
