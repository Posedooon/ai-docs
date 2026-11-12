"""phase269 v1.1 の計算の部品(numpy だけ。映像や重みには触らない)。設計 reports/phase269_banei_slope_pose_design.md 4 章 v1.1。

- find_h: 上下 2 分割の有無(1 秒ごと)から、坂を正面から映す場面の始まり H を取る。
- dedupe: 二重の枠を整理する(IoU 0.6 以上か、小さい枠の 8 割以上が大きい枠の中なら、確信度の高い方だけ残す)。
- Tracker: 前のコマの枠と IoU 0.3 以上でつなぐ(貪欲)。枠の中心が枠の幅の半分より大きく飛んだら切る。
- measures: 体に対する角度 3 つ(首の下げ・背中の傾き・後ろ脚の伸び)。進む向きをそろえるので左右の反転で変わらない。
"""

from __future__ import annotations

import math

import numpy as np

SPLIT_MIN_RUN = 10  # 分割がこれだけ続いた後に初めて消えた秒を H にする
WINDOW = (-25, 35)  # 測る区間 = H + これ(秒)
BOX_SCORE = 0.7
DUP_IOU = 0.6
DUP_CONTAIN = 0.8
TRACK_IOU = 0.3
TRACK_JUMP = 0.5  # 枠の中心の飛びが枠の幅のこの倍を越えたら切る
MIN_TRACK_FRAMES = 10  # 1 秒 = 10 コマ
KP_MIN = 0.5


def find_h(split: list[bool], min_run: int = SPLIT_MIN_RUN) -> int | None:
    """split[i] = i 秒目に上下 2 分割があるか。min_run 秒以上続いた分割が初めて消えた秒。無ければ None。"""
    run = 0
    for i, s in enumerate(split):
        if s:
            run += 1
        else:
            if run >= min_run:
                return i
            run = 0
    return None


def iou(a, b) -> float:
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = w * h
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def contain(small, big) -> float:
    """small のうち big の中にある割合。"""
    w = max(0.0, min(small[2], big[2]) - max(small[0], big[0]))
    h = max(0.0, min(small[3], big[3]) - max(small[1], big[1]))
    area = (small[2] - small[0]) * (small[3] - small[1])
    return w * h / area if area > 0 else 0.0


def _area(b) -> float:
    return (b[2] - b[0]) * (b[3] - b[1])


def dedupe(boxes: list, scores: list, dup_iou: float = DUP_IOU, dup_contain: float = DUP_CONTAIN) -> list[int]:
    """残す枠の番号(確信度の高い順)。"""
    order = sorted(range(len(boxes)), key=lambda i: -scores[i])
    keep: list[int] = []
    for i in order:
        bi = boxes[i]
        dup = False
        for j in keep:
            bj = boxes[j]
            small, big = (bi, bj) if _area(bi) <= _area(bj) else (bj, bi)
            if iou(bi, bj) >= dup_iou or contain(small, big) >= dup_contain:
                dup = True
                break
        if not dup:
            keep.append(i)
    return keep


class Tracker:
    """コマごとに update(t, boxes) を呼ぶ。cut() でカメラの切り替えなどの所で全部の追跡を閉じる。"""

    def __init__(self, link_iou: float = TRACK_IOU, jump: float = TRACK_JUMP):
        self.link_iou, self.jump = link_iou, jump
        self.active: dict[int, list] = {}  # id → [(t, box)]
        self.done: dict[int, list] = {}
        self.next_id = 0

    def _close(self, tid: int) -> None:
        self.done[tid] = self.active.pop(tid)

    def cut(self) -> None:
        for tid in list(self.active):
            self._close(tid)

    def update(self, t: float, boxes: list) -> None:
        pairs = sorted(((iou(self.active[tid][-1][1], b), tid, k) for tid in self.active for k, b in enumerate(boxes)),
                       reverse=True)
        used_t, used_b = set(), set()
        for v, tid, k in pairs:
            if v < self.link_iou or tid in used_t or k in used_b:
                continue
            last = self.active[tid][-1][1]
            cx0, cx1 = (last[0] + last[2]) / 2, (boxes[k][0] + boxes[k][2]) / 2
            cy0, cy1 = (last[1] + last[3]) / 2, (boxes[k][1] + boxes[k][3]) / 2
            if math.hypot(cx1 - cx0, cy1 - cy0) > self.jump * (last[2] - last[0]):
                continue  # 入れ替わりの恐れ。つながず、下で新しい追跡にする
            self.active[tid].append((t, list(boxes[k])))
            used_t.add(tid)
            used_b.add(k)
        for tid in [x for x in self.active if x not in used_t]:
            self._close(tid)
        for k, b in enumerate(boxes):
            if k not in used_b:
                self.active[self.next_id] = [(t, list(b))]
                self.next_id += 1

    def tracks(self, min_frames: int = MIN_TRACK_FRAMES) -> dict[int, list]:
        self.cut()
        return {tid: v for tid, v in self.done.items() if len(v) >= min_frames}


def _ang(v) -> float:
    return math.degrees(math.atan2(v[1], v[0]))


def _between(u, v) -> float:
    """u から v への符号つきの角度(度、−180〜180)。"""
    d = _ang(v) - _ang(u)
    return (d + 180) % 360 - 180


def measures(kp: dict, kp_min: float = KP_MIN) -> dict:
    """kp = {名前: (x, y, 確信度)}(画像の座標、y は下向き)。向きを「頭が左」にそろえて 3 つの角度(度)。
    neck_drop: 背中の線の前向き(tail_base → neck_base)から首の線(neck_base → nose)への角度。頭が下がるほど大きい。
    back_tilt: 背中の線の前向きが水平から下がっている角度(前のめりほど大きい)。同じコマの他の馬の中央値は呼ぶ側で引く。
    hind_reach: 背中の線の後ろ向き(neck_base → tail_base)から後ろ脚(thai → paw)への角度。左右のうち後ろへ伸びている方
    (角度の小さい方)。小さいほど脚が後ろへ伸びて踏み込んでいる。
    ground_tilt: 蹄の線の前上がりの角度。back_vs_ground: 坂(蹄の線)に対して背中の前が下がっている角度(前傾ほど大きい)。
    使う点の確信度が kp_min 未満なら None。"""
    def ok(n):
        return n in kp and kp[n][2] is not None and kp[n][2] >= kp_min

    out = {"neck_drop": None, "back_tilt": None, "hind_reach": None, "ground_tilt": None, "back_vs_ground": None}
    if not (ok("neck_base") and ok("tail_base")):
        return out
    flip = kp["nose"][0] > kp["tail_base"][0] if ok("nose") else kp["neck_base"][0] > kp["tail_base"][0]
    s = -1.0 if flip else 1.0

    def p(n):
        return np.array([s * kp[n][0], kp[n][1]], dtype=float)

    nb, tb = p("neck_base"), p("tail_base")
    fwd = nb - tb  # 頭が左なので x は負の向き
    # 水平の前向き (−1, 0) から fwd への角度。y が下向きなので、前が下がると正
    out["back_tilt"] = round(-_between(np.array([-1.0, 0.0]), fwd), 2)
    if ok("nose"):
        out["neck_drop"] = round(-_between(fwd, p("nose") - nb), 2)
    reach = []
    for side in ("left", "right"):
        th, pw = f"back_{side}_thai", f"back_{side}_paw"
        if ok(th) and ok(pw):
            reach.append(abs(_between(-fwd, p(pw) - p(th))))
    if reach:
        out["hind_reach"] = round(min(reach), 2)
    # 蹄の線(後ろ脚の蹄の中点 → 前脚の蹄の中点)。前が上がるほど正。坂の上のコマの判定と、坂に対する前傾に使う(やり直し 11/13)
    fr = [p(n) for n in ("front_left_paw", "front_right_paw") if ok(n)]
    hd = [p(n) for n in ("back_left_paw", "back_right_paw") if ok(n)]
    if fr and hd:
        g = np.mean(fr, axis=0) - np.mean(hd, axis=0)
        out["ground_tilt"] = round(_between(np.array([-1.0, 0.0]), g), 2)
        out["back_vs_ground"] = round(out["ground_tilt"] + out["back_tilt"], 2)  # 蹄の線より背中の前が下がっている角度
    return out


SLOPE_MIN_DEG = 5.0  # 蹄の線がこれ以上前上がりのコマを「坂の上」とする(設計 4 章 段 1b のやり直し)


def on_slope(m: dict) -> bool:
    return m.get("ground_tilt") is not None and m["ground_tilt"] >= SLOPE_MIN_DEG
