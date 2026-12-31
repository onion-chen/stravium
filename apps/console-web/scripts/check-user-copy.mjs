#!/usr/bin/env node
/**
 * 用户可见文案内部术语扫描。
 *
 * 规则来源：根 AGENTS.md / DESIGN.md 要求用户界面与错误文案使用大白话，
 * 不暴露 metaJson、style_json、styleVersion、Mapnik XML、RustFS、heavy 队列 等内部术语。
 *
 * 只检查面向用户的文本：
 * - .vue 模板中的文本节点、用户可见属性（title / aria-label / placeholder 等）与模板表达式字符串；
 * - .vue <script> 与 .ts 中的中文字符串字面量（注释与标识符不检查）。
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse as parseSfc } from 'vue/compiler-sfc'
import ts from 'typescript'

const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const DEFAULT_TARGET = path.join(APP_ROOT, 'src')

const RULES = [
  { name: 'metaJson / meta_json', pattern: /meta_?json/i },
  { name: 'style_json', pattern: /style_?json/i },
  { name: 'styleVersion / style_version', pattern: /style_?version/i },
  { name: 'Mapnik XML', pattern: /mapnik\s*xml/i },
  { name: 'RustFS', pattern: /rustfs/i },
  { name: 'heavy 队列', pattern: /heavy\s*队列/i },
]

const USER_VISIBLE_ATTRS = new Set([
  'title',
  'aria-label',
  'placeholder',
  'alt',
  'label',
  'description',
  'hint',
  'content',
  'message',
  'caption',
  'subtitle',
  'text',
  'tooltip',
])

const AST = {
  ELEMENT: 1,
  TEXT: 2,
  INTERPOLATION: 5,
  ATTRIBUTE: 6,
  DIRECTIVE: 7,
}

const HAN_RE = /[\u4e00-\u9fff]/

/** @type {{ file: string, line: number, column: number, rule: string, snippet: string }[]} */
const findings = []
let scannedFiles = 0

function collectTargetFiles(target) {
  const stat = fs.statSync(target)
  if (stat.isFile()) return [target]
  const files = []
  for (const entry of fs.readdirSync(target, { withFileTypes: true })) {
    const full = path.join(target, entry.name)
    if (entry.isDirectory()) {
      if (entry.name === 'node_modules' || entry.name === '__tests__') continue
      files.push(...collectTargetFiles(full))
    } else if (
      /\.(vue|ts)$/.test(entry.name) &&
      !/\.(spec|test)\.ts$/.test(entry.name) &&
      !entry.name.endsWith('.d.ts')
    ) {
      files.push(full)
    }
  }
  return files
}

function lineColFromIndex(text, index) {
  let line = 1
  let lastBreak = -1
  for (let i = 0; i < index && i < text.length; i += 1) {
    if (text.charCodeAt(i) === 10) {
      line += 1
      lastBreak = i
    }
  }
  return { line, column: index - lastBreak }
}

function checkText(file, line, column, text) {
  if (!text || !text.trim()) return
  for (const rule of RULES) {
    const match = rule.pattern.exec(text)
    if (!match) continue
    const compact = text.replace(/\s+/g, ' ').trim()
    findings.push({
      file,
      line,
      column: column + (match.index ?? 0),
      rule: rule.name,
      snippet: compact.length > 96 ? `${compact.slice(0, 96)}…` : compact,
    })
  }
}

/**
 * 用 TypeScript AST 提取字符串字面量，自动跳过注释与标识符/属性访问。
 * @param {string} source 待解析源码
 * @param {string} fileName 用于解析的文件名
 * @param {(value: string, sourceOffset: number) => void} onString
 */
function collectTsStringLiterals(source, fileName, onString) {
  if (!source.trim()) return
  const sourceFile = ts.createSourceFile(
    fileName,
    source,
    ts.ScriptTarget.Latest,
    true,
    fileName.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )
  const stringKinds = new Set([
    ts.SyntaxKind.StringLiteral,
    ts.SyntaxKind.NoSubstitutionTemplateLiteral,
    ts.SyntaxKind.TemplateHead,
    ts.SyntaxKind.TemplateMiddle,
    ts.SyntaxKind.TemplateTail,
  ])
  function visit(node) {
    if (stringKinds.has(node.kind)) {
      const value = node.text
      if (typeof value === 'string' && value.trim()) {
        onString(value, node.getStart(sourceFile))
      }
      // 模板字面量插值表达式内的字符串由子节点继续访问
    }
    ts.forEachChild(node, visit)
  }
  visit(sourceFile)
}

function scanScriptText(file, source, fullSource) {
  collectTsStringLiterals(source, file, (value, sourceOffset) => {
    if (!HAN_RE.test(value)) return
    const { line, column } = lineColFromIndex(fullSource, sourceOffset)
    checkText(file, line, column, value)
  })
}

function scanTemplateExpression(file, expression, fullSource, offsetBase) {
  if (!expression || !expression.trim()) return
  const wrapped = `(${expression})`
  collectTsStringLiterals(wrapped, `${file}.template.ts`, (value, wrappedOffset) => {
    if (!value.trim()) return
    // 去掉包裹前缀 "(" 的 1 个偏移
    const absoluteOffset = offsetBase + Math.max(0, wrappedOffset - 1)
    const { line, column } = lineColFromIndex(fullSource, absoluteOffset)
    checkText(file, line, column, value)
  })
}

function scanVueTemplate(file, fullSource, template) {
  const ast = template.ast
  if (!ast) return

  function walk(node) {
    if (!node || typeof node !== 'object') return

    if (node.type === AST.TEXT && typeof node.content === 'string') {
      const start = node.loc?.start
      if (start) checkText(file, start.line, start.column ?? 1, node.content)
    } else if (node.type === AST.INTERPOLATION) {
      const exp = node.content?.content
      if (typeof exp === 'string') {
        const start = node.content?.loc?.start ?? node.loc?.start
        const offset = start?.offset ?? fullSource.indexOf(exp)
        scanTemplateExpression(file, exp, fullSource, offset)
      }
    } else if (node.type === AST.ELEMENT) {
      for (const prop of node.props ?? []) {
        if (prop.type === AST.ATTRIBUTE) {
          const name = String(prop.name || '').toLowerCase()
          const value = prop.value?.content
          if (USER_VISIBLE_ATTRS.has(name) && typeof value === 'string') {
            const start = prop.loc?.start
            if (start) checkText(file, start.line, start.column ?? 1, value)
          }
        } else if (prop.type === AST.DIRECTIVE) {
          const exp = prop.exp?.content
          if (typeof exp === 'string') {
            const start = prop.exp?.loc?.start
            const offset = start?.offset ?? fullSource.indexOf(exp)
            scanTemplateExpression(file, exp, fullSource, offset)
          }
        }
      }
    }

    if (Array.isArray(node.children)) {
      for (const child of node.children) walk(child)
    }
  }

  walk(ast)
}

function scanVueFile(file, fullSource) {
  const { descriptor } = parseSfc(fullSource, { filename: file })
  if (descriptor.template) scanVueTemplate(file, fullSource, descriptor.template)

  for (const block of [descriptor.script, descriptor.scriptSetup]) {
    if (!block || !block.content) continue
    const contentStart = fullSource.indexOf(block.content, block.loc.start.offset)
    const baseOffset = contentStart >= 0 ? contentStart : 0
    collectTsStringLiterals(block.content, file, (value, blockOffset) => {
      if (!HAN_RE.test(value)) return
      const { line, column } = lineColFromIndex(fullSource, baseOffset + blockOffset)
      checkText(file, line, column, value)
    })
  }
}

function scanFile(file) {
  const fullSource = fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')
  scannedFiles += 1
  if (file.endsWith('.vue')) {
    scanVueFile(file, fullSource)
  } else {
    scanScriptText(file, fullSource, fullSource)
  }
}

const args = process.argv.slice(2)
const targetArg = args.find((arg) => !arg.startsWith('--'))
const target = targetArg ? path.resolve(process.cwd(), targetArg) : DEFAULT_TARGET

if (!fs.existsSync(target)) {
  console.error(`扫描目标不存在：${target}`)
  process.exit(2)
}

const files = collectTargetFiles(target)
for (const file of files) scanFile(file)

if (findings.length > 0) {
  console.error(`发现 ${findings.length} 处用户可见文案含内部术语（已扫描 ${scannedFiles} 个文件）：\n`)
  for (const finding of findings) {
    const relative = path.relative(process.cwd(), finding.file).replace(/\\/g, '/')
    console.error(`- ${relative}:${finding.line}:${finding.column} [${finding.rule}] ${finding.snippet}`)
  }
  console.error('\n请改用大白话文案；规则见根 AGENTS.md「通用红线」与 DESIGN.md。')
  process.exit(1)
}

console.log(`OK: 已扫描 ${scannedFiles} 个文件，用户可见文案未发现内部术语`)
