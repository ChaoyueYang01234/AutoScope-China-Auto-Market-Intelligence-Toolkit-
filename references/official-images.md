# 车型证件照取图细则（1.0.15 起）

> 纯结构化取图，**不做图像识别 / 部位判断 / 训练**。取到的图直接来自汽车之家图片库的既有分组。

## 1. 取图路径

| 用途 | URL | 说明 |
|------|-----|------|
| 车系索引 | `https://car.autohome.com.cn/pic/series/{sid}.html` | 一次拿全车系「车款 / 部位 / 外观色(含 hex) / 内饰色 / 每组张数」 |
| 车款级 | `https://car.autohome.com.cn/pic/series-s{specId}/{sid}.html` | **URL 末尾的 `{cat}` 后缀不过滤**（真过滤只在「车系+分类页」），且**不分页** |
| 车系+部位 | `https://car.autohome.com.cn/pic/series/{sid}-{cat}.html[?page=N]` | 每页 60 张，唯一带真过滤 + 分页的入口 |
| 单图详情 | `https://www.autohome.com.cn/cars/imgs-{sid}-{specId}-{cat}-x/{picid}.html` | `__NEXT_DATA__.props.pageProps.imgInfo` —— **详情 URL 里的 `{cat}` 段就是该图真实部位** |

**部位 category id（固定值）**：1 车身外观 / 3 车厢座椅 / 10 中控方向盘 / 12 其它细节 / 53 官图 / 55 车展。

**没有公开 JSON 接口**：`/api/**.ashx` 全 404，结构化数据只能从 SSR 直出的 HTML 与 `__NEXT_DATA__` 里挖。

## 2. 原图还原

缩略图 URL 去掉尺寸前缀：

```python
re.sub(r'^\d+x\d+_(?:[a-z]*\d+_)*', '', 文件名)
```

结果必须以 `autohomecar__` 开头。**尺寸不固定**：picFolder 官图常见 3840×2880（4K），cardfs/product 上限 1024×768 —— 脚本逐张记录 `width/height/hires`，**不假装每张都是 4K**。

## 3. 命令

```bash
cd 应用数据目录/skills/work-autohome-tracker/scripts

# 1) 抓图（每车款 1 张 + 清单 json + 原图落本地）
node fetch_official_images.mjs <series_id> [--out <图片目录>] --json-out <清单.json> --name "<车系名>"
#   → 原图写到 <out>/images/<车系名>_<车款名>_证件照.jpg，文件名带车款以区分

# 2a) 新抓配置表时：生成 xlsx 时直接带上证件照
python3 json_to_xlsx.py /tmp/autohome_<id>_完整数据.json /tmp/<车名>_配置表.xlsx --image-dir <图片目录>

# 2b) 已有 xlsx：追加「车型证件照」sheet（原有 sheet 一行不动）
python3 json_to_xlsx.py --attach <已有.xlsx> --official-images <清单.json> --image-dir <图片目录>
#   → [OK] ... 已追加「车型证件照」: 嵌图 N 张, 缺失 M 张
```

常用开关：`--mode trim|series` / `--official-first` / `--role-index` / `--no-download` / `--out` / `--json-out`。

**清单 json schema**：`autohome_official_images/1`，字段含 `trim` / `spec_id` / `tier` / `tier_label` / `category` / `orig_url` / `detail_url` / `file` / `bytes` / `width` / `height` / `hires`。

## 4. 「车型证件照」sheet 结构

表头 = 序号 / 车型名称 / 官方照片(原图) / 图片类别 / 取图来源 / 尺寸 / 原图链接 / 详情页 / 备注；一行一个车款，C 列用 openpyxl `add_image` 嵌**下载下来的原图文件本身**（显示尺寸另缩放，不做二次压缩），行高按像素 × 0.75 pt 撑开。

## 5. 角度一致性（关键）

汽车之家**不提供角度元数据**，角度只能靠列表顺序固定 —— 默认取「该车款车身外观组第 1 张」（车款主图，≈前 3/4 视角），全部车款同规则 ⇒ 跨车系角度一致。

## 6. 兜底链（逐车款独立判定）

`trim_main`（车款主图·车身外观首张）→ `trim_official`（车款官图·棚拍官方图）→ `series_official`（该车款无图，退到车系官方主图）→ `series_main`（车系外观首张）。

**官图只在 1~3 个车款有**（实测），所以默认档位是 `trim_main`，官图降为 `trim_official` 兜底。清单里 `tier` / `tier_label` 逐张记录实际用了哪档，`degraded_total` 统计降级车款数。全部档位都空的车款在 sheet 里留空行并计数，**不编图、不用别家图顶替**。

## 7. ⚠️ 已知坑（必读）

- **清单里的 `file` 是文件 basename，图片实际在 `<out>/images/` 子目录** → `--image-dir` 不传，「车型证件照」sheet 会**整片空白但仍 exit 0**（批量跑时静默产出空表）。批量场景上传前必须用 `zipfile` 数 `xl/media/*` 数量 ≥ 车款数做硬校验，不达标不写云端。
- **车款级 URL 的 `{cat}` 后缀被误当部位过滤** → 真过滤只在「车系+分类页」。

```bash
python3 -c "import zipfile,sys; print(len([n for n in zipfile.ZipFile(sys.argv[1]).namelist() if n.startswith('xl/media/')]))" /tmp/ids/8171/方程豹钛7_配置表.xlsx
```

## 8. 批量投产记录（2026-11 口径）

云盘 autohome-tracker 下 **198 个有源表的车系目录全部处理成功（198/198）**，覆盖 **1243 个车款**，其中 **81 个车款走降级档**（分布在 41 个车系，原因多为该车款自身无图）；每个车系的「车型证件照」sheet 嵌图数 == 车款数。

