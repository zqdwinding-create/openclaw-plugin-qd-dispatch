/**
 * openclaw-sdk.d.ts — 宿主 SDK 类型桩（仅声明用）。
 * openclaw 为 peer 依赖，由运行宿主（Gateway）在加载时提供实际模块（实测：宿主供 SDK，
 * 插件目录不装 openclaw 副本，避免版本倾斜与安全扫描问题）。此处只做最小类型声明以便 tsc 通过。
 */
declare module "openclaw/plugin-sdk/plugin-entry" {
  export function definePluginEntry(entry: any): any;
}
