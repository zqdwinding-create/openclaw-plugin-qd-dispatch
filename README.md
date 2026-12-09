# qd-dispatch · 登记制派单闸门 + 任务登记簿

**给个人 AI 助手装上任务台账**：子智能体派活必须先领工单号（防绕行），附带本地网页查看全部工单状态与轨迹。

qd-dispatch 是一个 [OpenClaw](https://github.com/openclaw/openclaw) 插件，提供两件事：

1. **派单闸门工具 `qd_dispatch`**——任何子任务派发前先校验工单号是否已在台账登记、任务书/验收标准是否齐备，缺一拒派（fail-closed）。没有工单号的活，派不出去。
2. **本地登记簿页面**——内置 HTTP 服务（`127.0.0.1` 绑定、免认证、不出机器），浏览器打开即看全部工单的状态、优先级、失败原因与完整事件轨迹。

## 这是什么

个人 AI 助手系统里最常见的失控是：你让主助手干活，它自作主张又拉起一串子智能体，活干了多少、谁在干、干成什么样——全黑箱。qd-dispatch 把这件事变成**登记制**：

- 先登记：每件任务先在台账领一个工单号（`ING-` 正式单 / `TEST-` 测试单），事件只追加不涂改（append-only），状态由事件历史推导；
- 再派活：主助手调 `qd_dispatch`，闸门校验三要素（工单号、任务书、验收标准）+ 工单在账，才允许派发给目标子智能体；
- 全程可看：`http://127.0.0.1:41207/board-panel` 实时渲染台账——跨项目一屏、单卡详情、事件轨迹、失败原因链路。

## 核心特性

- **登记制派单闸门**：`ticket / task / acceptance` 三参必填，工单不在台账直接拒绝（`E_TICKET_NOT_FOUND`），任务书文本脱敏后才投递给子智能体（默认掩码 32 位以上的长 token 形字符串，可用 `redactPatterns` 追加规则）。
- **本地免认证登记簿页面**：三个路由——`/board-panel`（列表页，10s 缓存）、`/board-panel/task/:id`（单卡详情+事件轨迹）、`/api/board-panel`（JSON 快照）。绑定 `127.0.0.1`，不暴露局域网。
- **零配置自包含**：Python 面板引擎随插件打包（`engine/`，纯标准库），数据根缺省用插件内 `data/`（空目录=空面板+闸门 fail-closed），装完即用，不依赖任何外部仓库。
- **降级健壮**：python3 缺失→页面 503 中文降级页（一行安装指引），派单闸门不受影响；端口被占自动 +1 重试至多 5 次；页面起不来也绝不拖死派单闸门。
- **全流扫描**：不指定台账项目时自动扫全部事件流定位工单，按项目分流的工单不会漏检。

## 快速开始

```bash
# 1. 克隆
git clone https://github.com/zqdwinding-create/openclaw-plugin-qd-dispatch.git
cd openclaw-plugin-qd-dispatch

# 2. 安装（仓库根即插件根，本地目录安装）
openclaw plugins install --force --accept-capabilities .

# 3. 打开登记簿
# 浏览器访问 http://127.0.0.1:41207/board-panel
```

> 两个参数的作用：`--force` 确认信任本地来源（非 ClawHub 渠道必带，否则直接取消）；`--accept-capabilities` 同意插件声明的能力（`qd_dispatch` 工具契约）。交互终端下也可直接运行 `openclaw plugins install .` 按提示逐项确认。

依赖：Node.js ≥ 20、python3（页面渲染用，纯标准库无第三方依赖）。

> 安装细节、从零验证、故障排除见 [INSTALL.md](INSTALL.md)。

## 登记簿页面

![登记簿列表页](docs/screenshots/board-list.png)

*列表页：跨项目卡片流，搜索直达，状态 chips 带计数*

![工单详情](docs/screenshots/board-task.png)

*详情页：当前负责人、事件轨迹（create→dispatch→claim→deliver→verdict）、失败原因链路*

## 派单工具用法

装好后，你的主助手会获得 `qd_dispatch` 工具：

```
qd_dispatch(
  ticket:      "ING-20260101-demo001",   # 必填，工单号（须已登记）
  task:        "任务书全文…",             # 必填，派给子智能体的任务说明
  acceptance:  "验收标准，可多条…",        # 必填
  agent:       "target-agent-id"          # 可选，缺省用配置 defaultTargetAgent
)
```

闸门行为：

| 情形 | 结果 |
|------|------|
| 工单未登记 / 台账不可用 | 拒绝派发 `E_TICKET_NOT_FOUND`（fail-closed） |
| 缺 ticket / task / acceptance | 拒绝派发（参数门） |
| 未指定 agent 且未配置 defaultTargetAgent | 拒绝派发 `E_NO_TARGET` |
| 全部通过 | 派发子任务 → 等待回传 → 返回执行元数据（sessionKey/runId/子回复预览） |

## 配置（可选）

插件配置（OpenClaw 的 `plugins.entries.qd-dispatch.config`）：

| 键 | 缺省 | 说明 |
|----|------|------|
| `defaultTargetAgent` | — | 派单目标 agent id；不配置时调用必须显式传 `agent` |
| `ledgerProject` | 自动全流扫描 | 固定台账项目流名 |
| `dataDir` | 插件内 `data/` | 数据根覆盖（指向已有台账目录即可复用旧数据） |
| `panelPort` | `41207` | 页面起始端口，被占自动 +1（至多 5 次） |
| `actor` | `qd-dispatch-plugin` | 台账查询身份 |
| `dispatchTimeoutMs` | `180000` | 派发等待超时 |
| `redactPatterns` | — | 附加脱敏正则（默认已掩码长 token 形字符串） |

## 数据放哪

一切数据都在数据根（缺省 `插件目录/data/`）：

```
data/
├── task-events/     # 事件记录簿（真相源）：<project>.jsonl，append-only
├── team-tasks/      # 重放产出的 L2 台账
├── console-logs/    # 派单决策日志
├── checkpoints/     # 断点锚点
└── ingress/         # 入口消息登记
```

仓库自带一份全虚构的样例流 `data/task-events/demo-project.jsonl`（5 张 ING-DEMO 工单，覆盖完成/进行/阻塞/排队/失败五种状态，并内置事件轨迹节点），装完打开页面就能看到列表卡片与详情页轨迹。运行期生成的真实数据已被 `.gitignore` 全部排除，不会误提交。

## 架构简述

```
主助手 ──qd_dispatch──▶ 闸门（TS：参数门 → 台账校验 → 脱敏 → 派发）
                          │                    │
                          │          status_cli.py（只读查询，白名单命令）
                          ▼
              data/task-events/<project>.jsonl（append-only 事件流）
                          │
              panel_entry.py（自包含启动器：数据根 patch）
                          ▼
              panel.py（纯标准库渲染）──▶ 127.0.0.1:41207/board-panel
```

- **TS 壳**（`src/`）：SDK 接线、参数校验、会话键归一化、文本脱敏、HTTP 服务生命周期；台账校验是白名单只读命令（`execFile` 数组传参，不经 shell）。
- **Python 引擎**（`engine/`）：事件记录簿、重放、视图、面板渲染，纯标准库零第三方依赖；`panel_entry.py` 负责把数据根 patch 进模块常量后启动渲染。
- 状态 = 事件历史推导（不存独立状态字段）；写入协议：原子追加 + seq 递增 + 幂等窗口。

## FAQ

**Q：装完页面是空的？**
正常——缺省数据根是空目录，台账为空即空面板（闸门也 fail-closed：没有登记工单就派不出活）。仓库自带的样例流 `demo-project.jsonl` 会在开箱时展示。要接已有数据，配置 `dataDir` 指向即可。

**Q：页面 503 提示 python3 不可用？**
页面渲染依赖 python3（纯标准库）。`brew install python3`（macOS）或 `sudo apt install python3`（Debian/Ubuntu）后重载插件即可。派单闸门不受页面降级影响。

**Q：工单号格式有限制吗？**
台账只接受 `ING-`（正式单）与 `TEST-`（测试单）前缀的工单号。样例数据用的 `ING-DEMO-` 前缀同样满足格式。

**Q：派单闸门会不会把敏感内容带给子智能体？**
任务书在壳侧先脱敏再投递：默认掩码 32 位以上的长 token 形字符串（API key/签名串一类），中文任务书不受影响；`redactPatterns` 可追加规则。子回复回传时只带 200 字预览。

**Q：端口 41207 被占了？**
自动尝试 +1，至多 5 次；日志会记录实际端口。也可显式配置 `panelPort`。

**Q：多机/远程能看页面吗？**
页面绑定 `127.0.0.1`，刻意不做远程暴露（免认证前提）。远程机器请在该机安装本插件查看该机台账。

## License

[MIT](LICENSE)
