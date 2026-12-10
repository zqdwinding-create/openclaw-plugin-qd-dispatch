# Changelog

所有显著变更记录于此。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [v0.2.0] - 2026-12-09

页面服务 + 零配置自包含版。

### Added

- **内置登记簿页面服务**：插件自起 HTTP 服务（绑定 `127.0.0.1`，缺省端口 `41207`，被占自动 +1 至多 5 次），三路由——`GET /board-panel`（列表页，10s TTL 缓存）、`GET /board-panel/task/:id`（工单详情+事件轨迹）、`GET /api/board-panel`（JSON 快照）。免认证、不出机器。
- **零配置自包含引擎**：`engine/` 随插件打包（面板引擎纯 Python 标准库），台账 CLI 目录缺省指向插件内 `engine/qdharness`，数据根缺省用插件内 `data/`——不依赖任何外部仓库路径，装完即用。
- **python3 降级页**：python3 缺失时页面返回 503 中文降级页（一行安装指引）；渲染失败返回 503 错误页（stderr 转义摘要）。页面不可用不影响派单闸门。
- **开箱样例数据**：`data/task-events/demo-project.jsonl` 全虚构样例流（5 张工单覆盖完成/进行/阻塞/排队/失败五种状态，并内置事件轨迹节点，详情页开箱即可见轨迹）。
- **只读子目录自动建档**：数据根缺省缺失时自动创建 `task-events/` 等子目录，渲染空面板而非异常。

### Changed

- 派单目标缺省行为收紧：未传 `agent` 参数且未配置 `defaultTargetAgent` 时拒绝派发（`E_NO_TARGET`），不再使用内置缺省目标。
- `ledgerProject` 省略时改为**自动全流扫描**定位工单所在流（此前写死单一项目流会漏检按项目分流的工单）；显式配置仍为固定流校验。
- 数据根定位改用宿主提供的 `api.rootDir`（网关 artifact preparation 场景下 `import.meta.url` 指向临时目录不可靠）。

### Fixed（发布前盲审整改）

- **安装命令修正并实机跑通**：README/INSTALL 改为 `openclaw plugins install --force --accept-capabilities .`（仓库根即插件根；此前误写不存在的 `--path` 参数，照做必失败。实测本地目录安装还需 `--force` 确认来源信任、`--accept-capabilities` 同意工具能力，已隔离环境验证安装→`plugins list` enabled 全链路）。
- **engine/ 内部标识中性化**：移除内部 agent 代号与内部文档路径残留，改通用表述。
- **`.gitignore` 补全**：补 `data/dispatch-outbox/`、`data/lessons-learned.jsonl`、`data/risk-register/`、`data/console/`、`config/`、`PROBLEM.md` 六条运行期写盘路径，杜绝真实数据误提交。
- **裁剪 engine/ 不可达模块**：移除 12 个插件运行时不可达的内部 harness 残留模块（约 1456 行，占 20.6%），可达链路零改动。
- **`plugin:validate` 脚本修正**：改跑 `openclaw plugins lint`（原命令走 tool-plugin authoring 元数据通道，对 `definePluginEntry` 形态插件必失败）。
- **依赖可复现**：提交 `package-lock.json`；`openclaw` peer 依赖补版本上限（`>=2026.5.17 <2027.0.0`）。
- **元数据统一**：manifest 与入口 name/description 统一为 `Ticket Dispatch`。
- **测试夹具**：key 形测试串改为明显无效占位（`sk-test-…`），避免 GitHub push protection 误判。
- **详情页截图更新**：与样例数据实际渲染一致（含轨迹时间轴）。

## [v0.1.0] - 2026-12-05

登记制派单闸门骨架版。

### Added

- **`qd_dispatch` 工具**：登记制派单闸门——`ticket / task / acceptance` 三参必填；工单号格式门（`ING-` 正式单 / `TEST-` 测试单）；工单存在性校验 fail-closed（不在台账即拒绝派发 `E_TICKET_NOT_FOUND`）。
- **台账只读校验**：白名单命令 `status_cli.py` 查询（`execFile` 数组传参不经 shell，防注入）；缺 `--actor` 的历史坑位已内置兜底。
- **会话键归一化**：派发子会话键全小写 + 非法字符剔除（宿主不归一化传入键大小写，壳内先行处理）。
- **任务书脱敏**：投递子智能体前在壳侧掩码长 token 形字符串（≥32 位字母数字连字符下划线），`redactPatterns` 可追加规则；回传仅带 200 字子回复预览。
- **事件记录簿**：append-only 事件流（13 事件类型），状态=事件历史推导；原子追加 + seq 递增 + 幂等窗口 + 非法流转守卫。

## v0.2.1 (2026-12-10)

- 📚 新增「安装后所需定时任务（运营依赖）」文档：送达巡检 / 漏登对账兜底 / reconcile 例检调度三任务的可复制安装命令与环境定制说明
- 🔧 reconcile 例检升级（随引擎同步）：
  - A-stale 长跑单白名单（config/reconcile_whitelist.json）：核实过的真活跃长跑单不再每日重复告警
  - 新增 C 类发现 `C-registered-unclaimed`：registered 超 24h 无人认领自动进告警——补「进簿后无主」巡检盲区
  - 白名单对 A/C 两类同样生效，降级安全（配置缺失行为同旧版）
- 🏷️ 闸门健康自检：`engine/qdharness/status_cli.py` 支持 `HARNESS_EVENTS_DIR` 环境变量定位数据根
