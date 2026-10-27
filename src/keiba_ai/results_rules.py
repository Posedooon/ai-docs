"""結果の読み方の共通の決まり(監査 2026-10-27 O-8、phase135)。

ここに寄せたのは凍結の外の表示・運用のコードだけ。凍結(model_v2.split_runners・pace・track_bias_live)、
A1 の判定の集計(tracking.evaluate_predictions)、T3(scripts/oddscap)は変えず、tests/test_results_rules.py で
同じ答えになることを見張る。朝の予想の照合(config/predict_modules.json)には入らない(predict_race から読まない)。
"""
from __future__ import annotations

import sqlite3


def is_confirmed(conn: sqlite3.Connection, race_id: str) -> bool:
    """結果の確定(予想と答え合わせに必要な分): 着順のある馬が 3 頭以上、払戻に単勝と複勝がある。"""
    n_fin = conn.execute("select count(*) from entries where race_id=? and finish_position is not null", (race_id,)).fetchone()[0]
    kinds = {r[0] for r in conn.execute("select distinct bet_type from payouts where race_id=?", (race_id,))}
    return n_fin >= 3 and {"単勝", "複勝"} <= kinds


def is_scratched(finish, win_odds) -> bool:
    """取消・除外 = 着順なし かつ 単勝オッズが空(model_v2.split_runners と同じ)。競走中止(着順なし・オッズあり)は含めない。
    単勝オッズ 0 は取り込みの誤りとして扱う(2026-10-27 時点で中央・地方とも 0 件)。"""
    return finish is None and win_odds is None


def scratched_numbers(conn: sqlite3.Connection, race_id: str) -> frozenset[int]:
    """取消・除外の馬番。"""
    return frozenset(n for n, f, o in conn.execute(
        "select horse_number, finish_position, win_odds from entries where race_id=?", (race_id,)) if n and is_scratched(f, o))


def popularity(odds: dict) -> dict:
    """人気: 同じオッズは同じ順位(phase32)。"""
    return {k: 1 + sum(1 for o in odds.values() if o < v) for k, v in odds.items()}
