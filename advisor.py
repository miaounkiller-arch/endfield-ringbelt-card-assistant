from __future__ import annotations

from collections import Counter
from typing import Iterable, Optional

from rules import Move, VALUE, DISPLAY, beats, cards_to_text, classify, generate_moves, remaining_after


def _contains_bomb(hand: Iterable[str]) -> bool:
    counts = Counter(hand)
    return any(count == 4 for count in counts.values()) or (counts["SJ"] and counts["BJ"])


def _role_name(landlord: str) -> str:
    return "地主" if landlord == "self" else "农民" if landlord in ("left", "right") else "身份未知"


def _structure_turns(hand: Iterable[str]) -> float:
    cards = list(hand)
    if not cards:
        return 0
    counts = Counter(cards)
    groups = len(counts)
    if counts["SJ"] and counts["BJ"]:
        groups -= 1
    groups -= sum(1 for count in counts.values() if count == 4) * 0.35
    triples = [rank for rank, count in counts.items() if count >= 3 and VALUE[rank] <= VALUE["A"]]
    attachments = sum(1 for rank, count in counts.items() if 0 < count <= 2 and rank not in triples)
    groups -= min(len(triples), attachments) * 0.55
    ordinary = sorted(VALUE[rank] for rank in RANKS_FOR_SEQUENCE if counts[rank])
    longest = 0
    current = 0
    previous = None
    for value in ordinary:
        current = current + 1 if previous is not None and value == previous + 1 else 1
        longest = max(longest, current)
        previous = value
    if longest >= 5:
        groups -= (longest - 3) * 0.45
    return max(1.0, groups)


RANKS_FOR_SEQUENCE = ["3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]


def _move_penalty(hand: Iterable[str], move: Move) -> tuple[float, list[str]]:
    before = Counter(hand)
    after = Counter(remaining_after(hand, move))
    penalty = 0.0
    notes = []
    for rank, count in before.items():
        if count == 4 and after[rank] not in (0, 4):
            penalty += 45
            notes.append(f"会拆散 {DISPLAY.get(rank, rank)} 炸弹")
        elif count == 3 and after[rank] == 2 and move.kind not in ("triple", "triple_single", "triple_pair", "airplane", "airplane_single", "airplane_pair"):
            penalty += 3
    if move.kind == "bomb":
        penalty += 32
        notes.append("需要动用炸弹，后续控制力会下降")
    if move.kind == "rocket":
        penalty += 55
        notes.append("需要动用王炸，属于高成本压牌")
    high = sum(1 for card in move.cards if VALUE[card] >= VALUE["2"])
    penalty += high * 4
    if high:
        notes.append("会消耗 2 或王牌等控制牌")
    return penalty, notes


def _move_dict(move: Move, score: float, reason: str) -> dict:
    data = move.to_dict()
    data.update({"action": "play", "score": round(score, 1), "reason": reason})
    return data


def _pass_dict(reason: str, score: float = 0) -> dict:
    return {"action": "pass", "cards": [], "text": "放弃 / 不出", "type_name": "过牌", "score": score, "reason": reason}


def _review_dict(reason: str) -> dict:
    return {"action": "review", "cards": [], "text": "先核对牌面", "type_name": "保守建议", "reason": reason}


def _waiting_dict(role: str) -> dict:
    return {
        "recommended": {"action": "waiting", "cards": [], "text": "等待轮到你出牌",
                        "type_name": "非行动回合", "reason": "当前不是你的行动回合，暂不计算出牌决策。"},
        "conditional_recommendation": None,
        "reasons": ["未检测到右下「出牌」或左下「不出」按钮，说明当前由其他玩家行动。",
                    "中央/左上的「放弃」只是放弃提示，不作为轮次依据；等到按钮出现时再给出建议，避免按残留牌面误判。"],
        "alternatives": [],
        "risks": [],
        "legal_move_count": 0,
        "context": {"role": role, "target": None, "urgent": False},
    }


def _no_play_dict(role: str) -> dict:
    return {
        "recommended": {"action": "no_play", "cards": [], "text": "无牌可出 · 跳过决策",
                        "type_name": "直接跳过", "reason": "界面已提示『无牌可出』，无需分析牌型，本手直接过牌。"},
        "conditional_recommendation": None,
        "reasons": ["界面明确提示无牌可出，直接跳过决策，不计算候选牌型。"],
        "alternatives": [],
        "risks": ["若这是动画过渡帧，请以轮到你时的实际按钮状态为准。"],
        "legal_move_count": 0,
        "context": {"role": role, "target": None, "urgent": False},
    }


def _bid_advice(hand: list[str], landlord: str = "unknown") -> dict:
    counts = Counter(hand)
    strength = 0.0
    strength += sum(4.0 for count in counts.values() if count == 4)
    if counts["SJ"] and counts["BJ"]:
        strength += 5.0
    else:
        strength += counts["BJ"] * 2.4 + counts["SJ"] * 1.4
    strength += counts["2"] * 0.8 + counts["A"] * 0.25
    if strength >= 5.2:
        action, text = "bid", "建议夺权"
        reason = f"手牌控制分约 {strength:.1f}，高牌或炸弹具备一定主动权。"
    elif strength >= 3.2:
        action, text = "bid_cautious", "可谨慎夺权"
        reason = f"手牌控制分约 {strength:.1f}，有一定高牌，但仍依赖顶部三张补牌。"
    else:
        action, text = "skip_bid", "建议暂不夺权"
        reason = f"手牌控制分约 {strength:.1f}，缺少稳定控制，农民协作更保守。"
    return {
        "recommended": {"action": action, "text": text, "cards": [], "type_name": "夺权阶段", "reason": reason},
        "conditional_recommendation": None,
        "reasons": [reason, "夺权判断只依据当前手牌，顶部三张未知，因此不代表必胜。"],
        "alternatives": [{"action": "skip_bid" if action != "skip_bid" else "bid_cautious", "text": "暂不夺权" if action != "skip_bid" else "谨慎夺权", "reason": "风险偏好不同时的可选策略。"}],
        "risks": ["顶部地主牌未揭晓，实际强度可能明显变化。", "叫分/夺权策略还会受座位和对手行为影响。"],
        "legal_move_count": 0,
        "context": {"role": _role_name(landlord), "target": None, "urgent": False},
    }


def advise(
    hand: Iterable[str],
    landlord: str = "unknown",
    target_cards: Optional[Iterable[str]] = None,
    target_seat: str = "none",
    counts: Optional[dict] = None,
    stage: str = "play",
    own_turn: bool = True,
    uncertain: bool = False,
    uncertainty_messages: Optional[list[str]] = None,
    no_play: bool = False,
) -> dict:
    hand = list(hand)
    counts = counts or {}
    uncertainty_messages = uncertainty_messages or []
    if stage == "bidding":
        result = _bid_advice(hand, landlord)
        if uncertain:
            # 夺权阶段同样遵守「高风险不确定先核对」：手牌没看准时不给确定的夺权结论。
            conditional = result["recommended"]
            result["recommended"] = _review_dict("存在影响牌面判断的识别不确定项；先核对，再参考夺权建议。")
            result["conditional_recommendation"] = conditional
            result["reasons"].insert(0, "为避免错识别导致误判，当前不直接给出确定操作。")
            result["risks"] = list(dict.fromkeys(result["risks"] + uncertainty_messages))
        return result

    role = _role_name(landlord)

    if no_play:
        # 游戏界面自己给出「无牌可出」时直接跳过决策，不计算任何候选牌型。
        return _no_play_dict(role)

    if not own_turn:
        # 只在轮到自己出牌时才分析出牌决策，避免拿回合外的残留牌面做无用推断。
        return _waiting_dict(role)

    target = classify(target_cards or []) if target_cards else None
    if target_cards and not target:
        return {
            "recommended": _review_dict("当前跟牌目标不是可识别的合法牌型，请先校正。"),
            "conditional_recommendation": None,
            "reasons": ["跟牌目标牌型不合法或不属于已支持的常见规则。"],
            "alternatives": [],
            "risks": ["目标牌型有误时，任何自动跟牌建议都不可靠。"],
            "legal_move_count": 0,
            "context": {"role": role, "target": None, "urgent": False},
        }

    legal = generate_moves(hand, target)
    opponent_counts = [value for seat, value in counts.items() if seat != "self" and isinstance(value, int) and value >= 0]
    min_opponent = min(opponent_counts) if opponent_counts else 17
    urgent = min_opponent <= 2
    teammate_leading = bool(target and landlord in ("left", "right") and target_seat in ("left", "right") and target_seat != landlord)

    reasons = []
    risks = []
    alternatives = []
    recommended = None

    if target:
        reasons.append(f"当前需跟：{target_seat} 的 {target.type_name}（{target.text}）。")
        if not legal:
            recommended = _pass_dict("没有同牌型且更大的组合，也没有可用炸弹或王炸。")
            reasons.append("合法压牌为 0，按规则只能放弃。")
        else:
            scored = []
            for move in legal:
                penalty, notes = _move_penalty(hand, move)
                remaining = remaining_after(hand, move)
                score = 100 - move.main * 1.5 - penalty - _structure_turns(remaining) * 2
                if not remaining:
                    score += 1000
                if urgent:
                    score += 20 if move.kind in ("bomb", "rocket") else 8
                scored.append((score, move, penalty, notes))
            scored.sort(key=lambda item: item[0], reverse=True)
            best_score, best, _, best_notes = scored[0]
            cheap_non_bomb = next((item for item in scored if item[1].kind not in ("bomb", "rocket")), None)
            chosen = cheap_non_bomb if cheap_non_bomb else scored[0]

            if teammate_leading and not urgent:
                recommended = _pass_dict("队友当前领先且对手暂非临界牌数，保留控制牌更有利。")
                reasons.append("你与当前出牌方同为农民，且无对手仅剩 1–2 张的紧急情况。")
            elif not cheap_non_bomb and best.kind in ("bomb", "rocket") and not urgent and len(remaining_after(hand, best)) > 0:
                recommended = _pass_dict("只能用炸弹或王炸压过，且对手并非临界牌数，建议保留。")
                reasons.append("当前压牌成本较高，保守策略是不消耗炸弹或王炸。")
            else:
                chosen_score, chosen_move, _, chosen_notes = chosen
                recommended = _move_dict(chosen_move, chosen_score, "在合法压牌中优先选择点数较低、破坏牌型较少的方案。")
                reasons.append(recommended["reason"])
                reasons.extend(chosen_notes)

            for score, move, _, notes in scored:
                if recommended["action"] == "play" and move.cards == tuple(recommended["cards"]):
                    continue
                reason = "可合法压过；" + ("；".join(notes) if notes else "作为次低成本备选。")
                alternatives.append(_move_dict(move, score, reason))
                if len(alternatives) >= 3:
                    break
            if recommended["action"] != "pass":
                alternatives.insert(0, _pass_dict("保留高牌或炸弹，把主动权让给下家。"))
    else:
        reasons.append("未检测到需要跟大的牌，按领出阶段分析。")
        if not legal:
            recommended = _review_dict("手牌为空或未识别出可用牌，无法计算领出方案。")
        else:
            scored = []
            for move in legal:
                remaining = remaining_after(hand, move)
                penalty, notes = _move_penalty(hand, move)
                sequence_bonus = len(move.cards) * 1.5 if move.chain >= 2 or move.kind in ("straight", "pair_straight") else 0
                low_bonus = max(0, 10 - move.main) * 0.7
                score = len(move.cards) * 3.0 + sequence_bonus + low_bonus - move.main * 0.55 - penalty
                score -= _structure_turns(remaining) * 7.0
                if not remaining:
                    score += 1000
                if min_opponent == 1 and move.kind == "single":
                    # 对手只剩 1 张：领单张几乎必被对方用最后一张压死，必须按「越大越安全」评分
                    # （并把 2/王的控制牌惩罚加回来——此时正该用它们领出；也不扣「留大牌」的常规惩罚）。
                    high_cards = sum(1 for card in move.cards if VALUE[card] >= VALUE["2"])
                    score += move.main * 3.0 - low_bonus + high_cards * 4
                else:
                    if move.kind in ("single", "pair") and len(hand) > 8 and move.main >= VALUE["A"]:
                        score -= 12
                    if min_opponent == 1 and len(move.cards) >= 2 and move.kind not in ("bomb", "rocket"):
                        # 多张组合对方一张牌接不了，优先考虑
                        score += 6.0
                    elif min_opponent == 2 and move.kind == "pair":
                        # 对手只剩 2 张：领对子可能被更大的对子直接走掉，优先拆成单张
                        score -= 18.0
                scored.append((score, move, notes))
            scored.sort(key=lambda item: item[0], reverse=True)
            best_score, best, best_notes = scored[0]
            recommended = _move_dict(best, best_score, "优先减少剩余手牌轮次，并尽量保留高牌与炸弹的控制能力。")
            reasons.append(recommended["reason"])
            if best.chain or len(best.cards) >= 5:
                reasons.append(f"该组合一次处理 {len(best.cards)} 张牌，有利于缩短后续出牌轮次。")
            elif best.kind in ("triple_single", "triple_pair"):
                reasons.append("三张附带低价值散牌，兼顾出牌效率与手牌结构。")
            reasons.extend(best_notes)
            for score, move, notes in scored[1:]:
                alternatives.append(_move_dict(move, score, "结构评分次优；" + ("；".join(notes) if notes else "可根据场上记牌调整。")))
                if len(alternatives) >= 3:
                    break

    if landlord == "unknown":
        risks.append("地主身份未确认，队友与对手关系无法可靠纳入决策。")
    if min_opponent <= 2:
        risks.append(f"有对手仅剩 {min_opponent} 张，必要时应提高压牌优先级。")
    if not _contains_bomb(hand):
        risks.append("当前手牌未识别到炸弹或王炸，面对对手炸弹时无法反制。")
    if uncertainty_messages:
        risks.extend(uncertainty_messages)

    conditional = recommended
    if uncertain:
        recommended = _review_dict("存在影响合法性的识别不确定项；先核对，再采用下方的条件建议。")
        reasons.insert(0, "为避免错识别导致非法出牌，当前不直接给出确定操作。")

    return {
        "recommended": recommended,
        "conditional_recommendation": conditional if uncertain else None,
        "reasons": reasons,
        "alternatives": alternatives[:4],
        "risks": list(dict.fromkeys(risks)),
        "legal_move_count": len(legal),
        "context": {"role": role, "target": target.to_dict() if target else None, "urgent": urgent},
    }
