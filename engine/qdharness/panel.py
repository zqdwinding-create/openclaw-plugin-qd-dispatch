#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""panel.py — 任务面板模块（四版块真实实时数据；接口形态与 board-watermark 对齐便于替换）。

导出（与旧模块导出名一一对应，便于宿主 server.js 平替）：
- load_snapshot()            ← 旧 loadSnapshot：实时数据快照 dict（events 真相源直读，非每日快照文件）
- render_html()              ← 旧 renderHtml：四版块整页 HTML
- render_embedded_section()  ← 旧 renderEmbeddedSection：主面板内嵌片段（无文档壳）
- （路由由宿主侧薄适配层挂载：本模块另提供 CLI render/serve 供独立运行）

四版块：任务登记簿/路由决策日志/关卡触发历史/Worker 评分卡。
数据源：data/task-events/*.jsonl + data/console-logs/*.jsonl + 评分 JSON
（WORKER_SCORES_PATH 环境变量，缺省 data/feedback/worker_scores.json）。
"""
import html
import json
import os
import re
import sys
from datetime import datetime

import events
import views

try:
    from path_constants import DATA_DIR, CONSOLE_LOG_DIR, AGENT_REGISTRY
except ImportError:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data")
    CONSOLE_LOG_DIR = os.path.join(DATA_DIR, "console-logs")
    AGENT_REGISTRY = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "config", "agent-registry.json")

WORKER_SCORES_PATH = os.environ.get("WORKER_SCORES_PATH",
                                    os.path.join(DATA_DIR, "feedback", "worker_scores.json"))

# 面板 CSS（模块级常量，独立维护）
_CSS = """body{margin:0;background:#f5f6f8;color:#1a1d21;font:14px/1.6 -apple-system,"PingFang SC",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:24px 20px}
h1{font-size:20px;margin:0 0 4px;color:#111827}
h2{font-size:16px;margin:0 0 12px;color:#1f2937}
h3{font-size:14px;margin:16px 0 8px;color:#374151}
section{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:16px 18px;margin-bottom:16px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;padding:8px 10px;background:#f9fafb;color:#6b7280;font-size:12px;border-bottom:1px solid #e5e7eb}
td{padding:8px 10px;border-bottom:1px solid #f3f4f6}
b{color:#111827}
a{color:#1d4ed8;text-decoration:none}
a:hover{text-decoration:underline}
footer{color:#9ca3af;font-size:12px;padding:6px 2px 20px}
.c-sub{color:#6b7280;font-size:13px;font-weight:400}
.c-note{color:#6b7280;font-size:13px;font-weight:400}
.banner{background:#fffbeb;border:1px solid #fde68a;color:#92400e;border-radius:8px;padding:6px 14px;font-size:12px;display:inline-block;margin-bottom:12px}
.empty{color:#9ca3af;font-style:italic}
.src{color:#9ca3af;font-size:11px}
code{background:#f3f4f6;color:#b91c1c;border-radius:4px;padding:1px 6px;font-size:11px}
.pass{color:#15803d}
.reject{color:#b91c1c}
.c-badge{display:inline-block;padding:1px 9px;border-radius:4px;font-size:12px;font-weight:600;white-space:nowrap}
.c-b-done{background:#dcfce7;color:#15803d}
.c-b-doing{background:#dbeafe;color:#1d4ed8}
.c-b-warn{background:#fee2e2;color:#b91c1c}
.c-b-muted{background:#f3f4f6;color:#4b5563;font-weight:400}
.c-tag{display:inline-block;min-width:64px;text-align:center;padding:2px 8px;border-radius:4px;font-size:12px;font-weight:600;white-space:nowrap}
.c-tag-user{background:#fef3c7;color:#a16207;border:1px solid #f59e0b}
.c-tag-disp{background:#e0e7ff;color:#4338ca}
.c-tag-exec{background:#dcfce7;color:#15803d}
.c-tag-audit{background:#fae8ff;color:#86198f}
.c-tag-sys{background:#f3f4f6;color:#6b7280}
.c-layout{display:flex;gap:16px;align-items:flex-start}
.c-left{width:46%;min-width:0}
.c-right{flex:1;min-width:0;background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:16px 18px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.c-panel-h{font-size:14px;font-weight:700;color:#374151;margin-bottom:8px}
.c-hint{font-weight:400;font-size:12px;color:#6b7280;margin-left:8px}
.c-list{background:#fff;border-radius:8px;overflow:hidden}
.c-list th,.c-list td{padding:7px 9px}
tr.c-group th{background:#eef2ff;color:#4338ca;font-weight:700;font-size:13px}
tr.c-row{cursor:pointer}
tr.c-row:hover{background:#f8fafc}
tr.c-row.c-sel{background:#eef2ff}
tr.c-inline td{background:#f8fafc;padding:12px 14px 14px 34px}
.c-inline-h{font-size:13px;font-weight:700;color:#4338ca;margin-bottom:6px}
.b-title{max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.c-detail-head{display:flex;align-items:center;gap:10px;border-bottom:2px solid #e5e7eb;padding-bottom:10px;margin-bottom:12px}
.c-d-title{font-size:16px;color:#111827}
.c-open{margin-left:auto;font-size:12px}
.c-kv{display:grid;grid-template-columns:92px 1fr;gap:6px 12px;font-size:13px;margin-bottom:6px}
.c-kv .k{color:#6b7280}
.c-tl-h{font-size:14px;margin:14px 0 6px;color:#374151}
.c-tl{list-style:none;margin:0;padding:0}
.c-tl li{display:flex;gap:10px;padding:8px 0;border-bottom:1px dashed #e5e7eb;font-size:13px}
.c-tl .t{color:#6b7280;min-width:88px;font-size:12px}
.c-tl .d{flex:1}
.c-tl .who{color:#9ca3af;font-size:12px}
.c-trace{margin-top:16px}
details.q-collapse{margin-top:8px}
summary{cursor:pointer;color:#6b7280;font-size:13px}
details.q-sub{margin:0}
details.q-sub>summary{background:#f9fafb;padding:6px 10px;border-radius:6px}
.q-grey td{color:#9ca3af}
.badge{display:inline-block;background:#e0e7ff;color:#4338ca;border-radius:4px;padding:0 8px;font-size:11px;margin-right:4px}
.c-merged{font-weight:600}
.c-phase-strip{margin-top:6px;font-size:12px;color:#374151;display:flex;flex-wrap:wrap;align-items:center;gap:4px}
.c-phase-item{display:inline-flex;align-items:center;gap:4px;background:#f8fafc;border:1px solid #e5e7eb;border-radius:6px;padding:1px 6px}
.c-phase-item .c-badge{font-size:10px}
.c-phase-table{margin-bottom:8px}
.c-phase-table th,.c-phase-table td{padding:5px 8px;font-size:12px}
.q-sub table{margin-top:6px}
/* 历史轨迹折叠区：与主列表同样式的分组表 */
.c-hist>summary{background:#eef2ff;color:#4338ca;font-weight:700;font-size:14px;padding:8px 12px;border-radius:8px}
.c-hist[open]>summary{margin-bottom:8px}
.c-hist-table th,.c-hist-table td{padding:6px 9px;font-size:12px}
.c-hist-table .badge{font-size:10px}
/* M1 项目卡片壳：v2 母单分组行升格卡片（项目名/单数/状态/当前负责人/参与执行者），
   仅充实 c-group 表头内容，DOM 结构与点击交互不变；配色沿用分组行靛蓝系 */
tr.c-proj-card th{padding-bottom:8px}
.c-proj-h{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.c-proj-kv{font-size:12px;color:#4b5563;margin-top:3px;font-weight:400;word-break:break-all}
/* 左栏窄表（46%）：定宽表格布局——列宽按百分比锁定，内容再长也不会把表撑出容器。
   （教训：靠 max-width 凑像素，数据一变就溢出——曾出现项目列被截、轨迹徽标随标题被裁。）
   标题列省略号截断；徽标换行到标题下方（排在标题后会随溢出被裁）。 */
.c-left .c-list{table-layout:fixed}
.c-left .c-list thead th:nth-child(1){width:22%}  /* 长工单号加粗需 ~100px */
.c-left .c-list thead th:nth-child(2){width:26%}
.c-left .c-list thead th:nth-child(3){width:12%}
.c-left .c-list thead th:nth-child(4){width:14%}  /* 多来源「Telegram/飞书」首行需 ~58px */
.c-left .c-list thead th:nth-child(5){width:12%}
.c-left .c-list thead th:nth-child(6){width:15%}
.c-left .c-list thead th,.c-left .c-list tr.c-row>td{padding:5px 4px;font-size:12px;overflow:hidden;text-overflow:ellipsis}
.c-left .c-list thead th{white-space:nowrap}
.c-left .c-list tr.c-row>td:first-child,.c-left .c-list tr.c-row>td:last-child{white-space:nowrap}
.c-left .c-list .b-title{max-width:none}

/* ── 方向B 筛选卡片流──────────────────────────
   设计基准：登记簿交互优化设计稿（方向B 筛选卡片流）
   视觉令牌与现网连续：#f5f6f8 底/#e5e7eb 边/靖蓝 #4338ca/进行中蓝/暂停红/完成绿/归档灰。 */
.b-tools{position:sticky;top:0;z-index:20;background:linear-gradient(#f5f6f8 94%,transparent);padding:6px 0 10px}
.b-search{display:flex;align-items:center;gap:8px;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:0 14px;height:44px;box-shadow:0 1px 3px rgba(0,0,0,.05)}
.b-search input{flex:1;border:0;outline:0;font-size:16px;background:transparent;min-width:0}
.b-chips{display:flex;gap:6px;margin-top:8px;overflow-x:auto;-webkit-overflow-scrolling:touch;padding-bottom:2px;scrollbar-width:none}
.b-chips::-webkit-scrollbar{display:none}
.chip{border:1px solid #e5e7eb;background:#fff;border-radius:999px;padding:4px 12px;font-size:12px;color:#1a1d21;cursor:pointer;white-space:nowrap}
.chip.on{background:#4338ca;border-color:#4338ca;color:#fff}
.chip b{font-weight:600}
.b-result{font-size:12px;color:#6b7280;margin-top:6px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.b-fold{border:1px solid #c7d2fe;background:#eef2ff;color:#4338ca;border-radius:999px;font-size:12px;padding:2px 10px;cursor:pointer}
.b-grid{display:grid;grid-template-columns:1fr;gap:10px;margin-top:10px}
@media(min-width:720px){.b-grid{grid-template-columns:1fr 1fr}}
@media(min-width:1080px){.b-grid{grid-template-columns:1fr 1fr 1fr}}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:12px 14px;box-shadow:0 1px 3px rgba(0,0,0,.05);cursor:pointer;display:flex;flex-direction:column;gap:6px;min-width:0}
.card.done{opacity:.82}
.card.hide{display:none}
.card .c-top{display:flex;align-items:flex-start;gap:8px}
.card .c-title{flex:1;min-width:0;font-size:14px;font-weight:600;color:#111827;line-height:1.45;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.card .c-title a{color:#111827;text-decoration:none}
.card .c-title a:hover{text-decoration:underline}
.card .c-meta{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:11px;color:#6b7280}
.ptag{background:#eef2ff;color:#4338ca;border-radius:4px;padding:0 7px;font-size:11px;white-space:nowrap}
.card .rel{color:#9ca3af}
.card .src{color:#9ca3af}
.c-id{display:flex;align-items:center;gap:8px}
.tid{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;color:#475569;background:#f3f4f6;border-radius:4px;padding:1px 6px;border:0;cursor:copy;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:100%}
.copy-btn{border:1px solid #e5e7eb;background:#fff;border-radius:6px;font-size:11px;color:#6b7280;padding:2px 8px;cursor:pointer;white-space:nowrap}
.copy-btn:active{background:#eef2ff}
.card .c-owner{font-size:11px;color:#6b7280;border-top:1px dashed #f3f4f6;padding-top:5px}
.members{display:flex;flex-wrap:wrap;gap:5px}
.m-chip{border:1px dashed #c7d2fe;color:#4338ca;background:#eef2ff;border-radius:999px;font-size:11px;padding:2px 9px;cursor:pointer;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.m-detail{background:#f8fafc;border-radius:8px;padding:6px 8px;font-size:12px}
.m-detail .m-row{display:flex;align-items:center;gap:6px;padding:3px 0;min-width:0;flex-wrap:wrap}
.m-detail .m-title{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#374151}
.b-empty{color:#6b7280;font-size:13px;padding:32px 0;text-align:center}
"""


# 来源显示标准映射表（§十 第一批 #3：单测锁定，键=渠道键+历史显示名直通）
CHANNEL_DISPLAY = {
    "feishu": "飞书", "wechat": "微信", "weixin": "微信", "telegram": "Telegram",
    "whatsapp": "WhatsApp", "qq": "QQ", "qqbot": "QQ", "chat": "对话",
    "cron": "定时任务", "project": "项目", "mail": "邮件",
    "飞书": "飞书", "微信": "微信", "Telegram": "Telegram", "WhatsApp": "WhatsApp",
    "QQ": "QQ", "对话": "对话", "定时任务": "定时任务", "项目": "项目",
}


# F8 痕迹跟项目走：无 parent 痕迹的归属常量（TEST/DEMO 演示单→演示桶）
TRACE_PROJECT = {
    "": "任务台账", "": "任务台账",
    "": "任务台账", "": "任务台账",
    "": "任务台账", "": "任务台账",
    "": "任务台账",
    "": "任务台账",
}

# 任务级工单归属常量：台账无 project 属性时的渲染层兜底（只读红线下的过渡解；
# 持久解=登记时写入 project 属性，属数据层）。键=工单号，值=项目名。
TASK_PROJECT_OVERRIDE = {"": "openclaw"}


def channel_display(source):
    """来源显示统一走标准映射表；未收录值显示「—」（宁缺毋错）。"""
    return CHANNEL_DISPLAY.get(source or "", "—")


def _parse_goal(goal):
    """补录/测试前缀解析（第二批 #6/#7）：徽标+真实任务名+灰显标记。

    【补录·原派单<日期> <HH:MM>·<渠道>】前缀 → 「补录 HH:MM」徽标，】后为真实任务名；
    TEST-/DEMO 前缀 → 「测试」徽标。
    """
    import re
    goal = goal or ""
    badges, display, replenish_hhmm = [], goal, None
    m = re.match(r"^【补录(?:·[^】]*)?】\s*", goal)  # 双形态：【补录·…】含「原派单时间…」无渠道段变体/【补录】
    if m:
        import re as _re
        prefix = goal[:m.end()]
        # P0 修复（第二轮审计 Bug①）：HH:MM 提取失败（如「00:3x」占位符）→
        # 优先显示原始时间段文本，再降级纯「补录」——禁止 None 字面量直出
        tm = _re.search(r"(\d{1,2}:\d{1,2}[A-Za-z]?)", prefix)  # 兼容「00:3x」占位符（x=脱敏位）
        replenish_hhmm = tm.group(1) if tm else None
        badges.append(f"补录 {replenish_hhmm}".rstrip() if replenish_hhmm else "补录")
        display = goal[m.end():].strip() or goal
    elif goal.startswith("TEST-") or goal.startswith("DEMO"):
        badges.append("测试")
    return badges, display, replenish_hhmm


def _correction_map(stream):
    """更正链解析（第二批 #8/#9）：progress 说明「更正：来源应为X，见新单 Y」→ 旧单映射。"""
    import re
    cmap = {}
    for e in stream:
        if e.get("type") != "progress":
            continue
        note = (e.get("payload") or {}).get("note") or ""
        m = re.search(r"更正：来源应为(.+?)，见新单\s*([A-Za-z0-9-]+)", note)
        if m and e.get("task_id"):
            # P0 修复（第二轮审计 Bug②）：剥离「（任意注记）」括号尾巴，取来源核心词
            core = re.match(r"([^(（]+)", m.group(1))
            src = (core.group(1) if core else m.group(1)).strip()
            cmap[e["task_id"]] = {"new": m.group(2), "source": src}
        elif "更正" in note and e.get("task_id"):
            # 仍解析失败的更正行：记 unverified——渲染显示 create 来源+「来源待核」，不以「—」误导
            cmap[e["task_id"]] = {"unverified": True, "new": None, "source": None}
    return cmap
STATUS_CN = {"registered": "已登记", "queued": "排队中", "dispatched": "已派单", "in_progress": "进行中",
             "checkpointed": "暂停(有锚点)", "done": "已完成", "failed": "失败", "blocked": "受阻",
             "degraded": "降级", "archived": "已归档", "unknown": "未知"}
PRIORITY_CN = {"project-large": "项目大", "long-mid": "长中", "short-small": "短小", "locked": "锁定"}

GATE_CN = {"charter": "关卡1 立项", "dispatch": "关卡2 派单", "write_file": "关卡3 写盘",
           "deliver": "关卡4 交付", "close": "关卡5 收工"}


def _esc(v):
    return html.escape(str(v if v is not None else ""))


def _rows_jsonl(path, tail=40):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                out.append(json.loads(line))
            except Exception:
                continue
    return out[-tail:]


def load_snapshot():
    """实时数据快照（对齐旧 loadSnapshot 名）：events 真相源直读+评分。"""
    ov = views.collect_overview()
    scores_path = os.environ.get("WORKER_SCORES_PATH", WORKER_SCORES_PATH)
    scores = []
    if os.path.exists(scores_path):
        try:
            scores = json.load(open(scores_path, encoding="utf-8"))
        except Exception:
            scores = []
    return {"generatedAt": datetime.now().isoformat(timespec="seconds"),
            "source": "台账事件流（真相源直读，实时）",
            "summary": ov["summary"], "projects": ov["projects"], "tasks": ov["tasks"],
            "recentFailures": ov["failures"][:5], "scores": scores}


# 内嵌片段自带样式（宿主页面 未定义 qpanel 系样式；scoped 前缀防泄漏，
# var(变量,兜底) 双兼容：宿主页有主题变量则随主题，独立 embed.html 场景走兜底色）。
_EMBED_CSS = (
    ".qpanel{background:var(--paper,#fff);border:1px solid var(--rule,#e0d8ce);border-radius:10px;"
    "padding:14px 16px;margin:0 0 16px;color:var(--ink,#1a1a1a);font-size:13px;line-height:1.55}"
    ".qpanel h3{margin:0 0 10px;font-size:15px;color:var(--ink,#1a1a1a);"
    "display:flex;align-items:baseline;gap:10px}"
    ".qb-gen{margin-left:auto;font-weight:400;font-size:11px;color:var(--muted,#8a8178);"
    "white-space:nowrap;font-variant-numeric:tabular-nums}"
    ".qb-group{margin:0 0 8px}"
    ".qb-proj-h{font-weight:600;font-size:12px;color:var(--muted,#8a8178);margin:2px 0 4px}"
    "ul.qb-list{list-style:none;margin:0;padding:0}"
    ".qb-row{display:flex;align-items:center;gap:8px;padding:6px 8px;margin:0 0 6px;"
    "border:1px solid var(--rule,#e0d8ce);border-radius:6px;background:var(--cream,#faf6f0)}"
    ".qb-title{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600}"
    ".qb-proj,.qb-ts{font-size:11px;color:var(--muted,#8a8178);white-space:nowrap}"
    ".qb-ts{font-variant-numeric:tabular-nums}"
    ".qpanel .c-badge{flex:none;font-size:11px;padding:1px 8px;border-radius:999px;white-space:nowrap}"
    ".qpanel .c-b-doing{background:var(--navy-bg,#eef1f7);color:var(--navy,#1b2a4a)}"
    ".qpanel .c-b-done{background:var(--green-bg,#eef7f1);color:var(--green,#2d7d46)}"
    ".qpanel .c-b-warn{background:var(--red-bg,#fdf0f2);color:var(--red,#c41e3a)}"
    ".qpanel .c-b-muted{background:var(--cream,#faf6f0);color:var(--muted,#8a8178)}"
    ".qb-folds{font-size:12px;color:var(--muted,#8a8178);margin:2px 0 10px}"
    ".qb-btn{display:inline-block;background:var(--navy,#1b2a4a);color:#fff;font-weight:700;font-size:13px;"
    "padding:8px 18px;border-radius:8px;text-decoration:none;box-shadow:0 1px 3px rgba(27,42,74,.25)}"
    ".qb-btn:hover{background:var(--gold,#c8952e)}"
    ".qb-empty{color:var(--muted,#8a8178);font-size:12px;padding:6px 8px}")


def _load_merged_stream():
    """全项目流合并取数口（ A 项）：events.all_projects() 全部流
    读取，按 ts 稳定排序合并；每事件挂内存态 _origin（来源流名，仅渲染期使用，不落盘）。
    背景（2026-12-08 数据实证）：项目流单 create 与 ingress 零交集（各流分治登记），
    ingress 单流取数面漏掉全部项目流单与其活跃事件（12-07/08 活跃事件全部缺席）。
    异常回退 ingress 单流（宁缺勿崩）。"""
    try:
        projects = list(events.all_projects())
    except Exception:
        projects = ["ingress"]
    merged = []
    for pid in projects or ["ingress"]:
        try:
            for e in events.load_stream(pid):
                merged.append(dict(e, _origin=pid))
        except Exception:
            continue
    if not merged:
        return [dict(e, _origin="ingress") for e in events.load_stream("ingress")]
    merged.sort(key=lambda e: e.get("ts") or "")
    return merged


def _fmt_ts(ts):
    """时间列统一格式「MM-DD HH:MM」；空值如实「—」（宁缺毋错）。"""
    return (ts or "")[5:16].replace("T", " ") or "—"


def _fmt_generated(ts):
    """generatedAt → 「YYYY-MM-DD HH:MM」（解析失败降级原文截取）。"""
    try:
        return datetime.fromisoformat(ts or "").strftime("%Y-%m-%d %H:%M")
    except Exception:
        return (ts or "")[:16].replace("T", " ")


def _embed_last_ts(ctx, tid):
    """内嵌列表「最近活动」时间：本单+成员单+并入消息单的事件最新 ts（只读派生，零新管道）。

    ctx["stream"] 已切换为全项目流合并流（_load_merged_stream），
    时间口径=该单在 data/task-events/ 全部流（ingress+项目流）的最后事件 ts。"""
    tids = {tid}
    tids |= set((ctx["creates"].get(tid, {}).get("attrs") or {}).get("activities") or [])
    tids |= {src for src, ref in ctx["merged_into"].items() if ref == tid}
    return max((e.get("ts") or "" for e in ctx["stream"] if e.get("task_id") in tids), default="")


def render_embedded_section():
    """主面板内嵌片段（主面板任务列表模块）：无文档壳。

    ①进行中任务全量列出（按项目分组、最近活动倒序；行=任务名 title_v2 优先+中文状态徽标+项目名）；
    ②其余状态折叠为一行中文计数（口径=projects[].summary 实际键，进行中已全列不重复计）；
    ③「打开任务登记簿」醒目按钮 → /board-panel。数据=load_snapshot+既有取数口，零新管道。"""
    snap = load_snapshot()
    ctx = _build_panel_context()
    status_of = ctx["status_of"]
    rows_by_proj = {}
    for t in snap["tasks"]:
        st = status_of.get(t["task_id"], t["status"])  # 合并流推导状态优先（快照行=流内 replay 口径）
        if st != "in_progress" or t["task_id"] in ctx["member_of"]:
            continue  # 成员单随母单卡呈现（①登记簿同款分拣），不独立进列表
        attrs = (ctx["creates"].get(t["task_id"]) or {}).get("attrs") or {}
        proj, _fx = _task_project(ctx, t["task_id"], attrs)  # 业务项目口径与①登记簿一致（快照行 project=事件 pid）
        rows_by_proj.setdefault(proj or "未分组", []).append({
            "ts": _embed_last_ts(ctx, t["task_id"]),
            "title": attrs.get("title_v2") or t["title"] or t["task_id"],
            "status_cn": STATUS_CN.get(st, st), "project": proj or "未分组"})
    groups = ""
    for proj in sorted(rows_by_proj):
        items = sorted(rows_by_proj[proj], key=lambda r: r["ts"], reverse=True)
        lis = "".join(
            f'<li class="qb-row"><span class="qb-title" title="{_esc(r["title"])}">{_esc(r["title"])}</span>'
            f'{_status_badge(r["status_cn"])}<span class="qb-proj">{_esc(r["project"])}</span>'
            f'<span class="qb-ts">{_esc(r["ts"][5:16].replace("T", " ") if r["ts"] else "—")}</span></li>'
            for r in items)
        groups += (f'<div class="qb-group"><div class="qb-proj-h">📁 {_esc(proj)}</div>'
                   f'<ul class="qb-list">{lis}</ul></div>')
    if not groups:
        groups = '<div class="qb-empty">暂无进行中任务</div>'
    agg = {}
    for st in ctx["status_of"].values():  # 折叠计数与主列表同源合并流状态（口径一致）
        agg[st] = agg.get(st, 0) + 1
    agg.pop("in_progress", None)  # 进行中已全量列出，折叠计数不重复计
    folds = " · ".join(f"{STATUS_CN.get(k, k)} {v}" for k, v in
                       sorted(agg.items(), key=lambda kv: -kv[1]) if v > 0)
    fold_html = f'<div class="qb-folds">其余状态：{folds}</div>' if folds else ""
    generated_txt = _fmt_generated(snap["generatedAt"])
    return (f'<div class="qpanel"><style>{_EMBED_CSS}</style>'
            f'<h3>任务面板（实时）'
            f'<span class="qb-gen">数据更新至 {_esc(generated_txt)}</span></h3>{groups}{fold_html}'
            f'<a class="qb-btn" href="/board-panel">打开任务登记簿</a></div>')


def _build_panel_context():
    """渲染上下文（渲染层唯一取数口）：事件流/派生状态/项目分组/轨迹索引。

    Phase 1 Step 2 治本重构：render_html 原先在函数体内堆叠取数逻辑，
    此处抽为模块级函数，各渲染子函数只吃 ctx，避免各版块重复取数、口径分叉。
    """
    stream = _load_merged_stream()  #  A：全项目流合并取数口
    cmap = _correction_map(stream)
    merged_into = {}  # 消息单 → 任务单（progress.activities_ref）
    for e in stream:
        if e.get("type") == "progress":
            ref = (e.get("payload") or {}).get("activities_ref")
            if ref and e.get("task_id"):
                merged_into[e["task_id"]] = ref
    tids = sorted({e["task_id"] for e in stream})
    creates, status_of = {}, {}
    for tid in tids:
        mine = events.task_events(stream, tid)
        ce = next((e for e in mine if e["type"] == "create"), None)
        if ce is None:
            continue
        attrs = dict((ce.get("payload") or {}).get("attributes") or {})
        # 批次④：归属/属性补记识别——progress 事件 payload.attributes 按序覆盖 create 属性
        #（台账只追加语义下 create 不可改写，补记走新事件）
        for e in mine:
            if e.get("type") == "progress":
                patch = (e.get("payload") or {}).get("attributes")
                if isinstance(patch, dict):
                    attrs.update(patch)
        creates[tid] = {"ts": ce.get("ts") or "", "attrs": attrs,
                        "origin": ce.get("_origin") or ""}  # origin=create 所在流（渲染层流证据）
        # 状态推导用单内 seq 序视图（免疫合并流 ts 倒挂：fixture/补录场景事件 ts 可能早于
        # create ts，按 ts 排序后 create 沉底会把状态错推回 registered；seq=流内写入序是
        # 状态历史语义的真相。仍复用 events.derive_status 本体，仅喂重排视图，零口径分叉）
        status_of[tid] = events.derive_status(
            sorted(mine, key=lambda e: e.get("seq") or 0), tid)
    # 轨迹时间轴（v2.1）：task_id → [trajectory nodes]
    trajectory_map = {}
    for e in stream:
        traj = (e.get("payload") or {}).get("trajectory")
        if traj and e.get("task_id"):
            trajectory_map.setdefault(e["task_id"], []).append(
                {"ts": e.get("ts", ""), **traj})
    # 任务级工单（v2）与消息痕迹单（legacy）分拣
    v2_groups, legacy_tids = {}, []
    for tid, info in creates.items():
        attrs = info["attrs"]
        if attrs.get("title_v2") or attrs.get("activities"):
            v2_groups.setdefault(attrs.get("project") or "未分组", []).append(tid)
        else:
            legacy_tids.append(tid)
    return _extend_context({"stream": stream, "cmap": cmap, "merged_into": merged_into,
                            "creates": creates, "status_of": status_of,
                            "trajectory_map": trajectory_map, "v2_groups": v2_groups,
                            "legacy_tids": legacy_tids})


# ── 内容整改：归属更正 / 提炼标题 / 成员反查（只读派生，不改事件结构）──
_PROJECT_FIX_RE = re.compile(r"项目归属更正\s*[:：]\s*(.*)")
_ACTIVITY_RE = re.compile(r"^【轨迹·(\d{1,2}:\d{2})·([^】]+)】\s*(.+)$", re.S)


def _parse_project_fix(note):
    """「项目归属更正：X…」→ 项目名 X（取括号/逗号/句读前的核心词）；解析不出返回 None。"""
    m = _PROJECT_FIX_RE.search(note or "")
    if not m:
        return None
    name = re.split(r"[（(，,。;；]", m.group(1).strip(), maxsplit=1)[0].strip()
    return name or None


def _project_fix_map(stream):
    """工单 → 归属更正：{"project": X}（已解析）或 {"unverified": True}（有说明但解析失败）。

    取该工单最后一条更正说明（后写覆盖先写）。
    """
    out = {}
    for e in stream:
        note = (e.get("payload") or {}).get("note") or ""
        if not e.get("task_id") or "项目归属更正" not in note:
            continue
        name = _parse_project_fix(note)
        out[e["task_id"]] = {"project": name} if name else {"unverified": True}
    return out


def _activity_nodes(stream):
    """渠道消息记录 → 轨迹节点（补登形态，只读解析）。
    主线补登的轻量轨迹写在 progress.payload.activity：「【轨迹·HH:MM·渠道】正文」。
    渠道消息（QQ/Telegram/飞书…）= 用户在对话渠道提出的内容 → 归「用户指令」，执行主体=用户（渠道），
    时间=事件日期 + 文内 HH:MM。无该前缀的 activity 不当轨迹（宁缺毋错）。
    """
    out = {}
    for e in stream:
        pj = e.get("payload") or {}
        act = pj.get("activity")
        if not act or not e.get("task_id"):
            continue
        m = _ACTIVITY_RE.match(str(act).strip())
        if not m:
            continue
        hhmm, channel, body = m.group(1), m.group(2).strip(), m.group(3).strip()
        out.setdefault(e["task_id"], []).append(
            {"ts": f"{(e.get('ts') or '')[:10]}T{hhmm}:00", "actor_type": "用户指令",
             "actor": f"用户（{CHANNEL_DISPLAY.get(channel, channel)}）",
             "action_type": "", "summary": body, "evidence_ref": ""})
    return out


def _milestone_nodes(stream):
    """里程碑徽标节点（只读派生）。

    约定：progress.payload.milestone={"name": X}（零事件结构变更，EVENT_TYPES 零扩）。
    无 milestone 输入 → 零节点（golden 全输入冻结安全：v1-v4 基线不含 milestone 事件）。
    与 payload.activity 互不干扰；note 可选附注拼接进摘要。
    """
    out = {}
    for e in stream:
        if e.get("type") != "progress" or not e.get("task_id"):
            continue
        payload = e.get("payload") or {}
        ms = payload.get("milestone")
        if not isinstance(ms, dict) or not str(ms.get("name") or "").strip():
            continue
        note = str(payload.get("note") or "").strip()
        out.setdefault(e["task_id"], []).append(
            {"ts": e.get("ts", ""), "actor_type": "里程碑", "actor": e.get("actor", ""),
             "action_type": "里程碑",
             "summary": str(ms["name"]).strip() + (f"：{note}" if note else ""),
             "evidence_ref": ""})
    return out


def _task_project(ctx, tid, attrs=None):
    """任务所属项目 → (项目名, 是否归属待核)。
    优先级：已解析的归属更正 > 登记属性 project > 渲染层归属常量 > 事件流证据 > 「未分组」；
    有更正说明但解析失败 → 维持原归属并标「归属待核」（兜底）。
    整单登记在项目流（create._origin≠ingress）→ 流名即归属
    证据（回写引擎按项目写流）；与 append-only 补记（progress 归属更正 note）互补——
    补记=台账持久更正，流证据=渲染层只读兑底（覆盖未来新登记单）。"""
    attrs = ctx["creates"][tid]["attrs"] if attrs is None else attrs
    fix = ctx["project_fix"].get(tid) or {}
    if fix.get("project"):
        return fix["project"], False
    origin = (ctx["creates"].get(tid) or {}).get("origin") or ""
    stream_evidence = origin if origin and origin != "ingress" else None
    proj = attrs.get("project") or TASK_PROJECT_OVERRIDE.get(tid) or stream_evidence or "未分组"
    return proj, bool(fix.get("unverified"))


def _history_project(ctx, tid):
    """历史轨迹归属 → (项目名, 是否归属待核)：本单更正 > 父单项目 > 归属常量 > 「未归入」。"""
    fix = ctx["project_fix"].get(tid) or {}
    parent = ctx["merged_into"].get(tid) or ctx["member_of"].get(tid)
    proj = _task_project(ctx, parent)[0] if parent in ctx["task_level"] else None
    proj = fix.get("project") or proj or TRACE_PROJECT.get(tid) or "未归入"
    return proj, bool(fix.get("unverified"))


def _extend_context(ctx):
    """增量上下文（只读派生）：归属更正/提炼标题/成员反查/任务级分拣重算。"""
    stream, creates = ctx["stream"], ctx["creates"]
    ctx["project_fix"] = _project_fix_map(stream)
    ctx["activity_map"] = _activity_nodes(stream)
    # 里程碑徽标节点合入 activity_map（无 milestone 输入零合入，golden 冻结安全）
    for ms_tid, ms_nodes in _milestone_nodes(stream).items():
        ctx["activity_map"].setdefault(ms_tid, []).extend(ms_nodes)
    # 提炼标题：progress.payload.title_v2（非 create 事件）——有提炼标题的单按任务级工单进主列表
    refined = {}
    for e in stream:
        pj = e.get("payload") or {}
        if e.get("type") != "create" and e.get("task_id") and pj.get("title_v2"):
            refined[e["task_id"]] = pj["title_v2"]
    ctx["refined_titles"] = refined
    # 成员反查：任务级工单的 activities → 父单（成员单即便带提炼标题也不单独进主列表）
    member_of = {}
    for tid, info in creates.items():
        if info["attrs"].get("title_v2") or info["attrs"].get("activities"):
            for m in info["attrs"].get("activities") or []:
                member_of.setdefault(m, tid)
    ctx["member_of"] = member_of
    # M2 批2b 双口径分拣（工程备忘 R3）：phases 母单（演进快照）与阶段子单（phase+parent）
    phases_of, phase_subs = {}, {}
    for tid, info in creates.items():
        entries = _latest_phases_snapshot(stream, tid, info["attrs"])
        if entries:
            phases_of[tid] = entries
        if info["attrs"].get("phase") and info["attrs"].get("parent"):
            phase_subs.setdefault(info["attrs"]["parent"], []).append(tid)
    for parent, subs in phase_subs.items():
        for s in subs:
            member_of.setdefault(s, parent)  # 阶段子单归属母单卡（不独立进列表/历史区）
    ctx["phases_of"], ctx["phase_subs"] = phases_of, phase_subs
    phase_sub_tids = {s for subs in phase_subs.values() for s in subs}
    v2_groups, legacy_tids = {}, []
    for tid, info in creates.items():
        attrs = info["attrs"]
        is_task_level = bool(attrs.get("title_v2") or attrs.get("activities")) \
            or (tid in refined and tid not in member_of) or tid in phases_of
        if is_task_level:
            v2_groups.setdefault(_task_project(ctx, tid, attrs)[0], []).append(tid)
        elif tid in phase_sub_tids:
            continue  # 阶段子单随母单卡呈现，不进历史区（双口径并存期不重复不消失）
        else:
            legacy_tids.append(tid)
    ctx["v2_groups"], ctx["legacy_tids"] = v2_groups, legacy_tids
    ctx["task_level"] = {t for ts in v2_groups.values() for t in ts}
    return ctx


# ── 历史区折叠单并入状态 + 详情当前负责人（只读派生） ──
# 完结态：done/archived（failed/blocked 仍属未完结，需人工核对去留）
_TERMINAL_STATUSES = {"done", "archived"}
# 实际处理记录的事件类型：认领/交付/判定（进度汇报 actor 是汇报记录，不算处理人）
_HANDLER_EVENT_TYPES = {"claim", "deliver", "verdict"}


def _merged_parent(ctx, tid):
    """并入标记 → 母单号：迁移/聚合映射（activities_ref）> 成员反查（activities）。"""
    return ctx["merged_into"].get(tid) or ctx["member_of"].get(tid)


def _parent_title(ctx, parent):
    """母单显示名：提炼标题（progress.title_v2）> create.title_v2 > goal。"""
    attrs = (ctx["creates"].get(parent) or {}).get("attrs") or {}
    return ctx["refined_titles"].get(parent) or attrs.get("title_v2") or attrs.get("goal") or parent


def _merged_status_cell(ctx, tid):
    """并入单状态列：已并入 <母单名>，链接跳母单详情；非并入单返回 None。"""
    parent = _merged_parent(ctx, tid)
    if not parent:
        return None
    return (f'<a class="c-merged" href="/board-panel/task/{_esc(parent)}" '
            f'title="查看母单 {_esc(parent)}">已并入 {_esc(_parent_title(ctx, parent))}</a>')


def _unmerged_active_traces(ctx):
    """无并入标记且未完结的痕迹单：不许静默留在历史区，单独列出交主线核对。
    测试/演示单豁免（与渲染同口径：已有测试徽标+灰显自描述）。"""
    out = []
    for tid in ctx["legacy_tids"]:
        if _merged_parent(ctx, tid) or ctx["status_of"].get(tid, "unknown") in _TERMINAL_STATUSES:
            continue
        attrs = (ctx["creates"].get(tid, {}) or {}).get("attrs") or {}
        badges, _display, _hhmm = _parse_goal(attrs.get("goal", ""))
        if any(b == "测试" for b in badges) or "-DEMO" in tid:
            continue
        out.append(tid)
    return out


def _handler_actors_from_stream(stream, tids):
    """实际处理主体（去重、时间正序）：claim/deliver/verdict 事件 actor + 轨迹节点执行主体。
    轨迹「用户指令」节点是需求提出记录（执行主体=用户），不计入处理人。"""
    seen, actors = set(), []
    for tid in tids:
        for e in events.task_events(stream, tid):
            actor = (e.get("actor") or "").strip()
            if e.get("type") in _HANDLER_EVENT_TYPES and actor and actor not in seen:
                seen.add(actor)
                actors.append(actor)
            tj = (e.get("payload") or {}).get("trajectory")
            if not isinstance(tj, dict) or tj.get("actor_type") == "用户指令":
                continue
            actor = (tj.get("actor") or "").strip()
            if actor and actor not in seen:
                seen.add(actor)
                actors.append(actor)
    return actors


def _member_tids(ctx, tid):
    """单的成员单（双口径）：activities 优先，phases 母单回退阶段子单（M2 批2b）。"""
    members = list((ctx["creates"].get(tid, {}).get("attrs") or {}).get("activities") or [])
    if not members and (ctx.get("phases_of") or {}).get(tid):
        members = [e.get("task_id") for e in ctx["phases_of"][tid] if e.get("task_id")]
    return members


def _handler_actors(ctx, tid):
    """详情实际处理候选：本单 + 任务级成员单（activities/阶段子单双口径，聚合同口径）。"""
    return _handler_actors_from_stream(ctx["stream"], [tid] + _member_tids(ctx, tid))


# ──  第二轮：执行者显示层（职能中文名·执行者名） + 负责人两段 ──
# 系统组件（无真实执行者）：轨迹/事件落账 actor 为这些值或空 → 如实标「系统」
_SYSTEM_ACTORS = {"system", "migrate-v2", "dispatch-engine"}
_ACTOR_VIEW_CACHE = {}  # 进程内惰性缓存一次：面板每次渲染 fork 新进程，无跨渲染陈旧问题


def _actor_role_map():
    """agent → (职能中文名, 显示名)：同 agent 多职能绑定时按 priority 降序取最高职能（绑定表口径），
    取 role display_name；未绑定执行者用注册表首个能力词表 label；名字用注册表 name。
    只读，异常降级为空映射。"""
    if _ACTOR_VIEW_CACHE:
        return _ACTOR_VIEW_CACHE
    role_of, name_of, taxonomy = {}, {}, {}
    try:
        import dispatch
        specs = dispatch.load_role_specs() or {}
        taxonomy = {t.get("id"): t.get("label") for t in specs.get("taxonomy") or []}
        display = {r.get("id"): r.get("display_name") for r in specs.get("roles") or []}
        # 同 agent 多条绑定：按 priority 降序稳定取最高职能（同分保列表先出现）
        by_agent = {}
        for idx, b in enumerate((dispatch.load_bindings() or {}).get("bindings") or []):
            aid = b.get("agent")
            if not aid:
                continue
            by_agent.setdefault(aid, []).append((-(b.get("priority") or 0), idx, b))
        for aid, entries in by_agent.items():
            best = min(entries)[2]
            role_of[aid] = display.get(best.get("role")) or taxonomy.get(best.get("role")) or ""
    except Exception:
        pass
    registry_path = globals().get("AGENT_REGISTRY")
    if registry_path and os.path.exists(registry_path):
        try:
            with open(registry_path, encoding="utf-8") as fh:
                for ex in (json.load(fh).get("executors") or []):
                    aid = ex.get("agent_id")
                    if not aid:
                        continue
                    if aid not in role_of:
                        role_of[aid] = taxonomy.get((ex.get("capabilities") or [None])[0], "") or ""
                    if ex.get("name"):
                        name_of[aid] = ex["name"]
        except Exception:
            pass
    _ACTOR_VIEW_CACHE.update({"role": role_of, "name": name_of})
    return _ACTOR_VIEW_CACHE


def _actor_display(actor):
    """执行者显示口径（轨迹节点/负责人共用）：职能中文名·执行者名（如 开发工程师·demo-agent）；
    无 actor/系统组件如实标「系统」；未注册执行者显示原名（超长截短，如会话 hash）。"""
    a = (actor or "").strip()
    if not a or a.lower() in _SYSTEM_ACTORS:
        return "系统"
    view = _actor_role_map()
    role = view["role"].get(a, "")
    name = view["name"].get(a) or a
    if len(name) > 20:
        name = name[:16] + "…"
    return f"{role}·{name}" if role else name


def _participant_actors(ctx, tid):
    """参与执行者：本单+成员单的处理记录 actor 去重保序（排除系统组件与空值）。"""
    return [a for a in _handler_actors(ctx, tid) if a.lower() not in _SYSTEM_ACTORS]


def _current_owner_from_stream(stream, tids):
    """当前负责人（stream 版）：tids 范围内最新一条 claim/deliver 事件的执行者
    （排除系统组件）；无记录返回 None。"""
    stamped = []
    for t in tids:
        for e in events.task_events(stream, t):
            if e.get("type") not in {"claim", "deliver"}:
                continue
            a = (e.get("actor") or "").strip()
            if a and a.lower() not in _SYSTEM_ACTORS:
                stamped.append(((e.get("ts") or ""), a))
    return max(stamped)[1] if stamped else None


def _current_owner(ctx, tid):
    """当前负责人：本单+成员单范围内最新 claim/deliver 执行者（排除系统组件，双口径成员）。"""
    return _current_owner_from_stream(ctx["stream"], [tid] + _member_tids(ctx, tid))


# ── M1 项目卡片壳（升级规划第一步；纯渲染零事件改动）──
# 采纳工程修正一：砍掉「阶段推断」——只重组现有反查信息，不做任何启发式推断。
# 数据全部复用现成反查：_current_owner_from_stream/_handler_actors/_actor_display/_agg_status_cn。
# 卡片无阶段层（M2 phases 落地后再在卡内插阶段分组行）＝四层架构的两层退化形态；
# 普通单（legacy 痕迹）走历史区，形态零变化。


# ── M2 批2b：phases 双口径（阶段快照/阶段状态/关口判定/阶段条与一览表） ──

def _latest_phases_snapshot(stream, tid, attrs=None):
    """母单最新 phases 快照（批1 约定：progress.payload.phases 演进快照随子单登记追加，
    create.attributes.phases 兜底；台账只追加不改写）。无快照返回 []。"""
    snap = None
    for e in events.task_events(stream, tid):
        p = (e.get("payload") or {}).get("phases")
        if isinstance(p, list):
            snap = p
    if snap is None and isinstance(attrs, dict) and isinstance(attrs.get("phases"), list):
        snap = attrs["phases"]
    return snap or []


def _phase_status_cn(ctx, entry):
    """阶段状态中文词（呈现词表）：真实 gate_decision 三值优先（不伪造），
    其余按子单事件状态映射（registered/queued→未开始，与左栏同一套中文词表）。"""
    tid = entry.get("task_id")
    gate = None
    for e in events.task_events(ctx["stream"], tid):
        if e.get("type") == "verdict":
            gd = (e.get("payload") or {}).get("gate_decision")
            if gd:
                gate = gd  # 取最新一条带判定的 verdict
    if gate == "通过":
        return "已通过"
    if gate == "需返工":
        return "需返工"
    if gate == "终止":
        return "已终止"
    return {"done": "已完成", "archived": "已归档", "in_progress": "进行中",
            "dispatched": "已派单", "queued": "排队中", "registered": "未开始",
            "blocked": "受阻", "failed": "失败", "checkpointed": "暂停(有锚点)"
            }.get(ctx["status_of"].get(tid, "unknown"), "未知")


def _phase_gate_cn(ctx, entry):
    """关口判定列：真实 gate_decision → 「关口：通过/需返工/终止」；无判定如实「未到关口」（不伪造）。"""
    for e in events.task_events(ctx["stream"], entry.get("task_id")):
        if e.get("type") == "verdict":
            gd = (e.get("payload") or {}).get("gate_decision")
            if gd:
                gate = gd
    try:
        gate
    except NameError:
        return "未到关口"
    return f"关口：{gate}"


def _render_phase_table(ctx, tid):
    """阶段×负责人一览表（呈现备忘 §2.2 五列：阶段/职能/执行者/状态/关口判定）。
    无 phases 快照的母单返回空串（零变化）。执行者口径沿用 _actor_display；
    未绑定/未派单显示「待派单」。"""
    entries = (ctx.get("phases_of") or {}).get(tid) or []
    if not entries:
        return ""
    rows = []
    for entry in entries:
        sub_tid = entry.get("task_id") or ""
        owner = _current_owner_from_stream(ctx["stream"], [sub_tid]) if sub_tid else None
        executor = _actor_display(owner) if owner else "待派单"
        status_cn = _phase_status_cn(ctx, entry)
        rows.append(
            f'<tr>'
            f'<td>{_esc(entry.get("phase", "—"))}</td>'
            f'<td>{_esc(entry.get("role") or "未指定")}</td>'
            f'<td>{_esc(executor)}</td>'
            f'<td>{_status_badge(status_cn)}</td>'
            f'<td>{_esc(_phase_gate_cn(ctx, entry))}</td>'
            f'</tr>')
    return (f'<h3 class="c-tl-h">阶段×负责人一览表（{len(entries)} 个阶段）</h3>'
            f'<table class="c-list c-phase-table"><thead><tr>'
            f'<th scope="col">阶段</th><th scope="col">职能</th><th scope="col">执行者</th>'
            f'<th scope="col">状态</th><th scope="col">关口判定</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table>')


def _project_card_data(ctx, proj, tids):
    """项目卡片数据（只读反查聚合，零推断）：
    单数=组内母单数；成员单数=母单 activities 成员合计；
    状态=逐单（成员单状态聚合 > 本单状态）再经 _agg_status_cn 项目级聚合；
    当前负责人=组内最新 claim/deliver 执行者；参与执行者=组内处理记录 actor 去重保序（排除系统组件）。"""
    creates, status_of = ctx["creates"], ctx["status_of"]
    member_count, status_pool, group_tids = 0, [], list(tids)
    phase_statuses, phase_items = [], []
    for tid in tids:
        attrs = creates[tid]["attrs"]
        members = attrs.get("activities") or []
        phase_entries = (ctx.get("phases_of") or {}).get(tid) or []
        if members:
            member_count += len(members)
            group_tids.extend(members)
            status_pool.extend(status_of.get(m, "unknown") for m in members)
        elif phase_entries:
            # M2 批2b 双口径：phases 母单成员=阶段子单，状态池用阶段完成度中文词
            subs = [e.get("task_id") for e in phase_entries if e.get("task_id")]
            member_count += len(subs)
            group_tids.extend(subs)
            for e in phase_entries:
                st = _phase_status_cn(ctx, e)
                phase_statuses.append(st)
                phase_items.append({"phase": e.get("phase", ""), "status": st})
        else:
            status_pool.append(status_of.get(tid, "unknown"))
    owner = _current_owner_from_stream(ctx["stream"], group_tids)
    seen, participants = set(), []
    for tid in group_tids:  # 组内母单+成员/阶段子单全部参与反查（phases 母单含阶段子单处理人）
        for a in _participant_actors(ctx, tid):
            if a not in seen:
                seen.add(a)
                participants.append(a)
    return {"name": proj, "orders": len(tids), "members": member_count,
            "status": _agg_status_cn(status_pool, phase_statuses), "owner": owner,
            "participants": participants, "phase_items": phase_items}


def _render_project_card(card):
    """M1 项目卡片渲染（分组行升格；方向B重构后不再被整页调用，本体保留可回退）：
    第一行=项目名+单数徽标+项目状态徽标；第二行=当前负责人/参与执行者。
    阶段条渲染抽出为 _render_phase_strip 共用（输出逐字节一致，Golden/PhasesCard 契约不变）。"""
    owner_txt = _actor_display(card["owner"]) if card["owner"] else "未记录"
    part_txt = "、".join(_actor_display(a) for a in card["participants"]) if card["participants"] else "未记录"
    phase_strip = _render_phase_strip(card.get("phase_items") or [])
    return (f'<tr class="c-group c-proj-card"><th colspan="6">'
            f'<div class="c-proj-h">📁 {_esc(card["name"])}'
            f'<span class="c-badge c-b-muted">{card["orders"]} 单 · 成员单 {card["members"]} 条</span>'
            f'{_status_badge(card["status"])}</div>'
            f'<div class="c-proj-kv">当前负责人：{_esc(owner_txt)} ｜ 参与执行者：{_esc(part_txt)}</div>'
            f'{phase_strip}'
            f'</th></tr>')


def _render_phase_strip(items):
    """阶段条（M2 批2b）：各阶段名+状态徽标+完成度，真实快照零推断。
    从 _render_project_card 抽出共用（方向B母单卡同款渲染，输出逐字节一致）。"""
    if not items:
        return ""
    done = sum(1 for it in items if it["status"] in ("已通过", "已完成", "已归档"))
    strip = "".join(
        f'<span class="c-phase-item">{_esc(it["phase"])}{_status_badge(it["status"])}</span>'
        for it in items)
    return f'<div class="c-phase-strip">阶段 {done}/{len(items)} 完成{strip}</div>'


def _capability_label(specs, decision):
    """决策 → 词表中文通用名（与 role_specs.yaml taxonomy label 一致，如「编程开发」）。
    口径：capability_type（id 或别名）→ 条目 label > role 必需能力 → label > role 显示名。"""
    taxonomy = specs.get("taxonomy") or []
    cap = decision.get("capability_type")
    for item in taxonomy:
        if cap and (cap == item.get("id") or cap in (item.get("aliases") or [])):
            return item.get("label") or ""
    required = ((decision.get("evidence") or {}).get("role_requirements") or {}).get(
        "required_capabilities") or []
    for item in taxonomy:
        if item.get("id") in required:
            return item.get("label") or ""
    return decision.get("role_display") or ""


def _engine_suggestion(stream, tid, recommender=None):
    """引擎建议（影子推荐·只读）：dispatch.recommend_task 反事实推荐，不写任何事件/日志。
    返回 {role: 词表中文通用名, executor: 执行者}；取不到（无 create 证据/无执行者/异常）返回 None。"""
    try:
        import dispatch
        decision = (recommender or dispatch.recommend_task)(tid, stream)
        try:
            specs = dispatch.load_role_specs()
        except Exception:
            specs = {}
    except Exception:
        return None
    executor = decision.get("executor") or {}
    name = (executor.get("name") or "").strip() or (executor.get("agent_id") or "").strip()
    label = _capability_label(specs or {}, decision)
    if not name or not label:
        return None
    return {"role": label, "executor": name, "agent_id": executor.get("agent_id") or ""}


def _owner_texts(owner, participants, suggestion):
    """当前负责人区三行文案（右栏详情与独立详情页共用，保证口径一致）。
    当前负责人=最新 claim/deliver 执行者；参与执行者=轨迹聚合去重；无记录如实显示「未记录」；
    引擎建议取不到显示「无推荐」。"""
    owner_txt = _actor_display(owner) if owner else "未记录"
    part_txt = "、".join(_actor_display(a) for a in participants) if participants else "未记录"
    sug = (f'{suggestion["role"]} · {suggestion["executor"]}（影子推荐·未实际派单）'
           if suggestion else "无推荐")
    return owner_txt, part_txt, sug


def _render_owner_kv(owner, participants, suggestion):
    """当前负责人区（右栏 C 详情）：当前负责人 + 参与执行者 + 引擎建议三行 kv
    （多执行者过渡态：完整多职能工作流展示待 PMP 调研后另立一轮）。"""
    owner_txt, part_txt, sug = _owner_texts(owner, participants, suggestion)
    return (f'<h3 class="c-tl-h">当前负责人</h3>'
            f'<div class="c-kv">'
            f'<span class="k">当前负责人</span><span class="v">{_esc(owner_txt)}</span>'
            f'<span class="k">参与执行者</span><span class="v">{_esc(part_txt)}</span>'
            f'<span class="k">引擎建议</span><span class="v">{_esc(sug)}</span>'
            f'</div>')


def _render_scores_section(scores):
    """④ Worker 评分卡版块（独立维护；render_html 只做编排拼装）。"""
    score_rows = "".join(f"<tr><td><b>{_esc(s_.get('worker'))}</b></td><td class='pass'>{_esc(s_.get('score'))}</td>"
                         f"<td>{_esc(s_.get('passed'))}/{_esc(s_.get('total'))}</td>"
                         f"<td>{_esc(s_.get('updated_at'))}</td></tr>" for s_ in scores) or \
                 '<tr><td colspan=4 class=empty>暂无评分数据（WORKER_SCORES_PATH 未命中）</td></tr>'
    return (f'<table><thead><tr><th>执行者</th><th>分数</th><th>通过/总数</th><th>更新时间</th></tr></thead>'
            f'<tbody>{score_rows}</tbody></table>'
            f'<p class="src">评分数据源：{_esc(os.environ.get("WORKER_SCORES_PATH", WORKER_SCORES_PATH))}</p>')


def _render_gates_section():
    """③ 关卡触发历史版块（独立维护；render_html 只做编排拼装）。"""
    g_entries = _rows_jsonl(os.path.join(CONSOLE_LOG_DIR, "gate_triggers.jsonl"))
    gate_rows = ""
    for e in g_entries:
        ok = e.get("ok")
        v = '<span class="pass">通过</span>' if ok else \
            f'<span class="reject">拒收/提醒</span> <code>{_esc("、".join(e.get("failure_ids") or []))}</code>'
        gate_rows += (f"<tr><td>{_esc(e.get('ts'))}</td><td>{_esc(e.get('task_ref') or '—')}</td>"
                      f"<td>{_esc(GATE_CN.get(e.get('gate'), e.get('gate')))}</td><td>{v}</td>"
                      f"<td>{_esc(e.get('level'))}</td></tr>")
    return (f'<table><thead><tr><th>时间</th><th>任务</th><th>关口</th><th>判定（拒收附门号）</th><th>级别</th></tr></thead>'
            f'<tbody>{gate_rows or "<tr><td colspan=5 class=empty>暂无关卡触发记录</td></tr>"}</tbody></table>')


def _render_router_section():
    """② 路由决策日志版块（独立维护；render_html 只做编排拼装）。"""
    r_entries = _rows_jsonl(os.path.join(CONSOLE_LOG_DIR, "router_decisions.jsonl"))
    router_rows = "".join(f"<tr><td>{_esc(e.get('ts'))}</td><td>{_esc(e.get('task_ref') or '—')}</td>"
                          f"<td>{_esc(e.get('matched_rule') or '兜底规则')}</td>"
                          f"<td><b>{_esc(e.get('worker'))}</b></td></tr>" for e in r_entries) or \
                 '<tr><td colspan=4 class=empty>暂无路由决策记录</td></tr>'
    return (f'<table><thead><tr><th>时间</th><th>任务</th><th>命中规则</th><th>目标执行者</th></tr></thead>'
            f'<tbody>{router_rows}</tbody></table>')


def _agg_status_cn(status_list, phase_statuses=None):
    """父单状态=子单状态聚合：全完→已完成；任一进行中→进行中；全 registered→已登记。

    M2 批2b 双口径兼容：phase_statuses（阶段完成度中文词列表）仅在无成员状态池时生效，
    activities 聚合口径的行为与改前逐字一致（golden 对照锁定）。"""
    if not status_list and phase_statuses:
        # phases 口径：阶段完成度 → 项目卡状态（同一套中文词表+卡片徽标配色）
        if all(s in ("已通过", "已完成", "已归档") for s in phase_statuses):
            return "已完成"
        if any(s == "需返工" for s in phase_statuses):
            return "需返工"
        if any(s == "已终止" for s in phase_statuses):
            return "受阻"
        return "进行中" if any(s != "未开始" for s in phase_statuses) else "已登记"
    if not status_list:
        return "已登记"
    if all(s == "registered" for s in status_list):
        return "已登记"
    if all(s in ("done", "archived") for s in status_list):
        return "已完成"
    if any(s == "in_progress" for s in status_list):
        return "进行中"
    if any(s == "blocked" for s in status_list):
        return "受阻"
    if any(s == "checkpointed" for s in status_list):
        return "暂停(有锚点)"
    if any(s == "failed" for s in status_list):
        return "失败"
    return "进行中"


# 轨迹类型 → 中文文字标签（零符号编码：禁止 ★●▶■○ 记号）
# 「里程碑」徽标复用 c-tag-audit 配色（关键测量点语义，不新增 CSS 类——golden 逐字节保全）
TRAJ_LABEL = {"用户指令": "用户指令", "编排决策": "开发派单", "执行交付": "执行交付",
              "质量关卡": "外部审计", "状态流转": "状态变更", "里程碑": "里程碑"}
TRAJ_LABEL_CLS = {"用户指令": "c-tag-user", "编排决策": "c-tag-disp", "执行交付": "c-tag-exec",
                  "质量关卡": "c-tag-audit", "状态流转": "c-tag-sys", "里程碑": "c-tag-audit"}
# 轨迹执行主体显示已升级为 _actor_display（职能中文名·执行者名；无 actor/系统节点如实标「系统」）
# 状态 → 徽标配色（文案一律中文，徽标仅配色）
_STATUS_BADGE_CLS = {"已完成": "c-b-done", "已通过": "c-b-done", "已归档": "c-b-muted", "未开始": "c-b-muted",
                     "进行中": "c-b-doing", "已派单": "c-b-doing",
                     "排队中": "c-b-doing", "失败": "c-b-warn", "受阻": "c-b-warn",
                     "需返工": "c-b-warn", "已终止": "c-b-warn",
                     "降级": "c-b-warn", "暂停(有锚点)": "c-b-warn"}
_PRIO_RANK = {"locked": 0, "project-large": 1, "long-mid": 2, "short-small": 3}
_PRIO_CN = {0: "锁定", 1: "项目大", 2: "长中", 3: "短小"}


def _status_badge(status_cn):
    """状态徽标：中文文字 + 配色（零符号编码）。"""
    cls = _STATUS_BADGE_CLS.get(status_cn, "c-b-muted")
    return f'<span class="c-badge {cls}">{_esc(status_cn)}</span>'


def _short_tid(tid):
    """工单号短显示（长号截断，悬浮/链接给全号）。"""
    return tid if len(tid) <= 12 else tid[:8] + "…" + tid[-4:]


def _traj_label(actor_type):
    """轨迹类型 → 中文文字标签（用户指令/开发派单/执行交付/外部审计/状态变更）。"""
    return TRAJ_LABEL.get(actor_type, actor_type or "其他")



def _task_items(ctx):
    """任务清单 [(登记时间, 工单号, 项目)]：按登记时间倒序（默认选中最新任务）。"""
    creates = ctx["creates"]
    items = []
    for proj in sorted(ctx["v2_groups"]):
        for tid in ctx["v2_groups"][proj]:
            attrs = creates[tid]["attrs"]
            members = attrs.get("activities") or []
            times = (sorted(creates[m]["ts"] for m in members if m in creates)
                     or [creates[tid]["ts"]])  # 无成员：用本单 create 时间（原兜底恒为空串）
            items.append((times[0], tid, proj))
    items.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return items


def _task_meta(ctx, tid, project=None):
    """任务档案元信息（状态/来源/登记时间/优先级聚合口径与登记簿一致）。"""
    creates = ctx["creates"]
    status_of = ctx["status_of"]
    attrs = creates[tid]["attrs"]
    members = attrs.get("activities") or []
    phase_entries = (ctx.get("phases_of") or {}).get(tid) or []
    if not members and phase_entries:
        # M2 批2b 双口径：phases 母单无 activities 时成员=阶段子单（聚合口径与登记簿一致）
        members = [e.get("task_id") for e in phase_entries if e.get("task_id")]
    member_statuses = [status_of.get(m, "unknown") for m in members]
    if attrs.get("activities"):
        status_agg = _agg_status_cn(member_statuses)
    elif phase_entries:
        # 方向B：phases 母单卡状态=阶段完成度口径（与 M1 项目卡
        # _project_card_data 同源，承接关口判定真实信号：任一阶段需返工→需返工，不伪进行中）
        status_agg = _agg_status_cn([], [_phase_status_cn(ctx, e) for e in phase_entries])
    elif members:
        status_agg = _agg_status_cn(member_statuses)
    else:
        status_agg = STATUS_CN.get(status_of.get(tid, "unknown"), "未知")
    seen_src, src_list = set(), []
    for m in members:
        if m not in creates:
            continue
        s = channel_display(creates[m]["attrs"].get("source"))
        if s not in seen_src:
            seen_src.add(s)
            src_list.append(s)
    source_agg = "/".join(src_list) if src_list else channel_display(attrs.get("source"))
    times = (sorted(creates[m]["ts"] for m in members if m in creates)
             or [creates[tid]["ts"]])  # 无成员：用本单 create 时间
    t0 = (times[0])[5:16].replace("T", " ")
    prios = [_PRIO_RANK.get(creates[m]["attrs"].get("priority"), 3) for m in members if m in creates]
    prio_cn = _PRIO_CN.get(min(prios) if prios else _PRIO_RANK.get(attrs.get("priority"), 3), "短小")
    project, fix_unverified = _task_project(ctx, tid, attrs)
    # last_ts=本单+成员单在全部流（ingress+项目流）的最后事件 ts
    #（口径与嵌入版块 _embed_last_ts 一致）；time 保留登记时间语义（详情页 kv「登记时间」用）
    return {"status": status_agg, "source": source_agg, "time": t0, "prio": prio_cn,
            "last_ts": _embed_last_ts(ctx, tid),
            "project": project or "未分组", "fix_unverified": fix_unverified,
            "title": attrs.get("title_v2") or ctx["refined_titles"].get(tid) or attrs.get("goal", ""),
            "attrs": attrs, "members": members}


def _traj_nodes(ctx, tid):
    """任务轨迹节点（时间正序）：正式轨迹节点（payload.trajectory）+ 渠道消息记录（payload.activity）。"""
    nodes = list(ctx["trajectory_map"].get(tid) or []) + list(ctx["activity_map"].get(tid) or [])
    nodes.sort(key=lambda n: n.get("ts", ""))
    return nodes


def _render_task_detail_block(ctx, tid, project=None):
    """C 双栏·右栏任务详情：档案 kv 网格 + 完整轨迹时间线（时间正序）+ 独立页面链接。"""
    meta = _task_meta(ctx, tid, project)
    nodes = _traj_nodes(ctx, tid)
    items = []
    for n in nodes:
        at = n.get("actor_type", "")
        ts = (n.get("ts", "") or "")[5:16].replace("T", " ")
        ev = n.get("evidence_ref", "")
        ev_txt = f"（证据：{_esc(ev)}）" if ev else ""
        items.append(
            f'<li title="主体类型：{_esc(at)}｜动作类型：{_esc(n.get("action_type", ""))}">'
            f'<span class="t">{_esc(ts)}</span>'
            f'<span class="c-tag {TRAJ_LABEL_CLS.get(at, "c-tag-sys")}">{_esc(_traj_label(at))}</span>'
            f'<span class="d">{_esc(n.get("summary", ""))}{ev_txt}'
            f'<br><span class="who">执行者：{_esc(_actor_display(n.get("actor")))}</span></span></li>')
    tl_html = "".join(items) or '<li class="empty">暂无轨迹节点</li>'
    proj_fix = ' <span class="c-badge c-b-warn">归属待核</span>' if meta["fix_unverified"] else ""
    return (
        f'<div class="c-detail-head"><b class="c-d-title">{_esc(meta["title"])}</b>'
        f'{_status_badge(meta["status"])}'
        f'<a class="c-open" href="/board-panel/task/{_esc(tid)}" target="_blank">独立页面打开 →</a></div>'
        f'<div class="c-kv">'
        f'<span class="k">工单号</span><span class="v">{_esc(tid)}</span>'
        f'<span class="k">所属项目</span><span class="v">{_esc(meta["project"])}{proj_fix}</span>'
        f'<span class="k">来源渠道</span><span class="v">{_esc(meta["source"])}</span>'
        f'<span class="k">登记时间</span><span class="v">{_esc(meta["time"])}</span>'
        f'<span class="k">优先级</span><span class="v">{_esc(meta["prio"])}</span>'
        f'<span class="k">轨迹条数</span><span class="v">{len(nodes)} 条</span>'
        f'</div>'
        f'{_render_owner_kv(_current_owner(ctx, tid), _participant_actors(ctx, tid), _engine_suggestion(ctx["stream"], tid))}'
        f'{_render_phase_table(ctx, tid)}'
        f'<h3 class="c-tl-h">执行轨迹（{len(nodes)} 条 · 时间正序）</h3>'
        f'<ul class="c-tl">{tl_html}</ul>')


def _render_task_inline_block(ctx, tid):
    """C 双栏·行内展开轻量轨迹（时间 + 文字标签 + 摘要 + 执行者，与详情页同口径）。"""
    nodes = _traj_nodes(ctx, tid)
    if not nodes:
        return '<p class="empty">该任务暂无轨迹节点</p>'
    items = []
    for n in nodes:
        at = n.get("actor_type", "")
        ts = (n.get("ts", "") or "")[5:16].replace("T", " ")
        items.append(
            f'<li><span class="t">{_esc(ts)}</span>'
            f'<span class="c-tag {TRAJ_LABEL_CLS.get(at, "c-tag-sys")}">{_esc(_traj_label(at))}</span>'
            f'<span class="d">{_esc(n.get("summary", "")[:60])}'
            f'<br><span class="who">执行者：{_esc(_actor_display(n.get("actor")))}</span></span></li>')
    return (f'<div class="c-inline-h">执行轨迹（{len(nodes)} 条 · 时间正序）</div>'
            f'<ul class="c-tl">{"".join(items)}</ul>')


# ── 方向B 筛选卡片流（设计基准 direction-B-filter-card-stream.html）──
# 取数口 _build_panel_context 零变化，仅重构渲染模板层。
# 默认活跃视图：完结（聚合词「已完成」）卡 SSR 全量渲染 + data-active=0 + done 类，
# 由 JS 默认隐藏/一键展开；禁用脚本时全量平铺退化可用（搜索全库命中的结构基础）。
_B_DONE_STATUSES = {"已完成", "已归档"}  # _agg_status_cn/STATUS_CN 输出词中的完结态；失败/受阻/需返工不静默藏入折叠区


def _b_card_active(status_cn):
    """方向B活跃判定：聚合状态非完结即活跃（进行中/暂停/已登记/受阻/失败/需返工…）。"""
    return status_cn not in _B_DONE_STATUSES


def _b_abs_ts(ts):
    """卡片时间副行悬浮绝对时间「YYYY-MM-DD HH:MM」；空值如实「—」。"""
    return (ts or "")[:16].replace("T", " ") or "—"


def _b_member_row(ctx, m):
    """母单卡成员明细行（m-detail）：状态徽标 + 标题（goal 有值即用，无值兜底「消息单+短号」）+ 全号可复制。"""
    st_cn = STATUS_CN.get(ctx["status_of"].get(m, "unknown"), "未知")
    attrs = (ctx["creates"].get(m) or {}).get("attrs") or {}
    m_title = attrs.get("goal") or attrs.get("title_v2") or f"消息单 {_short_tid(m)}"
    return (f'<div class="m-row">{_status_badge(st_cn)}'
            f'<span class="m-title" title="{_esc(m_title)}">{_esc(m_title)}</span>'
            f'<code class="tid" data-copy="{_esc(m)}" title="点击复制工单号">{_esc(m)}</code></div>')


def _render_b_card(ctx, tid, proj, meta):
    """方向B任务卡（设计基准 cardHTML 对应 SSR 版）：
    两行标题不截断（-webkit-line-clamp:2）/ 工单号全号等宽+双通道复制 /
    相对+绝对时间副行（SSR 初始绝对时间，JS 刷新相对）/ 项目 tag /
    母单卡负责人行+成员 chips+卡内明细 / 阶段条（phases 母单，零推断）。"""
    title_raw = meta["title"] or tid
    badges, display, _hh = _parse_goal(title_raw)
    title = display if display and display != tid else tid
    active = _b_card_active(meta["status"])
    done_cls = "" if active else " done"
    fix_badge = ('<span class="c-badge c-b-warn">归属待核</span>' if meta["fix_unverified"] else "")
    badge_html = "".join(f'<span class="badge">{_esc(b)}</span> ' for b in badges)
    ts = meta["last_ts"] or ""
    rel_html = (f'<span class="rel" data-ts="{_esc(ts)}" title="{_esc(_b_abs_ts(ts))}">'
                f'{_esc(_fmt_ts(ts))}</span>' if ts else '<span class="rel">—</span>')
    extra = []
    members = _member_tids(ctx, tid)
    if members:
        owner = _current_owner(ctx, tid)
        parts = _participant_actors(ctx, tid)
        owner_txt = _actor_display(owner) if owner else "未记录"
        part_txt = "、".join(_actor_display(a) for a in parts) if parts else "未记录"
        chips = "".join(
            f'<button class="m-chip" data-mem="{_esc(m)}" type="button">'
            f'<span style="opacity:.7">{_esc(STATUS_CN.get(ctx["status_of"].get(m, "unknown"), "未知")[:3])}</span> '
            f'{_esc(_short_tid(m))}</button>' for m in members)
        rows = "".join(_b_member_row(ctx, m) for m in members)
        extra.append(f'<div class="c-owner">母单 · 当前负责人 {_esc(owner_txt)} ｜ 参与者 {_esc(part_txt)}</div>')
        extra.append(f'<div class="members">{chips}</div>')
        extra.append(f'<div class="m-detail" hidden>{rows}</div>')
    phase_entries = (ctx.get("phases_of") or {}).get(tid) or []
    if phase_entries:
        strip_items = [{"phase": e.get("phase", ""), "status": _phase_status_cn(ctx, e)}
                       for e in phase_entries]
        extra.append(_render_phase_strip(strip_items))
    return (
        f'<article class="card{done_cls}" data-tid="{_esc(tid)}" '
        f'data-title="{_esc(title)}" data-project="{_esc(meta["project"])}" '
        f'data-status="{_esc(meta["status"])}" data-active="{1 if active else 0}">'
        f'<div class="c-top"><span class="c-title">'
        f'<a href="/board-panel/task/{_esc(tid)}" title="{_esc(title)}">{_esc(title)}</a>'
        f'{badge_html}{fix_badge}</span>{_status_badge(meta["status"])}</div>'
        f'<div class="c-meta"><span class="ptag">{_esc(meta["project"])}</span>{rel_html}'
        f'<span class="src">来源 {_esc(meta["source"])}</span></div>'
        f'<div class="c-id"><code class="tid" data-copy="{_esc(tid)}" title="点击复制工单号">{_esc(tid)}</code>'
        f'<button class="copy-btn" data-copy="{_esc(tid)}" type="button">复制</button></div>'
        f'{"".join(extra)}</article>')


def _render_b_cards(ctx):
    """方向B卡片流：全部任务级单（含完结）按最近活动倒序 SSR 渲染（设计基准排序口径）。
    完结卡由 JS 默认隐藏（默认活跃视图）；禁用脚本退化全量平铺。"""
    items = []
    for proj in sorted(ctx["v2_groups"]):
        for tid in ctx["v2_groups"][proj]:
            meta = _task_meta(ctx, tid, proj)
            items.append((meta["last_ts"] or meta["time"] or "", tid, proj, meta))
    items.sort(key=lambda x: (x[0], x[1]), reverse=True)
    cards = "".join(_render_b_card(ctx, tid, proj, meta) for _ts, tid, proj, meta in items)
    return (cards
            + '<div class="b-empty" id="b-empty" hidden>无匹配工单——试试清空筛选或换关键词</div>')


def _render_b_tools(ctx):
    """方向B sticky 工具条：44px 搜索框 + 状态 chips（带计数）+ 项目 chips（横滑）
    + 计数行 + 折叠快捷键。chips 服务端渲染计数；初始选中与 JS 默认一致（活跃+全部项目）。"""
    metas = []
    for proj, tids in ctx["v2_groups"].items():
        for tid in tids:
            metas.append(_task_meta(ctx, tid, proj))
    total = len(metas)
    done_n = sum(1 for m in metas if not _b_card_active(m["status"]))
    st_cnt = {}
    for m in metas:
        st_cnt[m["status"]] = st_cnt.get(m["status"], 0) + 1
    order = ["进行中", "暂停(有锚点)", "已登记", "受阻", "失败", "需返工", "已完成"]
    st_chips = [f'<button class="chip on" data-v="活跃" type="button">活跃 <b>{total - done_n}</b></button>',
                f'<button class="chip" data-v="全部" type="button">全部 <b>{total}</b></button>']
    st_chips += [f'<button class="chip" data-v="{_esc(s)}" type="button">{_esc(s)} <b>{st_cnt[s]}</b></button>'
                 for s in order if st_cnt.get(s)]
    st_chips += [f'<button class="chip" data-v="{_esc(s)}" type="button">{_esc(s)} <b>{n}</b></button>'
                 for s, n in sorted(st_cnt.items()) if s not in order]  # 词表演进兜底不丢计数
    proj_cnt = {}
    for m in metas:
        proj_cnt[m["project"]] = proj_cnt.get(m["project"], 0) + 1
    pj_chips = [f'<button class="chip on" data-v="全部" type="button">全部项目 <b>{total}</b></button>']
    pj_chips += [f'<button class="chip" data-v="{_esc(p)}" type="button">{_esc(p)} <b>{proj_cnt[p]}</b></button>'
                 for p in sorted(proj_cnt)]
    return (f'<div class="b-tools">'
            f'<div class="b-search"><input id="b-q" type="search" '
            f'placeholder="搜任务名、工单号、项目…" aria-label="搜索"></div>'
            f'<div class="b-chips" id="b-status">{"".join(st_chips)}</div>'
            f'<div class="b-chips" id="b-proj">{"".join(pj_chips)}</div>'
            f'<div class="b-result"><span id="b-cnt">显示 {total - done_n} / {total} 单</span>'
            f'<button class="b-fold" id="b-fold" type="button">展开已完成/归档（{done_n} 单）</button></div>'
            f'</div>')


def _render_left_panel(ctx):
    """C 双栏·左栏：任务列表（按项目分组）+ 可点击任务行。

    任务行字段：工单号短显 / 任务名 / 登记时间 / 来源 / 状态文字徽标 / 项目。
    状态与轨迹类型一律中文文字标签（零符号编码）。
    M1：项目分组行升格项目卡片（_render_project_card），任务行与交互零变化。
    """
    creates = ctx["creates"]
    items = _task_items(ctx)
    default_tid = items[0][1] if items else None
    rows = []
    for proj in sorted(ctx["v2_groups"]):
        rows.append(_render_project_card(_project_card_data(ctx, proj, ctx["v2_groups"][proj])))
        for tid in ctx["v2_groups"][proj]:
            meta = _task_meta(ctx, tid, proj)
            attrs = meta["attrs"]
            members = meta["members"]
            title = meta["title"].replace("（v2 任务级聚合单）", "").strip()
            hover_goals = "；".join(creates[m]["attrs"].get("goal", "").replace("（v2 任务级聚合单）", "")
                                    for m in members if m in creates)
            hover = f"任务：{attrs.get('title_v2', '')}（{len(members)} 条消息轨迹）成员目标：{hover_goals}"
            traj_nodes = _traj_nodes(ctx, tid)
            if traj_nodes:
                traj_lines = "\n".join(
                    f"[{n.get('actor_type', '')}] {n.get('actor', '')}：{n.get('summary', '')[:40]} "
                    f"证据:{n.get('evidence_ref', '')}" for n in traj_nodes)
                hover += f"\n轨迹时间轴（{len(traj_nodes)} 节点）:\n{traj_lines}"
            traj_badge = f'<span class="c-badge c-b-muted">{len(traj_nodes)} 轨迹</span>' if traj_nodes else ""
            fix_badge = '<span class="c-badge c-b-warn">归属待核</span>' if meta["fix_unverified"] else ""
            sub_line = "<br>" + " ".join(b for b in (traj_badge, fix_badge) if b) if (traj_badge or fix_badge) else ""
            cls = "c-row c-sel" if tid == default_tid else "c-row"
            rows.append(
                f'<tr class="{cls}" data-tid="{_esc(tid)}">'
                f'<td title="工单号: {_esc(tid)}">'
                f'<a href="/board-panel/task/{_esc(tid)}" target="_blank"><b>{_esc(_short_tid(tid))}</b></a></td>'
                f'<td class="b-title" title="{_esc(hover)}">{_esc(title)}{sub_line}</td>'
                f'<td>{_esc(_fmt_ts(meta["last_ts"]))}</td>'
                f'<td>{_esc(meta["source"])}</td>'
                f'<td>{_status_badge(meta["status"])}</td>'
                f'<td>{_esc(proj)}</td>'
                f'</tr>')
    return rows


def _render_right_panel(ctx):
    """C 双栏·右栏：默认选中最新任务的详情（档案 kv 网格 + 完整轨迹时间线）。

    切换用的各任务详情模板另由 _render_task_templates 输出到独立容器——
    模板不能放在右栏容器内：前端切换详情时会整块替换右栏 innerHTML，模板随之被清空。
    """
    items = _task_items(ctx)
    if not items:
        return '<p class="empty">暂无可选任务</p>'
    default_tid, default_proj = items[0][1], items[0][2]
    return _render_task_detail_block(ctx, default_tid, default_proj)


def _render_task_templates(ctx):
    """各任务的详情/行内轨迹模板（前端切换与行内展开的数据源，独立容器存放）。"""
    blocks = []
    for _t0, tid, proj in _task_items(ctx):
        blocks.append(
            f'<template data-tid="{_esc(tid)}" data-kind="detail">'
            f'{_render_task_detail_block(ctx, tid, proj)}</template>'
            f'<template data-tid="{_esc(tid)}" data-kind="inline">'
            f'{_render_task_inline_block(ctx, tid)}</template>')
    return '<div id="c-templates" hidden>' + "".join(blocks) + '</div>'


def _render_trace_section(ctx):
    """历史轨迹区：页尾折叠区「历史轨迹」，内部按项目分组 + 完整行（与主列表同样式）。

    行字段：工单号短显 / 标题 / 登记时间 / 来源 / 状态文字徽标 / 优先级；
    状态三分支：有并入标记 → 「已并入 <母单名>」（点击跳母单详情）；
    无并入标记且已完结 → 按完结状态显示；无并入标记且未完结 → 不许静默留在历史区，
    归入「待核对」分组单独列出交主线核对（测试/演示单豁免：已有测试徽标+灰显自描述）。
    归属：本单归属更正 > 父单（activities_ref / 成员反查）项目 > 归属常量 > 「未归入」；
    痕迹行悬浮含 goal 全文 + 最近 3 条事件摘要（轨迹节点用文字标签，零符号编码）。
    """
    stream, creates, status_of = ctx["stream"], ctx["creates"], ctx["status_of"]
    cmap = ctx["cmap"]
    groups = {}  # 项目 → [行 HTML]
    pending_rows = []  # 待核对：无并入标记且未完结（交主线核对，不与常规历史行混排）
    for tid in ctx["legacy_tids"]:
        info = creates[tid]
        attrs = info["attrs"]
        corrected = cmap.get(tid)
        badges, title_display, replenish_hhmm = _parse_goal(attrs.get("goal", ""))
        if corrected and corrected.get("source"):
            source_final = channel_display(corrected["source"])
        else:
            source_final = channel_display(attrs.get("source"))
        status_cn = STATUS_CN.get(status_of.get(tid, "unknown"), "未知")
        merged_cell = _merged_status_cell(ctx, tid)
        is_test = any(b == "测试" for b in badges) or "-DEMO" in tid  # 测试单灰显判定
        # 三分支：并入单换母单名显示；无并入标记且未完结的归待核对组（单独列出，不静默混排）。
        # 测试/演示单豁免：已有「测试」徽标+灰显自描述，不算静默；待核对组只收真实业务单。
        pending_check = merged_cell is None and status_of.get(tid, "unknown") not in _TERMINAL_STATUSES \
            and not is_test
        # 待核对行状态列统一显示「待核对」标识（原始状态收进悬浮与详情页，避免与主列表进行中混淆）
        if merged_cell:
            status_cell = merged_cell
        elif pending_check:
            status_cell = '<span class="c-badge c-b-warn">待核对</span>'
        else:
            status_cell = _status_badge(status_cn)
        badges_html = "".join(f'<span class="badge">{_esc(b)}</span> ' for b in badges)
        if corrected and corrected.get("new"):
            badges_html += f'<span class="badge">已更正→{_esc(corrected["new"])}</span> '
        if corrected and not corrected.get("source"):
            badges_html += '<span class="badge">来源待核</span> '
        proj_trace, fix_unverified = _history_project(ctx, tid)
        if fix_unverified:
            badges_html += '<span class="c-badge c-b-warn">归属待核</span> '
        mine = events.task_events(stream, tid)
        recent = mine[-3:]

        def _event_line(e):
            pj = e.get('payload') or {}
            tj = pj.get('trajectory')
            if tj:  # 轨迹节点富信息透传（文字标签：主体类型|动作|摘要|证据，零符号编码）
                return f"· [{tj.get('actor_type', '')}|{tj.get('action_type', '')}] {tj.get('summary', '')}（证据: {tj.get('evidence_ref', '—')}）"
            note = pj.get('note') or e.get('reason') or ''
            return f"· {e.get('type')} {e.get('ts', '')[5:16]} {str(note)[:30]}"

        detail_lines = "\n".join(_event_line(e) for e in recent)
        hover_goal = attrs.get("goal", "").replace("（v2 任务级聚合单）", "")
        status_hover = f"原始状态：{status_cn}\n" if pending_check else ""
        detail_hover = f"{status_hover}{hover_goal}\n最近 3 条事件:\n{detail_lines}"
        row_html = (
            f'<tr class="{"q-grey" if is_test else ""}">'
            f'<td title="工单号: {_esc(tid)}">'
            f'<a href="/board-panel/task/{_esc(tid)}" target="_blank"><b>{_esc(_short_tid(tid))}</b></a></td>'
            f'<td class="b-title" title="{_esc(detail_hover)}">{badges_html}{_esc(title_display if len(title_display) <= 28 else title_display[:28] + "…")}</td>'
            f'<td>{_esc(info["ts"][5:16].replace("T", " "))}</td>'
            f'<td>{_esc(source_final)}</td>'
            f'<td>{status_cell}</td>'
            f'<td>{_esc(PRIORITY_CN.get(attrs.get("priority", "short-small"), attrs.get("priority", "—")))}</td>'
            f'</tr>')
        if pending_check:
            pending_rows.append(row_html)
        else:
            groups.setdefault(proj_trace, []).append(row_html)
    rows = []
    # 待核对组置顶：无并入标记且未完结的痕迹单不许静默留在历史区，单独列出交主线核对
    if pending_rows:
        rows.append(f'<tr class="c-group"><th colspan="6">待核对（无并入标记且未完结，共 {len(pending_rows)} 条）</th></tr>')
        rows.extend(pending_rows)
    for bp in sorted(groups):
        traces = groups[bp]
        rows.append(f'<tr class="c-group"><th colspan="6">📁 {_esc(bp)} 轨迹（{len(traces)}）</th></tr>')
        rows.extend(traces)
    total = sum(len(v) for v in groups.values()) + len(pending_rows)
    if not rows:
        return '<p class="empty">暂无历史轨迹</p>'
    # 表头带 scope="col"（列头语义）：历史区自带独立表头，且不与主列表「表头仅 1 次」守卫的字面计数冲突
    return ('<details class="c-hist"><summary>历史轨迹（' + str(total)
            + ' 条 · 按项目分组 · 点击展开查询）</summary>'
            '<table class="c-list c-hist-table"><thead><tr>'
            '<th scope="col">工单号</th><th scope="col">标题</th><th scope="col">登记时间</th>'
            '<th scope="col">来源</th><th scope="col">状态</th><th scope="col">优先级</th>'
            '</tr></thead><tbody>' + "".join(rows) + '</tbody></table></details>')


_JS = """
(function () {
  // 方向B 筛选卡片流：单一状态源 fStatus/fProj/fQ；
  // 搜索词非空时突破状态过滤与折叠限制全库命中；折叠按钮=状态 chips 快捷键（无双态冲突）。
  var fStatus = '活跃', fProj = '全部', fQ = '';
  var cards = Array.prototype.slice.call(document.querySelectorAll('#b-app .card'));
  var cnt = document.getElementById('b-cnt');
  var fold = document.getElementById('b-fold');
  var empty = document.getElementById('b-empty');
  var stBar = document.getElementById('b-status');
  var pjBar = document.getElementById('b-proj');
  var total = cards.length;
  var doneN = cards.filter(function (c) { return c.dataset.active === '0'; }).length;
  function pass(card) {
    var q = fQ.toLowerCase();
    if (q) {
      var hay = (card.dataset.title + ' ' + card.dataset.tid + ' ' + card.dataset.project).toLowerCase();
      return hay.indexOf(q) >= 0;
    }
    if (fProj !== '全部' && card.dataset.project !== fProj) return false;
    if (fStatus === '活跃') return card.dataset.active === '1';
    if (fStatus !== '全部') return card.dataset.status === fStatus;
    return true;
  }
  function render() {
    var shown = 0;
    cards.forEach(function (card) {
      var ok = pass(card);
      card.classList.toggle('hide', !ok);
      if (ok) shown++;
    });
    if (cnt) cnt.textContent = '显示 ' + shown + ' / ' + total + ' 单';
    if (empty) empty.hidden = shown > 0;
    if (fold) fold.textContent = (fStatus === '全部') ? '收起已完成/归档（' + doneN + ' 单）'
                                                      : '展开已完成/归档（' + doneN + ' 单）';
  }
  function setOn(bar, btn) {
    Array.prototype.slice.call(bar.querySelectorAll('.chip')).forEach(function (c) {
      c.classList.toggle('on', c === btn);
    });
  }
  if (stBar) stBar.addEventListener('click', function (ev) {
    var b = ev.target.closest('.chip'); if (!b) return;
    fStatus = b.dataset.v; setOn(stBar, b); render();
  });
  if (pjBar) pjBar.addEventListener('click', function (ev) {
    var b = ev.target.closest('.chip'); if (!b) return;
    fProj = b.dataset.v; setOn(pjBar, b); render();
  });
  var q = document.getElementById('b-q');
  if (q) q.addEventListener('input', function () { fQ = this.value.trim(); render(); });
  if (fold) fold.addEventListener('click', function () {
    fStatus = (fStatus === '全部') ? '活跃' : '全部';
    if (stBar) setOn(stBar, stBar.querySelector('[data-v="' + fStatus + '"]'));
    render();
  });
  // 工单号复制（双通道：clipboard API + execCommand 回退；code.tid 与 copy-btn 共用 data-copy）
  document.addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-copy]');
    if (!b) return;
    copyText(b.dataset.copy);
    ev.stopPropagation();
  });
  // 成员 chip → 卡内明细展开/收起（不冒泡进卡片跳详情）
  document.addEventListener('click', function (ev) {
    var m = ev.target.closest('[data-mem]');
    if (!m) return;
    var card = m.closest('.card');
    var det = card ? card.querySelector('.m-detail') : null;
    if (det) det.hidden = !det.hidden;
    ev.stopPropagation();
  });
  // 卡片点击 → 任务详情页（复制/成员/链接不冒泡）
  cards.forEach(function (card) {
    card.addEventListener('click', function (ev) {
      if (ev.target.closest('[data-copy],[data-mem],a')) return;
      window.location.href = '/board-panel/task/' + card.dataset.tid;
    });
  });
  // 相对时间副行：data-ts 刷新为「X 前」，title 悬浮保留绝对时间
  function relTime(ts) {
    if (!ts) return '';
    var t = new Date(ts).getTime();
    if (isNaN(t)) return '';
    var d = Math.max(0, Date.now() - t) / 1000;
    if (d < 60) return '刚刚';
    if (d < 3600) return Math.floor(d / 60) + ' 分钟前';
    if (d < 86400) return Math.floor(d / 3600) + ' 小时前';
    if (d < 86400 * 30) return Math.floor(d / 86400) + ' 天前';
    return ts.slice(5, 10);
  }
  Array.prototype.slice.call(document.querySelectorAll('.rel[data-ts]')).forEach(function (el) {
    var r = relTime(el.dataset.ts);
    if (r) el.textContent = r;
  });
  function copyText(s) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(s).catch(function () { fallbackCopy(s); });
    } else fallbackCopy(s);
  }
  function fallbackCopy(s) {
    var ta = document.createElement('textarea');
    ta.value = s; ta.style.cssText = 'position:fixed;opacity:0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch (e) {}
    document.body.removeChild(ta);
  }
  render();
})();
"""


def render_html():
    """登记簿整页（方向B 筛选卡片流，）+ 路由决策日志版块。

    设计基准：登记簿交互优化设计稿（方向B 筛选卡片流）
    （）。结构：sticky 工具条（44px 搜索 + 状态 chips 带计数
    + 项目 chips 横滑）→ 卡片流网格（默认活跃视图：完结卡 SSR 全量渲染由 JS 默认隐藏，
    一键展开；禁用脚本退化全量平铺）→ 历史轨迹折叠区（结构不动）→ ② 路由决策日志。
    取数口 _build_panel_context 零变化；宿主 CLI 四子命令签名零变化（index.js 不改不重启）。
    旧 C 双栏渲染函数（_render_left_panel/_render_right_panel/_render_task_templates）
    本体保留不删（可回退编排，与 ③④ 函数同款策略），不再被本页调用。"""
    snap = load_snapshot()
    ctx = _build_panel_context()
    tools = _render_b_tools(ctx)
    cards = _render_b_cards(ctx)
    trace = _render_trace_section(ctx)
    router = _render_router_section()
    subtitle = '<span class="c-note">（筛选卡片流：默认活跃视图，搜索全库命中；消息轨迹折叠可溯源）</span>'
    return f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>任务登记簿</title>
<style>
{_CSS}
</style></head><body><div class="wrap">
<h1>任务登记簿 <span class="c-sub">方向B 筛选卡片流 · 手机优先搜索直达，卡片自带完整上下文</span></h1>
<div class="banner">实时直读事件记录簿（含测试与补录数据） · 数据更新至 {_esc(_fmt_generated(snap["generatedAt"]))}</div>
<section>
<h2>① 任务登记簿{subtitle}</h2>
{tools}
<div class="b-grid" id="b-app">
{cards}
</div>
<div class="c-trace">{trace}</div>
</section>
<section><h2>② 路由决策日志</h2>{router}</section>
<footer>任务台账 · panel.py · 接口形态与 board-watermark 对齐（loadSnapshot/renderHtml/renderEmbeddedSection）</footer>
</div>
<script>
{_JS}
</script></body></html>"""


def render_files(outdir):
    """CLI 落盘：整页+内嵌片段（宿主静态挂载/缓存场景）。"""
    import guarded_io
    os.makedirs(outdir, exist_ok=True)
    index = os.path.join(outdir, "index.html")
    embed = os.path.join(outdir, "embed.html")
    guarded_io.guarded_write(index, render_html(), kind="generic")
    guarded_io.guarded_write(embed, render_embedded_section(), kind="generic")
    return {"index": index, "embed": embed}


def _find_task_project(task_id, prefer="ingress"):
    """工单 → 所在流名（ 同源修复）：prefer 流命中即返回；
    否则全流反查（create 所在流优先，兑底任一事件所在流）。取不到返回 None。
    背景：项目流单 create 与 ingress 零交集，详情页固定 ingress 取数会把
    12-07/08 活跃单判成 404。"""
    candidates = [prefer] + [p for p in events.all_projects() if p != prefer]
    fallback = None
    for pid in candidates:
        try:
            stream = events.load_stream(pid)
        except Exception:
            continue
        for e in stream:
            if e.get("task_id") != task_id:
                continue
            if e.get("type") == "create":
                return pid
            fallback = fallback or pid
    return fallback


def render_task_detail(task_id, project_id="ingress"):
    """任务详情视图（A 案）：任务头+完整轨迹时间轴（五类着色）+成员消息痕迹。

    新增函数（不改写 render_html 既有逻辑——防再犯约束①）。
    返回 (html, status_code)。未知工单返回 (404 提示页, 404)。
    project_id 缺省命中失败时全流反查所在流（项目流单可见）。
    """
    import trajectory_cli as tc

    if not events.task_events(events.load_stream(project_id), task_id):
        found = _find_task_project(task_id, project_id)
        if found:
            project_id = found
    stream = events.load_stream(project_id)
    if not events.task_events(stream, task_id):
        page_html = (f'<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8"><title>工单不存在</title>'
                f'<style>body{{background:#0d1017;color:#ff8a96;font:16px sans-serif;padding:40px}}</style></head>'
                f'<body><h1>404 — 工单 {html.escape(str(task_id))} 不存在</h1>'
                f'<p><a href="/board-panel" style="color:#7fb3ff">← 返回任务面板</a></p></body></html>')
        return page_html, 404

    info = events.task_view(project_id, task_id)
    attrs = info["attributes"]
    status_cn = STATUS_CN.get(info["status"], info["status"])
    prio = PRIORITY_CN.get(attrs.get("priority") or attrs.get("classification") or "—",
                           attrs.get("priority") or "—")
    src = channel_display(attrs.get("source", "—"))
    created = next((e["ts"] for e in info["events"] if e["type"] == "create"), "—")

    # 轨迹时间轴（五类着色+证据引用+时间正序）
    timeline = tc.trajectory_timeline(project_id, task_id)
    icon_color = {"用户指令": ("★", "#ffd700"), "编排决策": ("●", "#7fb3ff"),
                  "执行交付": ("▶", "#6fe0a8"), "质量关卡": ("■", "#ff8a96"),
                  "状态流转": ("○", "#8b98a9")}
    traj_nodes = []
    for n in timeline:
        icon, color = icon_color.get(n.get("actor_type", ""), ("○", "#8b98a9"))
        ev = n.get("evidence_ref", "")
        ev_html = f' <span class="traj-ev">{_esc(ev)}</span>' if ev else ""
        traj_nodes.append(
            f'<div class="traj-node"><span class="traj-icon" style="color:{color}">{icon}</span>'
            f' [{_esc(n.get("actor_type", ""))}] 执行者 {_esc(_actor_display(n.get("actor")))}：'
            f'{_esc(n.get("summary", "")[:50])}{ev_html}'
            f'<span class="traj-ts"> {_esc(n.get("ts", ""))}</span></div>')
    traj_html = "".join(traj_nodes) or '<p class="empty">暂无轨迹节点</p>'

    # 成员消息痕迹（成员单均已并入本单：状态标签换「已并入 <母单名>」，与历史区三分支同口径，
    # 不再显示成员单自身迁移前的旧生命周期状态）
    activities = attrs.get("activities") or []
    parent_name = attrs.get("title_v2") or attrs.get("goal") or task_id
    member_rows = []
    for m in activities:
        member_rows.append(f'<div class="member">📍 {_esc(m)} <span class="tag">已并入 {_esc(parent_name)}</span></div>')
    members_section = "".join(member_rows) or '<p class="empty">无成员消息单</p>'
    # 当前负责人区（ 三行口径）：当前负责人+参与执行者+引擎建议，与右栏详情一致
    _acts = _handler_actors_from_stream(stream, [task_id] + list(activities))
    owner_txt, part_txt, sug_txt = _owner_texts(
        _current_owner_from_stream(stream, [task_id] + list(activities)),
        [a for a in _acts if a.lower() not in _SYSTEM_ACTORS],
        _engine_suggestion(stream, task_id))
    # M2 批2b 双口径：phases 母单追加阶段×负责人一览表（无 phases 零变化，与右栏同函数）
    phase_entries = _latest_phases_snapshot(stream, task_id, attrs)
    phase_table = ""
    if phase_entries:
        _sub_status = {e.get("task_id"): events.derive_status(stream, e.get("task_id"))
                       for e in phase_entries if e.get("task_id")}
        phase_table = _render_phase_table({"stream": stream, "status_of": _sub_status,
                                           "phases_of": {task_id: phase_entries}}, task_id)

    css = """
body{margin:0;background:#f5f6f8;color:#1a1d21;font:14px/1.7 -apple-system,"PingFang SC",sans-serif}
.wrap{max-width:900px;margin:0 auto;padding:24px 16px 40px}
h1{color:#111827;font-size:22px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-all}
h2{color:#1f2937;font-size:16px;margin:18px 0 8px}
.status-badge{display:inline-block;border-radius:4px;padding:1px 9px;font-size:12px;font-weight:600;background:#dcfce7;color:#15803d;white-space:nowrap}
.status-badge.c-b-doing{background:#dbeafe;color:#1d4ed8}
.status-badge.c-b-warn{background:#fee2e2;color:#b91c1c}
.status-badge.c-b-muted{background:#f3f4f6;color:#4b5563}
.traj-node{padding:8px 0;border-bottom:1px dashed #e5e7eb}
.traj-icon{font-size:16px;margin-right:8px}
.traj-ev{color:#9ca3af;font-size:12px}
.traj-ts{color:#6b7280;font-size:11px;margin-left:8px;font-variant-numeric:tabular-nums}
.member{padding:4px 0}
.tag{display:inline-block;border-radius:4px;padding:0 8px;font-size:11px;background:#e0e7ff;color:#4338ca}
section.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px 18px;margin-bottom:14px;box-shadow:0 1px 3px rgba(0,0,0,.05)}
.ptag{background:#eef2ff;color:#4338ca;border-radius:4px;padding:0 7px;font-size:11px;white-space:nowrap}
.meta-line{color:#6b7280;font-size:12px;margin-top:4px}
a{color:#1d4ed8;text-decoration:none}
a:hover{text-decoration:underline}
.empty{color:#9ca3af;font-style:italic}
"""

    badge_cls = {"已完成": "", "已通过": "", "已归档": "c-b-muted", "进行中": "c-b-doing",
                 "已派单": "c-b-doing", "排队中": "c-b-doing", "失败": "c-b-warn",
                 "受阻": "c-b-warn", "需返工": "c-b-warn", "已终止": "c-b-warn",
                 "降级": "c-b-warn", "暂停(有锚点)": "c-b-warn"}.get(status_cn, "c-b-muted")

    page = (f'<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{_esc(task_id)} 详情</title>'
            f'<style>{css}</style></head><body><div class="wrap">'
            f'<section class="card">'
            f'<h1>{_esc(task_id)}</h1>'
            f'<p><span class="status-badge {badge_cls}">{_esc(status_cn)}</span> '
            f'<span class="ptag">{_esc(info.get("project") or "未分组")}</span> '
            f'<span class="meta-line">{_esc(prio)} | {_esc(src)} | 登记于 {_esc(created[:10])}</span></p>'
            f'<h2>目标</h2><p>{_esc(attrs.get("goal", "—"))}</p>'
            f'<h2>当前负责人</h2>'
            f'<p><b>当前负责人：</b>{_esc(owner_txt)}<br>'
            f'<b>参与执行者：</b>{_esc(part_txt)}<br>'
            f'<b>引擎建议：</b>{_esc(sug_txt)}</p>'
            f'</section>'
            f'<section class="card">'
            f'<h2>轨迹时间轴</h2><div class="traj">{traj_html}</div>'
            f'<h2>成员消息痕迹</h2>{members_section}'
            f'{phase_table}'
            f'<p style="margin-top:24px"><a href="/board-panel">← 返回任务登记簿</a></p>'
            f'</section>'
            f'</div></body></html>')
    return page, 200


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="任务面板渲染")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("render", help="渲染落盘（index.html+embed.html）")
    td = sub.add_parser("task-detail", help="任务详情页 HTML → stdout")
    td.add_argument("--task", required=True, help="工单号")
    rp.add_argument("--outdir", required=True)
    sub.add_parser("html-stdout", help="整页 HTML → stdout")
    sub.add_parser("embed-stdout", help="内嵌片段 → stdout")
    sub.add_parser("snapshot-stdout", help="快照 JSON → stdout")
    args = ap.parse_args(argv)
    if args.cmd == "render":
        print(json.dumps(render_files(args.outdir), ensure_ascii=False))
    elif args.cmd == "task-detail":
        sys.stdout.write(render_task_detail(args.task)[0])
    elif args.cmd == "html-stdout":
        sys.stdout.write(render_html())
    elif args.cmd == "embed-stdout":
        sys.stdout.write(render_embedded_section())
    elif args.cmd == "snapshot-stdout":
        print(json.dumps(load_snapshot(), ensure_ascii=False))


if __name__ == "__main__":
    import sys
    main()


def _trajectory_html(project_id, ticket_id, creates):
    """轨迹时间轴 HTML（F7+：主体五类着色/按时间正序/每节点带 evidence）。"""
    import trajectory_cli as tc
    timeline = tc.trajectory_timeline(project_id, ticket_id)
    if not timeline:
        return ""
    icon_color = {"用户指令": ("★", "#ffd700"), "编排决策": ("●", "#7fb3ff"),
                  "执行交付": ("▶", "#6fe0a8"), "质量关卡": ("■", "#ff8a96"),
                  "状态流转": ("○", "#8b98a9")}
    nodes = []
    for n in timeline:
        icon, color = icon_color.get(n["actor_type"], ("○", "#8b98a9"))
        ev = n.get("evidence_ref", "")
        ev_html = f' <code>{_esc(ev)}</code>' if ev else ""
        nodes.append(f'<div class="traj-node" style="color:{color}">'
                     f'{icon} [{_esc(n["actor_type"])}] {_esc(n["actor"])}：{_esc(n["summary"][:40])}{ev_html}'
                     f'<span class="traj-ts"> {_esc(n["ts"][5:16])}</span></div>')
    return ('<details class="q-traj"><summary>轨迹（' + str(len(timeline)) + '）</summary>'
            + "".join(nodes) + '</details>')


def status_of_lookup(project_id, task_id):
    try:
        return events.derive_status(events.load_stream(project_id), task_id)
    except Exception:
        return "unknown"
