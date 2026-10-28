"""L6 の反証の確かめ(DB を読まない。算術とソースの文字数だけ)。"""
import ast
import math
from pathlib import Path

# 1. site_soon.NOTE の文字数(import しない)
src = Path("C:/Users/kudou/競馬AI/scripts/site_soon.py").read_text(encoding="utf-8")
for node in ast.parse(src).body:
    if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "NOTE" for t in node.targets):
        note = ast.literal_eval(node.value)
        half = sum(1 for ch in note if ord(ch) < 0x2000)
        print(f"V1 NOTE {len(note)} 字(うち半角 {half})")

# 2. 上がり好走の頭数がポアソンなら「該当なし」の割合(推測)
for lab, lam in (("中央", 1.74), ("地方", 1.97)):
    print(f"V2 {lab} 平均 {lam} 頭/R → P(0) ≈ {math.exp(-lam)*100:.1f}%(ポアソンと置いた推測)")

# 3. P4 の δ: phase116 E2 中央の 1 番人気 実際−見込み の R ごとの値の加重平均(全体の 1 番人気の基準)
r = {0: (4483, -1.8), 1: (6379, -2.9), 2: (1137, -5.5), 3: (114, -17.5)}
n = sum(v[0] for v in r.values())
avg = sum(v[0] * v[1] for v in r.values()) / n
print(f"V3 中央 1 番人気の 実際−見込み の加重平均 {avg:.2f}pt(n={n})。R≥2 の −6.6 との差 {(-6.6 - avg):.2f}pt")
# C1 の式に δ' を入れ直す(見込みが同じと置いた推測)
c1 = {"fav_place": (0.842, 1.316, 0.0), "p2_place": (0.840, 0.697, 1.094), "p234": (0.805, 0.636, 1.106), "wide23": (0.820, 0.541, 1.314)}
p_in = 0.639
d = (6.6 + avg) / 100
for k, (a, i, o) in c1.items():
    v = a * (p_in - d) / p_in if k == "fav_place" else a + d * (o - i)
    print(f"V3 δ'={d*100:.1f}pt {k}: {a*100:.1f} → {v*100:.1f}")

# 4. P2: phase143_history:17 中央 1〜3 番人気の R≥2 4,034 → 8,156(R9 を足した後)、phase121 対照 32,305、R9 True 7,354
races = (4034 + 32305) / 3
new = 8156 - 4034
print(f"V4 中央の対象のレース ≈ {races:.0f}R(1〜3 番人気 {4034+32305} 頭 ÷ 3)。R9 で新たに R≥2 になった馬 {new} 頭 = レースの {new/races*100:.1f}%。"
      f" R9 True {7354} = {7354/races*100:.1f}%。R9 True のうち新たに R≥2 {new/7354*100:.1f}%。R9 後の R≥2 のうち R9 由来の新規 {new/8156*100:.1f}%")
