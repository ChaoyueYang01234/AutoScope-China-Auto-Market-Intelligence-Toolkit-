#!/usr/bin/env node
// Fetch AutoHome seat-gallery metadata through Browserless and optionally save
// the gallery thumbnails locally. No vehicle configuration or sales endpoints.
import fs from 'node:fs/promises';
import path from 'node:path';

const args = process.argv.slice(2);
const value = (name, fallback = null) => {
  const i = args.indexOf(name);
  return i >= 0 && i + 1 < args.length ? args[i + 1] : fallback;
};
const has = (name) => args.includes(name);
const seriesId = value('--series-id');
const outFile = value('--out');
const imagesDir = value('--download-thumbnails');
const limit = Number(value('--limit', '0'));
const perSpec = Number(value('--per-spec', '0'));
const randomSeed = value('--random-seed', null);
const base = (value('--browserless') || process.env.BROWSERLESS_URL || 'http://browserless:3000').replace(/\/$/, '');
const delayMs = Number(value('--delay-ms', '120'));
const pageConcurrency = Math.max(1, Number(value('--page-concurrency', '4')));
const maxPages = Number(value('--max-pages', '100'));
const concurrency = Math.max(1, Number(value('--concurrency', '8')));
const specIdsArg = value('--spec-ids', '');
const specIds = new Set(specIdsArg ? specIdsArg.split(',').map((x) => x.trim()).filter(Boolean) : []);

if (!seriesId || !/^\d+$/.test(seriesId) || !outFile) {
  console.error('Usage: node scripts/fetch_seat_images.mjs --series-id <id> --out <manifest.json> [--download-thumbnails <dir>] [--spec-ids 78270,80065] [--concurrency 8] [--page-concurrency 4] [--browserless http://browserless:3000]');
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

async function pageHtml(page) {
  const url = `https://car.autohome.com.cn/pic/series/${seriesId}-3.html?page=${page}`;
  let lastError;
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const response = await fetch(`${base}/content`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ url }),
        signal: AbortSignal.timeout(30000),
      });
      const html = await response.text();
      if (!response.ok) throw new Error(`Browserless HTTP ${response.status}: ${html.slice(0, 200)}`);
      if (!html.includes(`series/${seriesId}-3.html`)) {
        // Some pages do not repeat their own URL in source; title/category checks follow.
        if (!html.includes('车厢座椅') && !html.includes('车厢座椅图片')) {
          throw new Error(`page ${page}: expected AutoHome gallery markers missing`);
        }
      }
      return html;
    } catch (error) {
      lastError = error;
      if (attempt < 3) await sleep(500 * attempt);
    }
  }
  throw new Error(`page ${page} failed: ${lastError?.message || lastError}`);
}

function parseTotal(html) {
  const patterns = [
    /車廂座椅\s*\((\d+)張\)/,
    /车厢座椅[^\n]{0,120}?\((\d+)张\)/,
    /車廂座椅[^\n]{0,120}?\((\d+)張\)/,
    /\((\d+)张\)/,
  ];
  for (const re of patterns) {
    const match = html.match(re);
    if (match) return Number(match[1]);
  }
  return null;
}

function parseItems(html, page) {
  const re = /<li>\s*<a href="https?:\/\/www\.autohome\.com\.cn\/cars\/imgs-(\d+)-(\d+)-(\d+)-([A-Za-z0-9-]+)\/(\d+)\.html"\s+title="([^"]*)"[^>]*>\s*<img[^>]*data-webp="([^"]+)"/gs;
  const result = [];
  for (const m of html.matchAll(re)) {
    const [, sid, specid, categoryId, colorId, picid, specName, rawThumb] = m;
    if (sid !== seriesId) continue;
    if (categoryId !== '3') continue;
    const thumb = rawThumb.startsWith('//') ? `https:${rawThumb}` : rawThumb;
    const original = thumb.replace(/\/\d+x\d+_0_q95_c\d+_/, '/');
    if (original === thumb) throw new Error(`Cannot derive original URL for pic_id=${picid}`);
    result.push({
      series_id: Number(sid),
      specid: Number(specid),
      spec_name: specName,
      category_id: Number(categoryId),
      color_id: colorId,
      picid: Number(picid),
      gallery_page: page,
      gallery_order: null,
      thumb,
      original,
      detail_url: `https://www.autohome.com.cn/cars/imgs-${sid}-${specid}-${categoryId}-${colorId}/${picid}.html`,
      unique_key: (() => {
        const m = original.match(/(autohomecar__[^./?]+)/);
        return m ? m[1] : `autohome:${sid}:${picid}`;
      })(),
    });
  }
  return result;
}

async function saveThumbnails(items) {
  await fs.mkdir(imagesDir, { recursive: true });
  const failed = [];
  let nextIndex = 0;
  let finished = 0;
  const total = items.length;
  async function worker() {
    while (true) {
      const i = nextIndex++;
      if (i >= total) return;
      const item = items[i];
      const dest = path.join(imagesDir, `${item.picid}.jpg`);
      try {
        try {
          const existing = await fs.readFile(dest);
          if (existing.length > 1000) {
            item.local_path = dest;
            item.thumbnail_bytes = existing.length;
            finished++;
            continue;
          }
        } catch {}
        const r = await fetch(item.thumb, {
          headers: { 'user-agent': 'Mozilla/5.0', referer: 'https://car.autohome.com.cn/' },
          signal: AbortSignal.timeout(20000),
        });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const bytes = Buffer.from(await r.arrayBuffer());
        if (bytes.length < 1000) throw new Error(`unexpectedly small response (${bytes.length} bytes)`);
        await fs.writeFile(dest, bytes);
        item.local_path = dest;
        item.thumbnail_bytes = bytes.length;
      } catch (error) {
        failed.push({ picid: item.picid, url: item.thumb, error: error.message });
      }
      finished++;
      if (finished % 50 === 0 || finished === total) {
        console.log(`downloaded ${finished}/${total}; failures=${failed.length}`);
      }
      if (delayMs > 0) await sleep(delayMs);
    }
  }
  await Promise.all(Array.from({ length: Math.min(concurrency, Math.max(1, total)) }, () => worker()));
  return failed;
}

try {
  const first = await pageHtml(1);
  const total = parseTotal(first);
  if (!Number.isInteger(total) || total <= 0) throw new Error('Could not determine seat-gallery total count');
  const pages = Math.ceil(total / 60);
  if (pages > maxPages) throw new Error(`Refusing unexpected page count ${pages} (max ${maxPages})`);
  console.log(`series=${seriesId} category=3 total=${total} pages=${pages}`);
  const items = parseItems(first, 1);
  if (pages > 1) {
    const perPage = new Array(pages + 1).fill(null);
    perPage[1] = parseItems(first, 1);
    let nextPage = 2;
    let indexed = 1;
    async function pageWorker() {
      while (true) {
        const page = nextPage++;
        if (page > pages) return;
        if (delayMs > 0) await sleep(delayMs);
        const html = await pageHtml(page);
        perPage[page] = parseItems(html, page);
        indexed++;
        console.log(`indexed page ${page}/${pages}; pages_done=${indexed}`);
      }
    }
    await Promise.all(Array.from({ length: Math.min(pageConcurrency, pages - 1) }, () => pageWorker()));
    for (let page = 2; page <= pages; page++) items.push(...perPage[page]);
  }
  const ids = new Set();
  const unique = [];
  for (const item of items) {
    if (ids.has(item.picid)) continue;
    ids.add(item.picid);
    item.gallery_order = unique.length + 1;
    unique.push(item);
  }
  if (unique.length !== total) {
    throw new Error(`Gallery count mismatch: page count says ${total}, parsed ${unique.length}; refusing to write an incomplete manifest`);
  }
  let selected = unique;
  if (specIds.size > 0) {
    selected = selected.filter((item) => specIds.has(String(item.specid)));
    if (selected.length === 0) throw new Error(`No gallery items matched --spec-ids ${[...specIds].join(',')}`);
  }
  if (randomSeed !== null) {
    let seed = Number(randomSeed) >>> 0;
    const random = () => {
      seed = (seed + 0x6D2B79F5) >>> 0;
      let t = seed;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
    const groups = new Map();
    for (const item of unique) {
      if (!groups.has(item.specid)) groups.set(item.specid, []);
      groups.get(item.specid).push(item);
    }
    selected = [];
    for (const group of groups.values()) {
      for (let i = group.length - 1; i > 0; i--) {
        const j = Math.floor(random() * (i + 1));
        [group[i], group[j]] = [group[j], group[i]];
      }
      selected.push(...group.slice(0, perSpec > 0 ? perSpec : group.length));
    }
    selected.sort((a, b) => a.gallery_order - b.gallery_order);
  } else if (limit > 0) {
    selected = unique.slice(0, limit);
  } else if (perSpec > 0) {
    const counts = new Map();
    selected = unique.filter((item) => {
      const n = counts.get(item.specid) || 0;
      if (n >= perSpec) return false;
      counts.set(item.specid, n + 1);
      return true;
    });
  }
  const specCounts = new Map();
  for (const item of selected) specCounts.set(`${item.specid}\t${item.spec_name}`, (specCounts.get(`${item.specid}\t${item.spec_name}`) || 0) + 1);
  let failed = [];
  if (imagesDir) failed = await saveThumbnails(selected);
  const out = {
    schema_version: 1,
    source: 'AutoHome gallery category 3; metadata fetched with Browserless',
    series_id: Number(seriesId),
    category_id: 3,
    expected_total: total,
    parsed_total: unique.length,
    sample_limit: limit || null,
    sample_method: randomSeed !== null ? 'stratified_random_by_spec' : (limit || perSpec ? 'gallery_order' : 'all'),
    random_seed: randomSeed !== null ? Number(randomSeed) : null,
    sample_count: selected.length,
    pages,
    extracted_at: new Date().toISOString(),
    specs: [...specCounts].map(([key, count]) => {
      const [specid, name] = key.split('\t');
      return { specid: Number(specid), name, image_count: count };
    }),
    images: selected,
    download_failures: failed,
  };
  await fs.mkdir(path.dirname(path.resolve(outFile)), { recursive: true });
  await fs.writeFile(outFile, `${JSON.stringify(out, null, 2)}\n`);
  console.log(`manifest=${outFile} total=${unique.length} selected=${selected.length} specs=${specCounts.size} download_failures=${failed.length}`);
  if (failed.length) process.exitCode = 1;
} catch (error) {
  console.error(`ERROR: ${error.message}`);
  process.exitCode = 1;
}
