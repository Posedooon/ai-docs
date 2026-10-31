"""展開予想の段 4「誰に向く流れか」(phase176、表示だけ)。設計 reports/phase176_flow_favor_design.md。

- 表 E[面][ペース][位置]: 4 角の前・中・後の見込み(phase170)の重みでの、3着内の実際 − 市場の見込み(中央 2021〜2024 の実際)。
- 向き v_i = Σ_k P̂_k · Σ_g P_i(g) · E[面][k][g]。P̂ はペースの見込み(phase173)、P_i は 4 角の前・中・後の見込み。
- 値は割合(0.01 = 1pt)。確率・判定・買い目には使わない。
"""
from __future__ import annotations

import json
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[2] / "config" / "flow_favor.json"
PACES = ("速め", "平均", "遅め")
POSITIONS = ("前", "中", "後")
SURFACE_LABEL = {"芝": "芝", "ダ": "ダート"}


def load_config(path: Path = CONFIG) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def surface_key(surface: str | None) -> str | None:
    s = surface or ""
    return "芝" if s.startswith("芝") else ("ダ" if s.startswith("ダ") else None)


def surface_table(cfg: dict | None, surface: str | None) -> dict | None:
    """その面の {ペース: {位置: 差}}。設定・面が無ければ None。"""
    part = (cfg or {}).get("jra") or {}
    key = surface_key(surface)
    return (part.get("table") or {}).get(key) if key else None


def favor(p4: dict[int, tuple], pace_p: tuple, table: dict) -> dict[int, float]:
    """{馬番: 向き v}。p4 = {馬番: (前, 中, 後) の確率}、pace_p = (速め, 平均, 遅め) の確率。"""
    return {num: sum(pk * sum(gp * table[k][pos] for gp, pos in zip(g, POSITIONS)) for pk, k in zip(pace_p, PACES))
            for num, g in p4.items()}


def favored(v: dict[int, float], min_v: float | None, k: int = 2) -> list[tuple[int, float]]:
    """v が min_v 以上の上位 k 頭(同じ値は馬番の小さい方)。min_v が None なら閾値なしでいつも上位 k 頭(11/01 ユーザーの決定)。"""
    return sorted(((n, x) for n, x in v.items() if min_v is None or x >= min_v), key=lambda t: (-t[1], t[0]))[:k]


def pt(x: float, digits: int = 1) -> str:
    """0.019 → 「+1.9pt」、−0.012 → 「−1.2pt」。向く馬の値はごく小さいので digits = 2(0.0008 → 「+0.08pt」)。"""
    return f"{'+' if x >= 0 else '−'}{abs(x) * 100:.{digits}f}pt"


def case_text(table: dict) -> str:
    """「速めなら 前 −1.2pt・後ろ +1.9pt / 遅めなら 前 +1.5pt・後ろ −0.8pt」。"""
    return " / ".join(f"{k}なら 前 {pt(table[k]['前'])}・後ろ {pt(table[k]['後'])}" for k in ("速め", "遅め"))


def note(cfg: dict | None = None) -> str:
    part = ((cfg if cfg is not None else load_config()) or {}).get("jra") or {}
    fit = part.get("fit") or ["?", "?"]
    return (f"流れの向き(phase176、表示だけ): {fit[0][:4]}〜{fit[1][:4]} の中央で、実際のペース(前半 600m)ごとに、4 角の前・中・後の"
            "見込みの馬が市場の見込み(確定の単勝から)より 3着内にどれだけ多く来たか。向く馬は、今回のペースの見込みとその馬の"
            "前・中・後の見込みで重みを付けた値の上位。確率・判定・買い目には入っていない。")
