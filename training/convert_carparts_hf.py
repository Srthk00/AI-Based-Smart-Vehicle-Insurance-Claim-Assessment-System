"""
Hugging Face Car-Parts Segmentation Converter & Merger
Ingests `yoha2112/car-parts-segmentation-yolo` (998 images across train/val/test)
and remaps its 33 fine-grained classes into this project's 9-class taxonomy,
critically adding `fender` / `quarter-panel` annotations missing from `carparts-seg`.

Target 9-class taxonomy:
  0: bumper_front
  1: bumper_rear
  2: door
  3: fender
  4: headlamp
  5: taillamp
  6: mirror
  7: hood
  8: windshield
"""

import shutil
import urllib.request
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT_DIR / "datasets" / "carparts-hf"
TARGET_DIR = ROOT_DIR / "training" / "data" / "parts"

HF_DATASET_ID = "yoha2112/car-parts-segmentation-yolo"
HF_API_TREE = f"https://huggingface.co/api/datasets/{HF_DATASET_ID}/tree/main"
HF_RESOLVE = f"https://huggingface.co/datasets/{HF_DATASET_ID}/resolve/main"

# Mapping from yoha2112/car-parts-segmentation-yolo class IDs (0..32) to target 9 classes
HF_CARPARTS_TO_TARGET_MAP = {
    2: 0,   # front-bumper -> bumper_front
    0: 1,   # back-bumper -> bumper_rear
    5: 2,   # left_back-door -> door
    9: 2,   # left_front-door -> door
    18: 2,  # right_back-door -> door
    22: 2,  # right_front-door -> door
    31: 2,  # trunk -> door
    8: 3,   # left_fender -> fender
    21: 3,  # right_fender -> fender
    14: 3,  # left_quarter-panel -> fender
    27: 3,  # right_quarter-panel -> fender
    12: 4,  # left_headlight -> headlamp
    25: 4,  # right_headlight -> headlamp
    16: 5,  # left_tail-light -> taillamp
    29: 5,  # right_tail-light -> taillamp
    13: 6,  # left_mirror -> mirror
    26: 6,  # right_mirror -> mirror
    4: 7,   # hood -> hood
    1: 8,   # back-windshield -> windshield
    32: 8,  # windshield -> windshield
}


def _list_hf_files(subpath: str) -> list[str]:
    url = f"{HF_API_TREE}/{subpath}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        items = json.loads(resp.read().decode("utf-8"))
    return [item["path"] for item in items if item.get("type") == "file"]


def _download_file(rel_path: str, dest_path: Path) -> bool:
    if dest_path.exists() and dest_path.stat().st_size > 0:
        return True
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    encoded_path = urllib.request.quote(rel_path, safe="/")
    url = f"{HF_RESOLVE}/{encoded_path}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(dest_path, "wb") as f:
            f.write(resp.read())
        return True
    except Exception as e:
        print(f"[Warn] Failed downloading {rel_path}: {e}")
        if dest_path.exists():
            dest_path.unlink()
        return False


def _remap_yolo_label_lines(text: str) -> list[str]:
    remapped = []
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) < 7:
            continue
        try:
            orig_cls = int(parts[0])
        except ValueError:
            continue
        if orig_cls in HF_CARPARTS_TO_TARGET_MAP:
            target_cls = HF_CARPARTS_TO_TARGET_MAP[orig_cls]
            remapped.append(f"{target_cls} " + " ".join(parts[1:]))
    return remapped


def ingest_and_deploy_hf_carparts(
    max_samples_per_split: int | None = None,
    merge_with_existing: bool = True,
) -> dict[str, int]:
    """
    Downloads and remaps `yoha2112/car-parts-segmentation-yolo` into `training/data/parts`.
    When `merge_with_existing=True`, preserves any existing `carparts-seg` files already in
    `TARGET_DIR` and adds HF files with an `hf_` prefix to avoid filename collisions.
    """
    if not merge_with_existing and TARGET_DIR.exists():
        shutil.rmtree(TARGET_DIR)

    split_map = {"train": "train", "val": "val", "test": "val"}
    stats = {"images": 0, "annotations": 0, "fender_annotations": 0}

    for src_split, tgt_split in split_map.items():
        print(f"[Converter:HF-Parts] Listing {src_split} split from {HF_DATASET_ID}...")
        img_paths = _list_hf_files(f"images/{src_split}")
        lbl_paths = _list_hf_files(f"labels/{src_split}")

        lbl_by_stem = {Path(p).stem: p for p in lbl_paths}
        pairs = []
        for img_p in img_paths:
            stem = Path(img_p).stem
            if stem in lbl_by_stem:
                pairs.append((img_p, lbl_by_stem[stem]))

        if max_samples_per_split:
            pairs = pairs[:max_samples_per_split]

        tgt_img_dir = TARGET_DIR / "images" / tgt_split
        tgt_lbl_dir = TARGET_DIR / "labels" / tgt_split
        tgt_img_dir.mkdir(parents=True, exist_ok=True)
        tgt_lbl_dir.mkdir(parents=True, exist_ok=True)

        tasks = []
        for img_p, lbl_p in pairs:
            img_cache = CACHE_DIR / img_p
            lbl_cache = CACHE_DIR / lbl_p
            tasks.append((img_p, img_cache, lbl_p, lbl_cache))

        with ThreadPoolExecutor(max_workers=12) as executor:
            futures = []
            for img_p, img_cache, lbl_p, lbl_cache in tasks:
                futures.append(executor.submit(_download_file, img_p, img_cache))
                futures.append(executor.submit(_download_file, lbl_p, lbl_cache))
            for fut in as_completed(futures):
                fut.result()

        deployed_split = 0
        for img_p, img_cache, lbl_p, lbl_cache in tasks:
            if not img_cache.exists() or not lbl_cache.exists():
                continue
            remapped = _remap_yolo_label_lines(lbl_cache.read_text(encoding="utf-8", errors="ignore"))
            if not remapped:
                continue

            safe_stem = "hf_" + Path(img_p).stem.replace(" ", "_")
            dest_img = tgt_img_dir / f"{safe_stem}{Path(img_p).suffix}"
            dest_lbl = tgt_lbl_dir / f"{safe_stem}.txt"

            shutil.copyfile(img_cache, dest_img)
            dest_lbl.write_text("\n".join(remapped) + "\n", encoding="utf-8")

            deployed_split += 1
            stats["images"] += 1
            stats["annotations"] += len(remapped)
            stats["fender_annotations"] += sum(1 for ln in remapped if ln.startswith("3 "))

        print(
            f"[Converter:HF-Parts] {src_split.upper()} -> {tgt_split.upper()}: "
            f"deployed {deployed_split} images."
        )

    print(
        f"[Converter:HF-Parts] Done! Total deployed: {stats['images']} images, "
        f"{stats['annotations']} polygons ({stats['fender_annotations']} fender polygons)."
    )
    return stats


if __name__ == "__main__":
    ingest_and_deploy_hf_carparts()
