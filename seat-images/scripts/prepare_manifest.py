#!/usr/bin/env python3
"""Validate/normalize upstream AutoHome seat-image manifests; no network IO."""
import argparse
import csv
import json
import sys
from pathlib import Path


def rows_from_doc(doc):
    if isinstance(doc, dict) and isinstance(doc.get("images"), list):
        yield from doc["images"]
        return
    if isinstance(doc, dict) and isinstance(doc.get("specs"), list):
        series_id = doc.get("series_id")
        for spec in doc["specs"]:
            if not isinstance(spec, dict):
                raise ValueError("specs entries must be objects")
            for image in spec.get("imgs", []):
                yield {
                    "series_id": series_id,
                    "specid": spec.get("specid"),
                    "spec_name": spec.get("name"),
                    "picid": image.get("picid"),
                    "color": image.get("color"),
                    "thumb": image.get("thumb"),
                    "local_path": image.get("local_path"),
                }
        return
    if isinstance(doc, list):
        yield from doc
        return
    if isinstance(doc, dict):
        yield doc
        return
    raise ValueError("JSON must be a probe manifest, object, or list of rows")


def load_source(path):
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            yield from csv.DictReader(f)
    elif suffix == ".jsonl":
        with path.open(encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                if line.strip():
                    try:
                        yield from rows_from_doc(json.loads(line))
                    except Exception as exc:
                        raise ValueError(f"JSONL line {line_no}: {exc}") from exc
    else:
        with path.open(encoding="utf-8") as f:
            yield from rows_from_doc(json.load(f))


def normalize(row, source):
    row = {str(k).strip(): v for k, v in row.items()}
    picid = str(row.get("picid") or row.get("pic_id") or "").strip()
    thumb = str(row.get("thumb") or row.get("thumbnail_url") or "").strip()
    local_path = str(row.get("local_path") or "").strip()
    if not picid:
        raise ValueError("row missing picid")
    if not thumb and not local_path:
        raise ValueError(f"picid {picid}: missing thumb and local_path")
    if local_path and not Path(local_path).is_file():
        raise ValueError(f"picid {picid}: local_path does not exist: {local_path}")
    return {
        "series_id": str(row.get("series_id") or "").strip(),
        "specid": str(row.get("specid") or row.get("spec_id") or "").strip(),
        "spec_name": str(row.get("spec_name") or row.get("name") or "").strip(),
        "color": str(row.get("color") or row.get("color_id") or "").strip(),
        "picid": picid,
        "thumb": thumb,
        "local_path": local_path,
        "source_manifest": str(source),
        "gallery_order": None,
        "clip_id": "",
        "viewpoint": "待人工",
        "row_position": "待人工",
        "legrest_state": "待人工",
        "zero_gravity_state": "待人工",
        "review_note": "",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--review-csv", type=Path)
    args = parser.parse_args()
    if not args.source.is_file():
        parser.error(f"input not found: {args.source}")

    items = []
    seen = set()
    duplicates = []
    try:
        for raw in load_source(args.source):
            item = normalize(raw, args.source)
            key = (item["series_id"], item["specid"], item["color"], item["picid"])
            if key in seen:
                duplicates.append(item["picid"])
                continue
            seen.add(key)
            item["gallery_order"] = len(items) + 1
            items.append(item)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"schema_version": 1, "images": items},
                                   ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    if args.review_csv:
        args.review_csv.parent.mkdir(parents=True, exist_ok=True)
        fields = list(items[0]) if items else [
            "series_id", "specid", "spec_name", "color", "picid", "thumb",
            "local_path", "gallery_order", "clip_id", "viewpoint",
            "row_position", "legrest_state", "zero_gravity_state", "review_note",
        ]
        with args.review_csv.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(items)
    print(f"validated={len(items)} duplicates_skipped={len(duplicates)}")
    if duplicates:
        print("duplicate_picids=" + ",".join(duplicates[:30]))
    print(f"manifest={args.out}")
    if args.review_csv:
        print(f"review_csv={args.review_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
