export type RunResult = {
    code: number;
    stdout: string;
    stderr: string;
};
export type RunFn = (cmd: string, args: string[]) => Promise<RunResult>;
/** env 透传合并（纯函数）：显式 env 叠加在进程环境之上；无覆盖时返回 undefined（继承默认）。 */
export declare function mergeEnv(env?: Record<string, string>): Record<string, string> | undefined;
export type LedgerCheckerDeps = {
    pythonBin: string;
    ledgerCliDir: string;
    /** 查询模式必带的 --actor 身份（集成实测：缺 --actor argparse 退出码 2，在账单也会被误判不存在）。 */
    actor?: string;
    run?: RunFn;
    /** 子进程 env 叠加（零配置化：HARNESS_EVENTS_DIR 定位数据根，status_cli/events 均认此覆盖）。 */
    env?: Record<string, string>;
};
export type TicketExistsFn = (ticket: string, project: string) => Promise<boolean>;
/**
 * 工单存在性校验。status_cli 查询：退出码 0=在账；非 0/异常=不在账（fail-closed 拒派）。
 *
 * project 语义：非空白=固定流校验（传 --project）；空白=省略 --project，
 * 由 status_cli 扫全部 task-events 分流定位工单——按项目分流的工单不再被写死单流漏检。
 */
export declare function makeLedgerChecker(deps: LedgerCheckerDeps): TicketExistsFn;
