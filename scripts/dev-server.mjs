#!/usr/bin/env node
/**
 * gis-console-web 开发服务守护进程
 *
 * - 启动 Vite 开发服务（默认 http://127.0.0.1:5173，strictPort）
 * - 监听 src/、index.html、vite/tailwind/postcss/tsconfig/package.json、.env*，
 *   代码保存后防抖 350ms 自动重启 Vite 进程
 * - Vite 异常退出时自动拉起
 *
 * 日志：logs/dev-server.log
 * PID ：logs/dev-server.pid（Vite 子进程）、logs/dev-supervisor.pid（守护进程）
 *
 * 手动停止：taskkill /PID <logs/dev-supervisor.pid 中的值> /T /F
 */
import { spawn, spawnSync } from 'node:child_process'
import {
  appendFileSync,
  closeSync,
  existsSync,
  mkdirSync,
  openSync,
  watch,
  writeFileSync,
} from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const logsDir = path.join(root, 'logs')
mkdirSync(logsDir, { recursive: true })
const logFile = path.join(logsDir, 'dev-server.log')
const childPidFile = path.join(logsDir, 'dev-server.pid')
const supervisorPidFile = path.join(logsDir, 'dev-supervisor.pid')

const HOST = process.env.DEV_HOST || '127.0.0.1'
const PORT = String(process.env.DEV_PORT || '5173')
const VITE_BIN = path.join(root, 'node_modules', 'vite', 'bin', 'vite.js')
const RESTART_DEBOUNCE_MS = 350
const CRASH_RESTART_DELAY_MS = 1200
const KILL_FALLBACK_MS = 2500

function log(message) {
  try {
    appendFileSync(logFile, `[${new Date().toISOString()}] [supervisor] ${message}\n`)
  } catch {
    /* 日志失败不影响守护逻辑 */
  }
}

if (!existsSync(VITE_BIN)) {
  log(`vite not found at ${VITE_BIN}, run pnpm install first`)
  process.stderr.write(`vite not found at ${VITE_BIN}\n`)
  process.exit(1)
}

writeFileSync(supervisorPidFile, String(process.pid))

let child = null
let stopping = false
let intentionalKill = false
let debounceTimer = null
let crashTimer = null
let startedAt = 0
let restartCount = 0

function spawnVite() {
  crashTimer = null
  if (stopping) return
  const fd = openSync(logFile, 'a')
  try {
    appendFileSync(
      logFile,
      `\n[${new Date().toISOString()}] [supervisor] starting vite on http://${HOST}:${PORT}\n`,
    )
    child = spawn(
      process.execPath,
      [VITE_BIN, '--host', HOST, '--port', PORT, '--strictPort'],
      {
        cwd: root,
        env: { ...process.env, FORCE_COLOR: '0' },
        stdio: ['ignore', fd, fd],
        windowsHide: true,
      },
    )
  } finally {
    closeSync(fd)
  }

  const thisChild = child
  startedAt = Date.now()
  intentionalKill = false
  writeFileSync(childPidFile, String(thisChild.pid))
  log(`vite started pid=${thisChild.pid} on http://${HOST}:${PORT} (restart #${restartCount})`)

  thisChild.on('error', (err) => log(`vite spawn error: ${err.message}`))
  thisChild.on('exit', (code, signal) => {
    if (child === thisChild) child = null
    log(
      `vite exited pid=${thisChild.pid} code=${code} signal=${signal} uptime=${Date.now() - startedAt}ms`,
    )
    if (stopping) return
    if (intentionalKill) {
      intentionalKill = false
      spawnVite()
      return
    }
    log(`vite exited unexpectedly, restarting in ${CRASH_RESTART_DELAY_MS}ms`)
    crashTimer = setTimeout(() => {
      crashTimer = null
      spawnVite()
    }, CRASH_RESTART_DELAY_MS)
  })
}

function killChild(reason) {
  if (!child) return
  intentionalKill = true
  restartCount += 1
  const victim = child
  log(`restarting vite (${reason}) pid=${victim.pid}`)

  // 若优雅终止在宽限期内未生效，则强制结束整个进程树（按 pid 精确匹配）。
  const fallback = setTimeout(() => {
    try {
      spawnSync('taskkill', ['/PID', String(victim.pid), '/T', '/F'], {
        windowsHide: true,
        stdio: 'ignore',
      })
    } catch {
      /* ignore */
    }
  }, KILL_FALLBACK_MS)
  fallback.unref?.()
  victim.once('exit', () => clearTimeout(fallback))
  try {
    victim.kill()
  } catch (err) {
    log(`kill failed: ${err.message}`)
  }
}

function scheduleRestart(reason) {
  if (stopping) return
  clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => {
    debounceTimer = null
    if (stopping) return
    if (child) {
      killChild(reason)
    } else {
      clearTimeout(crashTimer)
      crashTimer = null
      spawnVite()
    }
  }, RESTART_DEBOUNCE_MS)
}

const IGNORED_FILE = /(\.tmpdir(\/|$)|\.tmp$|\.swp$|\.swx$|\.crswap$|~$)/i
const ROOT_TRIGGER_FILES = new Set([
  'index.html',
  'vite.config.ts',
  'vite.config.js',
  'tailwind.config.js',
  'postcss.config.js',
  'package.json',
  'tsconfig.json',
  'tsconfig.app.json',
  'tsconfig.node.json',
])

const watchers = []
function addWatcher(target, recursive, isRelevant) {
  if (!existsSync(target)) return
  try {
    const watcher = watch(target, { recursive }, (eventType, filename) => {
      const name = filename ? String(filename).replace(/\\/g, '/') : ''
      if (IGNORED_FILE.test(name)) return
      if (isRelevant && !isRelevant(name)) return
      const rel = name ? path.posix.join(path.relative(root, target).replace(/\\/g, '/'), name) : target
      scheduleRestart(`${eventType} ${rel}`)
    })
    watcher.on('error', (err) => log(`watcher error ${target}: ${err.message}`))
    watchers.push(watcher)
  } catch (err) {
    log(`watch failed ${target}: ${err.message}`)
  }
}

addWatcher(path.join(root, 'src'), true)
addWatcher(root, false, (name) => ROOT_TRIGGER_FILES.has(name) || /^\.env(\.|$)/.test(name))
addWatcher(path.join(root, 'public'), true)

function shutdown(signal) {
  if (stopping) return
  stopping = true
  clearTimeout(debounceTimer)
  clearTimeout(crashTimer)
  for (const watcher of watchers) {
    try {
      watcher.close()
    } catch {
      /* ignore */
    }
  }
  log(`received ${signal}, shutting down`)
  const victim = child
  const finish = () => {
    try {
      writeFileSync(childPidFile, '')
    } catch {
      /* ignore */
    }
    process.exit(0)
  }
  if (!victim) {
    finish()
    return
  }
  victim.once('exit', finish)
  try {
    victim.kill()
  } catch {
    finish()
  }
  setTimeout(finish, 3000).unref()
}

process.on('SIGINT', () => shutdown('SIGINT'))
process.on('SIGTERM', () => shutdown('SIGTERM'))
process.on('SIGBREAK', () => shutdown('SIGBREAK'))
process.on('uncaughtException', (err) => log(`uncaughtException: ${err.stack || err.message}`))
process.on('unhandledRejection', (reason) => log(`unhandledRejection: ${String(reason)}`))

log(`supervisor started pid=${process.pid} root=${root}`)
spawnVite()
