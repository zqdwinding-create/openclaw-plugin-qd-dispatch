/**
 * panel-runner.ts — 面板渲染子进程执行器。
 *
 * 统一通过 engine/panel_entry.py 调 panel.py（dataDir patch 在 Python 侧完成）。
 * 结果语义化三态：ok / python-missing（ENOENT → 降级页）/ failed（退出码+stderr）。
 * 执行器不抛异常：超时/信号终止一律归入 failed，由 HTTP 层渲染 503。
 */
import { execFile } from "node:child_process";

export type PanelRunResult =
  | { kind: "ok"; stdout: string }
  | { kind: "python-missing" }
  | { kind: "failed"; code: number | string; stderr: string };

export type PanelRunner = (args: string[]) => Promise<PanelRunResult>;

export type PanelRunnerDeps = {
  pythonBin: string;
  panelEntryPy: string;
  dataDir: string;
  /** 可选 config 根覆盖；缺省由 panel_entry.py 探测数据根兄弟目录 config/。 */
  configDir?: string;
};

/** panel_entry.py 参数组装（纯函数，单测覆盖注入面）。 */
export function buildPanelEntryArgs(deps: PanelRunnerDeps, panelArgs: string[]): string[] {
  const base = [deps.panelEntryPy, "--data-dir", deps.dataDir];
  if (deps.configDir) base.push("--config-dir", deps.configDir);
  return [...base, "--", ...panelArgs];
}

export function makePanelRunner(deps: PanelRunnerDeps): PanelRunner {
  return (panelArgs: string[]) =>
    new Promise<PanelRunResult>((resolve) => {
      execFile(
        deps.pythonBin,
        buildPanelEntryArgs(deps, panelArgs),
        { timeout: 15_000, maxBuffer: 8 * 1024 * 1024, encoding: "utf8" },
        (err: any, stdout, stderr) => {
          if (!err) {
            resolve({ kind: "ok", stdout: String(stdout ?? "") });
            return;
          }
          const code: number | string | null | undefined = err?.code;
          if (code === "ENOENT") {
            resolve({ kind: "python-missing" });
            return;
          }
          resolve({
            kind: "failed",
            code: typeof code === "number" ? code : String(code ?? "unknown"),
            stderr: String(stderr ?? err?.message ?? ""),
          });
        },
      );
    });
}

/** 启动时 python 可用性探测（--version，5s 超时）。失败 → 降级态（页面仍响应 503 降级页）。 */
export function makePythonProbe(pythonBin: string): () => Promise<boolean> {
  return () =>
    new Promise((resolve) => {
      execFile(pythonBin, ["--version"], { timeout: 5_000 }, (err) => resolve(!err));
    });
}
