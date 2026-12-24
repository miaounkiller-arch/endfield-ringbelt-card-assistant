"""校准画面识别基线评估（逐牌准确率 / 张数准确率 / state 完全一致率）。

真值来源：
  - bootstrap_templates.py 的 HANDS/COUNTS/CAL_HANDS/CAL_TOPS/CAL_TABLES/CAL_COUNTS/CAL6_*（带花色）
  - tests/test_samples.py、tests/test_calibration.py 的断言（rank 级）
  - samples 的 top / played 经放大目视核对（rank 级）
  - cal5_rules.jpg 是牌型表浮层异常样本，无完整牌面真值，只单独检查，不计入指标

指标口径：
  - 逐牌准确率：按保序 LCS 对齐真值/预测序列，命中牌数 / 真值牌数（召回型）；
    同时给出精确率 = 命中 / 预测牌数，多检与漏检都会扣分。
  - 花色级逐牌准确率：把 detail 的 rank+suit 拼成完整牌（如 "7H"）后同样对齐，
    仅统计有带花色真值的区域。
  - 张数准确率：区域预测张数 == 真值张数的比例。
  - 区域完全一致率：序列逐位相等的比例。
  - state 完全一致率：一张图所有牌面区域 + 剩余牌数 + 身份/阶段/目标座位全对的比例。

注意：9 张画面本身就是模板来源（同源评估），指标反映「拟合上限」而非泛化能力；
脚本额外跑一组扰动帧（缩放/亮度/模糊/JPEG/黑边）作为泛化基线。

用法：
  .venv/Scripts/python.exe tools/evaluate.py [--json 报告路径] [--no-perturb] [--quiet]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402

from bootstrap_templates import (  # noqa: E402
    CAL6_COUNTS, CAL6_HAND, CAL6_TABLES, CAL6_TOP,
    CAL_COUNTS, CAL_HANDS, CAL_TABLES, CAL_TOPS,
    COUNTS, HANDS,
)
from calibration_service import annotation_cases  # noqa: E402
from recognizer import ScreenshotRecognizer  # noqa: E402
from image_io import imread  # noqa: E402

REGIONS = ("hand", "top", "played.left", "played.right", "played.self")
PLAY_SEATS = ("left", "right", "self")


def ranks(labels):
    return [label if label in ("SJ", "BJ") else label[:-1] for label in labels]


def table_truth(entries):
    """把 (bbox, labels) 按位置映射到 left/right/self。"""
    out = {seat: [] for seat in PLAY_SEATS}
    for (x, y, _w, _h), labels in entries:
        seat = "left" if x < 450 else ("self" if y > 300 else "right")
        out[seat] = list(labels)
    return out


CAL_TABLE_TRUTH = {number: table_truth(entries) for number, entries in CAL_TABLES.items()}
CAL6_TABLE_TRUTH = table_truth(CAL6_TABLES)


TRUTH = [
    {
        "name": "sample1", "path": "samples/sample1.png",
        "hand": ranks(HANDS[1]), "hand_suits": HANDS[1],
        "top": ["3", "7", "A"],
        "played": {"left": ["4"], "right": ["6"], "self": ["3"]},
        "counts": COUNTS[1],
        "fields": {"landlord": "self", "stage": "waiting", "target_seat": "right"},
        "source": "test_samples 断言 + 目视核对 top/played",
    },
    {
        "name": "sample2", "path": "samples/sample2.png",
        "hand": ranks(HANDS[2]), "hand_suits": HANDS[2],
        "top": None,  # 三张底牌背面朝上，top_hidden=True，无真值
        "played": {"left": [], "right": [], "self": []},
        "counts": COUNTS[2],
        "fields": {"landlord": "unknown", "stage": "bidding", "target_seat": "none"},
        "source": "test_samples 断言 + 目视核对（首牌红色 JOKER=BJ，常量原误标 SJ 已修正）",
    },
    {
        "name": "sample3", "path": "samples/sample3.png",
        "hand": ranks(HANDS[3]), "hand_suits": HANDS[3],
        "top": ["5", "5", "K"],
        "played": {"left": [], "right": [], "self": []},
        "counts": COUNTS[3],
        "fields": {"landlord": "self", "stage": "play", "target_seat": "none"},
        "source": "test_samples 断言 + 目视核对",
    },
    {
        "name": "sample4", "path": "samples/sample4.png",
        "hand": ranks(HANDS[4]), "hand_suits": HANDS[4],
        "top": ["10", "5", "K"],
        "played": {"left": ["K", "K", "K", "5"], "right": [], "self": []},
        "counts": COUNTS[4],
        "fields": {"landlord": "left", "stage": "play", "target_seat": "left"},
        "source": "test_samples / test_order 断言 + 目视核对",
    },
    {
        "name": "cal1", "path": "calibration/cal1.jpg",
        "hand": ranks(CAL_HANDS[1]), "hand_suits": CAL_HANDS[1],
        "top": ranks(CAL_TOPS[1]), "top_suits": CAL_TOPS[1],
        "played": {seat: ranks(labels) for seat, labels in CAL_TABLE_TRUTH[1].items()},
        "played_suits": CAL_TABLE_TRUTH[1],
        "counts": CAL_COUNTS[1],
        "fields": {"landlord": "right", "stage": "waiting", "target_seat": "right"},
        "source": "test_calibration 断言 + bootstrap_templates 常量",
    },
    {
        "name": "cal2", "path": "calibration/cal2.jpg",
        "hand": ranks(CAL_HANDS[2]), "hand_suits": CAL_HANDS[2],
        "top": ranks(CAL_TOPS[2]), "top_suits": CAL_TOPS[2],
        "played": {seat: ranks(labels) for seat, labels in CAL_TABLE_TRUTH[2].items()},
        "played_suits": CAL_TABLE_TRUTH[2],
        "counts": CAL_COUNTS[2],
        "fields": {"landlord": "right", "stage": "waiting", "target_seat": "none"},
        "source": "test_calibration 断言 + bootstrap_templates 常量",
    },
    {
        "name": "cal3", "path": "calibration/cal3.jpg",
        "hand": ranks(CAL_HANDS[3]), "hand_suits": CAL_HANDS[3],
        "top": ranks(CAL_TOPS[3]), "top_suits": CAL_TOPS[3],
        "played": {seat: ranks(labels) for seat, labels in CAL_TABLE_TRUTH[3].items()},
        "played_suits": CAL_TABLE_TRUTH[3],
        "counts": CAL_COUNTS[3],
        "fields": {"landlord": "right", "stage": "play", "target_seat": "right"},
        "source": "test_calibration 断言 + bootstrap_templates 常量",
    },
    {
        "name": "cal4", "path": "calibration/cal4.jpg",
        "hand": ranks(CAL_HANDS[4]), "hand_suits": CAL_HANDS[4],
        "top": ranks(CAL_TOPS[4]), "top_suits": CAL_TOPS[4],
        "played": {seat: ranks(labels) for seat, labels in CAL_TABLE_TRUTH[4].items()},
        "played_suits": CAL_TABLE_TRUTH[4],
        "counts": CAL_COUNTS[4],
        "fields": {"landlord": "left", "stage": "play", "target_seat": "right"},
        "source": "test_calibration 断言 + bootstrap_templates 常量",
    },
    {
        "name": "cal6", "path": "calibration/cal6.jpg",
        "hand": ranks(CAL6_HAND), "hand_suits": CAL6_HAND,
        "top": ranks(CAL6_TOP), "top_suits": CAL6_TOP,
        "played": {seat: ranks(labels) for seat, labels in CAL6_TABLE_TRUTH.items()},
        "played_suits": CAL6_TABLE_TRUTH,
        "counts": CAL6_COUNTS,
        "fields": {"landlord": "right", "stage": "play", "target_seat": "right"},
        "source": "test_recalibration 断言 + bootstrap_templates 常量",
    },
]


# 用户通过「截图导入校准」新增的标注，自动纳入同一套逐牌/张数指标。
USER_CASES = annotation_cases()
TRUTH.extend(USER_CASES)


def truth_region(case, region):
    if region == "hand":
        return case["hand"]
    if region == "top":
        return case["top"]
    return case["played"][region.split(".")[1]]


def truth_suit_region(case, region):
    """完整牌（rank+suit）真值；没有带花色标注时返回 None。"""
    if region == "hand":
        return case.get("hand_suits")
    if region == "top":
        return case.get("top_suits")
    suits = case.get("played_suits")
    return suits[region.split(".")[1]] if suits else None


def state_region(state, region):
    if region == "hand":
        return state["hand"]
    if region == "top":
        return [] if state.get("top_hidden") else state["top_cards"]
    return state["played"][region.split(".")[1]]


def state_suit_region(state, region):
    detail = (state["hand_detail"] if region == "hand"
              else state["top_detail"] if region == "top"
              else state["played_detail"][region.split(".")[1]])
    return [item["rank"] if item["rank"] in ("SJ", "BJ") else item["rank"] + item["suit"]
            for item in detail]


def lcs_matches(a, b):
    """保序对齐下的命中牌数（最长公共子序列长度）。"""
    dp = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            dp[i][j] = dp[i - 1][j - 1] + 1 if a[i - 1] == b[j - 1] else max(dp[i - 1][j], dp[i][j - 1])
    return dp[-1][-1]


def ratio(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else None


def accum():
    return {"truth": 0, "pred": 0, "hit": 0, "regions": 0, "count_ok": 0, "exact": 0}


def score_case(case, result):
    """把一帧识别结果与真值比较，返回统一的区域/字段明细（主评估与扰动评估共用）。"""
    state = result["state"]
    row = {
        "name": case["name"], "regions": {}, "errors": [], "suit_errors": [],
        "counts_ok": 0, "counts_total": 3, "fields_ok": 0, "fields_total": 3,
        "state_exact": True, "uncertainties": len(result["uncertainties"]),
        "cards": {"truth": 0, "pred": 0, "hit": 0},
        "suits": {"truth": 0, "pred": 0, "hit": 0, "regions": 0},
    }
    for region in REGIONS:
        truth = truth_region(case, region)
        if truth is None:
            continue
        pred = state_region(state, region)
        hit = lcs_matches(truth, pred)
        exact = truth == pred
        count_ok = len(truth) == len(pred)
        row["cards"]["truth"] += len(truth)
        row["cards"]["pred"] += len(pred)
        row["cards"]["hit"] += hit
        suit_truth = truth_suit_region(case, region)
        suit_hit = suit_exact = None
        if suit_truth is not None:
            suit_pred = state_suit_region(state, region)
            suit_hit = lcs_matches(suit_truth, suit_pred)
            suit_exact = suit_truth == suit_pred
            row["suits"]["truth"] += len(suit_truth)
            row["suits"]["pred"] += len(suit_pred)
            row["suits"]["hit"] += suit_hit
            row["suits"]["regions"] += 1
            if not suit_exact:
                row["suit_errors"].append({"image": case["name"], "region": region,
                                           "truth": suit_truth, "pred": suit_pred})
        row["regions"][region] = {"truth": truth, "pred": pred, "hit": hit,
                                  "count_ok": count_ok, "exact": exact,
                                  "suit_hit": suit_hit, "suit_exact": suit_exact}
        if not exact:
            row["errors"].append({"image": case["name"], "region": region,
                                  "truth": truth, "pred": pred})
            row["state_exact"] = False
    for seat, value in case["counts"].items():
        ok = state["counts"].get(seat) == value
        row["counts_ok"] += int(ok)
        if not ok:
            row["errors"].append({"image": case["name"], "region": f"counts.{seat}",
                                  "truth": value, "pred": state["counts"].get(seat)})
            row["state_exact"] = False
    for field, value in case["fields"].items():
        ok = state.get(field) == value
        row["fields_ok"] += int(ok)
        if not ok:
            row["errors"].append({"image": case["name"], "region": field,
                                  "truth": value, "pred": state.get(field)})
            row["state_exact"] = False
    row["card_accuracy"] = ratio(row["cards"]["hit"], row["cards"]["truth"])
    row["count_accuracy"] = ratio(row["counts_ok"], row["counts_total"])
    return row


def aggregate(rows):
    """把 score_case 的行聚合成指标字典。"""
    overall, suit, by_region, errors, suit_errors = accum(), accum(), {r: accum() for r in REGIONS}, [], []
    count_total = count_ok = field_total = field_ok = state_exact = 0
    for row in rows:
        errors.extend(row["errors"])
        suit_errors.extend(row["suit_errors"])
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
        suit["truth"] += row["suits"]["truth"]
        suit["pred"] += row["suits"]["pred"]
        suit["hit"] += row["suits"]["hit"]
        suit["regions"] += row["suits"]["regions"]
        suit["count_ok"] += sum(1 for item in row["regions"].values() if item["suit_exact"] is True)
        suit["exact"] += sum(1 for item in row["regions"].values() if item["suit_exact"] is True)
        count_total += row["counts_total"]
        count_ok += row["counts_ok"]
        field_total += row["fields_total"]
        field_ok += row["fields_ok"]
        state_exact += int(row["state_exact"])
    return {
        "card_accuracy": ratio(overall["hit"], overall["truth"]),
        "card_precision": ratio(overall["hit"], overall["pred"]),
        "card_f1": ratio(2 * overall["hit"], overall["truth"] + overall["pred"]),
        "count_accuracy": ratio(overall["count_ok"], overall["regions"]),
        "region_exact_accuracy": ratio(overall["exact"], overall["regions"]),
        "suit_card_accuracy": ratio(suit["hit"], suit["truth"]),
        "suit_region_exact_accuracy": ratio(suit["exact"], suit["regions"]),
        "remaining_count_accuracy": ratio(count_ok, count_total),
        "field_accuracy": ratio(field_ok, field_total),
        "state_exact_rate": ratio(state_exact, len(rows)),
    }, {
        "truth_cards": overall["truth"], "pred_cards": overall["pred"], "hit_cards": overall["hit"],
        "regions": overall["regions"], "suit_truth_cards": suit["truth"],
        "suit_hit_cards": suit["hit"], "suit_regions": suit["regions"],
        "remaining_counts": count_total, "fields": field_total,
    }, {
        region: {
            "card_accuracy": ratio(b["hit"], b["truth"]),
            "count_accuracy": ratio(b["count_ok"], b["regions"]),
            "region_exact_accuracy": ratio(b["exact"], b["regions"]),
            "truth_cards": b["truth"], "pred_cards": b["pred"], "regions": b["regions"],
        } for region, b in by_region.items()
    }, errors, suit_errors


def perturb_frame(image, kind):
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
        h, w = image.shape[:2]
        pad = round(h * 0.08)
        return cv2.copyMakeBorder(image, pad, pad, 0, 0, cv2.BORDER_CONSTANT, value=(18, 24, 22))
    raise ValueError(kind)


PERTURBATIONS = ("shrink_0.75", "enlarge_1.4", "bright_+30", "dark_-30",
                 "blur_3x3", "jpeg_q55", "letterbox_8pct")
GENERALIZATION_IMAGES = ("sample1", "cal4", "cal6")


def evaluate(recognizer=None, include_overlay=True, include_perturb=True):
    recognizer = recognizer or ScreenshotRecognizer()
    rows, costs = [], []
    for case in TRUTH:
        image = imread(str(ROOT / case["path"]))
        if image is None:
            raise FileNotFoundError(case["path"])
        started = time.perf_counter()
        result = recognizer.recognize(image)
        row = score_case(case, result)
        row["ms"] = round((time.perf_counter() - started) * 1000, 1)
        costs.append(row["ms"])
        rows.append(row)

    overall, totals, by_region, errors, suit_errors = aggregate(rows)
    report = {
        "meta": {
            "images": len(TRUTH), "user_annotations": len(USER_CASES), "regions": REGIONS,
            "note": "sample2 底牌隐藏、其 top 区域不计入；cal5_rules.jpg 为浮层异常样本，单独检查。"
                    + (f" 其中 {len(USER_CASES)} 张来自用户导入校准。" if USER_CASES else ""),
            "leakage_warning": "这 9 张画面本身就是模板裁切来源（同源评估），数值是拟合上限而非泛化能力；"
                               "看泛化请参考 generalization 扰动基线或留出集。",
            "definition": "逐牌=LCS 保序对齐命中/真值；张数=区域预测长度等于真值长度；"
                          "state 完全一致=牌面区域+剩余牌数+身份/阶段/目标座位全对",
            "avg_ms": round(sum(costs) / len(costs), 1),
        },
        "overall": overall, "totals": totals, "by_region": by_region,
        "images": rows, "errors": errors, "suit_errors": suit_errors,
    }

    if include_perturb:
        by_kind = {}
        for kind in PERTURBATIONS:
            sub_rows = []
            for case in TRUTH:
                if case["name"] not in GENERALIZATION_IMAGES:
                    continue
                image = imread(str(ROOT / case["path"]))
                started = time.perf_counter()
                result = recognizer.recognize(perturb_frame(image, kind))
                row = score_case(case, result)
                row["ms"] = round((time.perf_counter() - started) * 1000, 1)
                sub_rows.append(row)
            metrics, sub_totals, _by_region, _err, _suit_err = aggregate(sub_rows)
            by_kind[kind] = {"metrics": metrics, "totals": sub_totals,
                             "frames": len(sub_rows),
                             "worst_images": [r["name"] for r in sub_rows if not r["state_exact"]]}
        report["generalization"] = {
            "description": f"对 {len(GENERALIZATION_IMAGES)} 张代表画面各施加 {len(PERTURBATIONS)} 种扰动，"
                           "真值不变；用于衡量模板匹配的泛化短板。",
            "perturbations": PERTURBATIONS, "images": GENERALIZATION_IMAGES,
            "by_kind": by_kind,
        }

    if include_overlay:
        path = ROOT / "calibration" / "cal5_rules.jpg"
        overlay = recognizer.recognize(imread(str(path)))
        fields = [item["field"] for item in overlay["uncertainties"]]
        report["overlay_case"] = {
            "name": "cal5_rules", "path": str(path.relative_to(ROOT)),
            "overlay_detected": "overlay" in fields,
            "high_risk_uncertainties": sum(1 for item in overlay["uncertainties"]
                                           if item["severity"] == "high"),
            "note": "牌型表浮层遮挡画面，无完整牌面真值，仅检查是否触发保守复核。",
        }
    return report


def fmt(value):
    return "-" if value is None else f"{value * 100:.1f}%"


def print_report(report):
    o, t, m = report["overall"], report["totals"], report["meta"]
    print(f"\n=== 识别基线：{m['images']} 张校准画面（平均 {m['avg_ms']:.0f} ms/帧）===")
    print("口径：逐牌=LCS 保序对齐；张数=区域长度相等；花色级=完整牌标签")
    print(f"\n逐牌准确率(rank)   {fmt(o['card_accuracy'])}  ({t['hit_cards']}/{t['truth_cards']} 张)"
          f"   精确率 {fmt(o['card_precision'])}   F1 {fmt(o['card_f1'])}")
    print(f"张数准确率         {fmt(o['count_accuracy'])}  ({t['regions']} 个区域)")
    print(f"区域完全一致率     {fmt(o['region_exact_accuracy'])}")
    print(f"花色级逐牌准确率   {fmt(o['suit_card_accuracy'])}  ({t['suit_hit_cards']}/{t['suit_truth_cards']} 张，"
          f"{t['suit_regions']} 个带花色真值区域)")
    print(f"花色级区域一致率   {fmt(o['suit_region_exact_accuracy'])}")
    print(f"剩余牌数准确率     {fmt(o['remaining_count_accuracy'])}  ({t['remaining_counts']} 个值)")
    print(f"身份/阶段/目标     {fmt(o['field_accuracy'])}  ({t['fields']} 个字段)")
    print(f"state 完全一致率   {fmt(o['state_exact_rate'])}  ({len(report['images'])} 张图)")

    print("\n--- 分区域 ---")
    print(f"{'区域':<16}{'逐牌':>9}{'张数':>9}{'完全一致':>11}{'真值/预测牌数':>16}")
    for region, b in report["by_region"].items():
        print(f"{region:<16}{fmt(b['card_accuracy']):>9}{fmt(b['count_accuracy']):>9}"
              f"{fmt(b['region_exact_accuracy']):>11}{b['truth_cards']:>8}/{b['pred_cards']:<7}")
    print("\n--- 分画面 ---")
    print(f"{'画面':<12}{'逐牌':>9}{'张数':>9}{'花色':>10}{'完全一致':>10}{'不确定项':>10}{'耗时ms':>9}")
    for row in report["images"]:
        s = row["suits"]
        print(f"{row['name']:<12}{fmt(row['card_accuracy']):>9}{fmt(row['count_accuracy']):>9}"
              f"{str(s['hit']) + '/' + str(s['truth']):>10}{str(row['state_exact']):>10}"
              f"{row['uncertainties']:>10}{row['ms']:>9}")

    print(f"\n--- rank 级错例（{len(report['errors'])}）---")
    if report["errors"]:
        for item in report["errors"]:
            print(f"  {item['image']:<10}{item['region']:<16} 真值 {item['truth']}  →  预测 {item['pred']}")
    else:
        print("  无：9 张画面全部区域、剩余牌数与状态字段均正确。")
    print(f"\n--- 花色级错例（{len(report['suit_errors'])} 个区域）---")
    for item in report["suit_errors"]:
        wrong = [(a, b) for a, b in zip(item["truth"], item["pred"]) if a != b]
        print(f"  {item['image']:<10}{item['region']:<16} 差异 {wrong}")
    if "generalization" in report:
        g = report["generalization"]
        print(f"\n--- 扰动泛化基线（{len(g['images'])} 张 × {len(g['perturbations'])} 种）---")
        print(f"{'扰动':<18}{'逐牌':>9}{'张数':>9}{'完全一致':>11}{'不完全画面':>14}")
        for kind, info in g["by_kind"].items():
            mm = info["metrics"]
            print(f"{kind:<18}{fmt(mm['card_accuracy']):>9}{fmt(mm['count_accuracy']):>9}"
                  f"{fmt(mm['region_exact_accuracy']):>11}{','.join(info['worst_images']) or '-':>14}")
    if "overlay_case" in report:
        ov = report["overlay_case"]
        print(f"\n浮层异常样本 cal5_rules：overlay 检出={ov['overlay_detected']}，"
              f"高风险不确定项={ov['high_risk_uncertainties']}（不计入上述指标）")
    print(f"\n注意：{m['leakage_warning']}")


def main():
    parser = argparse.ArgumentParser(description="校准画面识别基线评估")
    parser.add_argument("--json", default=str(Path(__file__).with_name("baseline_report.json")),
                        help="报告输出路径")
    parser.add_argument("--no-perturb", action="store_true", help="跳过扰动泛化基线")
    parser.add_argument("--quiet", action="store_true", help="只输出 JSON 路径，不打印表格")
    args = parser.parse_args()
    report = evaluate(include_perturb=not args.no_perturb)
    Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.quiet:
        print_report(report)
    print(f"\n报告已写入 {args.json}")


if __name__ == "__main__":
    main()
