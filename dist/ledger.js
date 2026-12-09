/**
 * ledger.ts — 台账校验（白名单命令：status_cli.py 查询，只读）。
 *
 * 安全口径：
 * - 参数以数组形式交给 execFile，不经过 shell（防注入，测试覆盖）。
 * - 白名单命令集合：status_cli.py（查询）。事件写回 CLI 为后续扩展点，
 *   本骨架不实现任何台账写入。
 */
import { execFile } from "node:child_process";
/** env 透传合并（纯函数）：显式 env 叠加在进程环境之上；无覆盖时返回 undefined（继承默认）。 */
export function mergeEnv(env) {
    if (!env || Object.keys(env).length === 0)
        return undefined;
    const merged = {};
    for (const [k, v] of Object.entries(process.env))
        if (v !== undefined)
            merged[k] = v;
    return { ...merged, ...env };
}
/** 默认真实执行器：execFile + 参数数组（不经 shell）；deps 级 env 叠加透传。 */
const realRun = (env) => (cmd, args) => new Promise((resolve) => {
    execFile(cmd, args, { timeout: 30_000, windowsHide: true, env: mergeEnv(env) }, (err, stdout, stderr) => {
        const code = err && typeof err.code === "number" ? err.code : err ? 1 : 0;
        resolve({ code, stdout: String(stdout ?? ""), stderr: String(stderr ?? "") });
    });
});
/** project 是否走固定流校验：空白串=全流扫描（省略 --project，status_cli 侧自动定位）。 */
function hasExplicitProject(project) {
    return typeof project === "string" && project.trim().length > 0;
}
/**
 * 工单存在性校验。status_cli 查询：退出码 0=在账；非 0/异常=不在账（fail-closed 拒派）。
 *
 * project 语义：非空白=固定流校验（传 --project）；空白=省略 --project，
 * 由 status_cli 扫全部 task-events 分流定位工单——按项目分流的工单不再被写死单流漏检。
 */
export function makeLedgerChecker(deps) {
    const run = deps.run ?? realRun(deps.env);
    return async (ticket, project) => {
        const script = `${deps.ledgerCliDir.replace(/\/+$/, "")}/status_cli.py`;
        const args = [
            script,
            "--task",
            ticket,
            "--status",
            "查询",
            "--actor",
            deps.actor ?? "qd-dispatch-plugin",
        ];
        if (hasExplicitProject(project))
            args.push("--project", project);
        try {
            const r = await run(deps.pythonBin, args);
            return r.code === 0;
        }
        catch {
            return false;
        }
    };
}
