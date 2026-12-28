"""独立记牌器：记录整局所有出牌，并分析尚未出现的牌与剩余牌分布。

只依赖本地识别结果，不读游戏内存、不修改游戏状态。
"""
from __future__ import annotations

from collections import Counter

from rules import DISPLAY, RANKS, VALUE, canonical, classify

# 环带斗牌（斗地主）整副牌：3~A、2 各 4 张，大小王各 1 张，共 54 张。
DECK = {rank: (1 if rank in ("SJ", "BJ") else 4) for rank in RANKS}
SEATS = ("left", "right", "self")
HIGH_RANKS = ("BJ", "SJ", "2", "A")
MAX_HISTORY = 120


def rank_text(rank: str) -> str:
    return DISPLAY.get(rank, rank)


class CardCounter:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.history: list[dict] = []
        self.seen: Counter = Counter()                  # 已出牌（各点数张数）
        self.seat_seen: dict[str, Counter] = {seat: Counter() for seat in SEATS}
        self.last_counts: dict[str, int] = {}           # 上一帧三家剩余牌数
        self.last_play: tuple | None = None             # 上一帧桌面最近一手 (seat, cards)
        self.baseline_ready = False
        self.turns = 0                                  # 累计记录的手数

    def _visible_play(self, state: dict) -> tuple[str, tuple[str, ...]] | None:
        """取当前桌面上可见的最近一手牌及其归属座位。"""
        played = state.get("played") or {}
        candidates = []
        for seat in SEATS:
            cards = tuple(canonical(played.get(seat) or []))
            if cards:
                candidates.append((seat, cards))
        if not candidates:
            return None
        # 桌面同一时刻只显示最近一手；多座位有牌时以出牌区归属（recognizer 已判定）为准。
        return max(candidates, key=lambda item: len(item[1]))

    def _record(self, seat: str, cards: tuple[str, ...], state: dict, seq: int | None) -> dict:
        move = classify(cards)
        entry = {
            "index": self.turns + 1,
            "seq": seq,
            "seat": seat,
            "cards": list(cards),
            "text": " ".join(rank_text(rank) for rank in cards),
            "kind": move.kind if move else "unknown",
            "type_name": move.type_name if move else "未识别牌型",
            "stage": state.get("stage", "play"),
        }
        self.turns += 1
        self.history.append(entry)
        if len(self.history) > MAX_HISTORY:
            self.history = self.history[-MAX_HISTORY:]
        self.seen.update(cards)
        self.seat_seen[seat].update(cards)
        return entry

    def observe(self, state: dict, seq: int | None = None) -> dict:
        """从一帧识别状态增量提取新出牌，返回记牌器快照。

        优先用「某座位剩余牌数减少」确定出手座位（不依赖出牌区位置归属），
        再用减少张数与桌面可见牌数匹配；计数不可用时回退到桌面归属推断。
        """
        if not isinstance(state, dict):
            return self.snapshot(None)

        counts = state.get("counts") or {}
        valid_counts = {seat: int(counts[seat]) for seat in SEATS
                        if isinstance(counts.get(seat), int) and counts[seat] >= 0}
        play = self._visible_play(state)

        # 剩余牌数回升说明换了新一局：自动清空旧局记录，避免两局数据串台。
        if any(seat in self.last_counts and current > self.last_counts[seat]
               for seat, current in valid_counts.items()):
            self.reset()

        if not self.baseline_ready:
            self.baseline_ready = True
            self.last_counts = valid_counts
            self.last_play = play
            return self.snapshot(state)

        drops = {seat: self.last_counts[seat] - current
                 for seat, current in valid_counts.items()
                 if seat in self.last_counts and current < self.last_counts[seat]}

        if drops:
            seat, drop = max(drops.items(), key=lambda item: item[1])
            cards = play[1] if play and len(play[1]) == drop else None
            if cards and (seat, cards) != self.last_play:
                self._record(seat, cards, state, seq)
        elif play and play != self.last_play:
            # 无牌数变化时（例如计数识别暂时缺失），仅在可见牌构成合法牌型时记录一次。
            seat, cards = play
            if classify(cards) and (seat, cards) != self.last_play:
                self._record(seat, cards, state, seq)

        self.last_counts = valid_counts
        self.last_play = play
        return self.snapshot(state)

    def snapshot(self, state: dict | None = None) -> dict:
        """汇总已出牌记录与剩余牌分析。传入当前 state 可补充我的手牌与已揭晓底牌。"""
        state = state or {}
        hand = Counter(canonical(state.get("hand") or []))
        top_cards = canonical(state.get("top_cards") or [])
        top_hidden = bool(state.get("top_hidden", True))
        landlord = state.get("landlord", "unknown")
        counts = state.get("counts") or {}

        # 已揭晓的底牌若非我拿到（我不是地主），属于地主已亮出的牌，应从「未见牌」扣除。
        revealed_top = Counter() if (top_hidden or landlord == "self" or not top_cards) else Counter(top_cards)
        known = self.seen + hand + revealed_top
        unseen = Counter({rank: max(0, total - known[rank]) for rank, total in DECK.items()})
        unseen = +unseen

        bomb_ranks = [rank for rank, total in DECK.items()
                      if total == 4 and unseen[rank] == 4]
        rocket_possible = unseen["BJ"] > 0 and unseen["SJ"] > 0
        possible_bombs = [
            {"rank": rank, "text": rank_text(rank), "cards": [rank] * 4}
            for rank in sorted(bomb_ranks, key=lambda rank: VALUE[rank], reverse=True)
        ]
        if rocket_possible:
            possible_bombs.append({"rank": "BJ+SJ", "text": "王炸", "cards": ["SJ", "BJ"]})

        opponent_counts = {seat: counts.get(seat) for seat in ("left", "right")}
        opponent_total = sum(value for value in opponent_counts.values()
                             if isinstance(value, int) and value >= 0)

        return {
            "turns": self.turns,
            "total_played": sum(self.seen.values()),
            "history": list(reversed(self.history)),  # 最近一手在最前
            "played_by_rank": {rank: self.seen[rank] for rank in sorted(RANKS, key=lambda r: VALUE[r], reverse=True)
                               if self.seen[rank]},
            "played_by_seat": {seat: sum(self.seat_seen[seat].values()) for seat in SEATS},
            "unseen_by_rank": {rank: unseen[rank] for rank in sorted(RANKS, key=lambda r: VALUE[r], reverse=True)
                               if unseen[rank]},
            "unseen_total": sum(unseen.values()),
            "high_unseen": {rank_text(rank): unseen[rank] for rank in HIGH_RANKS if unseen[rank]},
            "possible_bombs": possible_bombs,
            "opponent_counts": opponent_counts,
            "opponent_total": opponent_total or None,
            "my_hand_count": len(hand),
            "top_hidden": top_hidden,
        }
