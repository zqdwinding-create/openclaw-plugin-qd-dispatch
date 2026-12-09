/**
 * index.ts — qd-dispatch 插件入口（薄壳：SDK 接线，逻辑在 core/ledger/tool/panel-server）。
 * 内置登记簿页面服务（零配置自包含）；生产装载须走正式配置变更流程。
 */
import { fileURLToPath } from "node:url";
import path from "node:path";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";
import { createQdDispatchTool } from "./tool.js";
import { resolvePluginPaths, resolveDataDir } from "./panel-paths.js";
import { createPanelServer, DEFAULT_PANEL_PORT } from "./panel-server.js";
/** 兜底：编译产物 dist/index.js → 上两级 = 插件根。生产装载用 api.rootDir（网关 artifact preparation 会把 dist 搬进 captures 临时目录，import.meta.url 在该场景指向 captures，不可靠——干净环境实证）。 */
const FALLBACK_PLUGIN_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
export default definePluginEntry({
    id: "qd-dispatch",
    name: "Ticket Dispatch",
    description: "登记制派单工具 qd_dispatch（台账校验+子任务派发；内置登记簿页面服务与零配置自包含引擎）",
    register(api) {
        const config = (api.pluginConfig ?? {});
        // 真实插件根：api.rootDir（宿主提供，指向 load.paths 源目录）；缺省回退 import.meta.url 推导。
        const pluginRoot = typeof api.rootDir === "string" && api.rootDir.trim() ? api.rootDir : FALLBACK_PLUGIN_ROOT;
        // 派单闸门工具：注册面与校验逻辑保持既有语义（含 tool-discovery 语义不动）。
        api.registerTool(createQdDispatchTool({
            config,
            runtime: api.runtime,
            pluginRoot,
        }));
        // 登记簿页面服务：仅 full 装载起网络面（discovery/setup-only/cli-metadata 不起端口）。
        if (api.registrationMode !== "full")
            return;
        const paths = resolvePluginPaths(pluginRoot);
        const dataDir = resolveDataDir(paths, config.dataDir);
        const rawPort = config.panelPort;
        const port = typeof rawPort === "number" && Number.isInteger(rawPort) && rawPort > 0 && rawPort < 65536
            ? rawPort
            : DEFAULT_PANEL_PORT;
        const panelServer = createPanelServer({
            paths,
            dataDir,
            port,
            logger: api.logger,
        });
        // 服务生命周期受网关管理：reloadAndResume 重载时 stop→start（旧端口释放后重占）。
        // start 失败（端口全占）不抛错：页面不可用不拖死同插件派单闸门（降级健壮性）。
        api.registerService({
            id: "board-panel-http",
            async start() {
                try {
                    const r = await panelServer.start();
                    if (!r.ok) {
                        // 已由 panelServer 记 error 日志；闸门工具不受影响。
                        return;
                    }
                }
                catch (err) {
                    try {
                        api.logger?.error?.(`[qd-dispatch] 页面服务启动异常（闸门不受影响）：${err?.message ?? err}`);
                    }
                    catch {
                        /* 日志面失败不拖死插件 */
                    }
                }
            },
            async stop() {
                try {
                    await panelServer.close();
                }
                catch {
                    /* close 失败不阻塞 reload */
                }
            },
        });
    },
});
