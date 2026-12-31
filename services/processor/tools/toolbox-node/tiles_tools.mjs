#!/usr/bin/env node
/**
 * gis-processor toolbox Node 辅助入口（3D Tiles 后处理）。
 *
 * 子命令：
 *   compress --input <dir> --output <dir> [--draco true|false]
 *            [--texture-format original|webp|ktx2]
 *
 * 背景：3d-tiles-tools 0.5.4 的 CLI 没有 `compress` 子命令（只有
 * optimizeB3dm/optimizeI3dm 与 pipeline 的 optimizeGlb 阶段，且仅支持通过
 * gltf-pipeline 做 Draco）。因此本脚本用 3d-tiles-tools 自带的
 * @gltf-transform（core/extensions/functions）与 draco3dgltf 对 3D Tiles 包内
 * 的 GLB 瓦片内容执行二次压缩：
 *   - draco=true：KHR_draco_mesh_compression（gltf-transform 的 draco 变换）；
 *   - textureFormat=webp：将纹理转为 WebP 并写入 EXT_texture_webp（必需扩展），
 *     使用 gltf-transform 内置的纯 JS 回退编码器（不依赖 sharp 原生库）；
 *   - textureFormat=original：不做纹理转换；
 *   - textureFormat=ktx2：当前工具链不支持，直接报错（不会静默忽略）。
 *
 * 其它文件（tileset.json、b3dm/i3dm/pnts、外部纹理等）原样复制；本脚本只处理
 * `.glb` 瓦片内容。使用 --output 时输出目录必须不存在或为空，脚本会保留输入包
 * 的相对目录布局。
 *
 * 成功时在 stdout 输出一行 `TILES_TOOLS_RESULT {json}`；失败时向 stderr 输出
 * `TILES_TOOLS_ERROR ...` 并以非零状态码退出。
 */

import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const RESULT_PREFIX = "TILES_TOOLS_RESULT ";
const ERROR_PREFIX = "TILES_TOOLS_ERROR ";

function fail(message, code = 1) {
  process.stderr.write(`${ERROR_PREFIX}${message}\n`);
  process.exit(code);
}

function parseArgs(argv) {
  const args = { _: [] };
  for (let index = 0; index < argv.length; index += 1) {
    const token = argv[index];
    if (token.startsWith("--")) {
      const key = token.slice(2);
      const next = argv[index + 1];
      if (next === undefined || next.startsWith("--")) {
        args[key] = "true";
      } else {
        args[key] = next;
        index += 1;
      }
    } else {
      args._.push(token);
    }
  }
  return args;
}

function parseBool(raw, label) {
  if (raw === undefined) {
    return false;
  }
  const text = String(raw).trim().toLowerCase();
  if (["true", "1", "yes"].includes(text)) {
    return true;
  }
  if (["false", "0", "no"].includes(text)) {
    return false;
  }
  throw new Error(`${label} 必须是 true/false，收到 ${raw}`);
}

function collectFiles(root) {
  const files = [];
  const walk = (relative) => {
    const absolute = relative ? path.join(root, relative) : root;
    const entries = fs.readdirSync(absolute, { withFileTypes: true });
    entries.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    for (const entry of entries) {
      const childRelative = relative ? path.join(relative, entry.name) : entry.name;
      const childAbsolute = path.join(root, childRelative);
      const stat = fs.lstatSync(childAbsolute);
      if (stat.isSymbolicLink()) {
        throw new Error(`输入包内不允许符号链接: ${childRelative}`);
      }
      if (stat.isDirectory()) {
        walk(childRelative);
      } else if (stat.isFile()) {
        files.push(childRelative);
      }
    }
  };
  walk("");
  return files;
}

async function createIO(dracoNeeded) {
  const { NodeIO } = await import("@gltf-transform/core");
  const { ALL_EXTENSIONS } = await import("@gltf-transform/extensions");
  const io = new NodeIO().registerExtensions(ALL_EXTENSIONS);
  if (dracoNeeded) {
    const draco3d = (await import("draco3dgltf")).default;
    io.registerDependencies({
      "draco3d.encoder": await draco3d.createEncoderModule(),
      "draco3d.decoder": await draco3d.createDecoderModule(),
    });
  }
  return io;
}

async function runCompress(args) {
  const input = args.input;
  const output = args.output;
  if (!input || !output) {
    fail("compress 需要 --input 与 --output");
  }
  const inputRoot = path.resolve(input);
  const outputRoot = path.resolve(output);
  if (!fs.existsSync(inputRoot) || !fs.statSync(inputRoot).isDirectory()) {
    fail(`输入目录不存在: ${input}`);
  }
  if (fs.existsSync(outputRoot)) {
    const entries = fs.readdirSync(outputRoot);
    if (entries.length > 0) {
      fail(`输出目录必须为空: ${output}`);
    }
  }
  let dracoNeeded = true;
  try {
    dracoNeeded = parseBool(args["draco"], "--draco");
  } catch (error) {
    fail(String(error.message ?? error));
  }
  const textureFormat = String(args["texture-format"] ?? "original").trim().toLowerCase();
  if (!["original", "webp", "ktx2"].includes(textureFormat)) {
    fail(`textureFormat 仅支持 original/webp/ktx2，收到 ${textureFormat}`);
  }
  if (textureFormat === "ktx2") {
    fail(
      "textureFormat=ktx2 当前不支持：3d-tiles-tools 0.5.4 未提供可用的 KTX2 纹理压缩 CLI，" +
        "仓库未集成 Basis 编码器；请使用 webp 或 original",
    );
  }
  if (!dracoNeeded && textureFormat === "original") {
    fail("compress 未请求任何压缩项（draco=false 且 textureFormat=original）");
  }

  const files = collectFiles(inputRoot);
  fs.mkdirSync(outputRoot, { recursive: true });
  const { draco, textureCompress } = await import("@gltf-transform/functions");

  const transforms = [];
  if (dracoNeeded) {
    transforms.push(draco());
  }
  if (textureFormat === "webp") {
    transforms.push(textureCompress({ targetFormat: "webp", quality: 80 }));
  }
  const needsIO = transforms.length > 0;
  const io = needsIO ? await createIO(dracoNeeded) : null;

  const stats = {
    filesCopied: 0,
    glbCount: 0,
    glbCompressed: 0,
    glbBytesBefore: 0,
    glbBytesAfter: 0,
    otherContentFiles: 0,
    draco: dracoNeeded,
    textureFormat,
  };
  for (const relative of files) {
    const source = path.join(inputRoot, relative);
    const target = path.join(outputRoot, relative);
    fs.mkdirSync(path.dirname(target), { recursive: true });
    if (relative.toLowerCase().endsWith(".glb")) {
      stats.glbCount += 1;
      const before = fs.readFileSync(source);
      stats.glbBytesBefore += before.byteLength;
      let after = before;
      if (needsIO) {
        const document = await io.readBinary(new Uint8Array(before));
        await document.transform(...transforms);
        after = Buffer.from(await io.writeBinary(document));
      }
      fs.writeFileSync(target, after);
      stats.glbCompressed += 1;
      stats.glbBytesAfter += after.byteLength;
    } else {
      fs.copyFileSync(source, target);
      if ([".b3dm", ".i3dm", ".pnts", ".cmpt", ".gltf"].includes(path.extname(relative).toLowerCase())) {
        stats.otherContentFiles += 1;
      }
    }
    stats.filesCopied += 1;
  }
  process.stdout.write(`${RESULT_PREFIX}${JSON.stringify(stats)}\n`);
}

async function main() {
  if (typeof process.versions.node !== "string" || Number(process.versions.node.split(".")[0]) < 24) {
    fail(`需要 Node 24（当前 ${process.versions.node}）`);
  }
  const parsed = parseArgs(process.argv.slice(2));
  const command = parsed._[0];
  if (!command) {
    fail("缺少子命令（仅支持 compress）");
  }
  if (command === "compress") {
    await runCompress(parsed);
    return;
  }
  fail(`不支持的子命令: ${command}（仅支持 compress）`);
}

main().catch((error) => {
  fail(`执行失败: ${error?.message ?? String(error)}`);
});
