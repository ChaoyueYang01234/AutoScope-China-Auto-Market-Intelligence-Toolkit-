// 快速探测: 更短超时
import { loadPuppeteer, chromePath } from './deps.mjs';
const puppeteer = await loadPuppeteer();

const ids = process.argv.slice(2);
if (ids.length === 0) { console.error('Usage: probe_fast.mjs <id1> ...'); process.exit(1); }

const browser = await puppeteer.launch({
  executablePath: chromePath(),
  headless: true,
  args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage'],
});

// 减少等待时间:从 3500ms → 1500ms,提高并发度
const CONCURRENCY = 4;
for (let i = 0; i < ids.length; i += CONCURRENCY) {
  const batch = ids.slice(i, i + CONCURRENCY);
  await Promise.all(batch.map(async id => {
    const page = await browser.newPage();
    await page.setRequestInterception(true);
    page.on('request', req => {
      const t = req.resourceType();
      if (['image', 'font', 'media'].includes(t) || req.url().includes('baidu.com')) req.abort();
      else req.continue();
    });
    try {
      const url = `https://car.autohome.com.cn/config/series/${id}.html`;
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 15000 });
      await new Promise(r => setTimeout(r, 1500));
      const data = await page.evaluate(() => {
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
          return r;
        }
        let name = '';
        const el = document.querySelector('.subnav, .main-title, [class*="series-name"], [class*="seriesname"], .car-name, h1');
        if (el) name = getText(el).split('\n')[0].trim();
        if (!name || name === '汽车之家') {
          name = (document.title || '').split(/[_\||]/).filter(s => s && !['汽车之家', '报价', '参数', '大全'].includes(s))[0] || '';
        }
        return name.slice(0, 40);
      });
      console.log(`${id}\t${data}`);
    } catch (e) {
      console.log(`${id}\tERROR`);
    } finally {
      await page.close();
    }
  }));
}
await browser.close();

