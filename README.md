# AutoScope

中国汽车市场配置采集与快速对标工具 / China Auto Market Configuration Collection & Quick Benchmarking Tool

## 项目简介 / Overview

`AutoScope` 是一个通用 skill 和数据处理工具，用于快速获取中国市场车型的公开配置、车型信息、官方图片与月度销量，并整理为便于阅读和比较的结构化 Excel 文件。

`AutoScope` is a general-purpose skill and data-processing toolkit for collecting public vehicle specifications, model information, official images, and monthly sales data from the Chinese auto market, then organizing the results into structured Excel workbooks for quick review and lightweight benchmarking.

适合用于快速了解车型、进行简单横向对比、建立可持续更新的车型资料库，并将结果保存到本地或用户指定的文件存储服务。

It is designed for quick model reviews, lightweight comparisons, refreshable vehicle libraries, and saving results locally or to a user-selected storage service.

## 工作流程 / Workflow

1. 根据车型名或 `series_id` 定位车系；
2. 使用本机 Chrome/Chromium 渲染公开页面并提取配置；
3. 获取可用的月度销量数据；
4. 整理车型、配置、选装包、颜色、图片和销量；
5. 输出 Excel 与机器可读 JSON；
6. 可选地将结果上传到用户指定的位置。

1. Resolve a vehicle series from its name or `series_id`.
2. Render public pages in local Chrome/Chromium and extract specifications.
3. Retrieve available monthly sales data.
4. Organize model, specification, options, colors, images, and sales data.
5. Produce an Excel workbook and machine-readable JSON.
6. Optionally upload results to a destination selected by the user.

## 主要能力 / Features

- 汽车之家配置页抓取与页面反混淆处理；
- 车系台账与 `series_id` 解析；
- 车型配置、选装包和内外饰颜色提取；
- 官方车型图片抓取与嵌入 Excel；
- 懂车帝公开月度销量榜读取；
- 标配、选配、无配置等状态的可视化标记；
- 本地缓存、审计日志和失败原因记录；
- 支持单车型、批量车型和全库刷新；
- 上传接口与具体平台解耦，默认只生成本地结果；
- 座椅图库抓取、座位检索、可扩展参考图模板检索与多车型批量获取（`seat-images/`）。

- Autohome configuration extraction with page de-obfuscation handling;
- Series ledger and `series_id` resolution;
- Extraction of specifications, options, and exterior/interior colors;
- Official vehicle image retrieval and Excel embedding;
- Monthly sales data from the public Dongchedi ranking endpoint;
- Visual markers for standard, optional, and unavailable equipment;
- Local caching, audit logs, and explicit failure reporting;
- Single-model, batch, and library refresh workflows;
- Storage integration kept optional and separate from the core pipeline;
- Seat-gallery retrieval, extensible reference-template search, and multi-model batch fetching (`seat-images/`).

## 扩展模块：座椅识图 / Extension: Seat Image Retrieval

`seat-images/` 是面向座椅工程师的座椅识图与获取模块：给定车型和座位位置，从汽车之家座椅图库抓取并检索对应座椅照片。当前采用“配置事实（AutoScope 配置表）+ 图片事实（本地 DINOv2 参考图模板检索）”的低标注路线：新增查询标签只需增加参考图文件夹，查询阶段不消耗 LLM token；支持分数阈值判定（通过 / 需人工复核 / 无匹配 / 不适用）、座位数适用性过滤、多车型并行批量抓取（超时重试、断点续跑）以及人工复核页输出。模块可独立运行，后续与 AutoScope 的车系/车款解析、配置数据和图片工作流合并。

The `seat-images/` module is a seat-image recognition and retrieval feature for seat engineers. Given a vehicle and seat position, it fetches and retrieves matching seat photos from the Autohome seat gallery. It uses a low-annotation route — configuration facts from AutoScope plus image facts from local DINOv2 reference-template retrieval. New query labels are added by dropping reference images into a folder; query time uses zero LLM tokens. It supports score-band verdicts (accepted / needs_review / no_match / not_applicable), seat-count applicability filtering, parallel multi-model batch retrieval with retries and resume, and human review pages. It runs standalone and is intended to merge with AutoScope's series/spec/configuration and image workflows.

详见 / See: [seat-images/README.md](seat-images/README.md) · [模块变更记录 Changelog](seat-images/CHANGELOG.md)

## 依赖与安装 / Requirements and Installation

- Node.js 18+
- Python 3.8+
- `openpyxl`
- `puppeteer-core`
- 本机 Chrome 或 Chromium / Local Chrome or Chromium
- 上传功能所需的目标存储 CLI 或 API（可选） / Optional storage CLI or API

```bash
cd AutoScope
npm install puppeteer-core
pip install openpyxl
python scripts/selftest.py
```

## 基本用法 / Quick Start

```bash
python scripts/track.py "车型名称"
python scripts/track.py "车型名称1" "车型名称2" --no-sales
python scripts/resolve_series_id.py --name "车型名称"
node scripts/fetch_sales.mjs --month 202611
```

默认输出到本地工作目录。上传需要使用者自行配置目标存储适配器和凭据。本项目不包含第三方账户、租户、内部目录或访问令牌。

The default output is local. Uploading requires the user to configure a destination adapter and credentials. This repository contains no third-party account, tenant, internal directory, or access token.

## 数据来源与责任 / Data Sources and Responsibility

- 汽车之家公开车型配置与图片页面 / Public Autohome specification and image pages;
- 懂车帝公开销量榜接口 / Public Dongchedi sales ranking data;
- `swoiow/autohome` 提供的车系台账数据 / Series ledger data from `swoiow/autohome`.

请遵守相关网站的服务条款、robots 规则、版权和数据使用要求。数据仅用于信息整理、市场了解和简单对标；商业使用前请自行确认授权。

Please comply with applicable terms of service, robots rules, copyright requirements, and data-use restrictions. The output is intended for information organization, market understanding, and lightweight benchmarking; verify authorization before commercial use.

## 许可 / License

项目代码采用 Apache-2.0，车系台账数据按上游要求采用 CC BY 4.0 并署名 PyLab.me。详见 `LICENSE` 与 `NOTICE`。

The project code is licensed under Apache-2.0. The series ledger is distributed under CC BY 4.0 with attribution to PyLab.me, as required by its upstream source. See `LICENSE` and `NOTICE`.

