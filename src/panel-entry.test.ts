import { describe, it, expect } from "vitest";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const run = promisify(execFile);
// 测试定位真实插件根：src/*.test.ts → 上级即插件根（拷贝场景同构）。
const pluginRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const panelEntryPy = path.join(pluginRoot, "engine", "panel_entry.py");

const CREATE_EVENT = {
  event_id: "e-TEST-ENTRY-001-1",
  task_id: "TEST-ENTRY-001",
  seq: 1,
  ts: "2026-12-09T16:00:00",
  actor: "test:panel-entry",
  from_status: null,
  to_status: "registered",
  type: "create",
  payload: {
    attributes: {
      source: "Test",
      goal: "panel_entry dataDir 覆盖实证单",
      priority: "short-small",
      project: "演示流",
    },
  },
  checkpoint_ref: null,
  reason: null,
};

function makeDataDir(withEvent: boolean): string {
  const dir = mkdtempSync(path.join(tmpdir(), "qd-panel-entry-"));
  if (withEvent) {
    mkdirSync(path.join(dir, "task-events"), { recursive: true });
    writeFileSync(
      path.join(dir, "task-events", "演示流.jsonl"),
      JSON.stringify(CREATE_EVENT) + "\n",
    );
  }
  return dir;
}

describe("engine/panel_entry.py（python3 实测；无 python3 环境由集成阶段兜底）", () => {
  it("空数据目录 snapshot-stdout → 合法 JSON 快照", async () => {
    const dataDir = makeDataDir(false);
    const { stdout } = await run(
      "python3",
      [panelEntryPy, "--data-dir", dataDir, "--", "snapshot-stdout"],
      { timeout: 30_000, maxBuffer: 8 * 1024 * 1024 },
    );
    const snap = JSON.parse(stdout);
    expect(snap && typeof snap === "object").toBe(true);
  });

  it("--data-dir 覆盖生效：临时事件工单出现在快照（本机读真实台账的等价机制）", async () => {
    const dataDir = makeDataDir(true);
    const { stdout } = await run(
      "python3",
      [panelEntryPy, "--data-dir", dataDir, "--", "snapshot-stdout"],
      { timeout: 30_000, maxBuffer: 8 * 1024 * 1024 },
    );
    expect(stdout).toContain("TEST-ENTRY-001");
  });

  it("空数据 html-stdout 渲染完整 HTML 页", async () => {
    const dataDir = makeDataDir(false);
    const { stdout } = await run(
      "python3",
      [panelEntryPy, "--data-dir", dataDir, "--", "html-stdout"],
      { timeout: 30_000, maxBuffer: 8 * 1024 * 1024 },
    );
    expect(stdout).toMatch(/<!DOCTYPE html>/);
  });

  it("task-detail 对存在工单渲染详情页；不存在工单输出 404 页", async () => {
    const dataDir = makeDataDir(true);
    const { stdout } = await run(
      "python3",
      [panelEntryPy, "--data-dir", dataDir, "--", "task-detail", "--task", "TEST-ENTRY-001"],
      { timeout: 30_000, maxBuffer: 8 * 1024 * 1024 },
    );
    expect(stdout).toContain("TEST-ENTRY-001");
    expect(stdout).toContain("轨迹时间轴");

    const missing = await run(
      "python3",
      [panelEntryPy, "--data-dir", dataDir, "--", "task-detail", "--task", "TEST-不存在-无此单"],
      { timeout: 30_000, maxBuffer: 8 * 1024 * 1024 },
    );
    expect(missing.stdout).toContain("工单不存在");
  });
});
