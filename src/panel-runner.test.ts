import { describe, expect, it } from "vitest";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildPanelEntryArgs, makePanelRunner, makePythonProbe } from "./panel-runner.js";

const DEPS = {
  pythonBin: "python3",
  // 真实子进程用例指向真实 engine/panel_entry.py（src/ 上级即插件根，与编译后定位同构）
  panelEntryPy: path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "engine", "panel_entry.py"),
  dataDir: "/plugins/qd/data",
};

describe("panel-runner.buildPanelEntryArgs", () => {
  it("基础组装：panel_entry.py --data-dir <D> -- <panel 参数>", () => {
    expect(buildPanelEntryArgs(DEPS, ["html-stdout"])).toEqual([
      DEPS.panelEntryPy,
      "--data-dir",
      "/plugins/qd/data",
      "--",
      "html-stdout",
    ]);
  });

  it("configDir 可选插入（-- 与 panel 参数之前）", () => {
    expect(buildPanelEntryArgs({ ...DEPS, configDir: "/cfg" }, ["task-detail", "--task", "ING-1"])).toEqual([
      DEPS.panelEntryPy,
      "--data-dir",
      "/plugins/qd/data",
      "--config-dir",
      "/cfg",
      "--",
      "task-detail",
      "--task",
      "ING-1",
    ]);
  });
});

describe("panel-runner.makePanelRunner（真实子进程）", () => {
  it("pythonBin 不存在 → python-missing（降级页触发源）", async () => {
    const r = await makePanelRunner({ ...DEPS, pythonBin: "definitely-not-python3-xyz" })(["html-stdout"]);
    expect(r.kind).toBe("python-missing");
  });

  it("真实 python3 + 真实空临时 data 目录 → snapshot ok（自动建档目录）", async () => {
    const probe = await makePythonProbe("python3")();
    if (!probe) return; // 无 python3 环境跳过（集成阶段兜底）
    const r = await makePanelRunner({ ...DEPS, dataDir: mkdtempSync(path.join(tmpdir(), "qd-runner-empty-")) })(["snapshot-stdout"]);
    expect(r.kind).toBe("ok");
    expect(JSON.parse((r as { kind: "ok"; stdout: string }).stdout)).toBeTypeOf("object");
  }, 30_000);
});
