/**
 * panel-paths.ts — 插件自包含路径定位。
 *
 * 一切运行期路径以插件根为锚点，禁止引用插件外部的任意仓库路径。
 * pluginRoot 由入口 import.meta.url 推导；测试可显式传入（纯函数，无 IO）。
 */
import path from "node:path";
import { fileURLToPath } from "node:url";

export type PluginPaths = {
  pluginRoot: string;
  /** engine/ — Python 引擎打包根 */
  engineDir: string;
  /** engine/qdharness — qdharness 包副本（panel.py/status_cli.py 所在） */
  qdharnessDir: string;
  /** engine/panel_entry.py — 自包含启动器（dataDir patch + panel.main） */
  panelEntryPy: string;
  /** engine/qdharness/panel.py — 面板渲染模块 */
  panelPy: string;
  /** engine/qdharness/status_cli.py — 台账查询 CLI（闸门只读校验用） */
  statusCliPy: string;
  /** <root>/data — 新机器缺省数据根（打包为空目录） */
  defaultDataDir: string;
};

/** 编译产物在 dist/ 下：dist/<file>.js → dist → 插件根。 */
export function resolvePluginRoot(moduleUrl: string | URL = import.meta.url): string {
  const filePath = fileURLToPath(moduleUrl);
  return path.resolve(path.dirname(filePath), "..", "..");
}

export function resolvePluginPaths(pluginRoot: string): PluginPaths {
  const engineDir = path.join(pluginRoot, "engine");
  const qdharnessDir = path.join(engineDir, "qdharness");
  return {
    pluginRoot,
    engineDir,
    qdharnessDir,
    panelEntryPy: path.join(engineDir, "panel_entry.py"),
    panelPy: path.join(qdharnessDir, "panel.py"),
    statusCliPy: path.join(qdharnessDir, "status_cli.py"),
    defaultDataDir: path.join(pluginRoot, "data"),
  };
}

/**
 * 数据根解析：config.dataDir 显式覆盖（本机指向真实台账）优先；
 * 空白缺省 = 插件内 data/（新机器空目录 → 页面空面板、闸门 fail-closed）。
 */
export function resolveDataDir(paths: PluginPaths, configDataDir?: string): string {
  const explicit = (configDataDir ?? "").trim();
  return explicit.length > 0 ? explicit : paths.defaultDataDir;
}
