#!/usr/bin/env python3
"""Build offline, large-tile HTML contact sheets from normalized manifests."""
import argparse
import csv
import html
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--images", type=Path, required=True,
                        help="local image directory; filenames are <picid>.<ext>")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tile-width", type=int, default=680)
    parser.add_argument("--columns", type=int, default=2)
    parser.add_argument("--batch-size", type=int, default=6)
    parser.add_argument("--extensions", default=".jpg,.jpeg,.png,.webp")
    args = parser.parse_args()
    if args.tile_width < 640:
        parser.error("--tile-width must be at least 640px")
    if args.columns != 2:
        parser.error("the reviewed layout is fixed to 2 columns")
    if args.batch_size < 1 or args.batch_size > 6:
        parser.error("--batch-size must be 1..6")

    manifest_path = args.manifest.resolve()
    image_dir = args.images.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    items = manifest.get("images", [])
    args.out.mkdir(parents=True, exist_ok=True)
    exts = [x.strip().lower() for x in args.extensions.split(",")]
    missing = []
    loaded = []
    for item in items:
        path = Path(item.get("local_path") or "")
        if not path.is_absolute():
            path = (manifest_path.parent / path).resolve()
        if not path.is_file():
            path = next((image_dir / (str(item["picid"]) + ext) for ext in exts
                         if (image_dir / (str(item["picid"]) + ext)).is_file()), None)
        if path is None or not path.is_file():
            missing.append({"picid": item.get("picid", ""), "reason": "local image missing"})
            continue
        loaded.append((item, path.resolve()))

    for batch_no, start in enumerate(range(0, len(loaded), args.batch_size), 1):
        batch = loaded[start:start + args.batch_size]
        cards = []
        for item, path in batch:
            metadata = (f"pic_id={item.get('picid','')} | color={item.get('color','')} | "
                        f"order={item.get('gallery_order','')}")
            cards.append(
                '<article class="tile">'
                f'<header>{html.escape(str(item.get("spec_name", "")))} '
                f'[{html.escape(str(item.get("specid", "")))}]</header>'
                f'<img src="{html.escape(path.as_uri(), quote=True)}" '
                f'alt="pic_id {html.escape(str(item.get("picid", "")))}">'
                f'<footer>{html.escape(metadata)}</footer></article>'
            )
        page = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AutoHome seat image review</title>
<style>
*{box-sizing:border-box}body{margin:16px;font:15px system-ui,sans-serif;color:#222}
.grid{display:grid;grid-template-columns:repeat(2,minmax(640px,1fr));gap:12px}
.tile{min-width:640px;border:1px solid #777;background:#fff}
header,footer{padding:8px;overflow-wrap:anywhere}header{font-weight:600}
img{display:block;width:100%;height:auto;aspect-ratio:4/3;object-fit:contain;background:#e7e7e7}
@media(max-width:1320px){.grid{grid-template-columns:minmax(640px,1fr);overflow-x:auto}}
</style></head><body><main class="grid">
""".replace("\n+", "\n") + "\n".join(cards) + "\n</main></body></html>"
        target = args.out / f"contact-{batch_no:04d}.html"
        target.write_text(page, encoding="utf-8")

    missing_path = args.out / "missing-images.csv"
    with missing_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=("picid", "reason"))
        writer.writeheader()
        writer.writerows(missing)
    print(f"loaded={len(loaded)} missing={len(missing)} sheets={len(list(args.out.glob('contact-*.html')))}")
    print(f"missing_csv={missing_path}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
