#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""workitems.py — 存量任务索引导入（配套兼容层）。

将存量 md 工单（frontmatter: status/type/claimed_by/resolution）转换为
统一事件（create/claim/deliver+verdict）写入事件记录簿；只读解析，源文件不动。
task_id 规则：WI-<文件名大写去扩展>（幂等去重依赖 create 语义）。
"""
import glob
import os
import re

try:
    from path_constants import LEGACY_ITEMS_DIR
except ImportError:
    LEGACY_ITEMS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "data", "legacy", "workitems")

WORKITEMS_DIR = os.environ.get("WORKITEMS_DIR", LEGACY_ITEMS_DIR)


def import_workitems(items_dir=WORKITEMS_DIR, project_id="legacy", dry_run=False, events_mod=None):
    """解析存量 md → 统一事件流。dry_run=True 时只解析不写入（返回转换预览）。"""
    import json
    ev = events_mod
    if ev is None:
        import events as ev
    from datetime import datetime
    results = []
    for path in sorted(glob.glob(os.path.join(items_dir, "*.md"))):
        fname = os.path.basename(path)
        if not re.match(r"\d{2}-[a-z0-9-]+\.md", fname):
            continue
        text = open(path, encoding="utf-8").read()
        fm = {}
        m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        if m:
            try:
                import yaml
                fm = yaml.safe_load(m.group(1)) or {}
            except Exception:
                fm = {}
        tid = "WI-" + fname[:-3].upper()
        status = str(fm.get("status") or "open")
        claimed = str(fm.get("claimed_by") or "").strip()
        resolution = str(fm.get("resolution") or "").strip()
        events_out = [{"type": "create", "actor": claimed or "legacy",
                       "payload": {"attributes": {"goal": fname, "source": "legacy-import",
                                                  "type": fm.get("type") or "",
                                                  "priority": "short-small"}}}]
        if claimed:
            events_out.append({"type": "claim", "actor": claimed, "payload": {}})
        if status in ("resolved", "done") and resolution:
            events_out.append({"type": "deliver", "actor": claimed or "legacy",
                               "payload": {"note": resolution[:80]}})
            events_out.append({"type": "verdict", "actor": "legacy",
                               "payload": {"passed": True, "note": resolution[:80]}})
        results.append({"task_id": tid, "source_file": fname, "original_status": status,
                        "events": events_out, "import_status": "converted" if not dry_run else "dry-run"})
        if not dry_run:
            if not ev.task_events(ev.load_stream(project_id), tid):
                first = events_out[0]
                ev.create_task(project_id, tid, first["payload"]["attributes"], actor=first["actor"])
            for e in events_out[1:]:
                try:
                    ev.append_event(project_id, tid, e["type"], e["actor"], payload=e["payload"])
                except ev.LedgerError:
                    pass  # 已到等价状态（重复导入幂等）
    return results


if __name__ == "__main__":
    import sys
    print(json.dumps(import_workitems(dry_run=True), ensure_ascii=False, indent=1))
