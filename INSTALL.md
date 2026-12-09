# INSTALL — 从零到页面可开

目标：新机器上从克隆到打开登记簿页面、并验证派单闸门可用，全程 ≤5 分钟。

## 前置依赖

| 依赖 | 用途 | 检查 |
|------|------|------|
| Node.js ≥ 20 | 插件运行时 | `node --version` |
| python3 | 登记簿页面渲染（纯标准库，无第三方依赖） | `python3 --version` |
| OpenClaw | 插件宿主 | `openclaw --version` |

python3 缺失时页面会显示 503 降级页（含安装指引），派单闸门不受影响——可以先装插件再补 python3。

```bash
# macOS（任选其一）
brew install python3
xcode-select --install

# Debian/Ubuntu
sudo apt install python3
```

## 安装三步

```bash
# 1. 克隆
git clone https://github.com/zqdwinding-create/openclaw-plugin-qd-dispatch.git
cd openclaw-plugin-qd-dispatch

# 2. 安装（仓库根即插件根，本地目录安装）
openclaw plugins install --force --accept-capabilities .

# 3. 验证
openclaw plugins list            # 应看到 qd-dispatch（enabled）
```

> `--force` 确认信任本地来源（非 ClawHub 渠道必带）；`--accept-capabilities` 同意插件声明的能力（`qd_dispatch` 工具契约）。交互终端下也可直接运行 `openclaw plugins install .` 按提示逐项确认。

安装完成后插件即随网关启动（`onStartup`）。**重载/重启网关后生效**：

```bash
openclaw plugins reload qd-dispatch
```

## 验证页面

浏览器打开：

```
http://127.0.0.1:41207/board-panel
```

能看到：

- **列表页**：跨项目卡片流 + 搜索框 + 状态 chips（带计数）。开箱自带一份全虚构样例流 `ING-DEMO-0001~0005`（完成/进行/阻塞/排队/失败五种状态）。
- **详情页**：点任一工单卡 → `http://127.0.0.1:41207/board-panel/task/ING-DEMO-0001`，事件轨迹逐条可见（样例单 ING-DEMO-0001 含完整 create→dispatch→claim→deliver→verdict 链路）。
- **JSON 快照**：`http://127.0.0.1:41207/api/board-panel`，供脚本消费。

curl 快验：

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:41207/board-panel              # 200
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:41207/board-panel/task/ING-DEMO-0001  # 200
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:41207/api/board-panel         # 200
```

端口被占时自动 +1（至多 5 次）；实际端口看网关日志，或 `lsof -iTCP -sTCP:LISTEN | grep 4120`。

## 验证派单闸门

闸门是 OpenClaw 工具 `qd_dispatch`，装好即注册。直接验证 fail-closed 行为：

```bash
openclaw tools list | grep qd_dispatch    # 工具已注册
```

让主助手尝试派发一个未登记工单（或调用时传不存在的工单号），应得到拒绝：

```
拒绝派发：E_TICKET_NOT_FOUND（… 不在台账全部分流）
```

登记一个测试工单后再派发，即可走通完整链路（派发→等待→回传执行元数据）。

## 数据与配置

- 数据根缺省在插件内 `data/`（开箱空台账；样例流随仓库提供）。
- 要接已有台账数据：插件配置 `dataDir` 指向数据根（`task-events/` 等的父目录）。
- 要指定派单目标：配置 `defaultTargetAgent`（不配置时调用必须显式传 `agent` 参数，否则 `E_NO_TARGET`）。
- 页面端口：配置 `panelPort`（缺省 41207）。

配置示例（OpenClaw 配置文件）：

```json
{
  "plugins": {
    "entries": {
      "qd-dispatch": {
        "config": {
          "defaultTargetAgent": "my-worker",
          "panelPort": 41207
        }
      }
    }
  }
}
```

## 故障排除

| 现象 | 处置 |
|------|------|
| 页面 503「python3 不可用」 | 装 python3 后 `openclaw plugins reload qd-dispatch` |
| 页面 503 渲染失败 | 页面会显示 stderr 摘要；多为数据文件损坏行（引擎自动跳过坏行并告警） |
| 端口被占 | 自动 +1 重试至多 5 次；全占则页面不可用（闸门不受影响），换 `panelPort` |
| 工具未注册 | `openclaw plugins list` 确认装载；看网关日志中 `[qd-dispatch]` 前缀错误 |
| 派发总是 `E_TICKET_NOT_FOUND` | 工单号前缀须为 `ING-`/`TEST-` 且已登记进 `data/task-events/<project>.jsonl`；确认 `dataDir` 指向正确 |
| 配置了 `ledgerProject` 却查不到单 | 该值是固定流校验；删掉该配置改用自动全流扫描 |

## 卸载

```bash
openclaw plugins uninstall qd-dispatch
```

数据保留在插件目录 `data/`（卸载后随目录留存，手动删除前请先备份）。
