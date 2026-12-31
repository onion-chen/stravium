#!/usr/bin/env node
// OSGB 倾斜摄影 → 3D Tiles（3D Tiles 1.0，b3dm + 内嵌 GLB）Node 包装器。
//
// 由 gis-processor 以独立子进程方式执行（超时/取消由宿主强杀整个进程树）。
// 本脚本只读写本地文件、不访问网络；核心转换由 @haot/osgb-converter 完成。
//
// 用法：
//   node osgb_convert.mjs --input <含 metadata.xml 的数据集根目录> --output <输出目录>
//                         [--inject-srs <EPSG 数字>] [--max-resource-bytes N]
//                         [--max-output-bytes N] [--max-total-bytes N] [--max-entries N]
//
// 成功时 stdout 仅输出一行 JSON 摘要；失败时向 stderr 输出可读原因并以非零码退出。

import { lstat, mkdir, open, readdir, readFile, realpath, rm, stat } from "node:fs/promises";
import { basename, dirname, isAbsolute, join, relative, resolve } from "node:path";
import process from "node:process";
import { pathToFileURL } from "node:url";

const DEFAULT_LIMITS = {
  maxResourceBytes: 64 * 1024 * 1024,
  maxOutputBytes: 512 * 1024 * 1024,
  maxTotalBytes: 200 * 1024 * 1024 * 1024,
  maxEntries: 500000,
  maxDepth: 64,
};
const SUPPORTED_SRS = new Set([4480, 4490, ...Array.from({ length: 64 }, (_, i) => 4491 + i)]);
const METADATA_MAX_BYTES = 1024 * 1024;
const RESOURCE_KEY_UNSAFE = /[\\\x00-\x1f\x7f]/;
const OUTPUT_KEY_UNSAFE = /[\\\x00-\x1f\x7f]/;
const OUTPUT_KEY_WINDOWS_UNSAFE = /[<>:"|?*]/;
const TEXT = new TextDecoder("utf-8", { fatal: false });
const UTF8_ENCODER = new TextEncoder();

function usage() {
  return [
    "用法: node osgb_convert.mjs --input <dir> --output <dir> [选项]",
    "",
    "选项:",
    "  --input <dir>               OSGB 数据集根目录（必须直接包含 metadata.xml）",
    "  --output <dir>              输出目录（写入 tileset.json 与 tiles/*.b3dm）",
    "  --inject-srs <code>         metadata.xml 缺少 <SRS> 时注入的 CGCS2000 EPSG 编码",
    "  --max-resource-bytes <n>    单个输入资源字节上限（默认 64 MiB）",
    "  --max-output-bytes <n>      单个输出瓦片字节上限（默认 512 MiB）",
    "  --max-total-bytes <n>       输出总字节上限（默认 200 GiB）",
    "  --max-entries <n>           资源/输出文件数量上限（默认 500000）",
    "  --help                      显示本帮助",
    "",
    "要求 Node.js 24.12–24.x；成功时 stdout 打印一行 JSON 摘要。",
  ].join("\n");
}

class CliError extends Error {}

function fail(message) {
  throw new CliError(message);
}

function parsePositiveInt(raw, label) {
  if (typeof raw !== "string" || !/^\d+$/.test(raw)) {
    fail(`参数 ${label} 必须是正整数，收到 ${raw === undefined ? "<空>" : raw}`);
  }
  const value = Number(raw);
  if (!Number.isSafeInteger(value) || value <= 0) {
    fail(`参数 ${label} 必须是正整数，收到 ${raw}`);
  }
  return value;
}

function parseArgs(argv) {
  const options = {
    input: null,
    output: null,
    injectSrs: null,
    limits: {},
  };
  for (let index = 0; index < argv.length; index += 1) {
    const token = argv[index];
    let name = token;
    let inlineValue;
    const eq = token.indexOf("=");
    if (token.startsWith("--") && eq > 0) {
      name = token.slice(0, eq);
      inlineValue = token.slice(eq + 1);
    }
    const takeValue = () => {
      if (inlineValue !== undefined) return inlineValue;
      index += 1;
      if (index >= argv.length) fail(`参数 ${name} 缺少取值`);
      return argv[index];
    };
    switch (name) {
      case "--help":
      case "-h":
        process.stdout.write(`${usage()}\n`);
        process.exit(0);
        break;
      case "--input":
        options.input = takeValue();
        break;
      case "--output":
        options.output = takeValue();
        break;
      case "--inject-srs": {
        const raw = takeValue();
        const code = parsePositiveInt(raw, "--inject-srs");
        if (!SUPPORTED_SRS.has(code)) {
          fail(
            `--inject-srs 仅支持 CGCS2000 EPSG:4480、4490、4491–4554，收到 ${code}`,
          );
        }
        options.injectSrs = code;
        break;
      }
      case "--max-resource-bytes":
        options.limits.maxResourceBytes = parsePositiveInt(takeValue(), name);
        break;
      case "--max-output-bytes":
        options.limits.maxOutputBytes = parsePositiveInt(takeValue(), name);
        break;
      case "--max-total-bytes":
        options.limits.maxTotalBytes = parsePositiveInt(takeValue(), name);
        break;
      case "--max-entries":
        options.limits.maxEntries = parsePositiveInt(takeValue(), name);
        break;
      case "--max-depth":
        options.limits.maxDepth = parsePositiveInt(takeValue(), name);
        break;
      default:
        fail(`未知参数: ${token}`);
    }
  }
  if (!options.input || !options.input.trim()) fail("必须提供 --input <dir>");
  if (!options.output || !options.output.trim()) fail("必须提供 --output <dir>");
  return options;
}

function checkNodeVersion() {
  const [major, minor] = process.versions.node.split(".").map(Number);
  if (major !== 24 || minor < 12) {
    fail(
      `需要 Node.js 24.12–24.x（@haot/osgb-converter 0.2.2 要求），当前为 ${process.version}；` +
        "请通过 TOOLBOX_NODE_BIN 或 settings.toolbox_node_bin 指定 Node 24 可执行文件",
    );
  }
}

async function loadConverter() {
  try {
    return await import("@haot/osgb-converter");
  } catch (error) {
    // 脚本与 node_modules 不在同一目录时的兜底：从 TOOLBOX_NODE_MODULES 显式加载
    const modulesDir = (process.env.TOOLBOX_NODE_MODULES ?? "").trim();
    if (modulesDir) {
      try {
        const entry = join(modulesDir, "@haot", "osgb-converter", "dist", "index.js");
        return await import(pathToFileURL(entry).href);
      } catch {
        // 继续走统一错误提示
      }
    }
    const detail = error instanceof Error ? error.message : String(error);
    fail(
      "无法加载 @haot/osgb-converter；请确认 tools/toolbox-node 已执行 npm install" +
        `（--ignore-scripts）：${detail}`,
    );
  }
}

/** 校验数据集相对资源键：POSIX 相对路径、无空段/./..、无反斜杠与控制字符。 */
function validateResourceKey(key) {
  if (typeof key !== "string" || key.length === 0 || key.length > 4096) {
    fail(`非法的资源路径键: ${String(key).slice(0, 120)}`);
  }
  if (key.startsWith("/") || /^[A-Za-z]:/.test(key) || RESOURCE_KEY_UNSAFE.test(key)) {
    fail(`非法的资源路径键（绝对路径/反斜杠/控制字符）: ${key.slice(0, 120)}`);
  }
  for (const part of key.split("/")) {
    if (part === "" || part === "." || part === "..") {
      fail(`非法的资源路径键（含空段或跳转段）: ${key.slice(0, 120)}`);
    }
  }
  return key;
}

/** 校验输出相对键，防止路径穿越、盘符/ADS 与 Windows 非法字符。 */
function validateOutputKey(key) {
  if (typeof key !== "string" || key.length === 0 || key.length > 4096) {
    fail(`非法的输出路径键: ${String(key).slice(0, 120)}`);
  }
  const windowsUnsafe = process.platform === "win32" && OUTPUT_KEY_WINDOWS_UNSAFE.test(key);
  if (
    key.startsWith("/") ||
    /^[A-Za-z]:/.test(key) ||
    OUTPUT_KEY_UNSAFE.test(key) ||
    windowsUnsafe
  ) {
    fail(`非法的输出路径键: ${key.slice(0, 120)}`);
  }
  for (const part of key.split("/")) {
    if (part === "" || part === "." || part === ".." || part.length > 255) {
      fail(`非法的输出路径键（含空段或跳转段）: ${key.slice(0, 120)}`);
    }
  }
  return key;
}

/** 判断 target 是否严格位于 root 内（两者均应为已解析的绝对路径）。 */
function isStrictlyInside(root, target) {
  const rel = relative(root, target);
  return rel !== "" && !rel.startsWith("..") && !isAbsolute(rel);
}

async function resolveComparablePath(target) {
  const absolute = resolve(target);
  try {
    return await realpath(absolute);
  } catch {
    try {
      const parent = await realpath(dirname(absolute));
      return join(parent, basename(absolute));
    } catch {
      return absolute;
    }
  }
}

/** 递归列出输入根目录下的全部普通文件（资源键为 POSIX 相对路径，按字典序）。 */
async function collectResources(root, maxEntries) {
  const resources = [];
  async function walk(directory, prefix) {
    const entries = await readdir(directory, { withFileTypes: true });
    entries.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    for (const entry of entries) {
      const relativeKey = `${prefix}${entry.name}`;
      if (entry.isSymbolicLink()) {
        fail(`输入目录包含符号链接，拒绝处理: ${relativeKey}`);
      }
      const fullPath = join(directory, entry.name);
      const info = await lstat(fullPath);
      if (info.isSymbolicLink()) {
        fail(`输入目录包含符号链接，拒绝处理: ${relativeKey}`);
      }
      if (info.isDirectory()) {
        await walk(fullPath, `${relativeKey}/`);
        continue;
      }
      if (!info.isFile()) {
        fail(`输入目录包含非普通文件，拒绝处理: ${relativeKey}`);
      }
      validateResourceKey(relativeKey);
      resources.push(relativeKey);
      if (resources.length > maxEntries) {
        fail(`输入文件数量超过上限 ${maxEntries}；请拆分数据或提高 --max-entries`);
      }
    }
  }
  await walk(root, "");
  resources.sort();
  return resources;
}

/**
 * 预校验 metadata.xml 并在缺少 <SRS> 时按 --inject-srs 生成注入后的内容。
 * 返回 null 表示无需覆盖，否则返回覆盖用的 UTF-8 Uint8Array。
 */
async function prepareMetadata(inputRoot, injectSrs) {
  const metadataPath = join(inputRoot, "metadata.xml");
  let raw;
  try {
    const info = await lstat(metadataPath);
    if (info.isSymbolicLink() || !info.isFile()) {
      fail("输入目录中的 metadata.xml 不是普通文件");
    }
    if (info.size > METADATA_MAX_BYTES) {
      fail(`metadata.xml 超过 ${METADATA_MAX_BYTES} 字节上限`);
    }
    raw = await readFile(metadataPath);
  } catch (error) {
    if (error instanceof CliError) throw error;
    fail("输入目录缺少 metadata.xml（--input 必须指向 OSGB 数据集根目录）");
  }
  // 转换器内部按 UTF-8 读取 metadata.xml；UTF-16 BOM 时转码为 UTF-8 后覆盖提供。
  let text;
  let transcoded = false;
  if (raw.length >= 2 && raw[0] === 0xff && raw[1] === 0xfe) {
    text = new TextDecoder("utf-16le").decode(raw);
    transcoded = true;
  } else if (raw.length >= 2 && raw[0] === 0xfe && raw[1] === 0xff) {
    text = new TextDecoder("utf-16be").decode(raw);
    transcoded = true;
  } else {
    text = TEXT.decode(raw);
  }
  if (/<!DOCTYPE|<!ENTITY/i.test(text)) {
    fail("metadata.xml 包含 DOCTYPE/ENTITY 声明，出于安全原因拒绝处理");
  }
  const srsMatch = text.match(/<SRS>\s*(EPSG:\d+)\s*<\/SRS>/);
  const originMatch = text.match(/<SRSOrigin>\s*([^<]+)\s*<\/SRSOrigin>/);
  if (!originMatch) {
    fail("metadata.xml 缺少 <SRSOrigin>（应为经度,纬度,高程三个数值）");
  }
  const rawOriginParts = originMatch[1].split(",").map((item) => item.trim());
  const originParts = rawOriginParts.map((item) => Number(item));
  if (
    rawOriginParts.length !== 3 ||
    rawOriginParts.some((item) => item === "") ||
    !originParts.every(Number.isFinite)
  ) {
    fail("metadata.xml 的 <SRSOrigin> 必须是三个有限数值（经度,纬度,高程）");
  }
  if (srsMatch) {
    const declared = Number(srsMatch[1].slice("EPSG:".length));
    if (!SUPPORTED_SRS.has(declared)) {
      fail(
        `metadata.xml 声明的 ${srsMatch[1]} 不受支持；仅支持 CGCS2000 ` +
          "EPSG:4480、4490、4491–4554",
      );
    }
    if (injectSrs !== null && injectSrs !== declared) {
      fail(`--inject-srs=EPSG:${injectSrs} 与 metadata.xml 声明的 ${srsMatch[1]} 不一致`);
    }
    return transcoded ? UTF8_ENCODER.encode(text) : null;
  }
  if (injectSrs === null) {
    fail(
      "metadata.xml 缺少 <SRS>（CGCS2000 EPSG 编码）；请在算子参数提供 sourceSrid " +
        "（EPSG:4480、4490、4491–4554）后重试",
    );
  }
  const srsElement = `<SRS>EPSG:${injectSrs}</SRS>`;
  let patched;
  if (/<SRS>\s*<\/SRS>/.test(text)) {
    patched = text.replace(/<SRS>\s*<\/SRS>/, srsElement);
  } else {
    const anchor = text.search(/<SRSOrigin>/);
    patched = `${text.slice(0, anchor)}${srsElement}\n${text.slice(anchor)}`;
  }
  if (!/<SRS>\s*EPSG:\d+\s*<\/SRS>/.test(patched)) {
    fail("无法向 metadata.xml 注入 <SRS>；请检查 metadata.xml 结构");
  }
  const patchedBytes = Buffer.from(patched, "utf8");
  if (patchedBytes.length > METADATA_MAX_BYTES) {
    fail(`注入 <SRS> 后的 metadata.xml 超过 ${METADATA_MAX_BYTES} 字节上限`);
  }
  return new Uint8Array(patchedBytes);
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  checkNodeVersion();

  let inputRoot;
  try {
    inputRoot = await realpath(resolve(options.input));
    const inputInfo = await stat(inputRoot);
    if (!inputInfo.isDirectory()) {
      fail("--input 必须是指向 OSGB 数据集根目录的文件夹");
    }
  } catch (error) {
    if (error instanceof CliError) throw error;
    fail(`输入目录不存在或不可访问: ${options.input}`);
  }

  const outputRoot = resolve(options.output);
  const inputComparable = await resolveComparablePath(inputRoot);
  const outputComparable = await resolveComparablePath(outputRoot);
  if (outputComparable === inputComparable || isStrictlyInside(inputComparable, outputComparable)) {
    fail("--output 不能位于 --input 数据集目录内（避免产物被当作输入资源）");
  }
  if (outputComparable === inputComparable || isStrictlyInside(outputComparable, inputComparable)) {
    fail("--input 不能位于 --output 目录内");
  }
  try {
    const outputInfo = await stat(outputRoot);
    if (!outputInfo.isDirectory()) {
      fail(`输出路径已存在但不是文件夹: ${options.output}`);
    }
  } catch (error) {
    if (error instanceof CliError) throw error;
  }
  await mkdir(outputRoot, { recursive: true });

  const limits = { ...DEFAULT_LIMITS, ...options.limits };
  const resources = await collectResources(inputRoot, limits.maxEntries);
  if (!resources.includes("metadata.xml")) {
    fail("输入目录根下没有 metadata.xml（请将 --input 指向 metadata.xml 所在目录）");
  }
  const metadataOverride = await prepareMetadata(inputRoot, options.injectSrs);
  if (!resources.some((key) => /\.osgb$/i.test(key))) {
    fail("输入目录中没有 .osgb 文件，无法执行 OSGB 转换");
  }

  const { convertOsgb } = await loadConverter();
  const resourceSet = new Set(resources);
  const outputFiles = [];
  const written = new Set();
  let writtenBytes = 0;
  const metadataBytes = metadataOverride;

  async function readResource(key, maxBytes, signal) {
    signal?.throwIfAborted();
    if (typeof key !== "string" || !resourceSet.has(key)) {
      fail(`转换器请求了未登记的资源: ${String(key).slice(0, 160)}`);
    }
    if (metadataBytes !== null && key === "metadata.xml") {
      if (metadataBytes.byteLength > maxBytes) {
        fail(`metadata.xml 超过读取上限 ${maxBytes} 字节`);
      }
      return metadataBytes;
    }
    const fullPath = resolve(inputRoot, ...key.split("/"));
    if (!isStrictlyInside(inputRoot, fullPath)) {
      fail(`资源路径越出数据集目录: ${key.slice(0, 160)}`);
    }
    let handle;
    try {
      handle = await open(fullPath, "r");
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      fail(`无法读取资源 ${key}: ${detail}`);
    }
    try {
      const info = await handle.stat();
      if (!info.isFile()) {
        fail(`资源不是普通文件: ${key}`);
      }
      if (info.size > maxBytes) {
        fail(`资源 ${key} 大小 ${info.size} 字节超过读取上限 ${maxBytes} 字节`);
      }
      const buffer = await handle.readFile();
      if (buffer.length > maxBytes) {
        fail(`资源 ${key} 读取后超过上限 ${maxBytes} 字节`);
      }
      return new Uint8Array(buffer.buffer, buffer.byteOffset, buffer.byteLength);
    } finally {
      await handle.close();
    }
  }

  async function writeOutput(key, bytes, contentType, signal) {
    signal?.throwIfAborted();
    validateOutputKey(key);
    if (written.has(key)) {
      fail(`转换器重复写出同一路径: ${key}`);
    }
    if (typeof contentType !== "string" || !contentType) {
      fail(`转换器为 ${key} 提供了非法 contentType`);
    }
    const target = resolve(outputRoot, ...key.split("/"));
    if (!isStrictlyInside(outputRoot, target)) {
      fail(`输出路径越出输出目录: ${key}`);
    }
    if (written.size + 1 > limits.maxEntries) {
      fail(`输出文件数量超过上限 ${limits.maxEntries}`);
    }
    if (writtenBytes + bytes.byteLength > limits.maxTotalBytes) {
      fail(`输出总大小超过上限 ${limits.maxTotalBytes} 字节`);
    }
    if (bytes.byteLength > limits.maxOutputBytes) {
      fail(`输出文件 ${key} 超过单文件上限 ${limits.maxOutputBytes} 字节`);
    }
    await mkdir(dirname(target), { recursive: true });
    let handle;
    try {
      handle = await open(target, "wx");
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      fail(`无法创建输出文件 ${key}: ${detail}`);
    }
    try {
      await handle.writeFile(bytes);
      await handle.sync();
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      fail(`写入输出文件 ${key} 失败: ${detail}`);
    } finally {
      await handle.close();
    }
    written.add(key);
    outputFiles.push(key);
    writtenBytes += bytes.byteLength;
  }

  const controller = new AbortController();
  const abort = (reason) => {
    if (!controller.signal.aborted) controller.abort(new Error(reason));
  };
  process.once("SIGINT", () => abort("收到 SIGINT，转换中止"));
  process.once("SIGTERM", () => abort("收到 SIGTERM，转换中止"));

  const convertOptions = {
    resources,
    read: readResource,
    write: writeOutput,
    signal: controller.signal,
  };
  for (const [name, value] of Object.entries(options.limits)) {
    convertOptions[name] = value;
  }

  async function removePartialOutputs() {
    for (const key of outputFiles) {
      try {
        await rm(resolve(outputRoot, ...key.split("/")), { force: true });
      } catch {
        // 尽力清理；原始失败原因仍会输出
      }
    }
  }

  let result;
  try {
    result = await convertOsgb(convertOptions);
  } catch (error) {
    await removePartialOutputs();
    if (controller.signal.aborted) {
      fail("转换被中止");
    }
    const detail = error instanceof Error ? error.message : String(error);
    fail(detail);
  }
  if (!result || result.tilesetPath !== "tileset.json") {
    await removePartialOutputs();
    fail("转换器未返回预期的 tileset.json 结果");
  }
  if (!outputFiles.includes("tileset.json")) {
    await removePartialOutputs();
    fail("转换器未写出 tileset.json");
  }
  const summary = {
    ok: true,
    tilesetPath: result.tilesetPath,
    anchorEcef: result.anchorEcef,
    georeference: result.georeference,
    resources: result.resources,
    geometries: result.geometries,
    vertices: result.vertices,
    outputBytes: result.outputBytes,
    writtenFiles: outputFiles.length,
    writtenBytes,
    sourceCrs: result.georeference?.sourceCrs ?? null,
  };
  process.stdout.write(`${JSON.stringify(summary)}\n`);
}

main().catch((error) => {
  const message =
    error instanceof Error
      ? error.message
      : typeof error === "string"
        ? error
        : String(error);
  process.stderr.write(`OSGB 转换失败: ${message}\n`);
  process.exitCode = 1;
});
