/**
 * panel-paths.ts — 插件自包含路径定位。
 *
 * 一切运行期路径以插件根为锚点，禁止引用插件外部的任意仓库路径。
 * pluginRoot 由入口 import.meta.url 推导；测试可显式传入（纯函数，无 IO）。
 */
import path from "node:path";
import { fileURLToPath } from "node:url";
/** 编译产物在 dist/ 下：dist/<file>.js → dist → 插件根。 */
export function resolvePluginRoot(moduleUrl = import.meta.url) {
    const filePath = fileURLToPath(moduleUrl);
    return path.resolve(path.dirname(filePath), "..", "..");
}
export function resolvePluginPaths(pluginRoot) {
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
export function resolveDataDir(paths, configDataDir) {
    const explicit = (configDataDir ?? "").trim();
    return explicit.length > 0 ? explicit : paths.defaultDataDir;
}
