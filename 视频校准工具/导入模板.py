"""把视频校准工具导出的模板包（PNG + calibration_annotations.json）导入识别器。

用法：
    python 导入模板.py <导出目录> [--source 名称]

导出目录应包含：
    - 若干 <name>.png 模板图
    - calibration_annotations.json（标注清单：file/kind/label/x/y/w/h）

脚本会把 PNG 复制到 assets/templates/ 并追加 manifest.json，
使识别器下次启动时自动加载这些新模板。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # 视频校准工具/ 的上级 = 明日方舟终末地环带斗牌辅助工具/
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from atomic_io import atomic_write_text  # noqa: E402
from game_profile import current as _game_profile  # noqa: E402

# 模板目录跟随当前游戏配置（与识别器一致），不再硬编码默认游戏。
TEMPLATE_DIR = ROOT / _game_profile().get("template_dir", "assets/templates")
MANIFEST = TEMPLATE_DIR / "manifest.json"

# 工具导出的 kind → 识别器 manifest kind 映射
KIND_MAP = {
    "rank": "rank",
    "top_rank": "top_rank",
    "table_rank": "table_rank",
    "joker": "joker",
}


def import_package(export_dir: Path, source: str) -> dict:
    """导入模板包，返回统计信息。"""
    export_dir = Path(export_dir)
    annotations_path = export_dir / "calibration_annotations.json"
    if not annotations_path.is_file():
        raise FileNotFoundError(f"未找到标注清单：{annotations_path}")

    annotations = json.loads(annotations_path.read_text(encoding="utf-8"))
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.is_file() else []

    added = 0
    skipped = []
    for item in annotations:
        png = export_dir / item["file"]
        if not png.is_file():
            skipped.append(item["file"])
            continue
        kind = KIND_MAP.get(item["kind"], item["kind"])
        label = item["label"]
        # 中文王转 SJ/BJ
        if label in ("大王", "大鬼"):
            label = "BJ"
        elif label in ("小王", "小鬼"):
            label = "SJ"
        # 生成唯一文件名，避免覆盖
        stem = png.stem
        target_name = f"{stem}_{source}.png"
        target = TEMPLATE_DIR / target_name
        shutil.copy2(png, target)
        manifest.append({
            "file": target_name, "kind": kind, "label": label, "source": source,
            "bbox": [item.get("x"), item.get("y"), item.get("w"), item.get("h")],
        })
        added += 1

    atomic_write_text(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
    return {
        "added": added,
        "total": len(manifest),
        "skipped": skipped,
    }


def main():
    parser = argparse.ArgumentParser(description="导入视频校准工具导出的模板包")
    parser.add_argument("export_dir", help="导出目录（含 PNG 和 calibration_annotations.json）")
    parser.add_argument("--source", default="video", help="模板来源标识（默认 video）")
    args = parser.parse_args()

    result = import_package(Path(args.export_dir), args.source)
    print(f"导入完成：新增 {result['added']} 个模板，模板库共 {result['total']} 个")
    if result["skipped"]:
        print(f"跳过 {len(result['skipped'])} 个缺失文件：{result['skipped'][:5]}")
    print("重新启动识别服务后生效。")


if __name__ == "__main__":
    main()
