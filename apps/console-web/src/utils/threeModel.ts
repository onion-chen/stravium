/**
 * Three.js 模型加载/统计工具（v1.6 Three 预览工作台专用）。
 *
 * 该模块与 Vue 无关：按 URL 扩展名选择 loader，把不同格式统一包装成
 * `THREE.Group`，并负责材质适配、包围盒/相机适配计算、统计与资源释放。
 */
import * as THREE from 'three'
import { FBXLoader } from 'three/examples/jsm/loaders/FBXLoader.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { MTLLoader } from 'three/examples/jsm/loaders/MTLLoader.js'
import { OBJLoader } from 'three/examples/jsm/loaders/OBJLoader.js'
import { PLYLoader } from 'three/examples/jsm/loaders/PLYLoader.js'
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js'
import { getLayerAuthHeaderRecord, layerFetch } from '@/utils/layerAuth'

export const THREE_MODEL_FORMATS = ['glb', 'gltf', 'obj', 'fbx', 'stl', 'ply'] as const
export type ThreeModelFormat = (typeof THREE_MODEL_FORMATS)[number]

/** 支持格式的展示文案（错误态/HUD 复用） */
export const THREE_MODEL_FORMATS_LABEL = '.glb / .gltf / .obj / .fbx / .stl / .ply'

export type ThreeModelErrorCode =
  | 'unsupported-format'
  | 'empty-url'
  | 'http-404'
  | 'http'
  | 'network'
  | 'parse'
  | 'draco'
  | 'ktx2'
  | 'webgl'
  | 'load'

export interface ThreeModelStats {
  vertices: number
  triangles: number
  meshCount: number
  materialCount: number
  animationCount: number
  animationNames: string[]
}

export interface ThreeModelBounds {
  size: THREE.Vector3
  radius: number
  /** 居中后包围盒底部 y 坐标（网格/坐标轴摆放位置） */
  bottomY: number
}

export interface CameraFit {
  distance: number
  near: number
  far: number
  minDistance: number
  maxDistance: number
}

export interface ThreeModelLoadResult {
  format: ThreeModelFormat
  /** 统一包装后的 Group：模型已居中、材质已适配、统计已完成 */
  root: THREE.Group
  animations: THREE.AnimationClip[]
  stats: ThreeModelStats
}

export interface LoadThreeModelOptions {
  /** 主文件下载进度（0-100；total 未知时为 null） */
  onProgress?: (percent: number | null) => void
  /** 竞态保护：加载完成后若已过期（切换图层/卸载），直接释放并返回 null */
  isStale?: () => boolean
}

export class ThreeModelLoadError extends Error {
  readonly code: ThreeModelErrorCode

  constructor(code: ThreeModelErrorCode, message: string) {
    super(message)
    this.name = 'ThreeModelLoadError'
    this.code = code
  }
}

export function createEmptyStats(): ThreeModelStats {
  return {
    vertices: 0,
    triangles: 0,
    meshCount: 0,
    materialCount: 0,
    animationCount: 0,
    animationNames: [],
  }
}

/** 取 URL 的 pathname（忽略 query 与 hash；兼容相对/绝对/代理路径） */
export function extractModelPathname(url: string): string {
  const raw = (url || '').trim()
  if (!raw) return ''
  try {
    return new URL(raw, 'http://localhost').pathname
  } catch {
    const withoutQuery = raw.split('#')[0].split('?')[0]
    return withoutQuery.replace(/^[a-z][a-z0-9+.-]*:\/\/[^/]*/i, '')
  }
}

/**
 * 按 URL pathname 的扩展名识别模型格式（大小写不敏感，忽略 query/hash）。
 * 不支持的扩展名返回 null。
 */
export function detectModelFormat(url: string): ThreeModelFormat | null {
  let pathname = extractModelPathname(url)
  if (!pathname) return null
  try {
    pathname = decodeURIComponent(pathname)
  } catch {
    // 非法转义时按原样判断
  }
  pathname = pathname.replace(/\/+$/, '').toLowerCase()
  const match = /\.([a-z0-9]+)$/.exec(pathname)
  if (!match) return null
  const ext = match[1]
  return (THREE_MODEL_FORMATS as readonly string[]).includes(ext) ? (ext as ThreeModelFormat) : null
}

/** 从 URL 中提取扩展名（仅用于错误提示） */
export function extractModelExtension(url: string): string {
  let pathname = extractModelPathname(url)
  try {
    pathname = decodeURIComponent(pathname)
  } catch {
    // ignore
  }
  const match = /\.([a-z0-9]+)\/?$/i.exec(pathname)
  return match ? match[1].toLowerCase() : ''
}

/** 默认材质：STL/PLY 等无材质几何体使用；DoubleSide + 适中金属度/粗糙度保证室内无环境贴图也可见 */
export function createFallbackMaterial(options: { vertexColors?: boolean } = {}): THREE.MeshStandardMaterial {
  return new THREE.MeshStandardMaterial({
    color: options.vertexColors ? 0xffffff : 0xb9c7d9,
    metalness: 0.12,
    roughness: 0.58,
    side: THREE.DoubleSide,
    vertexColors: Boolean(options.vertexColors),
  })
}

function normalizeMaterial(material: THREE.Material): void {
  const mat = material as THREE.Material & {
    side?: THREE.Side
    metalness?: number
    roughness?: number
    envMapIntensity?: number
    shininess?: number
  }
  // 模型可能由单面片构成；预览统一双面，避免背面消失。
  if ('side' in mat) mat.side = THREE.DoubleSide
  // 无环境贴图时高金属度 PBR 会发黑：压低金属度并保留一定高光。
  if (typeof mat.metalness === 'number' && typeof mat.roughness === 'number') {
    mat.metalness = Math.min(Math.max(mat.metalness, 0), 0.35)
    mat.roughness = Math.min(Math.max(mat.roughness, 0.35), 1)
    if (typeof mat.envMapIntensity === 'number') mat.envMapIntensity = 1
  }
  // Phong（OBJ/FBX 默认）高光过强时收敛，避免塑料感过重。
  if (typeof mat.shininess === 'number') {
    mat.shininess = Math.min(Math.max(mat.shininess, 8), 48)
  }
  mat.needsUpdate = true
}

function meshMaterialList(mesh: THREE.Mesh): THREE.Material[] {
  const material = mesh.material as THREE.Material | THREE.Material[] | undefined | null
  if (!material) return []
  return Array.isArray(material) ? material.filter(Boolean) : [material]
}

/**
 * 遍历模型（含非 Mesh 对象），补齐缺失材质、计算缺失法线并适配材质参数。
 * 返回去重后的材质数量。
 */
export function normalizeModelObject(root: THREE.Object3D): { materialCount: number } {
  const seenMaterials = new Set<THREE.Material>()
  const meshes: THREE.Mesh[] = []
  root.traverse((object) => {
    if ((object as THREE.Mesh).isMesh) meshes.push(object as THREE.Mesh)
  })

  for (const mesh of meshes) {
    const geometry = mesh.geometry as THREE.BufferGeometry | undefined
    if (geometry && typeof geometry.getAttribute === 'function') {
      const position = geometry.getAttribute('position')
      const normal = geometry.getAttribute('normal')
      if (position && !normal) {
        // PLY 等格式可能不带法线；缺少法线时 PBR 光照会发黑。
        try {
          geometry.computeVertexNormals()
        } catch {
          // 非法几何体交由渲染阶段处理（保持可观察的错误/空模型表现）
        }
      }
    }

    if (!mesh.material) {
      const hasVertexColors = Boolean(geometry?.getAttribute?.('color'))
      mesh.material = createFallbackMaterial({ vertexColors: hasVertexColors })
    }

    for (const material of meshMaterialList(mesh)) {
      if (!material || (material as THREE.Material).isMaterial === false) continue
      if (!seenMaterials.has(material)) {
        seenMaterials.add(material)
        normalizeMaterial(material)
      }
    }
  }

  return { materialCount: seenMaterials.size }
}

/**
 * 统计模型：顶点数 = position.count 之和；三角面数按索引/非索引（及 InstancedMesh）处理。
 */
export function collectModelStats(
  root: THREE.Object3D,
  animations: readonly THREE.AnimationClip[] = [],
): ThreeModelStats {
  let vertices = 0
  let triangles = 0
  let meshCount = 0
  const materials = new Set<THREE.Material>()

  root.traverse((object) => {
    const mesh = object as THREE.Mesh & { isInstancedMesh?: boolean; count?: number }
    if (!mesh.isMesh) return
    meshCount += 1

    const instanceCount =
      mesh.isInstancedMesh && typeof mesh.count === 'number' && mesh.count > 0 ? mesh.count : 1
    const geometry = mesh.geometry as THREE.BufferGeometry | undefined
    if (geometry && typeof geometry.getAttribute === 'function') {
      const position = geometry.getAttribute('position')
      if (position && Number.isFinite(position.count)) {
        vertices += Math.max(0, Math.floor(position.count)) * instanceCount
      }
      const index = typeof geometry.getIndex === 'function' ? geometry.getIndex() : null
      let faceCount = 0
      if (index && Number.isFinite(index.count)) {
        faceCount = Math.floor(index.count / 3)
      } else if (position && Number.isFinite(position.count)) {
        faceCount = Math.floor(position.count / 3)
      }
      triangles += Math.max(0, faceCount) * instanceCount
    }

    const material = mesh.material as THREE.Material | THREE.Material[] | undefined | null
    if (Array.isArray(material)) {
      for (const item of material) if (item) materials.add(item)
    } else if (material) {
      materials.add(material)
    }
  })

  const animationNames = animations.map((clip, index) => {
    const name = typeof clip.name === 'string' ? clip.name.trim() : ''
    return name || `动画 ${index + 1}`
  })

  return {
    vertices,
    triangles,
    meshCount,
    materialCount: materials.size,
    animationCount: animations.length,
    animationNames,
  }
}

/** 把模型包围盒中心平移到世界原点，返回居中后的尺寸/半径/底部位置。 */
export function centerModelAtOrigin(root: THREE.Object3D): ThreeModelBounds {
  const FALLBACK: ThreeModelBounds = {
    size: new THREE.Vector3(1, 1, 1),
    radius: 1,
    bottomY: -0.5,
  }
  try {
    root.updateMatrixWorld(true)
    const box = new THREE.Box3().setFromObject(root)
    if (box.isEmpty()) return FALLBACK
    const center = box.getCenter(new THREE.Vector3())
    if (![center.x, center.y, center.z].every((value) => Number.isFinite(value))) return FALLBACK

    root.position.x -= center.x
    root.position.y -= center.y
    root.position.z -= center.z
    root.updateMatrixWorld(true)

    const centeredBox = new THREE.Box3().setFromObject(root)
    if (centeredBox.isEmpty()) return FALLBACK
    const size = centeredBox.getSize(new THREE.Vector3())
    const sphere = new THREE.Sphere()
    centeredBox.getBoundingSphere(sphere)
    const radius =
      Number.isFinite(sphere.radius) && sphere.radius > 0
        ? sphere.radius
        : Math.max(size.x, size.y, size.z, 1)
    const bottomY = Number.isFinite(centeredBox.min.y) ? centeredBox.min.y : -size.y / 2
    return { size, radius, bottomY }
  } catch {
    return FALLBACK
  }
}

/**
 * 透视相机 FOV 45° 下让包围球完整入镜的相机距离（同时考虑横/纵向视野）。
 * 返回距离、near/far 以及 OrbitControls 缩放范围。
 */
export function computeCameraFit(radius: number, aspect: number, fovDeg = 45, padding = 1.3): CameraFit {
  const r = Number.isFinite(radius) && radius > 0 ? radius : 1
  const safeAspect = Number.isFinite(aspect) && aspect > 0 ? aspect : 1
  const vFov = THREE.MathUtils.degToRad(fovDeg)
  const hFov = 2 * Math.atan(Math.tan(vFov / 2) * safeAspect)
  const distance = Math.max(r / Math.sin(vFov / 2), r / Math.sin(hFov / 2)) * padding
  const near = Math.max(r * 0.01, 0.001)
  const far = Math.max(distance + r * 4, r * 20)
  return {
    distance,
    near,
    far,
    minDistance: Math.max(r * 0.25, 0.005),
    maxDistance: Math.max(distance * 8, r * 12),
  }
}

/** 把任意正数向上取整到 1 / 2 / 2.5 / 5 × 10^n，用于网格尺寸 */
export function niceGridSize(value: number): number {
  const v = Number.isFinite(value) && value > 0 ? value : 10
  const exponent = Math.floor(Math.log10(v))
  const pow = 10 ** exponent
  const n = v / pow
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10
  return step * pow
}

function shortenDetail(detail: string, max = 160): string {
  const clean = detail.replace(/\s+/g, ' ').trim()
  if (!clean) return ''
  return clean.length > max ? `${clean.slice(0, max)}…` : clean
}

/** 把 loader / 网络 / 解析错误转换成面向用户的中文错误（errorCode 便于测试与 UI 分支）。 */
export function resolveThreeModelError(
  error: unknown,
  url?: string,
): { code: ThreeModelErrorCode; message: string } {
  if (error instanceof ThreeModelLoadError) {
    return { code: error.code, message: error.message }
  }
  const detail =
    error instanceof Error
      ? error.message || error.name
      : typeof error === 'string'
        ? error
        : error && typeof error === 'object' && 'message' in error
          ? String((error as { message?: unknown }).message ?? '')
          : ''

  const lower = detail.toLowerCase()

  if (lower.includes('dracoloader') || lower.includes('draco')) {
    return {
      code: 'draco',
      message: '该模型使用了 Draco 压缩，当前预览暂不支持 Draco 解码，请改用未压缩的 glTF/GLB 模型。',
    }
  }
  if (lower.includes('ktx2')) {
    return {
      code: 'ktx2',
      message: '该模型使用了 KTX2 压缩纹理，当前预览暂不支持，请改用标准贴图的模型。',
    }
  }
  if (lower.includes('meshopt')) {
    return {
      code: 'parse',
      message: '该模型使用了 Meshopt 压缩，当前预览暂不支持，请改用未压缩的模型。',
    }
  }
  if (lower.includes('unsupported asset') || lower.includes('gltf versions')) {
    return { code: 'parse', message: '模型解析失败：仅支持 glTF 2.0 模型，请重新导出后再试。' }
  }

  // 注意：错误详情里包含请求 URL（http://host:port/...），不能直接用 /http\D{0,6}(\d{3})/
  // 之类的宽泛规则，否则会把 "http://127" 误判成状态码；这里只认明确的 HTTP 状态表达。
  let status: number | null = null
  for (const pattern of [
    /responded with\s+(\d{3})/i,
    /status(?:\s*code)?\s*[:=]?\s*(\d{3})/i,
    /\bHTTP(?:\s+status)?\s*[:=]?\s*(\d{3})\b/i,
  ]) {
    const match = pattern.exec(detail)
    if (match) {
      const parsed = Number(match[1])
      if (parsed >= 100 && parsed <= 599) {
        status = parsed
        break
      }
    }
  }
  if (status === 404) {
    return {
      code: 'http-404',
      message: '模型加载失败：模型文件不存在或尚未发布（HTTP 404），请确认服务地址后重试。',
    }
  }
  if (status === 403) {
    return { code: 'http', message: '模型加载失败：没有访问该模型的权限（HTTP 403），请联系管理员开通权限后重试。' }
  }
  if (status !== null && status >= 400) {
    const suffix = status >= 500 ? '模型服务暂时不可用' : '模型服务返回错误'
    return { code: 'http', message: `模型加载失败：${suffix}（HTTP ${status}），请稍后重试。` }
  }

  if (
    lower.includes('failed to fetch') ||
    lower.includes('networkerror') ||
    lower.includes('load failed') ||
    lower.includes('network request failed') ||
    lower.includes('err_')
  ) {
    return {
      code: 'network',
      message: '模型加载失败：网络异常或模型服务不可用，请检查网络后重试。',
    }
  }
  if (lower.includes('timeout') || lower.includes('timed out')) {
    return { code: 'network', message: '模型加载失败：请求超时，请检查网络后重试。' }
  }
  // GLTFLoader 对外部 .bin/贴图失败只抛 "Failed to load buffer ..."，不携带状态码
  if (
    lower.includes('failed to load buffer') ||
    lower.includes('failed to load texture') ||
    lower.includes('failed to load image') ||
    lower.includes('couldn\'t load')
  ) {
    return {
      code: 'load',
      message:
        '模型加载失败：模型依赖的外部资源（如 .bin / 贴图）无法加载，请检查文件是否完整或地址是否可访问。',
    }
  }
  if (
    lower.includes('json') ||
    lower.includes('unexpected token') ||
    lower.includes('unexpected end') ||
    lower.includes('malformed') ||
    lower.includes('invalid gltf') ||
    lower.includes('invalid typed array') ||
    lower.includes('buffer length') ||
    lower.includes('parse')
  ) {
    return {
      code: 'parse',
      message: '模型解析失败：文件内容不是有效的模型数据（可能已损坏或与扩展名不匹配）。',
    }
  }

  const ext = url ? extractModelExtension(url) : ''
  const suffix = shortenDetail(detail)
  return {
    code: 'load',
    message: suffix
      ? `模型加载失败${ext ? `（.${ext}）` : ''}：${suffix}`
      : `模型加载失败${ext ? `（.${ext}）` : ''}，请检查模型文件后重试。`,
  }
}

/** 不支持的格式错误（供组件直接使用） */
export function buildUnsupportedFormatMessage(url: string): string {
  const ext = extractModelExtension(url)
  return ext
    ? `暂不支持「.${ext}」格式的模型，支持 ${THREE_MODEL_FORMATS_LABEL}。`
    : `无法识别模型格式（地址缺少扩展名），支持 ${THREE_MODEL_FORMATS_LABEL}。`
}

function toPercent(event: ProgressEvent): number | null {
  if (event && typeof event.total === 'number' && event.total > 0 && typeof event.loaded === 'number') {
    return Math.max(0, Math.min(100, Math.round((event.loaded / event.total) * 100)))
  }
  return null
}

/**
 * 为 Three.js Loader 附加当前登录态的 Bearer 请求头。
 * 仅当本地存在有效登录令牌时附加，否则保持加载器原有行为。
 */
function applyLayerAuth(loader: {
  setRequestHeader: (requestHeader: Record<string, string>) => unknown
}): void {
  const headers = getLayerAuthHeaderRecord()
  if (Object.keys(headers).length > 0) loader.setRequestHeader(headers)
}

/** 尝试加载 OBJ 同目录同名 .mtl（可选，失败不影响模型主体） */
async function tryLoadObjMaterials(url: string): Promise<MTLLoader.MaterialCreator | null> {
  try {
    const target = new URL(url, window.location.origin)
    if (!/\.obj$/i.test(target.pathname)) return null
    target.pathname = target.pathname.replace(/\.obj$/i, '.mtl')
    target.search = ''
    target.hash = ''
    const loader = new MTLLoader()
    applyLayerAuth(loader)
    const creator = await loader.loadAsync(target.toString())
    // 注意：MTLLoader.parse 之后 materialsInfo 才有内容，materials 需 preload() 后才创建
    if (!creator || !creator.materialsInfo || Object.keys(creator.materialsInfo).length === 0) {
      return null
    }
    creator.preload()
    if (!creator.materials || Object.keys(creator.materials).length === 0) return null
    return creator
  } catch {
    // MTL 是可选增强：404 / 解析失败时保持 OBJ 默认材质
    return null
  }
}

async function loadGltf(
  url: string,
  onProgress: (percent: number | null) => void,
  onMainProgress: (percent: number | null) => void,
): Promise<{ root: THREE.Object3D; animations: THREE.AnimationClip[] }> {
  const loader = new GLTFLoader()
  applyLayerAuth(loader)
  const gltf = await loader.loadAsync(url, (event) => {
    const percent = toPercent(event)
    onProgress(percent)
    onMainProgress(percent)
  })
  return { root: gltf.scene, animations: gltf.animations ?? [] }
}

async function loadFbx(
  url: string,
  onProgress: (percent: number | null) => void,
): Promise<{ root: THREE.Object3D; animations: THREE.AnimationClip[] }> {
  const loader = new FBXLoader()
  applyLayerAuth(loader)
  const object = await loader.loadAsync(url, (event) => onProgress(toPercent(event)))
  const animations = (object as THREE.Group & { animations?: THREE.AnimationClip[] }).animations ?? []
  return { root: object, animations }
}

async function loadObj(
  url: string,
): Promise<{ root: THREE.Object3D; animations: THREE.AnimationClip[] }> {
  // OBJ 与可选 MTL 并行获取；MTL 失败只是少一层材质，不阻塞模型。
  const [response, materials] = await Promise.all([layerFetch(url), tryLoadObjMaterials(url)])
  if (!response.ok) {
    throw new Error(
      `fetch for "${url}" responded with ${response.status}: ${response.statusText}`,
    )
  }
  const text = await response.text()
  const loader = new OBJLoader()
  if (materials) loader.setMaterials(materials)
  return { root: loader.parse(text), animations: [] }
}

async function loadStl(
  url: string,
  onProgress: (percent: number | null) => void,
): Promise<{ root: THREE.Object3D; animations: THREE.AnimationClip[] }> {
  const loader = new STLLoader()
  applyLayerAuth(loader)
  const geometry = await loader.loadAsync(url, (event) => onProgress(toPercent(event)))
  const mesh = new THREE.Mesh(geometry, createFallbackMaterial())
  mesh.name = 'STLModel'
  return { root: mesh, animations: [] }
}

async function loadPly(
  url: string,
  onProgress: (percent: number | null) => void,
): Promise<{ root: THREE.Object3D; animations: THREE.AnimationClip[] }> {
  const loader = new PLYLoader()
  applyLayerAuth(loader)
  const geometry = await loader.loadAsync(url, (event) => onProgress(toPercent(event)))
  const hasVertexColors = Boolean(geometry.getAttribute('color'))
  const mesh = new THREE.Mesh(geometry, createFallbackMaterial({ vertexColors: hasVertexColors }))
  mesh.name = 'PLYModel'
  return { root: mesh, animations: [] }
}

/**
 * 按扩展名加载模型：
 * - glb/gltf → GLTFLoader（外部 .bin/贴图按 URL 相对解析）
 * - fbx → FBXLoader；obj → OBJLoader（可选同目录同名 .mtl）；stl → STLLoader；ply → PLYLoader
 * 统一包装到 Group、居中、适配材质并统计。过期结果会被释放并返回 null。
 */
export async function loadThreeModel(
  url: string,
  options: LoadThreeModelOptions = {},
): Promise<ThreeModelLoadResult | null> {
  const { onProgress, isStale } = options
  const format = detectModelFormat(url)
  if (!format) throw new ThreeModelLoadError('unsupported-format', buildUnsupportedFormatMessage(url))

  const progress = (percent: number | null) => {
    try {
      onProgress?.(percent)
    } catch {
      // 进度回调异常不应中断加载
    }
  }
  let mainProgress = 0
  const onMainProgress = (percent: number | null) => {
    if (percent !== null) mainProgress = percent
  }
  const report = (percent: number | null) => {
    progress(percent === null ? (mainProgress > 0 ? mainProgress : null) : percent)
  }

  let loaded: { root: THREE.Object3D; animations: THREE.AnimationClip[] }
  switch (format) {
    case 'glb':
    case 'gltf':
      loaded = await loadGltf(url, report, onMainProgress)
      break
    case 'fbx':
      loaded = await loadFbx(url, report)
      break
    case 'obj':
      loaded = await loadObj(url)
      break
    case 'stl':
      loaded = await loadStl(url, report)
      break
    case 'ply':
      loaded = await loadPly(url, report)
      break
    default:
      throw new ThreeModelLoadError('unsupported-format', buildUnsupportedFormatMessage(url))
  }

  const group = new THREE.Group()
  group.name = 'ThreeWorkbenchModel'
  const source = loaded.root
  group.add(source)
  const animations = Array.isArray(loaded.animations) ? loaded.animations : []

  if (isStale?.()) {
    disposeObject3D(group)
    return null
  }

  normalizeModelObject(group)
  const stats = collectModelStats(group, animations)
  stats.animationCount = animations.length

  return { format, root: group, animations, stats }
}

function disposeMaterial(material: THREE.Material, textures: Set<THREE.Texture>): void {
  try {
    const record = material as unknown as Record<string, unknown>
    for (const key of Object.keys(record)) {
      const value = record[key]
      if (value && typeof value === 'object' && (value as THREE.Texture).isTexture) {
        textures.add(value as THREE.Texture)
      }
      if (key === 'uniforms' && value && typeof value === 'object') {
        for (const uniform of Object.values(value as Record<string, { value?: unknown }>)) {
          const uniformValue = uniform?.value
          if (uniformValue && typeof uniformValue === 'object' && (uniformValue as THREE.Texture).isTexture) {
            textures.add(uniformValue as THREE.Texture)
          }
        }
      }
    }
  } catch {
    // 忽略异常的材质字段
  }
}

/**
 * 释放模型树：geometry / material / material 上挂载的 texture、InstancedMesh 缓冲、
 * SkinnedMesh 骨架（如支持）一并清理。可安全重复调用。
 */
export function disposeObject3D(root: THREE.Object3D | null | undefined): void {
  if (!root) return
  const geometries = new Set<THREE.BufferGeometry>()
  const materials = new Set<THREE.Material>()
  const textures = new Set<THREE.Texture>()

  try {
    root.traverse((object) => {
      const mesh = object as THREE.Mesh & {
        isInstancedMesh?: boolean
        isSkinnedMesh?: boolean
        skeleton?: { dispose?: () => void }
        geometry?: THREE.BufferGeometry
        material?: THREE.Material | THREE.Material[]
      }
      if (mesh.geometry) geometries.add(mesh.geometry)
      const material = mesh.material
      if (Array.isArray(material)) {
        for (const item of material) if (item) materials.add(item)
      } else if (material) {
        materials.add(material)
      }
      if (mesh.isSkinnedMesh && mesh.skeleton && typeof mesh.skeleton.dispose === 'function') {
        try {
          mesh.skeleton.dispose()
        } catch {
          // ignore
        }
      }
      if (mesh.isInstancedMesh && typeof (mesh as unknown as { dispose?: () => void }).dispose === 'function') {
        try {
          ;(mesh as unknown as { dispose: () => void }).dispose()
        } catch {
          // ignore
        }
      }
    })
  } catch {
    // 遍历失败时仍尽量清理 root 自身
  }

  for (const material of materials) {
    disposeMaterial(material, textures)
  }
  for (const geometry of geometries) {
    try {
      geometry.dispose()
    } catch {
      // ignore
    }
  }
  for (const texture of textures) {
    try {
      texture.dispose()
    } catch {
      // ignore
    }
  }
  for (const material of materials) {
    try {
      material.dispose()
    } catch {
      // ignore
    }
  }
  try {
    root.removeFromParent()
    root.clear()
  } catch {
    // ignore
  }
}
