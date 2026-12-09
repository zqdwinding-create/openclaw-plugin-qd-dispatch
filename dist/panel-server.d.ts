import type { PluginPaths } from "./panel-paths.js";
import type { PanelRunner } from "./panel-runner.js";
export declare const DEFAULT_PANEL_PORT = 41207;
export declare const DEFAULT_PANEL_HOST = "127.0.0.1";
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
export type PanelStartResult = {
    ok: boolean;
    port?: number;
    error?: string;
};
export type PanelServerHandle = {
    start(): Promise<PanelStartResult>;
    close(): Promise<void>;
    /** start 成功后的实际监听端口（未启动/失败为 null）。 */
    readonly port: number | null;
};
export declare function createPanelServer(deps: PanelServerDeps): PanelServerHandle;
