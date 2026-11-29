#!/usr/bin/env node
/**
 * 懂车帝销量榜抓取 (v0.0.8)
 *
 * 端点: https://www.dongchedi.com/motor/pc/car/rank_data
 * 零签名 / 零验证码 / 单次 < 0.5s / 公开 API
 *
 * 用法:
 *   node fetch_sales.mjs                                  # 最新可用月, 深度 600, 紧凑摘要
 *   node fetch_sales.mjs --month 202607                  # 指定月份 (YYYYMM)
 *   node fetch_sales.mjs --month 202607 --out ./sales.json  # 写到文件 (完整 payload)
 *   node fetch_sales.mjs --month 202607 --refresh        # 强制刷新 (忽略缓存)
 *   node fetch_sales.mjs --match "星愿" --month 202607   # 按车型名查销量
 *   node fetch_sales.mjs --depth 600                     # 取榜深度 (默认 600 = 6 页)
 *   node fetch_sales.mjs --energy 1 --month 202607       # 1=纯电, 0=燃油, 2=插混, 3=增程
 *   node fetch_sales.mjs --full                          # stdout 输出完整 payload (默认只输出紧凑摘要)
 *
 * v0.0.8 变更:
 *   1) 月份校验: 接口在"该月无数据"时静默返回最近可用月且 status=0/success。
 *      本脚本用响应里的 sells_rank_month 拿可用月清单; 请求月不在清单时再用
 *      top20 指纹与"最新可用月"比对, 确认回退 → 报错退出(3), 绝不写缓存。
 *   2) 默认月份 = 最新可用月 (不再用当月; 当月必然回退)。
 *   3) 缓存键含 energy: <month>_all.json / <month>_e0.json ...; 读缓存校验 energy 一致。
 *   4) 翻页并行 (6 页 ~0.5s, 串行 ~3.6s), 单页失败重试 2 次 (指数退避)。
 *   5) stdout 默认只输出紧凑摘要 (避免 600 条 JSON 灌进 agent 上下文)。
 *
 * 缓存:
 *   应用数据目录/.cache/dongchedi_sales/<YYYYMM>_all.json
 *   TTL 7 天 (上个月销量基本不变)
 *
 * Audit:
 *   应用数据目录/.audit/dongchedi_sales.log (JSONL)
 *
 * 依赖: Node.js 18+ (内置 fetch)
 */
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';

// ====== v-portable: 状态 / 缓存 / 审计目录（可移植） ======
// 解析顺序: 环境变量 → 原路径(应用数据目录,存在则行为与迁移前一致) → XDG → 兜底
function _resolveStateBase() {
  const env = process.env.AUTOHOME_CACHE_DIR;
  if (env) return path.resolve(env);
  const xdg = process.env.XDG_CACHE_HOME;
  if (xdg) return path.join(path.resolve(xdg), 'autohome-tracker');
  return path.join(os.homedir(), '.cache', 'autohome-tracker');
}
function _resolveAuditBase() {
  const env = process.env.AUTOHOME_AUDIT_DIR;
  if (env) return path.resolve(env);
  const xdg = process.env.XDG_STATE_HOME;
  if (xdg) return path.join(path.resolve(xdg), 'autohome-tracker');
  return path.join(os.homedir(), '.local', 'state', 'autohome-tracker');
}
const STATE_BASE = _resolveStateBase();
const AUDIT_BASE = _resolveAuditBase();
const CACHE_DIR = path.join(STATE_BASE, 'dongchedi_sales');
fs.mkdirSync(CACHE_DIR, { recursive: true });

const AUDIT_LOG = path.join(AUDIT_BASE, 'dongchedi_sales.log');
const META_PATH = path.join(CACHE_DIR, '_meta.json');
const CACHE_TTL_DAYS = 7;
const META_TTL_HOURS = 12;
const ENDPOINT = 'https://www.dongchedi.com/motor/pc/car/rank_data';
const PAGE_MAX = 100;       // 端点单页上限
const DEFAULT_DEPTH = 600;  // 默认取榜深度 (实测榜上 >=600 个车系)
const RETRIES = 2;          // 单页失败重试次数
const TIMEOUT_MS = 15_000;

// ---------- args ----------
const args = process.argv.slice(2);
const getArg = (flag) => {
  const i = args.indexOf(flag);
  return i >= 0 && i + 1 < args.length ? args[i + 1] : null;
};
const hasFlag = (flag) => args.includes(flag);

let monthArg = getArg('--month');             // null / 'auto' = 最新可用月
if (monthArg === 'auto') monthArg = null;
const depth = parseInt(getArg('--depth') || getArg('--list') || String(DEFAULT_DEPTH), 10);
const outPath = getArg('--out');
const matchName = getArg('--match');
const energy = getArg('--energy');             // ''=全部, 0=燃油, 1=纯电, 2=插混, 3=增程
const forceRefresh = hasFlag('--refresh');
const fullOutput = hasFlag('--full');

// ---------- audit ----------
function audit(entry) {
  try {
    fs.mkdirSync(path.dirname(AUDIT_LOG), { recursive: true });
    fs.appendFileSync(AUDIT_LOG, JSON.stringify({ ts: new Date().toISOString(), ...entry }) + '\n');
  } catch (e) { /* 静默, audit 失败不阻断主流程 */ }
}

// ---------- utils ----------
function currentYYYYMM() {
  const d = new Date();
  return `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}`;
}

function cachePath(m, energyArg, depthArg) {
  const suffix = (energyArg === null || energyArg === undefined || energyArg === '') ? 'all' : `e${energyArg}`;
  // 深度进键: 100 深度的旧缓存不能顶替 600 深度请求(否则榜单被截断却不报错)
  const d = depthArg ? `_d${depthArg}` : '';
  return path.join(CACHE_DIR, `${m}_${suffix}${d}.json`);
}

function cacheFresh(p) {
  try {
    const st = fs.statSync(p);
    const ageDays = (Date.now() - st.mtimeMs) / (1000 * 60 * 60 * 24);
    return ageDays < CACHE_TTL_DAYS;
  } catch { return false; }
}

function loadCache(m, energyArg, depthArg) {
  const p = cachePath(m, energyArg, depthArg);
  if (!cacheFresh(p)) return null;
  try {
    const data = JSON.parse(fs.readFileSync(p, 'utf8'));
    // 缓存键已含 energy, 这里再校验一次 payload.energy, 防止历史脏缓存
    const want = (energyArg === null || energyArg === undefined || energyArg === '') ? 'all' : String(energyArg);
    if (String(data.energy ?? 'all') !== want) return null;
    return data;
  } catch { return null; }
}

function saveCache(m, data) {
  fs.mkdirSync(CACHE_DIR, { recursive: true });
  fs.writeFileSync(cachePath(m, data.energy === 'all' ? null : data.energy, data.depth), JSON.stringify(data, null, 2), 'utf8');
}

function loadMeta() {
  try {
    const st = fs.statSync(META_PATH);
    const ageH = (Date.now() - st.mtimeMs) / (1000 * 60 * 60);
    if (ageH > META_TTL_HOURS) return null;
    return JSON.parse(fs.readFileSync(META_PATH, 'utf8'));
  } catch { return null; }
}

function saveMeta(meta) {
  try {
    fs.mkdirSync(CACHE_DIR, { recursive: true });
    fs.writeFileSync(META_PATH, JSON.stringify(meta, null, 2), 'utf8');
  } catch { /* 静默 */ }
}

/** 响应里的可用月份清单 (sells_rank_month 里 month>=190001 的是真实月份; 500/1000 是累计口径) */
function availableMonths(data) {
  const raw = (data && data.sells_rank_month) || [];
  const months = [];
  for (const m of raw) {
    const v = Number(m && m.month);
    if (Number.isFinite(v) && v >= 190001 && v <= 299999) months.push(v);
  }
  return months.sort((a, b) => a - b);
}

/** top20 指纹: 用来判断"静默回退"(返回内容其实来自别的月份) */
function fingerprint(list) {
  const top = (list || []).slice(0, 20)
    .map(x => `${x.series_id}:${x.count}`).join('|');
  return top;
}

// ---------- fetch ----------
async function fetchPage(monthArg, offset, count, energyArg) {
  const params = new URLSearchParams({
    aid: '1839',
    app_name: 'auto_web_pc',
    rank_data_type: '2',  // 销量榜
    offset: String(offset),
    count: String(count),
    nation: '0',
  });
  if (monthArg) params.set('month', monthArg);
  if (energyArg !== null && energyArg !== undefined && energyArg !== '') params.set('new_energy_type', energyArg);

  const url = `${ENDPOINT}?${params}`;
  const headers = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Referer': 'https://www.dongchedi.com/sales',
    'Accept': 'application/json',
  };

  let lastErr = null;
  for (let attempt = 0; attempt <= RETRIES; attempt++) {
    const t0 = Date.now();
    try {
      const resp = await fetch(url, { headers, signal: AbortSignal.timeout(TIMEOUT_MS) });
      const elapsed = Date.now() - t0;
      if (!resp.ok) throw new Error(`HTTP ${resp.status} ${resp.statusText}`);
      const body = await resp.json();
      if (body.status !== 0) throw new Error(`API status=${body.status} msg=${body.message}`);
      return { data: body.data, elapsed_ms: elapsed };
    } catch (e) {
      lastErr = e;
      if (attempt < RETRIES) {
        const wait = 300 * Math.pow(3, attempt);   // 300ms → 900ms
        await new Promise(r => setTimeout(r, wait));
      }
    }
  }
  throw new Error(`fetch failed after ${RETRIES + 1} tries: ${lastErr && lastErr.message}`);
}

/** 并行翻页: 每批 PAGE_MAX 条, 一批最多 6 页并发 (实测 6 页并行 ~0.5s vs 串行 ~3.6s) */
async function fetchPages(monthArg, depthArg, energyArg) {
  const all = [];
  let totalElapsed = 0;
  let pages = 0;
  for (let base = 0; base < depthArg; base += PAGE_MAX * 6) {
    const offsets = [];
    for (let o = base; o < Math.min(base + PAGE_MAX * 6, depthArg); o += PAGE_MAX) offsets.push(o);
    const results = await Promise.all(offsets.map(async (offset) => {
      const count = Math.min(PAGE_MAX, depthArg - offset);
      const r = await fetchPage(monthArg, offset, count, energyArg);
      return { offset, ...r };
    }));
    // 按 offset 顺序合并, 保证 rank 单调
    for (const r of results.sort((a, b) => a.offset - b.offset)) {
      totalElapsed += r.elapsed_ms;
      pages += 1;
      if (r.data && r.data.list && r.data.list.length) all.push(...r.data.list);
      if (!r.data || !r.data.paging || !r.data.paging.has_more) {
        return { list: all, pages, totalElapsed, truncated: false };
      }
    }
  }
  return { list: all, pages, totalElapsed, truncated: true };
}

/**
 * 取某月榜单 + 月份校验
 * 返回 { list, pages, elapsed_ms, realMonth, availableMonths, fallbackDetected }
 */
async function fetchMonth(monthArg, depthArg, energyArg) {
  // 先探一页拿 sells_rank_month (可用月清单)
  const probe = await fetchPage(monthArg, 0, PAGE_MAX, energyArg);
  const avail = availableMonths(probe.data);
  const latest = avail.length ? avail[avail.length - 1] : null;
  let realMonth = monthArg ? Number(monthArg) : latest;
  const wallStart = Date.now();
  let list = (probe.data && probe.data.list) || [];
  let pages = 1;
  let totalElapsed = probe.elapsed_ms;
  let fallbackDetected = false;

  if (!monthArg) {
    // auto: 不带 month 参数时接口返回的是"最新已发布月"的榜; 以清单最大值重新取一遍, 保证多页同月
    if (!latest) throw new Error('接口未返回可用月份清单 (sells_rank_month 为空), 无法确定最新月');
    const rest = await fetchPages(String(latest), depthArg, energyArg);
    list = rest.list; pages = rest.pages; totalElapsed += rest.totalElapsed;
    realMonth = latest;
    saveMeta({ latest_month: latest, available_months: avail, fetched_at: new Date().toISOString() });
  } else {
    const req = Number(monthArg);
    if (!avail.includes(req)) {
      // 请求月不在"近 6 月"清单里 → 可能回退。取最新可用月做指纹比对
      if (latest) {
        const anchor = await fetchPage(String(latest), 0, PAGE_MAX, energyArg);
        const fa = fingerprint(anchor.data && anchor.data.list);
        const fr = fingerprint(list);
        if (fa && fr && fa === fr) {
          fallbackDetected = true;
          audit({ event: 'silent_fallback', month: monthArg, latest_month: latest, depth: depthArg });
          throw new Error(
            `静默回退: 接口没有 ${monthArg} 的数据, 返回的其实是 ${latest} 的榜 (status=0/success, 指纹一致)。` +
            `已拒绝写入缓存, 请改用 ${latest} 或更早的月份。`
          );
        }
      }
      // 指纹不同 = 确实是该月的老数据, 允许
      saveMeta({ latest_month: latest, available_months: avail, fetched_at: new Date().toISOString() });
    }
    // 补齐剩余页
    const rest = await fetchPages(monthArg, depthArg, energyArg);
    list = rest.list; pages = rest.pages; totalElapsed += rest.totalElapsed;
  }

  return { list, pages, totalElapsed, wall_ms: Date.now() - wallStart, realMonth, availableMonths: avail, fallbackDetected };
}

async function fetchAll(monthArg, depthArg, energyArg, useCache = true) {
  // 1) 显式月份: 先查缓存
  if (monthArg && useCache && !forceRefresh) {
    const cached = loadCache(monthArg, energyArg, depthArg);
    if (cached) {
      audit({ event: 'cache_hit', month: cached.month ?? monthArg, count: cached.list.length, file: cachePath(monthArg, energyArg, depthArg) });
      return { ...cached, source: 'cache' };
    }
  }
  // 2) auto: 用 meta 里缓存的"最新可用月"定位, 命中缓存则 0 网络
  if (!monthArg && useCache && !forceRefresh) {
    const meta = loadMeta();
    if (meta && meta.latest_month) {
      const cached = loadCache(String(meta.latest_month), energyArg, depthArg);
      if (cached) {
        audit({ event: 'cache_hit', month: cached.month ?? meta.latest_month, count: cached.list.length, file: cachePath(String(meta.latest_month), energyArg, depthArg) });
        return { ...cached, source: 'cache' };
      }
    }
  }

  const { list, pages, totalElapsed, wall_ms, realMonth, availableMonths: avail, fallbackDetected } =
    await fetchMonth(monthArg, depthArg, energyArg);

  const payload = {
    month: realMonth,
    requested_month: monthArg || 'auto',
    energy: (energyArg === null || energyArg === undefined || energyArg === '') ? 'all' : String(energyArg),
    depth: depthArg,
    fetched_at: new Date().toISOString(),
    endpoint: ENDPOINT,
    pages,
    elapsed_ms: wall_ms,
    sum_ms: totalElapsed,
    count: list.length,
    available_months: avail,
    fallback_detected: fallbackDetected,
    list,
  };
  if (!fallbackDetected) {
    saveCache(String(realMonth), payload);
    audit({
      event: 'fetched', month: realMonth, requested_month: payload.requested_month, energy: payload.energy,
      count: list.length, pages, depth: depthArg, elapsed_ms: wall_ms,
    });
  }
  return { ...payload, source: 'live' };
}

// ---------- match (调试用; 正式落表匹配在 json_to_xlsx.py) ----------
function matchByName(target, list) {
  if (!target) return null;
  const t = target.trim();
  const exact = list.filter(s => s.series_name === t);
  if (exact.length === 1) return { match: exact[0], tier: 'exact' };
  if (exact.length > 1) return { match: exact[0], tier: 'exact_dup', ambiguous: true };

  const contains = list.filter(s => {
    const sn = s.series_name || '';
    return t.includes(sn) || sn.includes(t);
  });
  if (contains.length === 1) return { match: contains[0], tier: 'contains' };
  if (contains.length > 1) return { match: null, tier: 'ambiguous', ambiguous: true, candidates: contains.slice(0, 8).map(s => s.series_name) };

  return null;
}

// ---------- main ----------
async function main() {
  if (monthArg && !/^\d{6}$/.test(monthArg)) {
    console.error(`✗ month 参数格式错: ${monthArg} (应为 YYYYMM, e.g. 202607)`);
    process.exit(2);
  }
  if (!Number.isFinite(depth) || depth < 1 || depth > 2000) {
    console.error(`✗ --depth 超出范围: ${depth} (1-2000)`);
    process.exit(2);
  }

  let data;
  try {
    data = await fetchAll(monthArg, depth, energy);
  } catch (e) {
    if (/静默回退/.test(e.message)) {
      console.error(`✗ ${e.message}`);
      process.exit(3);
    }
    throw e;
  }

  if (matchName) {
    const result = matchByName(matchName, data.list);
    if (result && result.match) {
      console.log(JSON.stringify({
        query: matchName, month: data.month, source: data.source, tier: result.tier,
        series_id: result.match.series_id, series_name: result.match.series_name,
        brand_name: result.match.brand_name, rank: result.match.rank,
        count: result.match.count, price: result.match.price,
      }, null, 2));
    } else {
      console.log(JSON.stringify({
        query: matchName, month: data.month, found: false, source: data.source,
        ambiguous: result ? result.ambiguous : false,
        candidates: result ? result.candidates : undefined,
      }, null, 2));
      process.exit(1);
    }
  } else if (outPath) {
    fs.writeFileSync(outPath, JSON.stringify(data, null, 2), 'utf8');
    console.error(`✓ ${data.list.length} 条 (${data.source}, ${data.elapsed_ms ?? 0}ms, ${data.pages} 页) → ${outPath}`);
  } else if (fullOutput) {
    process.stdout.write(JSON.stringify(data));
  } else {
    // 默认紧凑摘要: 不把几百条榜单灌进 agent 上下文
    console.log(JSON.stringify({
      month: data.month, requested_month: data.requested_month, energy: data.energy,
      count: data.count, pages: data.pages, depth: data.depth, elapsed_ms: data.elapsed_ms,
      source: data.source, available_months: data.available_months,
      top3: (data.list || []).slice(0, 3).map(x => `${x.series_name} ${x.count}`),
    }));
  }
}

main().catch(err => {
  audit({ event: 'error', month: monthArg || 'auto', error: String(err && err.message || err) });
  console.error(`✗ ${err && err.message || err}`);
  process.exit(1);
});

