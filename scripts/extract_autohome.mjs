/**
 * 汽车之家配置页抓取工具 v0.0.13
 *
 * v0.0.13 变更 (2026-08-20):
 *   - Bug fix: getCellValue 优先级错乱 — icon 检查 (i.icons-standard/select) 提前到 fontf 检查前面
 *     根因: autohome 标配/选配 cell 真实 DOM 是 <div class="fontf"><i class="icons-standard"></i></div>,
 *     fontf 只是 padding/对齐容器, 不是"无值"标记. v0.0.8-0.0.12 中 fontf.textContent === '' 先于 icon 检测,
 *     导致所有 fontf 包裹的 icon cell 被误判为 "-" (空), 主动安全/空调/灯光/驾驶功能等 section 大面积空值.
 *     修复后这些 section 的空值率从 39% → <5% (蔚来ES9 实测).
 *
 * v0.0.11 变更 (2026-08-20):
 *   - Bug A 修: tab_200 选装包行 tr_400/tr_401 th 为空 (<div>&nbsp;</div>),
 *              v0.0.10 因 paramName="" 丢弃整行 → 改用 row 内首个 .bag p>span 作 param name 兜底
 *   - Bug A 修: 选装包 cell value 走 .bag.optional/.bag.default 提取 (p>span 名字 + p>em 价格)
 *              格式: "舒享升级包 (10000元)" ; fontf &nbsp; → "-"
 *   - Bug B 修: 颜色 cell (tr_2003/tr_2004 ul.color-ul) 走 a[title]/span[title] + em[style*="background-color"] 提取
 *              单色: "山水绿 (#596A6F)" ; 双色: "黑色/暮云橙 (#000000/#D16D57)"
 *              多个 li 用 \n 拼接
 *   - Bug B 副: 部分 spec 颜色 wrapper 是 <span title> 而非 <a title> → 兼容两种
 *   - 整体 getCellValue 优先级: color-ul > bag.optional/default > fontf&- > icons-standard/select > textContent
 *
 * v0.0.10 变更 (2026-08-20):
 *   - getCellValue 分流: (1) cell 有 <p> 子元素 (座椅配置/胎压监测等多行结构) → 逐 p 提取 icon+文字, \n 拼接
 *                       (2) cell 无 <p> 子元素 (主动安全等纯 icon cell) → 走 v0.0.8 行为
 *   - 修复 v0.0.8 一刀切的副作用: 座椅配置 cell "前后调节/靠背调节" 文字之前被丢弃
 *
 * 用法:
 *   node extract_autohome.mjs <series_id> [<series_id> ...]
 *
 * 输出: /tmp/autohome_<id>_完整数据.json
 *
 * 数据结构 (JSON):
 *   {
 *     series_id: 8241,
 *     series_name: "长安启源Q05",
 *     map_size: 201,           // 解密用的 ::before CSS 规则数
 *     fetch_date: "2026-08-19",
 *     specs: [
 *       { spec_index: 0, name: "长安启源Q05 2026款 405Air", price_wan: 7.99 },
 *       ...
 *     ],
 *     sections: [
 *       {
 *         id: "tab_10001",
 *         name: "基本参数",
 *         params: [
 *           { name: "厂商", values: ["长安启源", "长安启源", ...] },
 *           { name: "级别", values: ["紧凑型SUV", ...] },
 *           ...
 *         ]
 *       },
 *       ...
 *     ]
 *   }
 *
 * 性能优化 (vs v0.0.1 单系列版 25-30s):
 *   1. 单次浏览器启动, page 复用 (共享 browser 实例)
 *   2. 阻断图片/字体/广告 (setRequestInterception, type=image/font abort)
 *   3. waitUntil: 'domcontentloaded' (非 networkidle0, 省 3-5s)
 *   4. 等待时间 8-10s → 4s (够 ::before CSS 规则解码即可)
 *   5. 多次 page.evaluate 合并成 1 次 (少一次 IPC)
 *   6. 显式 UA + Accept-Language (避免反爬)
 *
 * 反爬要点:
 *   - 汽车之家配置表用 CSS `::before { content: "字" }` 渲染字符
 *   - class 后缀每次刷新轮换 (hs_kw55_configMZ → configcQ → confignu)
 *   - 必须读当前页面的 styleSheets/cssRules 构建 map
 *   - getComputedStyle(::before).content 不可靠, 必须 map 直接 replaceChild
 */

import { loadPuppeteer, chromePath } from './deps.mjs';
const puppeteer = await loadPuppeteer();
import fs from 'fs';

const seriesIds = process.argv.slice(2).map(Number);
if (seriesIds.length === 0) {
  console.log('用法: node extract_autohome.mjs <series_id> [<series_id> ...]');
  process.exit(1);
}

const browser = await puppeteer.launch({
  executablePath: chromePath(),
  headless: true,
  args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage']
});

const results = {};

for (const seriesId of seriesIds) {
  const t0 = Date.now();
  const page = await browser.newPage();
  
  // Set headers + block unnecessary resources
  await page.setExtraHTTPHeaders({
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept-Language': 'zh-CN,zh;q=0.9'
  });
  
  // Block images, ads, analytics - keep only the config data
  await page.setRequestInterception(true);
  page.on('request', req => {
    const type = req.resourceType();
    const url = req.url();
    if (type === 'image' || type === 'font' || 
        url.includes('analytics') || url.includes('tracker') ||
        url.includes('baidu.com') || url.includes('cnzz.com') ||
        url.includes('hm.baidu') || url.includes('pos.baidu')) {
      req.abort();
    } else {
      req.continue();
    }
  });
  
  const url = `https://car.autohome.com.cn/config/series/${seriesId}.html`;
  console.log(`\n[${seriesId}] Loading ${url}...`);
  
  try {
    await page.goto(url, {
      waitUntil: 'domcontentloaded',  // ← 改用 domcontentloaded
      timeout: 45000
    });
    
    // Wait 4s for ::before CSS rules to be applied
    await new Promise(r => setTimeout(r, 4000));
    
    // Single evaluate to extract all data
    const data = await page.evaluate(() => {
      // 1. Build CSS rule map
      const hsKwMap = {};
      for (const sheet of document.styleSheets) {
        try {
          for (const rule of sheet.cssRules) {
            if (rule.selectorText && rule.selectorText.includes('hs_kw')) {
              const m = rule.selectorText.match(/hs_kw(\d+)_(\w+)/);
              if (m) {
                const content = rule.style.content;
                const cm = content?.match(/^["'](.+)["']$/);
                if (cm) hsKwMap[`${m[2]}:${parseInt(m[1])}`] = cm[1];
              }
            }
          }
        } catch (e) {}
      }
      
      // 2. Replace all spans in one pass
      for (const span of document.querySelectorAll('span[class*="hs_kw"]')) {
        const m = span.className.match(/hs_kw(\d+)_(\w+)/);
        if (m) {
          const c = hsKwMap[`${m[2]}:${parseInt(m[1])}`];
          if (c) span.parentNode.replaceChild(document.createTextNode(c), span);
        }
      }
      
      // 3. Get clean text
      function getText(el) {
        let r = '';
        for (const n of el.childNodes) {
          if (n.nodeType === 3) r += n.textContent;
          else if (n.nodeType === 1) r += getText(n);
        }
        return r;
      }

      // 3b. Get cell value handling ::before pseudo-element (v0.0.8 fix, v0.0.10 enhanced, v0.0.11 extended, v0.0.13 fixed)
      //    v0.0.13 优先级: (1) ul.color-ul 颜色 cell → 解析 a/span title + em hex
      //                  (2) .bag.optional / .bag.default 选装包 cell → 解析 p>span 名字 + p>em 价格
      //                  (3) i.icons-standard/select 标注 cell (v0.0.8/0.0.10 行为) ← 提前到 fontf 前面
      //                  (4) .fontf 含 &nbsp; 或空 → "-" (仅无 icon 时, 即真"无"的 cell)
      //                  (5) 普通 textContent 兜底
      function getCellValue(el) {
        // (1) 颜色 cell (tr_2003 外观颜色 / tr_2004 内饰颜色) — DOM: ul.color-ul > li > a[title]/span[title] > em[style*=background-color]
        const colorUl = el.querySelector('ul.color-ul');
        if (colorUl) {
          const lis = Array.from(colorUl.querySelectorAll('li'));
          const lines = [];
          for (const li of lis) {
            // v0.0.11 兼容: 部分 spec 颜色 wrapper 是 <span title> 而非 <a title>
            const titleEl = li.querySelector('a[title], span[title]');
            const name = titleEl?.getAttribute('title') || '';
            const ems = Array.from(li.querySelectorAll('em[style*="background-color"]'));
            const hexes = ems
              .map(em => (em.getAttribute('style') || '').match(/#[0-9A-Fa-f]{6}/)?.[0] || '')
              .filter(Boolean);
            if (name && hexes.length > 0) {
              lines.push(`${name} (${hexes.join('/')})`);
            }
          }
          return lines.join('\n');
        }

        // (2) 选装包 cell (tr_400/tr_401) — DOM: td > .bag.optional|.bag.default > p > span(名字) + em(价格)
        //     注意: 也可能在 tr_2003 选装包 + 颜色混合行 (罕见), 但优先级 color-ul > bag 已保证正确分流
        const bag = el.querySelector('.bag.optional, .bag.default');
        if (bag) {
          const pEl = bag.querySelector('p');
          const name = pEl?.querySelector('span')?.textContent?.trim() || '';
          const price = pEl?.querySelector('em')?.textContent?.trim() || '';
          if (name) return price ? `${name} ${price}` : name;
        }

        // (3) v0.0.13 修复: icon 检查提前到 fontf 前面
        //    autohome 标配/选配 cell 真实 DOM: <div class="fontf"><i class="icons-standard"></i></div>
        //    fontf 是 padding/对齐容器, 不是"无值"标记. 真实内容看子节点 (icon / text / &nbsp;).
        //    v0.0.8-0.0.12 bug: fontf.textContent === '' → return '-', icon 检查永远到不了
        //    v0.0.10: cell 有 <p> 子元素 (座椅配置等多行结构) → 逐 p 提取: icon 类型 + 文字 (反混淆后), \n 拼接
        //    v0.0.8: cell 无 <p> 子元素 (主动安全等纯 icon cell) → "标配" / "选配"
        const iconEl = el.querySelector('i.icons-standard, i.icons-select');
        if (iconEl) {
          const pEls = el.querySelectorAll('p');
          if (pEls.length > 0) {
            const parts = [];
            for (const p of pEls) {
              const pIcon = p.querySelector('i.icons-standard, i.icons-select');
              const clone = p.cloneNode(true);
              clone.querySelectorAll('i.icons-standard, i.icons-select').forEach(ic => ic.remove());
              const text = getText(clone).replace(/\s+/g, ' ').trim();
              if (pIcon) {
                const prefix = pIcon.classList.contains('icons-standard') ? '标配' : '选配';
                parts.push(text ? prefix + ' ' + text : prefix);
              } else if (text) {
                parts.push(text);
              }
            }
            if (parts.length > 0) return parts.join('\n');
          }
          if (iconEl.classList.contains('icons-standard')) return '标配';
          if (iconEl.classList.contains('icons-select')) return '选配';
        }

        // (4) fontf (无 icon 时) — 真"无"的 cell: <div class="fontf">-</div> 或 <div class="fontf">&nbsp;</div>
        const fontf = el.querySelector('.fontf');
        if (fontf) {
          const ft = fontf.textContent.replace(/\s/g, '');
          if (ft === '' || ft === '\u00a0') return '-';
        }

        // (5) 兜底: 普通 textContent (基本信息等数据表)
        return getText(el).replace(/\s+/g, ' ').trim();
      }
      
      // 4. Get series name from main title element (more reliable than document.title)
      //    Try multiple selectors: .subnav / .main-title / [class*="series-name"] / .car-name
      let seriesName = '';
      const mainTitleEl = document.querySelector('.subnav, .main-title, [class*="series-name"], [class*="seriesname"], .car-name, h1, .title');
      if (mainTitleEl) {
        seriesName = getText(mainTitleEl).split('\n')[0].trim();
        // Some elements have format "吉利汽车-星愿" or "吉利银河 星愿" - keep as-is
      }
      // Fallback: parse document.title (e.g. "汽车之家|星愿|报价大全|参数配置")
      if (!seriesName || seriesName === '汽车之家') {
        const titleParts = (document.title || '').split(/[_\||]/);
        // Skip "汽车之家" and "报价大全"/"参数配置" noise
        const filtered = titleParts.filter(p => p.trim() && p !== '汽车之家' && !p.includes('报价') && !p.includes('参数') && !p.includes('大全'));
        seriesName = filtered.join('-').trim() || `series_${window.location.href.match(/series\/(\d+)/)?.[1]}`;
      }
      
      const result = {
        series_id: parseInt(window.location.href.match(/series\/(\d+)/)?.[1] || 0),
        series_name: seriesName,
        map_size: Object.keys(hsKwMap).length,
        fetch_date: new Date().toISOString().split('T')[0],
        specs: [],
        sections: []
      };
      
      // 5. Get prices
      //    汽车之家改版后，配置主表（table.tbcs）firstRow 也含 "厂商指导价" 字样，
      //    但 cells 数 > 5，会被 find 误命中。真正的价格行恒为 1 行（firstRow + 1 数据行）。
      //    **用 rows.length === 1 做区分**（v0.0.5 fix 关键）。
      //    单元格格式: ["厂商指导价", "26.35", "28.85", "31.35", "暂无报价"]
      //    "暂无报价" 走 no-match 路径自动 null
      const priceTable = Array.from(document.querySelectorAll('table.tbcs')).find(t => {
        const rows = t.querySelectorAll('tr');
        if (rows.length !== 1) return false;
        const firstCell = rows[0].querySelector('th, td');
        return firstCell && getText(firstCell).includes('厂商指导价');
      });
      
      const prices = [];
      if (priceTable) {
        const cells = priceTable.querySelectorAll('tr:first-child > th, tr:first-child > td');
        for (let i = 1; i < cells.length; i++) {
          const text = getText(cells[i]).trim();
          const priceMatch = text.match(/(\d+\.?\d*)/);
          prices.push(priceMatch ? parseFloat(priceMatch[1]) : null);
        }
      }
      
      // 6. Get spec names (from table.tbset header row)
      //    Cell text format examples (v0.0.6):
      //      idx 0: "高亮显示差异参数隐藏相同参数..." (操作栏, 跳过)
      //      idx 1: "厂商指导价：26.35万Model Y 2026款 后轮驱动版左移对比右移"
      //      idx 4: "预售价：暂无报价Model Y 2026款 Performance高性能全轮驱动版左移对比右移"
      //    Need: spec name only (strip price/no-quote prefix + action button suffix)
      //    **Skip idx 0**: 操作栏 cell (e.g. "高亮显示差异参数..."), 与 price 表错位会导致 spec/price 数组长度不一致
      const specTable = document.querySelector('table.tbset');
      const specNames = [];
      if (specTable) {
        const headerCells = specTable.querySelectorAll('tr:first-child > th, tr:first-child > td');
        for (let i = 1; i < headerCells.length; i++) {  // v0.0.6 fix: skip 操作栏 cell
          const cell = headerCells[i];
          let text = getText(cell).trim();
          if (!text) continue;
          
          // Step 1: strip leading labels + "暂无报价"
          //   兼容 "预售价：暂无报价" / "厂商指导价：<price>万" / 裸 "暂无报价"
          text = text.replace(/^(预售价|厂商指导价|厂商建议零售价)[：:]\s*/, '');
          text = text.replace(/^暂无报价\s*/, '');
          
          // Step 2: drop "<price>万" prefix if present
          const wanIdx = text.indexOf('万');
          if (wanIdx > 0 && wanIdx < text.length - 1) {
            text = text.substring(wanIdx + 1);
          }
          
          // Step 3: stop at action button suffix ("左移对比" / "右移对比")
          const name = text.split(/[左右]/)[0].trim();
          
          if (name && name.length > 1) {
            specNames.push(name);
          }
        }
      }
      
      // 7. Combine specs
      for (let i = 0; i < Math.max(specNames.length, prices.length); i++) {
        result.specs.push({
          spec_index: i,
          name: specNames[i] || null,
          price_wan: prices[i] || null
        });
      }
      
      // 8. Get each config section
      const sectionTables = document.querySelectorAll('table[id^="tab_"]');
      for (const table of sectionTables) {
        const id = table.id;
        const rows = table.querySelectorAll('tr');
        if (rows.length === 0) continue;
        
        const headerRow = rows[0];
        const sectionName = getText(headerRow.querySelector('th, td') || headerRow).replace(/\s+/g, ' ').trim();
        
        const section = { id, name: sectionName, params: [] };
        
        for (let i = 1; i < rows.length; i++) {
          const row = rows[i];
          const cells = row.querySelectorAll('th, td');
          if (cells.length < 2) continue;
          
          let paramName = getCellValue(cells[0]);
          // v0.0.11 Bug A 兜底: 选装包行 (tr_400/tr_401) th 为空 (<div>&nbsp;</div>),
          //   扫描整 row 找第一个 .bag.optional/.bag.default 的 p>span 文字作 param name
          if (!paramName) {
            for (let k = 1; k < cells.length; k++) {
              const c = cells[k];
              const bagName = c.querySelector('.bag.optional p > span, .bag.default p > span, .bag.optional p.bag-tit, .bag.default p.bag-tit');
              if (bagName && bagName.textContent.trim()) {
                paramName = bagName.textContent.trim();
                break;
              }
            }
          }
          
          const values = [];
          for (let j = 1; j < cells.length; j++) {
            const v = getCellValue(cells[j]);
            values.push(v);
          }
          
          if (paramName) {
            section.params.push({ name: paramName, values });
          }
        }
        
        if (section.params.length > 0) {
          result.sections.push(section);
        }
      }
      
      return result;
    });
    
    const elapsed = ((Date.now() - t0) / 1000).toFixed(1);
    console.log(`  ✓ ${data.series_name}: ${data.specs.length} specs, ${data.sections.length} sections, ${data.map_size} CSS rules (${elapsed}s)`);
    
    // Save to file
    const filename = `/tmp/autohome_${seriesId}_完整数据.json`;
    fs.writeFileSync(filename, JSON.stringify(data, null, 2));
    console.log(`  → ${filename}`);
    
    results[seriesId] = data;
  } catch (e) {
    console.error(`  ✗ Failed: ${e.message}`);
  }
  
  await page.close();
}

await browser.close();
console.log(`\n=== Done: ${Object.keys(results).length} series processed ===`);

