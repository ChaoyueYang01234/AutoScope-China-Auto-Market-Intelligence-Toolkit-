#!/usr/bin/env node
/**
 * 汽车之家 车型证件照（官方车型照片）抓取 v0.2.0
 * ============================================================
 * 用途: 给 work-autohome-tracker 已抓好的车系补「每车款一张官方车型照片」,
 *       并落成 manifest 供 json_to_xlsx.py --official-images 嵌入配置表。
 *
 * 用法:
 *   node fetch_official_images.mjs <series_id> [<series_id> ...] [options]
 *
 * options:
 *   --out <dir>        图片输出目录 (默认 /tmp/official_images_<sid>)
 *   --json-out <file>  manifest 输出路径 (默认 <out>/official_images_<sid>.json)
 *   --mode trim|series 取图模式 (默认 trim)
 *                      trim   = 每个车款取自己那组图里的代表图
 *                      series = 每个车款都取同一张「车系级官图」首张 (角度最统一, 同车系重复)
 *   --official-first   优先用「车款官图」(棚拍官方图), 没有再用车款主图
 *   --role-index <n>   取图组内第几张 (默认 0 = 第一张)
 *   --no-download      只解析不下载 (调试)
 *   --name <车系名>    覆盖车系名 (默认从页面解析)
 *
 * 取图优先级 (2026-11-16 实测口径):
 *   1. trim_main      该车款「车身外观」组首张 = 汽车之家的车款主图, 实测都是前 3/4 视角 → 跨车系角度统一
 *   2. trim_official  该车款「官图」组首张 = 棚拍官方图, 只有约 1~2 个车款有
 *   3. series_official 车系级官图首张 (该车款自身无图时)
 *   4. series_main    车系级外观首张 (车系官图校验不过时)
 *
 * 数据来源 (2026-11-16 实测):
 *   - 车款列表: https://car.autohome.com.cn/pic/series/{sid}.html   「按车型」区
 *   - 车款图片: https://car.autohome.com.cn/pic/series-s{specId}/{sid}.html  (该车款全部图, 不分页)
 *   - 车系分类: https://car.autohome.com.cn/pic/series/{sid}-{cat}.html[?page=N]  (60 张/页, 按车款成组)
 *   - 单图详情: https://www.autohome.com.cn/cars/imgs-{sid}-{specId}-{cat}-x/{picid}.html
 *       → __NEXT_DATA__.props.pageProps.imgInfo  (categoryid / originalpic / nowebppic / colorname)
 *
 * 关键坑 (2026-11-16 全部实测确认):
 *   1. 页面是 GB2312/GBK 但含 GBK 之外字节 → 必须用 gb18030 解码 (gbk 严格解码会抛错)
 *   2. **车款级 URL 的 {cat} 后缀不生效**: /pic/series-s{spec}/{sid}-1.html 与 -53.html
 *      与不带后缀返回的是同一批图。所以不能靠「打开 cat=1 页」来拿外观图。
 *   3. **每张图的真实类别写在详情链接里**: /imgs-{sid}-{spec}-{cat}-x/{picid}.html
 *      的 cat 段就是该图所属部位 → 用它分类, 比抓 __NEXT_DATA__ 省一次请求。
 *   4. 车款级页不支持分页 (?page= 无效); 车系级分类页支持分页, 但 60 张/页只覆盖 1~3 个车款。
 *   5. 原图 = 缩略图 URL 去掉尺寸前缀 (480x360_0_q95_c42_ → autohomecar__xxx.jpg)
 *   6. **原图尺寸不固定**: picFolder 下的官图是 3840x2880 4K; cardfs/product 下的是 1024x768。
 *      所以不能只按「>=1200 才要」硬拒, 而是取能拿到的最大宽度并如实记录尺寸。
 *   7. 汽车之家不提供任何「角度/内外饰」字段 → 角度一致性只能靠取图顺序保证。
 */

import fs from 'fs';
import path from 'path';

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';

const CAT_OFFICIAL = 53;   // 官图
const CAT_EXTERIOR = 1;    // 车身外观
const HIRES_WIDTH = 1200;   // 原图级宽度门槛 (>= 记为 hires)

// ---------- args ----------
const argv = process.argv.slice(2);
const sids = [];
const opts = { out: null, jsonOut: null, mode: 'trim', roleIndex: 0, download: true, name: null, officialFirst: false };
for (let i = 0; i < argv.length; i++) {
  const a = argv[i];
  if (a === '--out') opts.out = argv[++i];
  else if (a === '--json-out') opts.jsonOut = argv[++i];
  else if (a === '--mode') opts.mode = argv[++i];
  else if (a === '--role-index') opts.roleIndex = parseInt(argv[++i], 10) || 0;
  else if (a === '--no-download') opts.download = false;
  else if (a === '--name') opts.name = argv[++i];
  else if (a === '--official-first') opts.officialFirst = true;
  else if (/^\d+$/.test(a)) sids.push(parseInt(a, 10));
}
if (sids.length === 0) {
  console.error('用法: node fetch_official_images.mjs <series_id> [...] [--out DIR] [--json-out F] [--mode trim|series] [--role-index N] [--official-first] [--no-download]');
  process.exit(1);
}
if (!['trim', 'series'].includes(opts.mode)) {
  console.error(`[ERROR] --mode 只能是 trim|series, 收到 ${opts.mode}`);
  process.exit(1);
}

// ---------- http ----------
let gbSupported = true;
try { new TextDecoder('gb18030'); } catch (e) { gbSupported = false; }

async function httpGet(url, { binary = false, tries = 3 } = {}) {
  let lastErr = null;
  for (let t = 0; t < tries; t++) {
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), 30000);
    try {
      const res = await fetch(url, {
        signal: ac.signal,
        headers: { 'User-Agent': UA, 'Accept-Language': 'zh-CN,zh;q=0.9', 'Referer': 'https://car.autohome.com.cn/' },
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const buf = Buffer.from(await res.arrayBuffer());
      if (buf.length === 0) throw new Error('empty body');
      if (binary) return buf;
      if (gbSupported) return new TextDecoder('gb18030').decode(buf);
      return new TextDecoder('utf-8').decode(buf);
    } catch (e) {
      lastErr = e;
      if (t < tries - 1) await new Promise(r => setTimeout(r, 800 * (t + 1)));
    } finally {
      clearTimeout(timer);
    }
  }
  throw lastErr;
}

// 下载缓存: mode=series 时同车系多车款共用一张图, 避免重复下载
const dlCache = new Map();
const DL_CACHE_MAX = 6;
async function downloadBuf(url) {
  if (dlCache.has(url)) {
    const v = dlCache.get(url);
    dlCache.delete(url);
    dlCache.set(url, v);   // LRU: 命中后移到末尾
    return v;
  }
  const buf = await httpGet(url, { binary: true });
  dlCache.set(url, buf);
  while (dlCache.size > DL_CACHE_MAX) {
    const oldest = dlCache.keys().next().value;
    dlCache.delete(oldest);
  }
  return buf;
}

// ---------- parse ----------
function splitSections(html) {
  const marks = [...html.matchAll(/search-pic-left">([^<]*)<\/div>/g)];
  const map = {};
  for (let i = 0; i < marks.length; i++) {
    const start = marks[i].index + marks[i][0].length;
    const end = i + 1 < marks.length ? marks[i + 1].index : html.length;
    map[marks[i][1].replace(/[:：]\s*$/, '').trim()] = html.slice(start, end);
  }
  return map;
}

function parseTrims(html) {
  const sections = splitSections(html);
  const block = sections['按车型'] || html;
  const trims = [];
  const re = /<dt>([^<]*)<\/dt>|<li><a href="\/pic\/series-s(\d+)\/(\d+)\.html[^"]*"[^>]*>\s*([^<]*)<span class="font-grey999">\((\d+)张\)/g;
  let year = '';
  let m;
  while ((m = re.exec(block)) !== null) {
    if (m[1] !== undefined) { year = m[1].trim(); continue; }
    const name = m[4].trim();
    trims.push({
      spec_id: m[2],
      year,
      name,
      full_name: year ? `${year} ${name}` : name,
      photo_count: parseInt(m[5], 10) || 0,
    });
  }
  return trims;
}

function parseCats(html) {
  const sections = splitSections(html);
  const block = sections['按分类'] || '';
  const cats = [];
  const re = /<a href="\/pic\/series\/(\d+)-(\d+)\.html[^"]*"[^>]*>\s*([^<]*)<span class="font-grey999">\((\d+)张\)/g;
  let m;
  while ((m = re.exec(block)) !== null) {
    cats.push({ cat_id: parseInt(m[2], 10), name: m[3].trim(), count: parseInt(m[4], 10) || 0 });
  }
  return cats;
}

function parseSeriesName(html) {
  const m = html.match(/<title>([^<]+)<\/title>/);
  if (m) {
    let t = m[1].split(/[_|]/)[0].trim();
    t = t.replace(/图片.*$/, '').replace(/车型.*$/, '').trim();
    if (t) return t;
  }
  const h = html.match(/<h1[^>]*>([\s\S]{0,120}?)<\/h1>/);
  if (h) return h[1].replace(/<[^>]+>/g, '').trim();
  return '';
}

function parseImageItems(html) {
  const items = [];
  const chunkRe = /<li\b[^>]*>([\s\S]*?)<\/li>/g;
  let cm;
  while ((cm = chunkRe.exec(html)) !== null) {
    const chunk = cm[1];
    if (!chunk.includes('imgs-')) continue;
    const href = chunk.match(/href="([^"]*imgs-[^"]*)"/);
    if (!href) continue;
    const title = chunk.match(/title="([^"]*)"/);
    const alt = chunk.match(/alt="([^"]*)"/);
    const imgTag = chunk.match(/<img\b([^>]*)>/);
    let thumb = '';
    if (imgTag) {
      const webp = imgTag[1].match(/data-webp="([^"]+)"/);
      const src = imgTag[1].match(/src="([^"]+)"/);
      thumb = (webp ? webp[1] : (src ? src[1] : ''));
    }
    if (!thumb) continue;
    if (thumb.startsWith('//')) thumb = 'https:' + thumb;
    let detail = href[1];
    if (detail.startsWith('//')) detail = 'https:' + detail;
    items.push({
      detail: detail.split('#')[0],
      title: title ? title[1] : '',
      alt: alt ? alt[1] : '',
      thumb,
    });
  }
  return items;
}

function parseNextData(html) {
  const m = html.match(/<script id="__NEXT_DATA__" type="application\/json">([\s\S]*?)<\/script>/);
  if (!m) return null;
  try { return JSON.parse(m[1]); } catch (e) { return null; }
}

// 详情链接 /imgs-{sid}-{spec}-{cat}-x/{picid}.html → 该图真实所属部位
const DET_RE = /\/imgs-(\d+)-(\d+)-(\d+)-x\/(\d+)\.html/;
function catOf(detailUrl) {
  const m = String(detailUrl || '').match(DET_RE);
  return m ? parseInt(m[3], 10) : null;
}
function specOf(detailUrl) {
  const m = String(detailUrl || '').match(DET_RE);
  return m ? m[2] : null;
}

// 原图 = 缩略图 URL 去掉尺寸前缀
function originalFromThumb(thumb) {
  try {
    const u = new URL(thumb);
    const dir = u.pathname.replace(/\/[^/]*$/, '/');
    const file = u.pathname.split('/').pop();
    const stripped = file.replace(/^\d+x\d+_(?:[a-z]*\d+_)*/, '');
    if (stripped === file || !stripped.startsWith('autohomecar__')) return null;
    u.pathname = dir + stripped;
    u.search = '';
    return u.toString();
  } catch (e) { return null; }
}

// JPEG 尺寸 (SOF 解析) / PNG
function jpegSize(buf) {
  if (!buf || buf.length < 4) return null;
  if (buf[0] === 0x89 && buf[1] === 0x50) {
    return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20) };
  }
  let i = 2;
  while (i < buf.length - 9) {
    if (buf[i] !== 0xFF) { i++; continue; }
    const marker = buf[i + 1];
    const len = buf.readUInt16BE(i + 2);
    if (marker >= 0xC0 && marker <= 0xCF && marker !== 0xC4 && marker !== 0xC8 && marker !== 0xCC) {
      return { height: buf.readUInt16BE(i + 5), width: buf.readUInt16BE(i + 7) };
    }
    i += 2 + len;
  }
  return null;
}

function sanitizeName(s) {
  return String(s).replace(/[\\/:*?"<>|\s]+/g, '_').replace(/[_]+/g, '_').replace(/^_|_$/g, '') || 'unnamed';
}

const TIER_LABEL = {
  trim_main: '车款主图·车身外观首张',
  trim_official: '车款官图·棚拍官方图',
  series_official: '车系官方主图(该车款无图)',
  series_main: '车系外观首张(车系官图校验不过)',
  none: '无可用图片',
};

// ---------- 主流程 ----------
async function fetchSeries(sid) {
  const outDir = opts.out || `/tmp/official_images_${sid}`;
  fs.mkdirSync(outDir, { recursive: true });
  const jsonOut = opts.jsonOut || path.join(outDir, `official_images_${sid}.json`);

  const indexUrl = `https://car.autohome.com.cn/pic/series/${sid}.html`;
  const html = await httpGet(indexUrl);
  const seriesName = (opts.name || parseSeriesName(html) || `series_${sid}`).replace(/[【】\[\]]/g, '');
  const trims = parseTrims(html);
  const cats = parseCats(html);
  const officialCat = cats.find(c => c.cat_id === CAT_OFFICIAL);
  console.log(`[${sid}] ${seriesName} | 车款 ${trims.length} 款 | 官图总量 ${officialCat ? officialCat.count : 0} 张`);
  if (officialCat) console.log(`        部位分布: ${cats.map(c => `${c.name}(${c.count})`).join(' ')}`);

  const images = [];
  const usedFiles = new Set();

  // ---- 车系级兜底图 (mode=series 用, 也是 Tier C/D) ----
  const loadSeriesPick = async (cat) => {
    try {
      const its = parseImageItems(await httpGet(`https://car.autohome.com.cn/pic/series/${sid}-${cat}.html`));
      if (!its.length) return null;
      const it = its[Math.min(opts.roleIndex, its.length - 1)];
      const nd = parseNextData(await httpGet(it.detail));
      const info = nd && nd.props && nd.props.pageProps && nd.props.pageProps.imgInfo;
      return { item: it, tier: cat === CAT_OFFICIAL ? 'series_official' : 'series_main', category: cat, info: info || {}, valid: !info || Number(info.categoryid) === cat };
    } catch (e) { return null; }
  };
  const seriesOfficial = await loadSeriesPick(CAT_OFFICIAL);
  const seriesMain = seriesOfficial && seriesOfficial.valid ? null : await loadSeriesPick(CAT_EXTERIOR);

  for (const trim of trims) {
    // ---- 该车款的全部图片 (车款级页不支持分页, 一次拿到) ----
    let items = [];
    const trimPage = `https://car.autohome.com.cn/pic/series-s${trim.spec_id}/${sid}.html`;
    try {
      items = parseImageItems(await httpGet(trimPage)).filter(it => {
        const sp = specOf(it.detail);
        return sp === null || sp === String(trim.spec_id);
      });
    } catch (e) {
      console.log(`    [warn] ${trim.full_name} 车款图片页抓取失败: ${e.message}`);
    }

    const mainItem = items.find(it => catOf(it.detail) === CAT_EXTERIOR) || null;
    const officialItem = items.find(it => catOf(it.detail) === CAT_OFFICIAL) || null;

    const picks = {
      trim_main: mainItem ? { item: mainItem, tier: 'trim_main', category: CAT_EXTERIOR } : null,
      trim_official: officialItem ? { item: officialItem, tier: 'trim_official', category: CAT_OFFICIAL } : null,
      series_official: seriesOfficial && seriesOfficial.valid ? seriesOfficial : null,
      series_main: seriesMain && seriesMain.valid ? seriesMain : null,
    };

    // ---- 选图优先级 ----
    const order = opts.officialFirst
      ? ['trim_official', 'trim_main', 'series_official', 'series_main']
      : ['trim_main', 'trim_official', 'series_official', 'series_main'];
    if (opts.mode === 'series') {
      order.splice(0, order.length, 'series_official', 'series_main', 'trim_official', 'trim_main');
    }
    let picked = null;
    for (const k of order) {
      if (picks[k]) { picked = picks[k]; break; }
    }

    if (!picked) {
      console.log(`    [miss] ${trim.full_name} → 无可用图片`);
      images.push({
        trim: trim.full_name, spec_id: trim.spec_id, tier: 'none', tier_label: TIER_LABEL.none,
        degraded: true, note: '该车款在车款图/车款官图/车系官图/车系外观四个来源均未取到图片',
      });
      continue;
    }

    // ---- 取详情页 (原图字段 + 类别校验) ----
    let info = picked.info || {};
    try {
      const nd = parseNextData(await httpGet(picked.item.detail));
      const dinfo = nd && nd.props && nd.props.pageProps && nd.props.pageProps.imgInfo;
      if (dinfo) info = dinfo;
    } catch (e) { /* 用列表页信息继续 */ }

    // ---- 下载: 取能拿到的最大宽度, 如实记录尺寸 ----
    const candidates = [];
    const derived = originalFromThumb(picked.item.thumb);
    if (derived) candidates.push({ url: derived, kind: 'derived_original' });
    if (info.originalpic) candidates.push({ url: String(info.originalpic).replace(/^http:/, 'https:'), kind: 'detail_originalpic' });
    if (info.nowebppic) candidates.push({ url: String(info.nowebppic).replace(/^http:/, 'https:'), kind: 'detail_nowebppic' });
    if (picked.item.thumb) candidates.push({ url: picked.item.thumb, kind: 'thumbnail' });

    let saved = null;
    const tried = new Set();
    for (const c of candidates) {
      if (tried.has(c.url)) continue;
      tried.add(c.url);
      try {
        const buf = await downloadBuf(c.url);
        const size = jpegSize(buf);
        const width = size ? size.width : 0;
        if (!saved || width > (saved.width || 0)) {
          saved = { url: c.url, kind: c.kind, bytes: buf.length, width: size ? size.width : null, height: size ? size.height : null, buf };
        }
        if (width >= HIRES_WIDTH) break;   // 原图级, 够了
      } catch (e) { /* next */ }
    }

    if (!saved) {
      console.log(`    [miss] ${trim.full_name} → 图片下载失败`);
      images.push({
        trim: trim.full_name, spec_id: trim.spec_id, tier: picked.tier, tier_label: TIER_LABEL[picked.tier],
        degraded: true, thumb_url: picked.item.thumb, detail_url: picked.item.detail,
        note: '原图/详情页原图/缩略图 全部下载失败',
      });
      continue;
    }

    let fname = `${sanitizeName(seriesName)}_${sanitizeName(trim.full_name)}_证件照.jpg`;
    let n = 1;
    while (usedFiles.has(fname)) { fname = `${sanitizeName(seriesName)}_${sanitizeName(trim.full_name)}_证件照_${n}.jpg`; n++; }
    usedFiles.add(fname);
    if (opts.download) fs.writeFileSync(path.join(outDir, fname), saved.buf);

    const primaryTier = opts.mode === 'series' ? 'series_official' : (opts.officialFirst ? 'trim_official' : 'trim_main');
    const degraded = picked.tier !== primaryTier;
    const hires = !!(saved.width && saved.width >= HIRES_WIDTH);
    const altOfficial = officialItem ? (originalFromThumb(officialItem.thumb) || officialItem.thumb) : null;
    const altMain = mainItem ? (originalFromThumb(mainItem.thumb) || mainItem.thumb) : null;

    images.push({
      trim: trim.full_name,
      spec_id: trim.spec_id,
      tier: picked.tier,
      tier_label: TIER_LABEL[picked.tier] || picked.tier,
      category: picked.category,
      alt: picked.item.alt || '',
      thumb_url: picked.item.thumb,
      orig_url: saved.url,
      detail_url: picked.item.detail,
      file: fname,
      bytes: saved.bytes,
      width: saved.width,
      height: saved.height,
      hires,
      download_kind: saved.kind,
      degraded,
      // 同车款的另一个来源, 供人工替换
      alt_official_url: picked.tier === 'trim_main' ? altOfficial : null,
      alt_main_url: picked.tier === 'trim_official' ? altMain : null,
      note: [
        degraded ? `未取到${TIER_LABEL[primaryTier] || primaryTier}, 已按兜底链降级取图` : '',
        hires ? '' : `该图最大可用尺寸仅 ${saved.width}x${saved.height}, 非原图级(>=${HIRES_WIDTH}px)`,
      ].filter(Boolean).join('; '),
    });
    console.log(`    ✓ ${trim.full_name} → ${picked.tier} / ${saved.width}x${saved.height} / ${(saved.bytes / 1024).toFixed(0)}KB${degraded ? ' [降级]' : ''}${hires ? '' : ' [非原图]'}`);
  }

  const manifest = {
    schema: 'autohome_official_images/1',
    generated_at: new Date().toISOString(),
    series_id: sid,
    series_name: seriesName,
    mode: opts.mode,
    official_first: opts.officialFirst,
    role_index: opts.roleIndex,
    primary_tier: opts.mode === 'series' ? 'series_official' : (opts.officialFirst ? 'trim_official' : 'trim_main'),
    source_index_url: indexUrl,
    categories: cats,
    trim_total: trims.length,
    image_total: images.filter(i => i.file).length,
    degraded_total: images.filter(i => i.degraded).length,
    hires_total: images.filter(i => i.hires).length,
    images,
  };
  fs.writeFileSync(jsonOut, JSON.stringify(manifest, null, 2), 'utf8');
  console.log(`  → manifest: ${jsonOut} (取到 ${manifest.image_total}/${trims.length}, 降级 ${manifest.degraded_total}, 原图级 ${manifest.hires_total})`);
  return manifest;
}

const all = [];
for (const sid of sids) {
  try {
    all.push(await fetchSeries(sid));
  } catch (e) {
    console.error(`[ERROR] sid ${sid} 失败: ${e.message}`);
    process.exitCode = 1;
  }
}
if (all.length > 1) {
  const summary = all.map(m => `${m.series_name}(${m.series_id}): ${m.image_total}/${m.trim_total} 张, 降级 ${m.degraded_total}`).join(' | ');
  console.log(`\n汇总: ${summary}`);
}

