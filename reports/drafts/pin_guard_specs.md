下書き(2026-11-20、無人の作業)。決めていない。

# 固定の見張りの H003・H009b の分が作業ツリーの SPECS を読む件(N-B8-1)の直し方の案

行番号はすべて HEAD 008fbfd8 の物(作業ツリーは HEAD と同じ。`scripts/pin_guard.py` の最後の変更は 2c23f2b9、`scripts/forward_guard.py` は b708fcf4)。
読んだ元: `scripts/pin_guard.py:10,49-87,156-171,229-232,277-300`、`scripts/forward_guard.py:35-71,137-166`、`tests/test_pin_guard.py:16-54,194-199`、`reports/fix_overview_2026-11-18_logs/issues_appendix.md:2207-2218`、`reports/issue_ledger.md:141`、`reports/phase317_guard_gaps_design.md:7`、固定の一覧(pinned_paths.txt。pin_guard.py・forward_guard.py・tests/test_pin_guard.py はどの固定にも入っていない)。
reviewer は呼んでいない。

## 1. 何が起きるか

`_forward_guard`(:156-171)は渡された View を使わず、`import forward_guard` で作業ツリーの SPECS を読む(一度 import すると同じ物が返る)。staged(:291)では HEAD 側もステージ側も同じ作業ツリーの SPECS になる。素通りする形は 3 つ。

1. 付録の形: 固定のファイル(h003_forward.py など)をステージで変え、SPECS は作業ツリーだけで書き換える → 通る。
2. コミットの中の SPECS を間違った値にする(作業ツリーも同じ)→ HEAD 側も間違った値で読むので「前から合っていない」の知らせだけ(:297-299)で、終了コードは 0。付録に無い形。
3. ステージの SPECS は間違い、作業ツリーは正しい → ステージ側を作業ツリーで読むので黙って通る。

確かめ(読むだけ、git の書き込みなし): forward_guard.py の中身が違う View を 2 つ作って `_forward_guard("h003")` に渡すと、今は同じ答えが返る。3 の形を staged の判定の順に手で追うと「通る」。2 の形はコードの順に読んだだけ(走らせていない)。check(:258-268)は作業ツリーどうしなので今のままで正しい。スクリプトは末尾。

## 2. 直し方の案

- **案 A View のバイト列を新しい名前空間で実行して SPECS を読む**。`v.load("scripts/forward_guard.py")` を `exec`(`__name__` は main にしない)。どんな書き方でも読めるが、その版のコードを実行する(今の forward_guard.py の上の段は定数と関数の定義と標準のライブラリの import だけ)。
- **案 B ★ 実行せずに AST で読む**。代入 `MLC`・`MLC_REG_SHA`・`MLC_NOW_SHA`・`_COMMON`・`PERIOD_SHA`・`SPECS` の右辺を、文字・名前・辞書・集合・`dict(x)`・`x | y` だけ読める小さな評価器で読む。知らない形が出たら止める(固定なしで黙って通さない)。
- 案 C SPECS を JSON に出す: forward_guard.py の守りの形(phase134 G2)が替わるので並べるだけ。

どちらの案も、ファイルが無い View では空を返す(他の元の `v.json(...) or {}` と同じ)。読めないときは例外を check・staged で受けて「固定の元が読めない」の行にする(毎時の警告 `check_lines` を落とさない)。`:10` の説明の 1 文(「SPECS だけは作業ツリーから読む」)も直す。

試作(案 B の芯。作業ツリーでは今の読み方と同じ答え、中身の違う View では違う答えになるのを確かめた):

```python
def _fg_env(v: View) -> dict | None:
    b = v.load("scripts/forward_guard.py")
    if b is None:
        return None
    env: dict = {}
    def ev(n):
        if isinstance(n, ast.Constant): return n.value
        if isinstance(n, ast.Name): return env[n.id]
        if isinstance(n, ast.Dict): return {ev(k): ev(x) for k, x in zip(n.keys, n.values)}
        if isinstance(n, ast.Set): return {ev(x) for x in n.elts}
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "dict" and len(n.args) == 1 and not n.keywords:
            return dict(ev(n.args[0]))
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr): return ev(n.left) | ev(n.right)
        raise PinReadError(f"forward_guard.py の {type(n).__name__} は読めない")
    for st in ast.parse(b.decode("utf-8")).body:
        if isinstance(st, ast.Assign) and len(st.targets) == 1 and getattr(st.targets[0], "id", None) in FG_NAMES:
            env[st.targets[0].id] = ev(st.value)
    return env
```

`_forward_guard(name)` の `read(v)` は `env = _fg_env(v)` から今と同じく `code`(lf)・`files`(raw)・MLC の 2 つ目の値を組む。

## 3. 変えるファイル

- `scripts/pin_guard.py`(`_forward_guard`・読めないときの受け・:10 の説明)、`tests/test_pin_guard.py`(2〜3 本)。forward_guard.py と固定の対象は変えない。
- どちらも固定の一覧に無い。レビューの要否は決めてほしい(`fix_overview_2026-11-18.md:172` は固定の見張りに足すならレビューとしている)。

## 4. テストの案(先に本数: 2 本、案 B なら 3 本)

仮のリポジトリ(今の `repo` の雛形)に、`scripts/a.py` を lf で固定する小さな forward_guard.py を入れ、SOURCES を `Source("H003", …, r"scripts/forward_guard\.py", pg._forward_guard("h003"))` にする。

1. 「`_forward_guard` が渡された View を使わない形に戻ったら落ちる」: ステージの SPECS の値を壊す(作業ツリーも同じ)→ `staged` が 1。今のコードでは 0(知らせだけ)になるので、直す前に落ちることを確かめる。
2. 「ステージ側だけ作業ツリーの SPECS を読むようになったら落ちる」: `scripts/a.py` をステージで変え、作業ツリーの SPECS だけ新しい値にする → `staged` が 1。1 では捕まらない片側だけの直しを捕まえる。
3. (案 B のとき)「SPECS が読めない形のとき、固定なしで黙って通るようになったら落ちる」: SPECS に関数呼び出しを書いた forward_guard.py をステージ → `staged` が 1 で「読めない」が出る。

今の `test_same_as_forward_guard`(:194-199、作業ツリーで forward_guard.check と同じ答え)は残す。

## 5. 決めてほしいこと

1. 案 A か案 B か。
2. 読めないときに止める形でよいか。
3. レビューを通すか。入れる時期(H003・H009b の判定 2027-04-16 の後より前。phase317 の範囲の外、`phase317_guard_gaps_design.md:7`)。

## 確かめのスクリプト

`C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\pg_specs_check.py`(`uv run python` で実行。リポジトリのファイルは変えない)。結果: 今の読み方は中身の違う 2 つの View で同じ答え(True)、案 A・B は h003・h009b とも作業ツリーで今と同じ答え(True)で、中身の違う View では答えが替わる(True)。3 の形は今の読み方で「通る」、案 B で「止まる」。
