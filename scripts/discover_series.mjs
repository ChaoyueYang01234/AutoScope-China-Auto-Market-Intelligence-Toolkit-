// discover_series.mjs — 汽车之家 series_id 批量发现脚本
// ============================================
// 替代逐个 ID 探测 (3.5s+/个, 易失败), 改为按 brand 抓价格页, 一次拿全该品牌所有车系
//
// 用法:
//   node discover_series.mjs --brand 577               # 单 brand
//   node discover_series.mjs --brand 577 575 582       # 多 brand 共享 browser
//   node discover_series.mjs --name 方程豹 吉利银河     # 按品牌名
//   node discover_series.mjs --search 钛7              # 按车系名 (在 cache 里)
//   node discover_series.mjs --model "猛士M701"        # 按车系名通用发现 (实时品牌表→品牌前缀→抓该品牌)
//   node discover_series.mjs --brand-list             # 全量品牌表 (名称 + brandId)
//   node discover_series.mjs --all-known              # 跑全部 12 个已知 brand
//   --refresh     强制刷新, 忽略 cache
//   --json-out F  输出到文件 (默认 stdout)
//   --cache-dir D cache 目录 (默认 /tmp/discover_cache)
//
// 性能: ~5-6s/brand (单 page, 一次 browser 跑多个 brand 共享实例)
// 准确率: 100% (3/3 已知车型验证, 反混淆 + 真实 DOM 拿车名)
//
// 已知 brandId (来自 AsLeftMenu/As_LeftListNew.ashx, 可能随时间变):
const KNOWN_BRANDS = {
  '比亚迪': 75,
  '长安启源': 582,
  '大众': 1,
  '方程豹': 577,
  '丰田': 3,
  '吉利汽车': 25,
  '吉利银河': 575,
  '理想汽车': 345,
  '零跑汽车': 318,
  '特斯拉': 133,
  '五菱汽车': 114,
  '小米汽车': 489,
  'MG': 20,
  // v0.0.8 (2026-08-19): 新增 11 个 brand - 抓取截图 31 款新车
  '宝马': 15,
  '奔驰': 36,
  '奥迪': 33,
  '本田': 14,
  '日产': 63,
  '蔚来': 284,
  '小鹏': 275,
  '极氪': 456,
  '深蓝汽车': 530,
  '智界': 595,
  'AITO 问界': 609,
  '华境': 686
};

import { loadPuppeteer, chromePath } from './deps.mjs';
const puppeteer = await loadPuppeteer();
import fs from 'fs';
import path from 'path';

// v-portable: 浏览器路径改由 ./deps.mjs 统一解析(CHROME_PATH → PATH → 常见安装位置)

// ====== 子品牌 → 母品牌 映射（汽车之家品牌表里部分子品牌不单列） ======
function loadSubBrands() {
  const f = path.join(path.dirname(new URL(import.meta.url).pathname), '..', 'references', 'series_ledger', 'sub_brands.json');
  try {
    const d = JSON.parse(fs.readFileSync(f, 'utf8'));
    return d.map || {};
  } catch (e) { return {}; }
}

// ====== 名称归一化（与 skill 台账归一化口径一致: NFKC / 去空白 / 去分隔符 / 小写） ======
function normKey(s) {
  return (s || '').normalize('NFKC')
    .replace(/[\s\u3000]/g, '')
    .replace(/[\u00b7\u30fb\u2022]/g, '')
    .replace(/[-_\u2013\u2014/]/g, '')
    .toLowerCase();
}

// ====== 实时品牌表 (brandId ↔ 品牌名), 7 天缓存 ======
async function fetchBrandList(page) {
  const f = path.join(opts.cacheDir, 'brand_list.json');
  if (!opts.refresh && fs.existsSync(f)) {
    try {
      const d = JSON.parse(fs.readFileSync(f, 'utf8'));
      if (d.brands && Date.now() - new Date(d.fetchedAt).getTime() < 7 * 24 * 3600 * 1000) {
        console.error(`[cache] 品牌表: ${d.brands.length} 个`);
        return d.brands;
      }
    } catch (e) {}
  }
  await page.goto('https://car.autohome.com.cn/price/brand-1.html', { waitUntil: 'domcontentloaded', timeout: 30000 });
  await new Promise(r => setTimeout(r, 4500));
  const brands = await page.evaluate(() => [...document.querySelectorAll('a[href*="/price/brand-"]')].map(a => {
    const m = a.href.match(/brand-(\d+)\.html/);
    const t = (a.textContent || '').trim();
    const cm = t.match(/\((\d+)\)\s*$/);
    return { id: m ? m[1] : null, name: t.replace(/\(\d+\)\s*$/, '').trim(), count: cm ? parseInt(cm[1], 10) : null };
  }).filter(x => x.id));
  const seen = new Set();
  const uniq = brands.filter(x => { if (seen.has(x.id)) return false; seen.add(x.id); return true; });
  fs.mkdirSync(opts.cacheDir, { recursive: true });
  fs.writeFileSync(f, JSON.stringify({ fetchedAt: new Date().toISOString(), brands: uniq }, null, 2));
  console.error(`[fetch] 品牌表: ${uniq.length} 个`);
  return uniq;
}

// ====== 参数解析 ======
const args = process.argv.slice(2);
const opts = { brand: [], name: [], search: [], model: [], brandList: false, refresh: false, allKnown: false, jsonOut: null, cacheDir: '/tmp/discover_cache' };
for (let i = 0; i < args.length; i++) {
  if (args[i] === '--brand') {
    while (++i < args.length && !args[i].startsWith('--')) opts.brand.push(args[i]);
    i--;
  } else if (args[i] === '--name') {
    while (++i < args.length && !args[i].startsWith('--')) opts.name.push(args[i]);
    i--;
  } else if (args[i] === '--search') {
    while (++i < args.length && !args[i].startsWith('--')) opts.search.push(args[i]);
    i--;
  } else if (args[i] === '--model') {
    while (++i < args.length && !args[i].startsWith('--')) opts.model.push(args[i]);
    i--;
  } else if (args[i] === '--brand-list') {
    opts.brandList = true;
  } else if (args[i] === '--refresh') opts.refresh = true;
  else if (args[i] === '--all-known') opts.allKnown = true;
  else if (args[i] === '--json-out') opts.jsonOut = args[++i];
  else if (args[i] === '--cache-dir') opts.cacheDir = args[++i];
  else if (args[i] === '--help' || args[i] === '-h') {
    console.log('Usage: node discover_series.mjs [options]');
    console.log('  --brand <id1> [id2 ...]    按 brandId 抓');
    console.log('  --name <name1> [name2 ...] 按品牌名查 (内置 12 个映射)');
    console.log('  --search <keyword>         按车系名 (在 cache 里)');
    console.log('  --model <name1> [name2]    按车系名通用发现: 实时品牌表→品牌前缀→抓该品牌→名称匹配');
    console.log('  --brand-list               输出全量品牌表 (名称 + brandId)');
    console.log('  --all-known                跑全部 12 个内置 brand');
    console.log('  --refresh                  强制刷新 (忽略 cache)');
    console.log('  --json-out <path>          输出到文件 (默认 stdout)');
    console.log('  --cache-dir <path>         cache 目录 (默认 /tmp/discover_cache)');
    process.exit(0);
  } else {
    console.error(`Unknown arg: ${args[i]}`);
    process.exit(1);
  }
}

if (opts.allKnown) opts.brand.push(...Object.values(KNOWN_BRANDS));
if (opts.name.length) {
  for (const n of opts.name) {
    if (KNOWN_BRANDS[n] != null) opts.brand.push(KNOWN_BRANDS[n]);
    else console.error(`Unknown brand name: ${n} (known: ${Object.keys(KNOWN_BRANDS).join(', ')})`);
  }
}

if (opts.brand.length === 0 && opts.search.length === 0 && opts.model.length === 0 && !opts.brandList) {
  console.error('Usage: node discover_series.mjs --brand <id> | --name <name> | --search <keyword> | --model <车系名> | --brand-list | --all-known');
  console.error('Try --help for more');
  process.exit(1);
}

fs.mkdirSync(opts.cacheDir, { recursive: true });

// ====== 核心抓取函数 ======
async function fetchBrand(page, brandId) {
  const url = `https://car.autohome.com.cn/price/brand-${brandId}.html`;
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  // SPA 渲染 + ::before 反混淆规则注入
  await new Promise(r => setTimeout(r, 4500));
  return page.evaluate(() => {
    // 反混淆
    const map = {};
    try {
      for (const sheet of document.styleSheets) {
        for (const rule of sheet.cssRules) {
          if (rule.selectorText && rule.selectorText.includes('hs_kw')) {
            const m = rule.selectorText.match(/hs_kw(\d+)_(\w+)/);
            if (m) {
              const cm = rule.style.content?.match(/^["'](.+)["']$/);
              if (cm) map[`${m[2]}:${parseInt(m[1])}`] = cm[1];
            }
          }
        }
      }
    } catch (e) {}
    for (const span of document.querySelectorAll('span[class*="hs_kw"]')) {
      const m = span.className.match(/hs_kw(\d+)_(\w+)/);
      if (m) {
        const c = map[`${m[2]}:${parseInt(m[1])}`];
        if (c) span.parentNode.replaceChild(document.createTextNode(c), span);
      }
    }
    function getText(el) {
      let r = '';
      for (const n of el.childNodes) {
        if (n.nodeType === 3) r += n.textContent;
        else if (n.nodeType === 1) r += getText(n);
      }
      return r.replace(/\s+/g, ' ').trim();
    }
    // 拿车系 + 价格
    const items = [];
    const seriesLinks = document.querySelectorAll('a[href*="/config/series/"]');
    for (const a of seriesLinks) {
      const m = a.href.match(/\/config\/series\/(\d+)\.html/);
      if (!m) continue;
      const sid = m[1];
      // 向上找 .list-cont-main 容器
      let p = a;
      for (let i = 0; i < 8; i++) {
        if (!p.parentElement) break;
        p = p.parentElement;
        if (p.classList && p.classList.contains('list-cont-main')) break;
      }
      const titleEl = p.querySelector('.main-title');
      const leverEl = p.querySelector('.main-lever');
      const titleText = titleEl ? getText(titleEl) : '';
      const leverText = leverEl ? getText(leverEl) : '';
      // 车名 = "车名用户评分：4.49" 切掉 "用户评分" 之前的部分
      const name = titleText.split('用户评分')[0].trim();
      if (!name) continue;
      // 价格
      const priceM = leverText.match(/指导价[：:]\s*([\d.]+-[\d.]+万)/);
      const price = priceM ? priceM[1] : '';
      // 级别: main-lever 第一段 (到 续航/发动机/电动机/指导价/外观/充电时间/车身结构/变速箱 边界)
      const levelText = leverText.split(/续航|发动机|电动机|指导价|外观|充电时间|车身结构|变速箱|变\s*速\s*箱|能\s*源/)[0];
      const levelM = levelText.match(/级\s*别[：:]\s*(.+)/);
      const level = levelM ? levelM[1].trim() : '';
      items.push({ sid, name, price, level });
    }
    // 去重 (按 sid), 价格取有值的那条
    const seen = new Map();
    for (const it of items) {
      if (!seen.has(it.sid) || (it.price && !seen.get(it.sid).price)) {
        seen.set(it.sid, it);
      }
    }
    return Array.from(seen.values());
  });
}

function getBrandName(brandId) {
  for (const [n, id] of Object.entries(KNOWN_BRANDS)) if (id === brandId) return n;
  return `brand-${brandId}`;
}

function cachePath(brandId) {
  return path.join(opts.cacheDir, `brand_${brandId}.json`);
}

// ====== --model 模式: 按车系名通用发现（台账未命中时的回落主路） ======
// 流程: 实时品牌表 → 品牌名前缀候选 → 抓该品牌价格页拿到全部车系 → 名称归一化匹配
if (opts.model.length > 0 || opts.brandList) {
  const tm = Date.now();
  const browser = await puppeteer.launch({
    executablePath: chromePath(),
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage'],
  });
  let modelResults = [];
  let ambiguous = false;
  try {
    const page = await browser.newPage();
    await page.setExtraHTTPHeaders({
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
      'Accept-Language': 'zh-CN,zh;q=0.9'
    });
    await page.setRequestInterception(true);
    page.on('request', req => {
      const t = req.resourceType();
      if (['image', 'font', 'media'].includes(t) ||
          req.url().includes('analytics') || req.url().includes('baidu.com')) {
        req.abort();
      } else {
        req.continue();
      }
    });
    const brands = await fetchBrandList(page);

    if (opts.brandList) {
      const out = opts.jsonOut ? JSON.stringify(brands, null, 2) : JSON.stringify(brands);
      if (opts.jsonOut) fs.writeFileSync(opts.jsonOut, out);
      else process.stdout.write(out + '\n');
      console.error(`[done] ${brands.length} brands in ${Date.now() - tm}ms`);
      process.exit(0);
    }

    for (const q of opts.model) {
      const nq = normKey(q);
      // 品牌前缀候选（品牌名最长者优先，避免「长安」吃掉「长安启源」）
      let cands = brands.filter(b => { const nb = normKey(b.name); return nb && nq.startsWith(nb); })
        .sort((a, b) => normKey(b.name).length - normKey(a.name).length)
        .slice(0, 4);
      // 前缀推断不出品牌 → 查子品牌映射（如「祥菱U9」→ 母品牌「福田」）
      if (!cands.length) {
        const sub = loadSubBrands();
        for (const [subName, parent] of Object.entries(sub)) {
          if (nq.startsWith(normKey(subName))) {
            const hit = brands.filter(b => normKey(b.name) === normKey(parent) || normKey(b.name).startsWith(normKey(parent)));
            if (hit.length) { cands = hit.slice(0, 2); console.error(`[model] 子品牌映射: ${subName} → ${parent}`); break; }
          }
        }
      }
      if (!cands.length) {
        console.error(`[model] "${q}" 无法从名称推断品牌（品牌表无前缀匹配）→ 用 --brand <品牌名> 或 --brand-list 查品牌名后重试`);
        continue;
      }
      const sids = new Set();
      for (const bc of cands) {
        const series = await fetchBrand(page, bc.id);
        const exact = series.filter(s => normKey(s.name) === nq);
        const soft = exact.length ? [] : series.filter(s => normKey(s.name).includes(nq) || nq.includes(normKey(s.name)));
        for (const s of exact.concat(soft)) {
          sids.add(s.sid);
          modelResults.push({ ...s, brandId: bc.id, brand: bc.name,
            matched: exact.length ? 'exact' : 'contains', query: q });
        }
        if (exact.length) break;   // 精确命中就不再试其他候选品牌
      }
      if (sids.size > 1) ambiguous = true;
    }
  } finally {
    await browser.close();
  }
  const outText = opts.jsonOut ? JSON.stringify(modelResults, null, 2) : JSON.stringify(modelResults);
  if (opts.jsonOut) fs.writeFileSync(opts.jsonOut, outText);
  else process.stdout.write(outText + '\n');
  console.error(`[done] ${modelResults.length} series in ${Date.now() - tm}ms`);
  // 退出码: 0=命中 / 3=未命中(需回落或人工) / 4=命中不唯一(并列候选交人工, 不猜)
  process.exit(modelResults.length === 0 ? 3 : (ambiguous ? 4 : 0));
}

// ====== 主流程 ======
const t0 = Date.now();
let allResults = [];
const brandIds = [...new Set(opts.brand.map(Number))];

// 加载 cache
if (!opts.refresh) {
  const stillNeed = [];
  for (const id of brandIds) {
    const f = cachePath(id);
    if (fs.existsSync(f)) {
      try {
        const data = JSON.parse(fs.readFileSync(f, 'utf8'));
        if (data.series && Date.now() - new Date(data.fetchedAt).getTime() < 7 * 24 * 3600 * 1000) {
          allResults.push(...data.series);
          console.error(`[cache] ${getBrandName(id)} (${id}): ${data.series.length} series`);
          continue;
        }
      } catch (e) {}
    }
    stillNeed.push(id);
  }
  brandIds.length = 0;
  brandIds.push(...stillNeed);
}

if (brandIds.length > 0) {
  const browser = await puppeteer.launch({
    executablePath: chromePath(),
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage'],
  });
  try {
    const page = await browser.newPage();
    await page.setExtraHTTPHeaders({
      'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
      'Accept-Language': 'zh-CN,zh;q=0.9'
    });
    await page.setRequestInterception(true);
    page.on('request', req => {
      const t = req.resourceType();
      if (['image', 'font', 'media'].includes(t) ||
          req.url().includes('analytics') || req.url().includes('baidu.com')) {
        req.abort();
      } else {
        req.continue();
      }
    });
    for (const id of brandIds) {
      const t1 = Date.now();
      try {
        const series = await fetchBrand(page, id);
        const t2 = Date.now();
        const brandName = getBrandName(id);
        const enriched = series.map(s => ({ ...s, brandId: id, brand: brandName }));
        allResults.push(...enriched);
        // 写 cache
        fs.writeFileSync(cachePath(id), JSON.stringify({
          brandId: id, brand: brandName, fetchedAt: new Date().toISOString(), series: enriched
        }, null, 2));
        console.error(`[fetch] ${brandName} (${id}): ${series.length} series, ${t2-t1}ms`);
      } catch (e) {
        console.error(`[fail] brand ${id}: ${e.message.slice(0, 100)}`);
      }
    }
  } finally {
    await browser.close();
  }
}

// ====== search 模式: 在 allResults 里搜车系名 ======
if (opts.search.length > 0) {
  const filtered = allResults.filter(r =>
    opts.search.some(kw => r.name.toLowerCase().includes(kw.toLowerCase()))
  );
  allResults = filtered;
  console.error(`[search] ${opts.search.join('|')} → ${filtered.length} matches`);
}

const elapsed = Date.now() - t0;
const out = opts.jsonOut ? JSON.stringify(allResults, null, 2) : JSON.stringify(allResults);

if (opts.jsonOut) {
  fs.writeFileSync(opts.jsonOut, out);
  console.error(`[done] ${allResults.length} series in ${elapsed}ms, written to ${opts.jsonOut}`);
} else {
  process.stdout.write(out + '\n');
  console.error(`[done] ${allResults.length} series in ${elapsed}ms`);
}

