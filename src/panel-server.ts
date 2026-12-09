/**
 * panel-server.ts — 登记簿页面内置 HTTP 服务。
 *
 * 路由：GET /board-panel（列表页，10s TTL 缓存）
 *       GET /board-panel/task/:id（工单详情轨迹）
 *       GET /api/board-panel（JSON 快照）
 * 绑定 127.0.0.1；默认端口 41207（5 位数非整百），占用自动 +1 至多试 5 次。
 * 降级：python3 缺失 → 503 中文降级页（一行安装指引）；渲染失败 → 503 错误页（stderr 转义摘要）。
 * 端口全占 → start 返回失败态不抛错（页面不可用不拖死同插件派单闸门）。
 */
import http from "node:http";
import type { PluginPaths } from "./panel-paths.js";
import type { PanelRunner } from "./panel-runner.js";
import { makePanelRunner, makePythonProbe } from "./panel-runner.js";

export const DEFAULT_PANEL_PORT = 41207;
export const DEFAULT_PANEL_HOST = "127.0.0.1";
const PORT_ATTEMPTS = 5;
const LIST_TTL_MS = 10_000;

export type PanelLog = {
  info: (...args: unknown[]) => void;
  warn: (...args: unknown[]) => void;
  error: (...args: unknown[]) => void;
};

export type PanelServerDeps = {
  paths: PluginPaths;
  dataDir: string;
  /** 注入点：缺省 makePanelRunner（真实 python 子进程）。 */
  runner?: PanelRunner;
  pythonBin?: string;
  port?: number;
  host?: string;
  logger?: Partial<PanelLog>;
  /** 注入点：启动时 python 可用性探测（缺省 execFile --version）。 */
  pythonProbe?: () => Promise<boolean>;
};

export type PanelStartResult = { ok: boolean; port?: number; error?: string };

export type PanelServerHandle = {
  start(): Promise<PanelStartResult>;
  close(): Promise<void>;
  /** start 成功后的实际监听端口（未启动/失败为 null）。 */
  readonly port: number | null;
};

/** 工单号白名单：ING-/TEST- 前缀惯例允许字母数字连字符下划线点 + 中文（TEST-P1B-冒烟 类测试单）。 */
const TASK_ID_RE = /^[A-Za-z0-9\-_\u4e00-\u9fff.]{1,128}$/;

function escapeHtml(s: string): string {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function degradeHtml(): string {
  return (
    '<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8"><title>任务面板暂不可用</title>'
    + '<style>body{background:#fffbeb;color:#92400e;font:15px/1.7 -apple-system,"PingFang SC",sans-serif;padding:40px}</style></head><body>'
    + "<h1>任务面板暂不可用</h1>"
    + "<p>页面渲染需要 <b>python3</b>（面板引擎为纯标准库 Python，无其他依赖），当前环境未找到 python3。</p>"
    + "<p>安装（任选其一）：</p>"
    + "<pre>brew install python3      # macOS（或 xcode-select --install）\nsudo apt install python3  # Debian/Ubuntu</pre>"
    + "<p>安装完成后重载插件即可恢复（openclaw plugins reload qd-dispatch）。</p>"
    + "</body></html>"
  );
}

function errorHtml(stderr: string): string {
  return (
    '<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8"><title>任务面板渲染失败</title>'
    + '<style>body{background:#fef2f2;color:#b91c1c;font:14px/1.7 sans-serif;padding:40px}pre{background:#fff;border:1px solid #fecaca;padding:12px;white-space:pre-wrap}</style></head><body>'
    + "<h1>任务面板渲染失败</h1><pre>" + escapeHtml(String(stderr).slice(0, 300)) + "</pre>"
    + "</body></html>"
  );
}

export function createPanelServer(deps: PanelServerDeps): PanelServerHandle {
  const logger: PanelLog = {
    info: deps.logger?.info ?? (() => {}),
    warn: deps.logger?.warn ?? (() => {}),
    error: deps.logger?.error ?? (() => {}),
  };
  const runner: PanelRunner =
    deps.runner ?? makePanelRunner({
      pythonBin: deps.pythonBin ?? "python3",
      panelEntryPy: deps.paths.panelEntryPy,
      dataDir: deps.dataDir,
    });
  const probe = deps.pythonProbe ?? makePythonProbe(deps.pythonBin ?? "python3");

  let server: http.Server | null = null;
  let boundPort: number | null = null;
  let pythonAvailable = true;
  let listCache: { html: string; at: number } | null = null;

  async function runListHtml(): Promise<string> {
    const now = Date.now();
    if (listCache && now - listCache.at < LIST_TTL_MS) return listCache.html;
    const r = await runner(["html-stdout"]);
    if (r.kind !== "ok") throw r;
    listCache = { html: r.stdout, at: now };
    return r.stdout;
  }

  async function render(kind: "list" | "snapshot" | "task", taskId?: string): Promise<{ status: number; body: string; type: string }> {
    try {
      if (kind === "list") {
        return { status: 200, body: await runListHtml(), type: "text/html; charset=utf-8" };
      }
      if (kind === "snapshot") {
        const r = await runner(["snapshot-stdout"]);
        if (r.kind !== "ok") throw r;
        return { status: 200, body: r.stdout, type: "application/json; charset=utf-8" };
      }
      const r = await runner(["task-detail", "--task", taskId!]);
      if (r.kind !== "ok") throw r;
      return { status: 200, body: r.stdout, type: "text/html; charset=utf-8" };
    } catch (e: any) {
      if (e && e.kind === "python-missing") {
        return { status: 503, body: degradeHtml(), type: "text/html; charset=utf-8" };
      }
      const detail = e && e.kind === "failed" ? e.stderr : String(e?.message ?? e);
      if (kind === "snapshot") {
        return { status: 503, body: JSON.stringify({ error: detail.slice(0, 300) }), type: "application/json; charset=utf-8" };
      }
      return { status: 503, body: errorHtml(detail), type: "text/html; charset=utf-8" };
    }
  }

  async function handler(req: http.IncomingMessage, res: http.ServerResponse): Promise<void> {
    const url = new URL(req.url ?? "/", `http://${deps.host ?? DEFAULT_PANEL_HOST}`);
    const p = url.pathname;
    const send = (r: { status: number; body: string; type: string }) => {
      res.statusCode = r.status;
      res.setHeader("Content-Type", r.type);
      res.end(r.body);
    };
    if (p === "/board-panel") {
      if (!pythonAvailable) return send({ status: 503, body: degradeHtml(), type: "text/html; charset=utf-8" });
      return send(await render("list"));
    }
    const m = /^\/board-panel\/task\/([^/]+)$/.exec(p);
    if (m) {
      const taskId = decodeURIComponent(m[1]);
      if (!TASK_ID_RE.test(taskId)) {
        res.statusCode = 400;
        res.setHeader("Content-Type", "text/plain; charset=utf-8");
        res.end("非法工单号");
        return;
      }
      return send(await render("task", taskId));
    }
    if (p === "/api/board-panel") {
      if (!pythonAvailable) return send({ status: 503, body: JSON.stringify({ error: "python3 不可用" }), type: "application/json; charset=utf-8" });
      return send(await render("snapshot"));
    }
    res.statusCode = 404;
    res.setHeader("Content-Type", "text/plain; charset=utf-8");
    res.end("Not Found（可用路由：/board-panel、/board-panel/task/:id、/api/board-panel）");
  }

  function tryListen(s: http.Server, host: string, port: number): Promise<boolean> {
    return new Promise((resolve) => {
      const onError = () => {
        s.off("error", onError);
        resolve(false);
      };
      s.once("error", onError);
      s.listen(port, host, () => {
        s.off("error", onError);
        resolve(true);
      });
    });
  }

  return {
    get port() {
      return boundPort;
    },
    async start(): Promise<PanelStartResult> {
      pythonAvailable = await probe().catch(() => false);
      if (!pythonAvailable) {
        logger.error(
          `[qd-dispatch] 页面服务降级：python3 不可用（pythonBin=${deps.pythonBin ?? "python3"}）。页面将返回降级页；派单闸门不受影响。`,
        );
      }
      const host = deps.host ?? DEFAULT_PANEL_HOST;
      // 防御纵深：非法/缺省 port（0/负数/非整数/越界）一律回落缺省端口（config 层已校验，deps 层再拉一道）。
      const base =
        typeof deps.port === "number" && Number.isInteger(deps.port) && deps.port > 0 && deps.port < 65536
          ? deps.port
          : DEFAULT_PANEL_PORT;
      for (let i = 0; i < PORT_ATTEMPTS; i++) {
        const s = http.createServer(handler);
        if (await tryListen(s, host, base + i)) {
          s.unref(); // 不阻塞网关进程退出
          server = s;
          boundPort = base + i;
          if (i === 0) logger.info(`[qd-dispatch] 登记簿页面服务已启动：http://${host}:${boundPort}/board-panel（dataDir=${deps.dataDir}）`);
          else logger.warn(`[qd-dispatch] 端口 ${base}..${base + i - 1} 被占，页面服务回落至 ${boundPort}`);
          return { ok: true, port: boundPort };
        }
        s.close();
        logger.warn(`[qd-dispatch] 页面端口 ${base + i} 被占用，尝试 +1（第 ${i + 1}/${PORT_ATTEMPTS} 次）`);
      }
      const err = `页面服务启动失败：端口 ${base}..${base + PORT_ATTEMPTS - 1} 全部占用（页面不可用，派单闸门不受影响）`;
      logger.error(`[qd-dispatch] ${err}`);
      return { ok: false, error: err };
    },
    async close(): Promise<void> {
      const s = server;
      server = null;
      boundPort = null;
      if (!s) return;
      await new Promise<void>((resolve) => {
        s.close(() => resolve());
        (s as unknown as { closeAllConnections?: () => void }).closeAllConnections?.();
      });
    },
  };
}
