import { describe, it, expect } from "vitest";
import { resolvePluginPaths, resolveDataDir } from "./panel-paths.js";

describe("panel-paths.resolvePluginPaths", () => {
  it("从插件根定位 engine 自包含组件（工单验收：路径全部相对插件根）", () => {
    const p = resolvePluginPaths("/plugins/qd");
    expect(p.pluginRoot).toBe("/plugins/qd");
    expect(p.engineDir).toBe("/plugins/qd/engine");
    expect(p.qdharnessDir).toBe("/plugins/qd/engine/qdharness");
    expect(p.panelEntryPy).toBe("/plugins/qd/engine/panel_entry.py");
    expect(p.panelPy).toBe("/plugins/qd/engine/qdharness/panel.py");
    expect(p.statusCliPy).toBe("/plugins/qd/engine/qdharness/status_cli.py");
  });

  it("defaultDataDir = 插件内 data/（新机器缺省数据根）", () => {
    expect(resolvePluginPaths("/plugins/qd").defaultDataDir).toBe("/plugins/qd/data");
  });

  it("resolveDataDir：缺省用插件内 data/；显式 dataDir 覆盖优先（本机兼容真实台账）", () => {
    const p = resolvePluginPaths("/plugins/qd");
    expect(resolveDataDir(p)).toBe("/plugins/qd/data");
    expect(resolveDataDir(p, "  ")).toBe("/plugins/qd/data");
    expect(resolveDataDir(p, "/real/demo-data")).toBe("/real/demo-data");
  });
});
