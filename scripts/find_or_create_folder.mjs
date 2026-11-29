// 指定文件存储 找/建子文件夹 helper v0.0.6
//
// 用法:
//   node find_or_create_folder.mjs <parent_folder_token> <folder_name>
//   node find_or_create_folder.mjs <parent_folder_token> <folder_name> --dry-run
//
// 输出: 打印 folder_token 到 stdout（供 shell 捕获 $()）
//       日志走 stderr
//
// 行为:
//   1. list parent 下所有 children
//   2. 若同名 folder 已存在 → 直接打印其 token（防重）
//   3. 否则 → 创建新 folder，**正确读 d.data.folder_token**（v0.0.5 bug 根因）
//   4. 错误时非 0 退出
//
// 关键历史 bug:
//   v0.0.5 用 d.data.token 读返回值 → undefined → 报错 → 重复创建
//   实际 `+create-folder` 返回: { ok, data: { folder_token, url, ... } }
//
// v0.0.6 修正:
//   - 用 `storage-cli drive files list`（不是 `+list`，已不存在）

import { execSync } from 'child_process';

const args = process.argv.slice(2);
const dryRun = args.includes('--dry-run');
const positional = args.filter(a => !a.startsWith('--'));

if (positional.length !== 2) {
  console.error('用法: node find_or_create_folder.mjs <parent_folder_token> <folder_name> [--dry-run]');
  process.exit(1);
}

const [parentToken, folderName] = positional;

function storageCli(argStr) {
  const cmd = `storage-cli drive ${argStr}`;
  return execSync(cmd, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit'] });
}

// 1. list 父文件夹下 children
let listResult;
try {
  const listJson = storageCli(`files list --as user --folder-token ${parentToken} --format json`);
  listResult = JSON.parse(listJson);
} catch (e) {
  console.error(`list 解析失败: ${e.message}`);
  process.exit(2);
}

if (!listResult.ok) {
  console.error(`list 失败: ${JSON.stringify(listResult)}`);
  process.exit(3);
}

const files = listResult.data?.files || [];
const existing = files.find(f => f.name === folderName && f.type === 'folder');

if (existing) {
  console.log(existing.token);
  console.error(`[reused] 复用已存在子文件夹: ${folderName} (${existing.token})`);
  process.exit(0);
}

// 2. 创建
if (dryRun) {
  console.log(`DRY-RUN: would create folder "${folderName}" under ${parentToken}`);
  process.exit(0);
}

let createResult;
try {
  const createJson = storageCli(`+create-folder --as user --folder-token ${parentToken} --name "${folderName}"`);
  createResult = JSON.parse(createJson);
} catch (e) {
  console.error(`create 解析失败: ${e.message}`);
  process.exit(4);
}

if (!createResult.ok) {
  console.error(`create 失败: ${JSON.stringify(createResult)}`);
  process.exit(5);
}

// 3. 关键：读 d.data.folder_token（v0.0.5 误读 d.data.token → undefined）
const folderToken = createResult.data?.folder_token || createResult.data?.token;
if (!folderToken) {
  console.error(`create 成功但返回无 folder_token: ${JSON.stringify(createResult)}`);
  process.exit(6);
}

console.log(folderToken);
console.error(`[created] 新建子文件夹: ${folderName} (${folderToken})`);

