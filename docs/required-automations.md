# 安装后所需定时任务（运营依赖）— 详细说明

> 面向独立安装者。qd-dispatch 插件本体零配置自包含（装完即有派单闸门 + 登记簿页面），但**运营闭环依赖三个定时任务**，插件不会自动创建，必须装完后手动配置。本机（作者部署）实况仅作参照，路径/渠道/agent 归属均因安装而异，见文末「环境定制项」。

## 总览

| # | 任务 | 建议调度 | 运行形态 | 依赖 |
|---|------|----------|----------|------|
| ① | 自动派单送达巡检 | `*/30 8-22 * * *`（工作时间每 30 分钟） | agent 轮（isolated 会话） | 数据根目录（dispatch-outbox / task-events） |
| ② | 漏登对账兜底 | `0 21 * * *`（每日 21:00） | agent 轮（**主会话**） | 聊天转录目录 + sessions_list 权限 + 登记命令 |
| ③ | reconcile 例检 | 每日一次（如 `0 8 * * *`） | agent 轮或 shell 命令 | qd-harness 工具仓（reconcile.py + 白名单） |

> ①②③均消费/生产 `<dataDir>`（即插件 `dataDir` 配置或工具仓 `data/`，含 `task-events/*.jsonl` append-only 事件流）。三者都是**只追加、零删除**纪律的消费者，不得改写历史事件。

---

## ① 自动派单送达巡检

**用途**：登记制派单走 outbox 缓冲——`qd_dispatch` 闸门通过后任务书落 `<dataDir>/dispatch-outbox/`，由本任务异步送达目标子智能体。巡检逻辑：

- 对照 `<dataDir>/task-events/ingress.jsonl`，凡已有 `claim` / `deliver` / `failure` 事件的跳过（防重复送达）；
- 未送达的按任务书 `payload.owner` 用 `sessions_spawn(agentId=owner, mode=run, task=任务书全文+认领回写指引)` 送达，**每轮最多 2 单**（并发上限）；
- 审计类 auditor 高险职能与低置信单**不自动送**，转人工通报；
- 送达失败写 `failure` 事件转人工；
- 无待送任务则不做任何操作，最终回复仅限单独一行 `HEARTBEAT_OK`（静默纪律）。

**建议调度**：`*/30 8-22 * * *`（每 30 分钟，8 点–22 点），加 `--exact` 关闭抖动。

**示例命令**（可直接复制，替换尖括号项）：

```bash
openclaw cron add \
  --cron "*/30 8-22 * * *" --tz Asia/Shanghai --exact \
  --session isolated \
  --agent <巡检agent，本机=main> \
  --timeout-seconds 300 \
  "自动派单送达巡检" \
  "【自动派单送达巡检】检查 <dataDir绝对路径>/dispatch-outbox/ 下待送达的任务书：对照 <dataDir绝对路径>/task-events/ingress.jsonl，凡已有 claim/deliver/failure 事件的跳过（防重复送达）；对未送达的按 payload.owner 用 sessions_spawn(agentId=owner, mode=run, task=任务书全文加认领回写指引) 送达，每次最多送 2 单（并发上限 2）；审计类 auditor 高险职能与低置信单不自动送，记录并转人工通报（用 message 工具发到你自己的通报渠道）；送达失败写 failure 事件转人工。无待送任务则不做任何操作、回复仅限单独一行 HEARTBEAT_OK。结果追踪：完成的送达在当日日流水记一行；卡点写 PROBLEM.md；新行动项写 TODO.md。"
```

> 本机实况参照：cron `e6196723`，`*/30 8-22 * * *`（exact），agent=main，isolated 会话，delivery=none（静默），toolsAllow=`*`（任务书送达需要 sessions_spawn + 文件读写 + message 通报，建议全工具放行）。

---

## ② 漏登对账兜底

**用途**：任务登记是**软挂载**——靠各会话自觉执行登记命令，没有强制钩子（漏登曾连续三天发生才拍板建此兜底）。本任务是兜底闸门，每天一次把漏掉的任务找回来：

1. 读当天全通道转录：`<conversations根>/raw/YYYY-MM/YYYY-MM-DD_*.jsonl`（按月分目录、按天分文件；跳过主助手自身会话与 heartbeat/dashboard 文件），提取 `role=user` 的消息原文；
2. 过滤疑似派工：动作指令、「帮忙检查/盘点/排查/跑一下/修一下」类动手请求、明确新目标；排除寒暄、知识问答、对已有工单的进度追问、定时任务自己生成的内容；
3. 读台账：`<dataDir>/task-events/*.jsonl`，找出当天 `create` 与 `--parent` 归入事件，与步骤 2 清单逐一比对；
4. 主线派单核查：`sessions_list(kind=subagent)` 里当天由主助手创建的子会话，查任务书是否含工单号且该工单在台账存在——派了活但无工单号或工单不存在 = 漏登；
5. 漏登逐条补登：`ingest_cli.py --channel <渠道> --sender <发送者> --text "<用户原话>" --project <归属流>`（同一目标多轮推进用 `--parent` 归入，判定模糊宁归入不新建）；登记失败如实记录，禁止静默。

**建议调度**：`0 21 * * *`（每日 21:00，赶在当日结束前对账）。

**示例命令**（可直接复制，替换尖括号项）：

```bash
openclaw cron add \
  --cron "0 21 * * *" --tz Asia/Shanghai \
  --session "session:agent:<主助手agent>:main" \
  --agent <主助手agent，本机=main> \
  --announce --channel <接收渠道，本机=telegram> --to <接收chatId> \
  --timeout-seconds 900 \
  "漏登对账兜底" \
  "【漏登对账兜底 · 每日 21:00】1) 读今天全通道转录 <conversations根>/raw/YYYY-MM/YYYY-MM-DD_*.jsonl（跳过主助手自身会话与 heartbeat、dashboard 文件），提取 role=user 消息原文。2) 过滤疑似派工：动作指令、动手请求、明确新目标；排除寒暄、知识问答、进度追问、定时任务自己生成的内容。3) 读台账 <dataDir绝对路径>/task-events/ 下所有 .jsonl，找出今天 create 与 --parent 归入事件，逐一比对。4) 用 sessions_list（kind=subagent）查当天由主助手创建的子会话，任务书含工单号且工单在台账存在，否则算漏登。5) 漏登逐条补登：<工具仓路径>/engineering/qdharness/ingest_cli.py --channel <真实渠道名> --sender <发送者标识> --text 「<用户原话或派单目标>」 --project <归属流>；补登失败如实记录禁止静默。红线：转录只读；台账只追加不改历史；零删除；不外部发消息。有漏登列「漏登 N 条已补登记」+每条一行；零漏登最终回复只写 NO_REPLY。"
```

**⚠️ 关键前提**：本任务**必须在主会话运行**（`--session "session:agent:<主助手>:main"`），因为要读聊天转录文件并调 `sessions_list` 核查派单；补登命令 `ingest_cli.py` 属 qd-harness 工具仓（不在插件包内），独立安装者需另行部署该仓，或替换为你自己的登记命令。

> 本机实况参照：cron `64a20d2e`，`0 21 * * * @ Asia/Shanghai`，session `session:agent:main:main`，agent=main，announce → telegram。

---

## ③ reconcile 例检

**用途**：台账健康三层例检——发现异常（如 stale 长跑单、registered 超期无人认领）**追加写** `<工具仓>/PROBLEM.md`（只追加不覆盖），无发现不写；支持 `--dry-run` 空跑（只报不写）。白名单机制：核实过的真活跃长跑单记入 `config/reconcile_whitelist.json`（schema：`{"whitelist": [{"task_id": str, "verified_date": str, "reason": str}]}`）豁免噪音，白名单命中仅豁免对应类别，其余照报（不扩免检面）。

**建议调度**：每日一次（如 `0 8 * * *`），**先 `--dry-run` 验证一轮再实跑**。

**示例命令**（可直接复制，替换尖括号项）：

```bash
# 第一步：空跑验证（不写 PROBLEM.md）
cd <工具仓路径> && python3.14 engineering/qdharness/reconcile.py --dry-run

# 第二步：实跑调度（有发现追加 PROBLEM.md）
openclaw cron add \
  --cron "0 8 * * *" --tz Asia/Shanghai \
  --session isolated \
  --agent <巡检agent，本机=main> \
  --command 'cd <工具仓路径> && python3.14 engineering/qdharness/reconcile.py' \
  --timeout-seconds 120 \
  "reconcile 例检"
```

**⚠️ 本机例外说明**：本机（作者部署）原「影子日巡」已**并入宿主 observation 日巡**，不再单独建 cron——但**独立安装者没有宿主日巡可搭车，必须按上例自建调度**，否则例检形同虚设。

> 本机实况参照：`reconcile.py` 位于 qd-harness 工具仓 `engineering/qdharness/`，白名单在仓根 `config/reconcile_whitelist.json`，PROBLEM.md 在仓根。

---

## 环境定制项（逐一核对，因安装而异）

| 定制项 | 影响范围 | 说明 | 本机参照 |
|--------|----------|------|----------|
| **target 通道** | ① 人工通报渠道；② 投递渠道 | ① 无待送时静默（delivery=none），异常通报走 message 工具；② 最终回复经 `--announce --channel --to` 投递 | ② telegram chatId `8680132071`；① 异常通报走飞书群 |
| **agent 归属** | ①②③ 的 `--agent` | 谁执行巡检/对账/例检；须有对应文件与工具权限 | 全部 `main` |
| **session 目标** | ①③ isolated；② 主会话 | ② 必须主会话（`session:agent:<主助手>:main`），读转录 + sessions_list 需要主会话上下文 | `session:agent:main:main` |
| **transcript 访问权限** | ② | 需可读 `<conversations根>/raw/YYYY-MM/*.jsonl`；目录结构（按月分目录/按天分文件/文件名含渠道会话键）因部署而异 | `/Users/dboy/.openclaw/workspace/conversations/raw/` |
| **python3.14 要求** | ②③ | 登记与例检脚本按 python3.14 运行（纯标准库，无第三方依赖）；页面引擎（插件内置）一般 python3 即可 | python3.14 |
| **dataDir / 路径** | ①②③ 全部 | 示例中所有 `<dataDir绝对路径>`、`<conversations根>`、`<工具仓路径>` 按实际部署替换 | `<dataDir>`=`qd-harness/data`；工具仓=`qd-harness` |
| **登记命令** | ② | `ingest_cli.py` 属 qd-harness 工具仓，插件包内**不含**；替换为自有登记命令时保持 `--channel/--sender/--text/--project` 语义即可 | qd-harness/engineering/qdharness/ingest_cli.py |
| **并发/静默纪律** | ①② | ① 每轮最多 2 单、无待送回 `HEARTBEAT_OK`；② 零漏登回 `NO_REPLY`（不投递）——投递配置必须尊重这两条静默约定 | 与本文示例一致 |

## 例外与边界

- **③ reconcile**：本机已并入宿主 observation 日巡（见上），独立安装者需自建——这是三个任务中唯一「本机与其他安装者形态不同」的项。
- **插件升级不迁移 cron**：插件只提供闸门与页面；以上三个任务建在本机 OpenClaw 的 cron 系统里，换机/重装需按本文重建。
- **静默回复约定**：`HEARTBEAT_OK` / `NO_REPLY` 是巡检与对账的「无事发生」信号，投递配置（announce）会据此不产生外部通知；不要改成常规汇报文案，否则每天都会打扰。
- **红线（三个任务通用）**：转录只读；台账 append-only 零删除零改写；不静默吞失败（补登/送达失败如实记录转人工）。

### 附：reconcile 例检白名单（可选配置）

例检的 A 类（开工停滞）与 C 类（进簿无主）发现支持白名单豁免——核实过的真活跃长跑单不再每日重复告警。白名单文件默认不入库（环境定制）：在插件根目录创建 `config/reconcile_whitelist.json`：

```json
{
  "whitelist": [
    {"task_id": "ING-XXXX", "verified_date": "YYYY-MM-DD", "reason": "真活跃长跑单，核实人/日期"}
  ]
}
```

文件缺失或损坏时优雅降级（行为同旧版，不炸不新增发现）。禁未经核实乱加——每条必须有核实日期与理由。
