// 轻量探测: 只取 series_name
// 用法: node probe_series.mjs <id1> <id2> ...
import { loadPuppeteer, chromePath } from './deps.mjs';
const puppeteer = await loadPuppeteer();

const ids = process.argv.slice(2);
if (ids.length === 0) {
  console.error('Usage: node probe_series.mjs <id1> <id2> ...');
  process.exit(1);
}

const browser = await puppeteer.launch({
  executablePath: chromePath(),
  headless: true,
  args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage'],
});

for (const id of ids) {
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
  try {
    const url = `https://car.autohome.com.cn/config/series/${id}.html`;
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await new Promise(r => setTimeout(r, 3500));
    const data = await page.evaluate(() => {
      // Build ::before map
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
      // Replace spans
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
        return r;
      }
      // Get series name + spec count
      let name = '';
      const el = document.querySelector('.subnav, .main-title, [class*="series-name"], [class*="seriesname"], .car-name, h1');
      if (el) name = getText(el).split('\n')[0].trim();
      if (!name || name === '汽车之家') {
        name = (document.title || '').split(/[_\||]/).filter(s => s && !['汽车之家', '报价', '参数', '大全'].includes(s))[0] || '';
      }
      // Get spec count from any spec row
      const specRows = document.querySelectorAll('[id^="spec_"]');
      return { name: name.slice(0, 40), specs: specRows.length };
    });
    console.log(`${id}\t${data.name}\t${data.specs}specs`);
  } catch (e) {
    console.log(`${id}\tERROR\t${e.message.slice(0,60)}`);
  } finally {
    await page.close();
  }
}
await browser.close();

