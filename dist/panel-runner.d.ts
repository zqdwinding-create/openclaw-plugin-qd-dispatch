export type PanelRunResult = {
    kind: "ok";
    stdout: string;
} | {
    kind: "python-missing";
} | {
    kind: "failed";
    code: number | string;
    stderr: string;
};
export type PanelRunner = (args: string[]) => Promise<PanelRunResult>;
export type PanelRunnerDeps = {
    pythonBin: string;
    panelEntryPy: string;
    dataDir: string;
    /** 可选 config 根覆盖；缺省由 panel_entry.py 探测数据根兄弟目录 config/。 */
    configDir?: string;
};
/** panel_entry.py 参数组装（纯函数，单测覆盖注入面）。 */
export declare function buildPanelEntryArgs(deps: PanelRunnerDeps, panelArgs: string[]): string[];
export declare function makePanelRunner(deps: PanelRunnerDeps): PanelRunner;
/** 启动时 python 可用性探测（--version，5s 超时）。失败 → 降级态（页面仍响应 503 降级页）。 */
export declare function makePythonProbe(pythonBin: string): () => Promise<boolean>;
