import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// manifest 零配置化红线（工单交付物②）：路径类配置删除，页面服务配置可选。
const manifest = JSON.parse(
  readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "openclaw.plugin.json"), "utf8"),
);

describe("openclaw.plugin.json（v0.2.0 零配置化）", () => {
  it("id 与入口一致；activation onStartup；工具契约保持", () => {
    expect(manifest.id).toBe("qd-dispatch");
    expect(manifest.activation).toEqual({ onStartup: true });
    expect(manifest.contracts.tools).toContain("qd_dispatch");
  });

  it("版本升至 0.2.0", () => {
    expect(manifest.version).toBe("0.2.0");
  });

  it("路径类配置已删除：无 ledgerCliDir / pythonBin（自包含化红线）", () => {
    const props = manifest.configSchema.properties;
    expect(props.ledgerCliDir).toBeUndefined();
    expect(props.pythonBin).toBeUndefined();
  });

  it("保留闸门行为配置 + 新增 dataDir/panelPort（均可选，零配置可装）", () => {
    const props = manifest.configSchema.properties;
    expect(Object.keys(props).sort()).toEqual(
      ["actor", "dataDir", "defaultTargetAgent", "dispatchTimeoutMs", "ledgerProject", "panelPort", "redactPatterns"].sort(),
    );
    expect(manifest.configSchema.additionalProperties).toBe(false);
    expect(props.dataDir.type).toBe("string");
    expect(props.panelPort.type).toBe("number");
  });
});
