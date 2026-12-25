---
name: AutoScope
label: 中国汽车市场配置采集与快速对标
version: 1.0.19
description: |
  获取中国市场车型的公开配置、车型信息、官方图片与月度销量，整理为结构化 Excel 和 JSON，
  用于市场了解、车型资料积累和简单横向对标。上传到何处由使用者自行配置。
---

# AutoScope

## 用途 / Purpose

本 skill 用于快速采集中国汽车市场的公开车型信息，并生成可阅读、可比较、可持续更新的结果文件。它服务于基础市场认知和简单对标，不替代专业定价、法规、产品认证或商业尽调。

This skill collects public vehicle information from the Chinese auto market and produces readable, comparable, refreshable output files. It supports basic market understanding and lightweight benchmarking; it is not a substitute for pricing analysis, regulatory review, certification, or commercial due diligence.

## 默认流程 / Default Flow

1. 根据车型名或 `series_id` 解析车系；
2. 优先读取本地车系台账，未命中时使用浏览器发现；
3. 用 Chrome/Chromium 打开公开页面，处理页面反混淆并提取配置；
4. 按需读取月度销量和官方车型图片；
5. 生成 Excel、JSON 和紧凑报告；
6. 如用户明确要求，调用其配置的存储适配器上传结果。

1. Resolve a series from a model name or `series_id`.
2. Check the local series ledger first, then fall back to browser discovery.
3. Open public pages in Chrome/Chromium, handle page obfuscation, and extract specifications.
4. Optionally retrieve monthly sales and official model images.
5. Generate Excel, JSON, and a compact report.
6. If explicitly requested, upload results through a storage adapter configured by the user.

## 主要命令 / Main Commands

```bash
python scripts/track.py "车型名称"
python scripts/track.py "车型名称1" "车型名称2" --no-sales
python scripts/resolve_series_id.py --name "车型名称"
node scripts/fetch_sales.mjs --month YYYYMM
python scripts/selftest.py
```

## 扩展模块 / Extension Module

- `seat-images/`：面向座椅工程师的座椅图库抓取、座位检索与 VLM/embedding 预标注模块。详见 `seat-images/README.md`。
- `seat-images/` provides seat-gallery retrieval and seat-position search for seat engineers. See `seat-images/README.md`.

## 输出 / Outputs

- 车型概览与 `series_id`；
- 各配置项和车款对照；
- 选装包、内外饰颜色；
- 可用的月度销量与匹配说明；
- 官方车型图片（如启用）；
- Excel 工作簿、原始 JSON、运行报告和审计日志。

## 数据口径 / Data Handling

- 未命中销量写为 `N/A`，不进行推算；
- 车系 ID 无法确认时应中止生成，除非显式允许缺失；
- 台账为快照，命中后仍应核对抓取到的车款数量；
- 页面改版、接口变化或反爬策略变化可能导致抓取失败；
- 所有数据应以来源页面和运行时间为背景理解，不应视为永久准确。

## 依赖 / Dependencies

Node.js 18+、Python 3.8+、`puppeteer-core`、`openpyxl` 和本机 Chrome/Chromium。上传不是核心依赖，目标存储由使用者自行选择和配置。

The core dependencies are Node.js 18+, Python 3.8+, `puppeteer-core`, `openpyxl`, and local Chrome/Chromium. Uploading is optional; users choose and configure their own storage destination.

## 合规 / Responsible Use

只访问公开页面和公开接口，遵守来源网站的服务条款、robots 规则、版权和数据使用要求。不要在仓库、日志或命令行中提交访问令牌、账号信息或私有链接。

Use only public pages and public endpoints. Follow the source websites' terms, robots rules, copyright requirements, and data-use restrictions. Do not commit access tokens, account details, or private links to the repository, logs, or command line.

## 许可 / License

代码采用 Apache-2.0。车系台账数据来自 `swoiow/autohome`，按 CC BY 4.0 使用并署名 PyLab.me；汽车之家和懂车帝的内容与数据权利归其各自权利人所有。详见 `LICENSE` 和 `NOTICE`。

The code is licensed under Apache-2.0. The series ledger comes from `swoiow/autohome` and is used under CC BY 4.0 with attribution to PyLab.me. Content and data from Autohome and Dongchedi remain subject to their respective rights holders. See `LICENSE` and `NOTICE`.
