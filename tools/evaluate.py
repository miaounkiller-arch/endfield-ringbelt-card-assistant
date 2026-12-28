"""校准画面识别基线评估（逐牌准确率 / 张数准确率 / state 完全一致率 / 单帧耗时）。

真值来源（都与仓库现有文件对齐，避免再次漂移）：
  - tests/test_new_calibration.py 的 TRUTH：cal1/cal3/cal4/cal5 的手牌、底牌、剩余牌数、地主；
  - bootstrap_templates.py 的 TABLE_TRUTH / SINGLE_TRUTH：cal1/cal2/cal4/cal5 的出牌区真值；
  - bootstrap_templates.py 的 HAND_TRUTH / COUNTS_TRUTH：cal0 夺权阶段帧的手牌与牌数；
  - calibration_service.annotation_cases()：用户通过「截图导入校准」标注的画面；
  - calibration/video_truth.json：从录屏抽取并按秒核实的画面（harvest 参与模板扩充，
    holdout 仅用于留出评估，检验泛化而非模板拟合）。

指标口径：
  - 逐牌准确率：按保序 LCS 对齐真值/预测序列，命中牌数 / 真值牌数（召回型）；
    同时给出精确率 = 命中 / 预测牌数，多检与漏检都会扣分。
  - 张数准确率：区域预测张数 == 真值张数的比例。
  - 区域完全一致率：序列逐位相等的比例。
  - state 完全一致率：一张图所有有真值的牌面区域 + 剩余牌数 + 地主身份全对的比例。
  - 单帧耗时：同一识别器实例连续识别各帧的毫秒数（首帧含缩放模板缓存构建）。

注意：这些画面本身就是模板来源（同源评估），指标反映「拟合上限」而非泛化能力；
脚本额外跑一组扰动帧（缩放/亮度/模糊/JPEG/黑边）作为泛化基线。

用法：
  python tools/evaluate.py [--json 报告路径] [--no-perturb] [--quiet]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402

import bootstrap_templates as bt  # noqa: E402
from calibration_service import annotation_cases  # noqa: E402
from image_io import imread  # noqa: E402
from recognizer import ScreenshotRecognizer  # noqa: E402
from tests.test_new_calibration import TRUTH as CAL_TRUTH  # noqa: E402

REGIONS = ("hand", "top", "played.left", "played.right", "played.self")
CAL_FILES = {
    "cal1_120s.jpg": "cal1",
    "cal2_82s.jpg": "cal2",
    "cal3_55s.jpg": "cal3",
    "cal4_175s.jpg": "cal4",
    "cal5_232s.jpg": "cal5",
}
PERTURBATIONS = ("shrink_0.75", "bright_+30", "blur_3x3", "jpeg_q55", "letterbox_8pct")
GENERALIZATION_IMAGES = ("cal1", "cal4")


def _ranks(labels):
    return [label if label in ("SJ", "BJ") else label[:-1] for label in labels]


def build_truth() -> list[dict]:
    """把三处真值源合并成统一的评估用例列表。"""
    cases: list[dict] = []
    by_name: dict[str, dict] = {}
    for filename, short in CAL_FILES.items():
        truth = CAL_TRUTH.get(filename)
        if truth is None:
            continue
        case = {
            "name": short, "path": f"calibration/{filename}",
            "hand": list(truth["hand"]), "top": list(truth["top"]),
            "played": {}, "counts": dict(truth["counts"]),
            "fields": {"landlord": truth["landlord"]},
            "source": "tests/test_new_calibration.py",
        }
        cases.append(case)
        by_name[short] = case

    def ensure_case(frame: str) -> dict:
        short = CAL_FILES[frame]
        case = by_name.get(short)
        if case is None:
            case = {"name": short, "path": f"calibration/{frame}", "hand": None, "top": None,
                    "played": {}, "counts": {}, "fields": {}, "source": "bootstrap_templates.py"}
            cases.append(case)
            by_name[short] = case
        return case

    # 出牌区真值：bbox 的 y 坐标与识别器 owner 判定一致（y < 500 视为上家/右家）
    for frame, (bbox, labels) in bt.TABLE_TRUTH.items():
        ensure_case(frame)["played"]["right" if bbox[1] < 500 else "self"] = list(labels)
    for frame, (bbox, labels) in bt.SINGLE_TRUTH.items():
        ensure_case(frame)["played"]["right" if bbox[1] < 500 else "self"] = list(labels)

    # 夺权阶段帧 cal0：底牌背面朝上（top 无真值）、无出牌区，手牌/牌数真值来自 bootstrap_templates
    if "cal0_20s.jpg" in bt.HAND_TRUTH and "cal0_20s.jpg" in bt.COUNTS_TRUTH:
        cases.append({
            "name": "cal0", "path": "calibration/cal0_20s.jpg",
            "hand": _ranks(bt.HAND_TRUTH["cal0_20s.jpg"]), "top": None, "played": {},
            "counts": dict(bt.COUNTS_TRUTH["cal0_20s.jpg"]),
            "fields": {"landlord": "unknown"},
            "source": "夺权阶段帧（bootstrap_templates.HAND_TRUTH / COUNTS_TRUTH）",
        })

    # 从录屏抽取的核实画面（仅包含已导出的打码帧）
    video_truth_path = ROOT / "calibration" / "video_truth.json"
    if video_truth_path.is_file():
        for item in json.loads(video_truth_path.read_text(encoding="utf-8")):
            if not (ROOT / item["path"]).is_file():
                continue
            played = {seat: list(labels) for seat, labels in (item.get("played") or {}).items() if labels}
            cases.append({
                "name": item["name"], "path": item["path"],
                "hand": list(item["hand"]), "top": item.get("top"),
                "played": played, "counts": dict(item["counts"]),
                "fields": dict(item["fields"]),
                "source": "录屏抽帧：" + item.get("split", "holdout"),
                "split": item.get("split", "holdout"),
            })

    # 用户导入校准的画面（calibration/annotations.json）
    for item in annotation_cases():
        if not (ROOT / item["path"]).is_file():
            continue
        cases.append({
            "name": item["name"], "path": item["path"],
            "hand": item["hand"] or None,
            "top": item.get("top") or None,
            "played": {seat: labels for seat, labels in item["played"].items() if labels},
            "counts": dict(item["counts"]),
            "fields": {"landlord": item["fields"]["landlord"]},
            "source": item.get("source", "用户导入校准"),
        })
    return cases


def truth_region(case: dict, region: str):
    if region == "hand":
        return case.get("hand")
    if region == "top":
        return case.get("top")
    return case.get("played", {}).get(region.split(".")[1])


def state_region(state: dict, region: str):
    if region == "hand":
        return state["hand"]
    if region == "top":
        return [] if state.get("top_hidden") else state["top_cards"]
    return state["played"][region.split(".")[1]]


def lcs_matches(a, b) -> int:
    """保序对齐下的命中牌数（最长公共子序列长度）。"""
    dp = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            dp[i][j] = dp[i - 1][j - 1] + 1 if a[i - 1] == b[j - 1] else max(dp[i - 1][j], dp[i][j - 1])
    return dp[-1][-1]


def ratio(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else None


def score_case(case: dict, result: dict) -> dict:
    """把一帧识别结果与真值比较，返回区域/字段明细（主评估与扰动评估共用）。"""
    state = result["state"]
    row = {
        "name": case["name"], "regions": {}, "errors": [],
        "counts_ok": 0, "counts_total": 0, "fields_ok": 0, "fields_total": 0,
        "state_exact": True, "uncertainties": len(result["uncertainties"]),
        "cards": {"truth": 0, "pred": 0, "hit": 0},
    }
    for region in REGIONS:
        truth = truth_region(case, region)
        if truth is None:
            continue
        pred = state_region(state, region)
        hit = lcs_matches(truth, pred)
        exact = truth == pred
        row["cards"]["truth"] += len(truth)
        row["cards"]["pred"] += len(pred)
        row["cards"]["hit"] += hit
        row["regions"][region] = {"truth": truth, "pred": pred, "hit": hit,
                                  "count_ok": len(truth) == len(pred), "exact": exact}
        if not exact:
            row["errors"].append({"image": case["name"], "region": region, "truth": truth, "pred": pred})
    for seat, value in (case.get("counts") or {}).items():
        ok = state["counts"].get(seat) == value
        row["counts_ok"] += int(ok)
        row["counts_total"] += 1
        if not ok:
            row["errors"].append({"image": case["name"], "region": f"counts.{seat}",
                                  "truth": value, "pred": state["counts"].get(seat)})
    for field, value in (case.get("fields") or {}).items():
        ok = state.get(field) == value
        row["fields_ok"] += int(ok)
        row["fields_total"] += 1
        if not ok:
            row["errors"].append({"image": case["name"], "region": field, "truth": value, "pred": state.get(field)})
    row["state_exact"] = not row["errors"]
    row["card_accuracy"] = ratio(row["cards"]["hit"], row["cards"]["truth"])
    return row


def aggregate(rows: list[dict]) -> tuple[dict, dict, dict, list]:
    overall = {"truth": 0, "pred": 0, "hit": 0, "regions": 0, "count_ok": 0, "exact": 0}
    by_region = {region: {"truth": 0, "pred": 0, "hit": 0, "regions": 0, "count_ok": 0, "exact": 0}
                 for region in REGIONS}
    errors: list[dict] = []
    count_total = count_ok = field_total = field_ok = state_exact = 0
    for row in rows:
        errors.extend(row["errors"])
        for region in REGIONS:
            item = row["regions"].get(region)
            if item is None:
                continue
            truth, pred, hit = item["truth"], item["pred"], item["hit"]
            for bucket in (overall, by_region[region]):
                bucket["truth"] += len(truth)
                bucket["pred"] += len(pred)
                bucket["hit"] += hit
                bucket["regions"] += 1
                bucket["count_ok"] += int(item["count_ok"])
                bucket["exact"] += int(item["exact"])
        count_total += row["counts_total"]
        count_ok += row["counts_ok"]
        field_total += row["fields_total"]
        field_ok += row["fields_ok"]
        state_exact += int(row["state_exact"])
    metrics = {
        "card_accuracy": ratio(overall["hit"], overall["truth"]),
        "card_precision": ratio(overall["hit"], overall["pred"]),
        "card_f1": ratio(2 * overall["hit"], overall["truth"] + overall["pred"]),
        "count_accuracy": ratio(overall["count_ok"], overall["regions"]),
        "region_exact_accuracy": ratio(overall["exact"], overall["regions"]),
        "remaining_count_accuracy": ratio(count_ok, count_total),
        "field_accuracy": ratio(field_ok, field_total),
        "state_exact_rate": ratio(state_exact, len(rows)),
    }
    totals = {
        "truth_cards": overall["truth"], "pred_cards": overall["pred"], "hit_cards": overall["hit"],
        "regions": overall["regions"], "remaining_counts": count_total, "fields": field_total,
    }
    region_stats = {
        region: {
            "card_accuracy": ratio(b["hit"], b["truth"]),
            "count_accuracy": ratio(b["count_ok"], b["regions"]),
            "region_exact_accuracy": ratio(b["exact"], b["regions"]),
            "truth_cards": b["truth"], "pred_cards": b["pred"], "regions": b["regions"],
        } for region, b in by_region.items() if b["regions"]
    }
    return metrics, totals, region_stats, errors


def perturb_frame(image, kind: str):
    if kind == "shrink_0.75":
        return cv2.resize(image, None, fx=0.75, fy=0.75, interpolation=cv2.INTER_AREA)
    if kind == "enlarge_1.4":
        return cv2.resize(image, None, fx=1.4, fy=1.4, interpolation=cv2.INTER_CUBIC)
    if kind == "bright_+30":
        return cv2.convertScaleAbs(image, alpha=1.0, beta=30)
    if kind == "dark_-30":
        return cv2.convertScaleAbs(image, alpha=1.0, beta=-30)
    if kind == "blur_3x3":
        return cv2.GaussianBlur(image, (3, 3), 0)
    if kind == "jpeg_q55":
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 55])
        return cv2.imdecode(buf, cv2.IMREAD_COLOR) if ok else image
    if kind == "letterbox_8pct":
        h, _w = image.shape[:2]
        pad = round(h * 0.08)
        return cv2.copyMakeBorder(image, pad, pad, 0, 0, cv2.BORDER_CONSTANT, value=(18, 24, 22))
    raise ValueError(kind)


def evaluate(recognizer=None, include_perturb: bool = True) -> dict:
    recognizer = recognizer or ScreenshotRecognizer()
    truth = build_truth()
    rows, costs = [], []
    for case in truth:
        image = imread(str(ROOT / case["path"]))
        if image is None:
            raise FileNotFoundError(case["path"])
        started = time.perf_counter()
        result = recognizer.recognize(image)
        row = score_case(case, result)
        row["ms"] = round((time.perf_counter() - started) * 1000, 1)
        costs.append(row["ms"])
        rows.append(row)

    overall, totals, by_region, errors = aggregate(rows)
    holdout_rows = [row for row in rows if row["name"].startswith("video_")]
    holdout_metrics = aggregate(holdout_rows)[0] if holdout_rows else None
    report = {
        "meta": {
            "images": len(truth), "regions": list(REGIONS),
            "avg_ms": round(sum(costs) / len(costs), 1),
            "truth_sources": [
                "tests/test_new_calibration.py::TRUTH（手牌/底牌/牌数/地主）",
                "bootstrap_templates.py::TABLE_TRUTH / SINGLE_TRUTH（出牌区）",
                "bootstrap_templates.py::HAND_TRUTH / COUNTS_TRUTH（cal0 夺权帧）",
                "calibration/annotations.json（用户导入校准）",
                "calibration/video_truth.json（录屏抽帧核实：harvest / holdout）",
            ],
            "definition": "逐牌=LCS 保序对齐命中/真值；张数=区域预测长度等于真值长度；"
                          "state 完全一致=所有有真值的牌面区域+剩余牌数+地主身份全对",
            "leakage_warning": "这些画面本身就是模板裁切来源（同源评估），数值是拟合上限而非泛化能力；"
                               "看泛化请参考 generalization 扰动基线或留出集。",
        },
        "overall": overall, "totals": totals, "by_region": by_region,
        "video_holdout": holdout_metrics,
        "images": rows, "errors": errors,
    }

    if include_perturb:
        by_kind = {}
        for kind in PERTURBATIONS:
            sub_rows = []
            for case in truth:
                if case["name"] not in GENERALIZATION_IMAGES or case.get("hand") is None:
                    continue
                image = imread(str(ROOT / case["path"]))
                started = time.perf_counter()
                result = recognizer.recognize(perturb_frame(image, kind))
                row = score_case(case, result)
                row["ms"] = round((time.perf_counter() - started) * 1000, 1)
                sub_rows.append(row)
            metrics, sub_totals, _by_region, _errors = aggregate(sub_rows)
            by_kind[kind] = {"metrics": metrics, "totals": sub_totals, "frames": len(sub_rows),
                             "worst_images": [r["name"] for r in sub_rows if not r["state_exact"]]}
        report["generalization"] = {
            "description": f"对 {len(GENERALIZATION_IMAGES)} 张代表画面各施加 {len(PERTURBATIONS)} 种扰动，"
                           "真值不变；用于衡量模板匹配的泛化短板。",
            "perturbations": list(PERTURBATIONS), "images": list(GENERALIZATION_IMAGES),
            "by_kind": by_kind,
        }
    return report


def fmt(value):
    return "-" if value is None else f"{value * 100:.1f}%"


def print_report(report: dict) -> None:
    o, t, m = report["overall"], report["totals"], report["meta"]
    print(f"\n=== 识别基线：{m['images']} 张校准画面（平均 {m['avg_ms']:.0f} ms/帧）===")
    print("口径：逐牌=LCS 保序对齐；张数=区域长度相等；state=所有真值字段全对")
    print(f"\n逐牌准确率         {fmt(o['card_accuracy'])}  ({t['hit_cards']}/{t['truth_cards']} 张)"
          f"   精确率 {fmt(o['card_precision'])}   F1 {fmt(o['card_f1'])}")
    print(f"张数准确率         {fmt(o['count_accuracy'])}  ({t['regions']} 个区域)")
    print(f"区域完全一致率     {fmt(o['region_exact_accuracy'])}")
    print(f"剩余牌数准确率     {fmt(o['remaining_count_accuracy'])}  ({t['remaining_counts']} 个值)")
    print(f"地主身份准确率     {fmt(o['field_accuracy'])}  ({t['fields']} 个字段)")
    print(f"state 完全一致率   {fmt(o['state_exact_rate'])}  ({len(report['images'])} 张图)")

    if report.get("video_holdout"):
        holdout = report["video_holdout"]
        print(f"录屏留出画面        逐牌 {fmt(holdout['card_accuracy'])}"
              f"   张数 {fmt(holdout['count_accuracy'])}"
              f"   state 完全一致 {fmt(holdout['state_exact_rate'])}")

    print("\n--- 分区域 ---")
    print(f"{'区域':<16}{'逐牌':>9}{'张数':>9}{'完全一致':>11}{'真值/预测牌数':>16}")
    for region, b in report["by_region"].items():
        print(f"{region:<16}{fmt(b['card_accuracy']):>9}{fmt(b['count_accuracy']):>9}"
              f"{fmt(b['region_exact_accuracy']):>11}{b['truth_cards']:>8}/{b['pred_cards']:<7}")
    print("\n--- 分画面 ---")
    print(f"{'画面':<12}{'逐牌':>9}{'完全一致':>10}{'不确定项':>10}{'耗时ms':>9}")
    for row in report["images"]:
        print(f"{row['name']:<12}{fmt(row['card_accuracy']):>9}{str(row['state_exact']):>10}"
              f"{row['uncertainties']:>10}{row['ms']:>9}")

    print(f"\n--- 错例（{len(report['errors'])}）---")
    if report["errors"]:
        for item in report["errors"]:
            print(f"  {item['image']:<10}{item['region']:<16} 真值 {item['truth']}  →  预测 {item['pred']}")
    else:
        print("  无：所有画面全部真值字段均正确。")
    if "generalization" in report:
        g = report["generalization"]
        print(f"\n--- 扰动泛化基线（{len(g['images'])} 张 × {len(g['perturbations'])} 种）---")
        print(f"{'扰动':<18}{'逐牌':>9}{'张数':>9}{'完全一致':>11}{'不完全画面':>14}")
        for kind, info in g["by_kind"].items():
            mm = info["metrics"]
            print(f"{kind:<18}{fmt(mm['card_accuracy']):>9}{fmt(mm['count_accuracy']):>9}"
                  f"{fmt(mm['region_exact_accuracy']):>11}{','.join(info['worst_images']) or '-':>14}")
    print(f"\n注意：{m['leakage_warning']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校准画面识别基线评估")
    parser.add_argument("--json", default=str(Path(__file__).with_name("baseline_report.json")),
                        help="报告输出路径")
    parser.add_argument("--no-perturb", action="store_true", help="跳过扰动泛化基线")
    parser.add_argument("--quiet", action="store_true", help="只输出 JSON 路径，不打印表格")
    args = parser.parse_args(argv)
    report = evaluate(include_perturb=not args.no_perturb)
    Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.quiet:
        print_report(report)
    print(f"\n报告已写入 {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
