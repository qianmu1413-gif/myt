#!/usr/bin/env node

import { readFile, writeFile } from 'node:fs/promises';
import { basename, dirname, extname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const PATCH_MARKER = '__codexTurnstileDx';
const PATCH_SNIPPET =
  't.__codexTurnstileDx=function(requirements,key,dx){D(requirements,key);return _n(requirements,dx)},';
const DEFAULT_SOURCE = resolve(__dirname, 'sdk.js');
const DEFAULT_ANCHORS = [
  't.init=we,t.sessionObserverToken=async function(t){',
];

export function createJsHookSnippet() {
  return PATCH_SNIPPET;
}

export function getDefaultHookAnchors() {
  return [...DEFAULT_ANCHORS];
}

function normalizeAnchors(anchorOption) {
  if (!anchorOption) {
    return getDefaultHookAnchors();
  }

  return anchorOption
    .split('||')
    .map((item) => item.trim())
    .filter(Boolean);
}

function getDefaultOutput(inputPath) {
  const extension = extname(inputPath);
  const filename = basename(inputPath, extension);
  return resolve(dirname(inputPath), `${filename}.hooked${extension || '.js'}`);
}

export function patchSdkSource(source, options = {}) {
  const anchors = normalizeAnchors(options.anchor);
  const snippet = options.snippet || PATCH_SNIPPET;

  if (source.includes(PATCH_MARKER)) {
    return {
      source,
      status: 'already-patched',
      anchor: PATCH_MARKER,
    };
  }

  for (const anchor of anchors) {
    if (!source.includes(anchor)) {
      continue;
    }

    return {
      source: source.replace(anchor, `${snippet}${anchor}`),
      status: 'patched',
      anchor,
    };
  }

  throw new Error(`未找到可用锚点。可尝试 --anchor 自定义锚点，当前锚点数: ${anchors.length}`);
}

function parseArgs(argv) {
  const options = {
    input: undefined,
    output: undefined,
    anchor: undefined,
    stdout: false,
    snippetOnly: false,
    help: false,
  };

  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];

    if (arg === '--in' || arg === '-i') {
      options.input = argv[index + 1];
      index += 1;
      continue;
    }

    if (arg === '--out' || arg === '-o') {
      options.output = argv[index + 1];
      index += 1;
      continue;
    }

    if (arg === '--anchor' || arg === '-a') {
      options.anchor = argv[index + 1];
      index += 1;
      continue;
    }

    if (arg === '--stdout') {
      options.stdout = true;
      continue;
    }

    if (arg === '--snippet') {
      options.snippetOnly = true;
      continue;
    }

    if (arg === '--help' || arg === '-h') {
      options.help = true;
      continue;
    }

    throw new Error(`未知参数: ${arg}`);
  }

  return options;
}

function printHelp() {
  console.log(`用法:
  node jshook.js
  node jshook.js --in ./sdk.js --out ./sdk.hooked.js
  node jshook.js --in ./sdk.js --anchor "t.init=we,t.sessionObserverToken=async function(t){"
  node jshook.js --snippet
  node jshook.js --stdout

说明:
  默认读取当前目录 sdk.js，并输出为 sdk.hooked.js
  --anchor 允许传入自定义锚点，多个锚点用 || 分隔
  --snippet 只输出注入片段
  --stdout  只把补丁后的完整源码打印到标准输出`);
}

export async function main(argv = process.argv.slice(2)) {
  const options = parseArgs(argv);

  if (options.help) {
    printHelp();
    return;
  }

  if (options.snippetOnly) {
    process.stdout.write(`${createJsHookSnippet()}\n`);
    return;
  }

  const inputPath = options.input ? resolve(process.cwd(), options.input) : DEFAULT_SOURCE;
  const outputPath = options.output ? resolve(process.cwd(), options.output) : getDefaultOutput(inputPath);
  const source = await readFile(inputPath, 'utf8');
  const result = patchSdkSource(source, { anchor: options.anchor });

  if (options.stdout) {
    process.stdout.write(result.source);
    return;
  }

  await writeFile(outputPath, result.source, 'utf8');
  console.log(`jshook ${result.status}: ${inputPath} -> ${outputPath}`);
  console.log(`命中锚点: ${result.anchor}`);
}

const isMain = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isMain) {
  main().catch((error) => {
    console.error(`jshook failed: ${error instanceof Error ? error.message : String(error)}`);
    process.exitCode = 1;
  });
}
