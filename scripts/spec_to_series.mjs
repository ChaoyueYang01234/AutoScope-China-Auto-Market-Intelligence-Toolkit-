// 从 spec_id 反推 series_id
// 用法: node spec_to_series.mjs <spec_id1> <spec_id2> ...
import { loadPuppeteer, chromePath } from './deps.mjs';
const puppeteer = await loadPuppeteer();

const specIds = process.argv.slice(2);
if (specIds.length === 0) {
  console.error('Usage: node spec_to_series.mjs <spec_id1> ...');
  process.exit(1);
}

const browser = await puppeteer.launch({
  executablePath: chromePath(),
  headless: true,
  args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage'],
});

for (const specId of specIds) {
  const page = await browser.newPage();
  await page.setRequestInterception(true);
  page.on('request', req => {
    const t = req.resourceType();
    if (['image', 'font', 'media'].includes(t) || req.url().includes('baidu.com')) {
      req.abort();
    } else {
      req.continue();
    }
  });
  try {
    // 访问 spec 页
    const url = `https://car.autohome.com.cn/config/spec/${specId}.html`;
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await new Promise(r => setTimeout(r, 2500));
    // 在页面上找 series 链接
    const result = await page.evaluate(() => {
      // 找所有 a[href*="config/series/"] 或 data-series-id
      const seriesLink = document.querySelector('a[href*="/config/series/"]');
      let seriesFromLink = '';
      if (seriesLink) {
        const m = seriesLink.href.match(/\/config\/series\/(\d+)\.html/);
        if (m) seriesFromLink = m[1];
      }
      // 找 data-series-id 属性
      const dataSeriesEl = document.querySelector('[data-series-id]');
      const dataSeries = dataSeriesEl ? dataSeriesEl.dataset.seriesId : '';
      // 车名从 h1 之类
      const titleEl = document.querySelector('h1, .cartype-title, [class*="spec-name"]');
      const title = titleEl ? titleEl.textContent.trim().slice(0, 40) : '';
      return { seriesFromLink, dataSeries, title };
    });
    console.log(`${specId}\t${result.seriesFromLink || result.dataSeries || '?'}\t${result.title}`);
  } catch (e) {
    console.log(`${specId}\tERROR\t${e.message.slice(0,60)}`);
  } finally {
    await page.close();
  }
}
await browser.close();

