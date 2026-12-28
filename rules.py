from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import combinations
import re
from typing import Iterable, Optional

RANKS = ["3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2", "SJ", "BJ"]
VALUE = {rank: index + 3 for index, rank in enumerate(RANKS)}
DISPLAY = {"SJ": "小王", "BJ": "大王"}
SUITS = "♠♥♣♦♤♡♧♢♦️♥️♣️♠️"

# 带翅膀组合的枚举上限：按点数升序枚举（优先用小牌当翅膀），
# 超出上限的极端牌型会被截断，用于把 generate_moves 控制在几毫秒内。
MAX_AIRPLANE_SINGLE_WINGS = 35
MAX_AIRPLANE_PAIR_WINGS = 20
MAX_FOUR_TWO_WINGS = 35

TYPE_NAMES = {
    "single": "单张",
    "pair": "对子",
    "triple": "三张",
    "triple_single": "三带一",
    "triple_pair": "三带一对",
    "straight": "顺子",
    "pair_straight": "连对",
    "airplane": "飞机",
    "airplane_single": "飞机带单牌",
    "airplane_pair": "飞机带对子",
    "four_two_single": "四带二",
    "four_two_pair": "四带两对",
    "bomb": "炸弹",
    "rocket": "王炸",
}


@dataclass(frozen=True)
class Move:
    cards: tuple[str, ...]
    kind: str
    main: int
    chain: int = 0

    @property
    def type_name(self) -> str:
        return TYPE_NAMES[self.kind]

    @property
    def text(self) -> str:
        return cards_to_text(self.cards)

    def to_dict(self) -> dict:
        return {
            "cards": list(self.cards),
            "text": self.text,
            "kind": self.kind,
            "type_name": self.type_name,
            "main": self.main,
            "chain": self.chain,
        }


def canonical(cards: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(cards, key=lambda card: (VALUE[card], RANKS.index(card))))


def cards_to_text(cards: Iterable[str]) -> str:
    return " ".join(DISPLAY.get(card, card) for card in canonical(cards))


def parse_cards(text: str | Iterable[str]) -> list[str]:
    if not isinstance(text, str):
        result = [str(item).upper() for item in text]
        unknown = [item for item in result if item not in VALUE]
        if unknown:
            raise ValueError("无法识别牌点：" + "、".join(unknown))
        return list(canonical(result))

    source = text.strip().upper().replace("大王", " BJ ").replace("小王", " SJ ")
    source = source.replace("小鬼", " SJ ").replace("大鬼", " BJ ")
    source = source.replace("X", " SJ ").replace("D", " BJ ")
    for suit in SUITS:
        source = source.replace(suit, "")
    source = re.sub(r"[，、；;|/\\]+", " ", source)
    if " " in source:
        pieces = [piece for piece in source.split() if piece]
    else:
        pieces = re.findall(r"BJ|SJ|10|[3-9JQKA2]", source)
    result = []
    for piece in pieces:
        if piece in VALUE:
            result.append(piece)
            continue
        sub = re.findall(r"BJ|SJ|10|[3-9JQKA2]", piece)
        if not sub or "".join(sub) != piece:
            raise ValueError(f"无法识别牌点：{piece}")
        result.extend(sub)
    return list(canonical(result))


def validate_card_set(cards: Iterable[str], max_cards: int = 20) -> list[str]:
    errors = []
    counts = Counter(cards)
    for rank, count in counts.items():
        limit = 1 if rank in ("SJ", "BJ") else 4
        if count > limit:
            errors.append(f"{DISPLAY.get(rank, rank)} 出现 {count} 张（最多 {limit} 张）")
    total = sum(counts.values())
    if total > max_cards:
        errors.append(f"牌数 {total} 超过本场景上限 {max_cards}")
    return errors


def _consecutive(values: list[int]) -> bool:
    return bool(values) and values[-1] <= VALUE["A"] and values == list(range(values[0], values[-1] + 1))


def _airplane_classification(counts: Counter, total: int) -> Optional[Move]:
    # 飞机链上的点数只需 ≥3 张：炸弹可以拆出三张当飞机身（如 3333 444 5 6 → 333 444 3 6），
    # 与 generate_moves 的取牌口径保持一致，否则生成的飞机着法会被 classify 判为非法。
    triple_values = sorted(VALUE[rank] for rank, count in counts.items() if count >= 3 and VALUE[rank] <= VALUE["A"])
    chains = []
    for start in range(len(triple_values)):
        chain = [triple_values[start]]
        for value in triple_values[start + 1:]:
            if value != chain[-1] + 1:
                break
            chain = chain + [value]
            if len(chain) >= 2:
                chains.append(list(chain))
    for chain in sorted(chains, key=len, reverse=True):
        size = len(chain)
        if total not in (size * 3, size * 4, size * 5):
            continue
        remainder = Counter(counts)
        for value in chain:
            remainder[RANKS[value - 3]] -= 3
        if any(count < 0 for count in remainder.values()):
            continue
        leftover = +remainder  # 去掉 0 计数，只留翅膀牌
        left_total = sum(leftover.values())
        if total == size * 3:
            if left_total:
                continue
            cards = []
            for value in chain:
                cards.extend([RANKS[value - 3]] * 3)
            return Move(canonical(cards), "airplane", chain[-1], size)
        if total == size * 4:
            if left_total == size:
                return Move(canonical(counts.elements()), "airplane_single", chain[-1], size)
        elif left_total == size * 2 and len(leftover) == size and all(count == 2 for count in leftover.values()):
            return Move(canonical(counts.elements()), "airplane_pair", chain[-1], size)
    return None


def classify(cards: Iterable[str]) -> Optional[Move]:
    card_tuple = canonical(cards)
    total = len(card_tuple)
    if not total:
        return None
    counts = Counter(card_tuple)
    groups = sorted((VALUE[rank], count) for rank, count in counts.items())
    values = [value for value, _ in groups]

    if total == 2 and counts["SJ"] == 1 and counts["BJ"] == 1:
        return Move(card_tuple, "rocket", VALUE["BJ"])
    if total == 4 and len(counts) == 1:
        return Move(card_tuple, "bomb", values[0])
    if total == 1:
        return Move(card_tuple, "single", values[0])
    if total == 2 and len(counts) == 1:
        return Move(card_tuple, "pair", values[0])
    if total == 3 and len(counts) == 1:
        return Move(card_tuple, "triple", values[0])
    if total == 4 and sorted(counts.values()) == [1, 3]:
        main = next(VALUE[rank] for rank, count in counts.items() if count == 3)
        return Move(card_tuple, "triple_single", main)
    if total == 5 and sorted(counts.values()) == [2, 3]:
        main = next(VALUE[rank] for rank, count in counts.items() if count == 3)
        return Move(card_tuple, "triple_pair", main)
    if total >= 5 and all(count == 1 for _, count in groups) and _consecutive(values):
        return Move(card_tuple, "straight", values[-1], total)
    if total >= 6 and total % 2 == 0 and all(count == 2 for _, count in groups) and _consecutive(values):
        return Move(card_tuple, "pair_straight", values[-1], total // 2)

    airplane = _airplane_classification(counts, total)
    if airplane:
        return airplane

    if total == 6 and any(count == 4 for count in counts.values()):
        main = next(VALUE[rank] for rank, count in counts.items() if count == 4)
        return Move(card_tuple, "four_two_single", main)
    if total == 8 and sorted(counts.values()) == [2, 2, 4]:
        main = next(VALUE[rank] for rank, count in counts.items() if count == 4)
        return Move(card_tuple, "four_two_pair", main)
    return None


def beats(move: Move, target: Optional[Move]) -> bool:
    if target is None:
        return True
    if move.kind == "rocket":
        return target.kind != "rocket"
    if target.kind == "rocket":
        return False
    if move.kind == "bomb" and target.kind != "bomb":
        return True
    if move.kind != target.kind:
        return False
    if move.kind == "bomb":
        return move.main > target.main
    return move.chain == target.chain and len(move.cards) == len(target.cards) and move.main > target.main


def _expanded(counts: Counter) -> list[str]:
    return list(canonical(counts.elements()))


def generate_moves(hand: Iterable[str], target: Optional[Move] = None, cap: int = 2500) -> list[Move]:
    hand_tuple = canonical(hand)
    counts = Counter(hand_tuple)
    candidates: dict[tuple[str, ...], Move] = {}

    def add(cards: Iterable[str]) -> None:
        if len(candidates) >= cap:
            return
        card_tuple = canonical(cards)
        if any(counts[rank] < need for rank, need in Counter(card_tuple).items()):
            return
        move = classify(card_tuple)
        if move and beats(move, target):
            candidates[card_tuple] = move

    for rank, count in counts.items():
        add([rank])
        if count >= 2:
            add([rank] * 2)
        if count >= 3:
            add([rank] * 3)
        if count == 4:
            add([rank] * 4)
    if counts["SJ"] and counts["BJ"]:
        add(["SJ", "BJ"])

    for rank, count in counts.items():
        if count < 3:
            continue
        base = [rank] * 3
        for wing, wing_count in counts.items():
            if wing == rank:
                continue
            add(base + [wing])
            if wing_count >= 2:
                add(base + [wing] * 2)

    ordinary = [rank for rank in RANKS[:12] if counts[rank]]
    for needed, minimum in ((1, 5), (2, 3), (3, 2)):
        available = [rank for rank in ordinary if counts[rank] >= needed]
        for start in range(len(available)):
            chain = [available[start]]
            for end in range(start + 1, len(available)):
                if VALUE[available[end]] != VALUE[chain[-1]] + 1:
                    break
                chain = chain + [available[end]]
                if len(chain) < minimum:
                    continue
                base = [rank for rank in chain for _ in range(needed)]
                add(base)
                if needed != 3:
                    continue
                size = len(chain)
                remainder = Counter(counts)
                for rank in chain:
                    remainder[rank] -= 3
                single_ranks = [rank for rank in RANKS if remainder[rank] > 0]
                for index, wings in enumerate(combinations(single_ranks, size)):
                    if index >= MAX_AIRPLANE_SINGLE_WINGS:
                        break
                    add(base + list(wings))
                pair_ranks = [rank for rank in RANKS if remainder[rank] >= 2]
                for index, wings in enumerate(combinations(pair_ranks, size)):
                    if index >= MAX_AIRPLANE_PAIR_WINGS:
                        break
                    add(base + [rank for wing in wings for rank in (wing, wing)])

    for rank, count in counts.items():
        if count != 4:
            continue
        base = [rank] * 4
        remainder = Counter(counts)
        remainder[rank] = 0
        expanded = _expanded(remainder)
        for index, wings in enumerate(combinations(expanded, 2)):
            if index >= MAX_FOUR_TWO_WINGS:
                break
            add(base + list(wings))
        pair_ranks = [other for other in RANKS if remainder[other] >= 2]
        for first, second in combinations(pair_ranks, 2):
            add(base + [first, first, second, second])

    moves = list(candidates.values())
    return sorted(moves, key=lambda move: (move.kind == "rocket", move.kind == "bomb", len(move.cards), move.main, move.cards))


def remaining_after(hand: Iterable[str], move: Move) -> list[str]:
    remainder = Counter(hand)
    remainder.subtract(move.cards)
    return _expanded(+remainder)
