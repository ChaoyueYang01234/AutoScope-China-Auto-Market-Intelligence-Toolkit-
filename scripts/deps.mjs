#!/usr/bin/env node
/**
 * deps.mjs —— 依赖与浏览器可执行文件的可移植解析（v-portable）
 *
 * 目的：同一份 skill 换机器 / 换 agent 环境后还能跑。
 * 本模块不依赖软链、不依赖任何写死的绝对路径。
 *
 * 解析顺序
 * --------
 * puppeteer-core:
 *   1) 环境变量 PUPPETEER_MODULE_PATH（指向包目录或入口文件）
 *   2) 标准裸导入 'puppeteer-core'（Node 会从本文件所在目录逐级向上找 node_modules）
 *   3) 全局 npm root（多个候选：npm root -g / npm prefix 的两种布局 / node 自带目录 /
 *      /usr/local、/usr/lib、~ 下的全局目录 / /opt 下发行版级目录 / nvm、fnm、volta 版本目录）
 *   4) CommonJS require 兜底
 *   全部失败 → 抛错并打印装法与试过的路径（不再莫名崩在某个写死路径上）
 *
 * 浏览器可执行文件:
 *   1) 环境变量 CHROME_PATH
 *   2) PATH 逐目录查找 chromium-browser / chromium / google-chrome / google-chrome-stable /
 *      chrome / microsoft-edge / msedge / brave-browser
 *   3) 各平台常见安装位置（Linux / macOS / Windows）
 *   全部失败 → 抛错并打印装法与试过的路径
 */

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const require_ = createRequire(import.meta.url);

function isFile(p) {
  try { return fs.statSync(p).isFile(); } catch (e) { return false; }
}

function isDir(p) {
  try { return fs.statSync(p).isDirectory(); } catch (e) { return false; }
}

function readDir(p) {
  try { return fs.readdirSync(p); } catch (e) { return []; }
}

/** 从 package.json 的 exports / main / module 里挑一个入口文件（相对包根） */
function packageEntry(dir) {
  const pkgPath = path.join(dir, 'package.json');
  if (!isFile(pkgPath)) return null;
  let pkg;
  try { pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8')); } catch (e) { return null; }

  const pick = (exp) => {
    if (typeof exp === 'string') return exp;
    if (!exp || typeof exp !== 'object') return null;
    for (const cond of ['import', 'module', 'browser', 'default', 'require']) {
      if (exp[cond] !== undefined) {
        const r = pick(exp[cond]);
        if (r) return r;
      }
    }
    return null;
  };

  const exp = pkg.exports;
  if (exp) {
    const root = (typeof exp === 'object' && exp['.'] !== undefined) ? exp['.'] : exp;
    const rel = pick(root);
    if (rel) return path.join(dir, rel);
  }
  if (typeof pkg.module === 'string') return path.join(dir, pkg.module);
  if (typeof pkg.main === 'string') return path.join(dir, pkg.main);
  return null;
}

/** 把一个候选路径解析成真实存在的入口文件 */
function resolveEntry(p) {
  if (!p) return null;
  if (isFile(p)) return p;
  if (isDir(p)) {
    const e = packageEntry(p);
    if (e && isFile(e)) return e;
    for (const cand of ['index.js', 'index.mjs', 'index.cjs']) {
      const f = path.join(p, cand);
      if (isFile(f)) return f;
    }
  }
  for (const ext of ['.js', '.mjs', '.cjs']) {
    if (isFile(p + ext)) return p + ext;
  }
  return null;
}

/** 从本文件所在目录逐级向上找 node_modules/<name> */
function resolveFromNodeModules(name) {
  let dir = path.dirname(import.meta.url);
  for (let i = 0; i < 12; i++) {
    const e = resolveEntry(path.join(dir, 'node_modules', name));
    if (e) return e;
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

let _globalRoots = null;

/** 全局 node_modules 候选目录（去重后返回真实存在的） */
export function globalRoots() {
  if (_globalRoots) return _globalRoots;
  const out = [];
  const add = (p) => { if (p && isDir(p)) out.push(path.resolve(p)); };

  // npm 自己的说法（有些环境 npm root -g 指向不存在的目录，靠下面的多路候选兜住）
  try {
    const r = execFileSync('npm', ['root', '-g'], {
      encoding: 'utf8', timeout: 20000, stdio: ['ignore', 'pipe', 'ignore'],
    });
    if (r && r.trim()) add(r.trim());
  } catch (e) { /* npm 不在 PATH 也没关系 */ }

  // npm prefix 的两种常见布局：<prefix>/node_modules 与 <prefix>/lib/node_modules
  const prefixes = [];
  if (process.env.NPM_CONFIG_PREFIX) prefixes.push(process.env.NPM_CONFIG_PREFIX);
  try {
    const p = execFileSync('npm', ['prefix', '-g'], {
      encoding: 'utf8', timeout: 20000, stdio: ['ignore', 'pipe', 'ignore'],
    });
    if (p && p.trim()) prefixes.push(p.trim());
  } catch (e) { /* 同上 */ }
  for (const pre of prefixes) {
    add(path.join(pre, 'node_modules'));
    add(path.join(pre, 'lib', 'node_modules'));
  }

  // node 自带目录
  add(path.resolve(path.dirname(process.execPath), '..', 'lib', 'node_modules'));
  add(path.resolve(path.dirname(process.execPath), '..', 'node_modules'));

  // 系统与用户级常见位置
  add('/usr/local/lib/node_modules');
  add('/usr/lib/node_modules');
  add(path.join(os.homedir(), '.npm-global', 'lib', 'node_modules'));
  add(path.join(os.homedir(), '.npm-global', 'node_modules'));
  add(path.join(os.homedir(), '.local', 'lib', 'node_modules'));
  add(path.join(os.homedir(), 'node_modules'));

  // /opt 下发行版级 / 运行时级目录（两层扫描，命中率高）
  for (const base of ['/opt']) {
    if (!isDir(base)) continue;
    for (const e1 of readDir(base)) {
      const d1 = path.join(base, e1);
      add(path.join(d1, 'node_modules'));
      add(path.join(d1, 'lib', 'node_modules'));
      add(path.join(d1, 'npm-global', 'lib', 'node_modules'));
      for (const e2 of readDir(d1)) {
        const d2 = path.join(d1, e2);
        add(path.join(d2, 'node_modules'));
        add(path.join(d2, 'lib', 'node_modules'));
      }
    }
  }

  // 版本管理器（nvm / fnm / volta）
  const home = os.homedir();
  for (const vdir of [path.join(home, '.nvm', 'versions', 'node'),
                      path.join(home, '.fnm', 'node-versions'),
                      path.join(home, '.volta', 'tools', 'image', 'node'),
                      '/opt/fnm/node-versions']) {
    if (!isDir(vdir)) continue;
    for (const v of readDir(vdir)) {
      const dv = path.join(vdir, v);
      add(path.join(dv, 'lib', 'node_modules'));
      add(path.join(dv, 'installation', 'lib', 'node_modules'));
      add(path.join(dv, 'node_modules'));
    }
  }

  _globalRoots = [...new Set(out)];
  return _globalRoots;
}

/** 只查不加载：返回 puppeteer-core 的入口文件路径，找不到返回 null */
export function resolvePuppeteerEntry() {
  const envMod = process.env.PUPPETEER_MODULE_PATH;
  if (envMod) {
    const e = resolveEntry(path.resolve(envMod));
    if (e) return e;
  }
  const local = resolveFromNodeModules('puppeteer-core');
  if (local) return local;
  for (const root of globalRoots()) {
    const e = resolveEntry(path.join(root, 'puppeteer-core'));
    if (e) return e;
  }
  try { return require_.resolve('puppeteer-core'); } catch (e) { return null; }
}

/** 加载 puppeteer-core，返回可直接 puppeteer.launch(...) 的对象 */
export async function loadPuppeteer() {
  const tried = [];

  const envMod = process.env.PUPPETEER_MODULE_PATH;
  if (envMod) {
    tried.push(`PUPPETEER_MODULE_PATH=${envMod}`);
    const e = resolveEntry(path.resolve(envMod));
    if (e) {
      const mod = await import(pathToFileURL(e).href);
      return mod.default || mod;
    }
  }

  tried.push('bare import "puppeteer-core"');
  try {
    const mod = await import('puppeteer-core');
    return mod.default || mod;
  } catch (e) { /* 继续找 */ }

  for (const root of globalRoots()) {
    tried.push(`global node_modules: ${root}`);
    const e = resolveEntry(path.join(root, 'puppeteer-core'));
    if (e) {
      const mod = await import(pathToFileURL(e).href);
      return mod.default || mod;
    }
  }

  tried.push('require("puppeteer-core")');
  try {
    return require_('puppeteer-core');
  } catch (e) { /* 继续 */ }

  throw new Error(
    '找不到 puppeteer-core。装法（任选其一）：\n' +
    '  cd <skill 目录> && npm install puppeteer-core      # 随包迁移，推荐\n' +
    '  npm install -g puppeteer-core                      # 全局安装\n' +
    '  export PUPPETEER_MODULE_PATH=/abs/path/to/puppeteer-core   # 手动指定\n' +
    '已尝试：\n  - ' + tried.join('\n  - ')
  );
}

const CHROME_NAMES = [
  'chromium-browser', 'chromium', 'google-chrome', 'google-chrome-stable',
  'chrome', 'microsoft-edge', 'msedge', 'brave-browser',
];

/** 找浏览器可执行文件；找不到就抛错并把试过的路径列出来 */
export function chromePath() {
  const tried = [];

  const env = process.env.CHROME_PATH;
  if (env) {
    const abs = path.resolve(env);
    tried.push(abs);
    if (isFile(abs)) return abs;
  }

  const PATH = (process.env.PATH || '').split(path.delimiter).filter(Boolean);
  for (const name of CHROME_NAMES) {
    for (const dir of PATH) {
      const p = path.join(dir, name);
      tried.push(p);
      if (isFile(p)) return p;
    }
  }
  if (process.platform === 'win32') {
    for (const dir of PATH) {
      for (const name of CHROME_NAMES) {
        const p = path.join(dir, name + '.exe');
        tried.push(p);
        if (isFile(p)) return p;
      }
    }
  }

  const fixed = [
    '/usr/bin/chromium-browser', '/usr/bin/chromium', '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable', '/usr/local/bin/chromium',
    '/usr/local/bin/chromium-browser', '/usr/local/bin/google-chrome',
    '/usr/local/bin/google-chrome-stable', '/opt/google/chrome/chrome',
    '/opt/google/chrome/chrome-browser', '/snap/bin/chromium',
    '/snap/bin/chromium-browser', '/snap/bin/chromium.launchpad',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  ];
  for (const p of fixed) {
    tried.push(p);
    if (isFile(p)) return p;
  }

  throw new Error(
    '找不到浏览器可执行文件（puppeteer 需要 Chrome / Chromium）。\n' +
    '装法（任选其一）：\n' +
    '  Debian/Ubuntu: apt-get install -y chromium\n' +
    '  RHEL/CentOS:    dnf install -y chromium\n' +
    '  macOS:         brew install --cask chromium\n' +
    '或直接指定： export CHROME_PATH=/abs/path/to/chrome\n' +
    '已尝试：\n  - ' + tried.join('\n  - ')
  );
}

/** 只查不抛错：浏览器在不在 */
export function browserAvailable() {
  try { return chromePath(); } catch (e) { return null; }
}

export default { loadPuppeteer, chromePath, browserAvailable, resolvePuppeteerEntry, globalRoots };

