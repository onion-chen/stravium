/**
 * 将 Cesium 运行时静态资源（Workers / Assets / ThirdParty / Widgets）复制到 public/cesium。
 *
 * Cesium Viewer 通过 window.CESIUM_BASE_URL = '/cesium/' 读取这些静态文件；
 * JS 内核由 Vite 对动态 import('cesium') 做按需拆包，首屏不加载三维引擎。
 */
import { cpSync, existsSync, mkdirSync, rmSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const source = path.join(root, 'node_modules', 'cesium', 'Build', 'Cesium')
const target = path.join(root, 'public', 'cesium')
const directories = ['Workers', 'Assets', 'ThirdParty', 'Widgets']

if (!existsSync(source)) {
  console.error('[copy-cesium-assets] 未找到 node_modules/cesium/Build/Cesium，请先安装 cesium 依赖')
  process.exit(1)
}

mkdirSync(target, { recursive: true })
for (const directory of directories) {
  const from = path.join(source, directory)
  const to = path.join(target, directory)
  if (!existsSync(from)) {
    console.error(`[copy-cesium-assets] 缺少 Cesium 静态目录: ${from}`)
    process.exit(1)
  }
  rmSync(to, { recursive: true, force: true })
  cpSync(from, to, { recursive: true })
}
console.log(`[copy-cesium-assets] 已同步 Cesium 静态资源到 ${path.relative(root, target)}`)
