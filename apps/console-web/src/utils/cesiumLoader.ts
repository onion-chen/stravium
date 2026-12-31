/**
 * Cesium 按需加载器：
 * - 只在进入 3D（Cesium）视图时才动态 import('cesium')，避免首屏包体膨胀；
 * - 在 Cesium 模块求值前设置 window.CESIUM_BASE_URL，指向 public/cesium 下的 Workers/Assets/Widgets。
 */
export type CesiumModule = typeof import('cesium')

let cesiumPromise: Promise<CesiumModule> | null = null

export function loadCesium(): Promise<CesiumModule> {
  if (!cesiumPromise) {
    if (typeof window !== 'undefined') {
      ;(window as unknown as { CESIUM_BASE_URL?: string }).CESIUM_BASE_URL = '/cesium/'
    }
    cesiumPromise = import('cesium')
  }
  return cesiumPromise
}
