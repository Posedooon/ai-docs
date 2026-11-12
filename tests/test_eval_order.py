"""phase271 評価の順番の表(scripts/eval_order.py・scripts/site_eval_order.py)のテスト。設計 5 章の 6 本だけ。

表は本物の config/eval_order.json を読み、台帳・研究方針・出力のファイルは一時フォルダの物を使う(本物の台帳・出力は読まない)。
"""

import json
from datetime import date

import pytest

import eval_order as eo
import site_eval_order as seo

TABLE = eo.ROOT / eo.TABLE


def _root(tmp_path, ledger=""):
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "oos_ledger.md").write_text(ledger, encoding="utf-8")
    (tmp_path / "reports" / "research_policy.md").write_text("", encoding="utf-8")
    return tmp_path


def _touch(root, rid, text="{}"):
    """その行の済みの証拠のファイルを置く。"""
    for p in eo.load_table(TABLE)["by"][rid]["evidence"]:
        f = root / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


def _check(root, rid, day, run=False):
    return eo.check(rid, root=root, today=date.fromisoformat(day), table=TABLE, run=run)


def _ng(res):
    return [x["need"] for x in res["needs"] if not x["ok"]]


def test_needs_and_run_needs_a_new_start_line(tmp_path):
    """needs の解決か「印の出現数 > 基準の数」の比べを変えて、前提の出力が無い評価や説明文に 1 回あるだけの印で通るようになったら落ちる。"""
    mark = "phase104 Forward 段2 の開始の行"
    root = _root(tmp_path, ledger=f"| 登録の手順の説明。{mark} を書いてから run |\n")  # 基準の 1 回(説明文の中)
    assert _ng(_check(root, "v3", "2027-04-01")) == ["done:p95"]
    _touch(root, "p95")
    assert _check(root, "v3", "2027-04-01")["ok"]
    assert _ng(_check(root, "v3", "2027-04-01", run=True)) == [f"ledger:{mark}"]
    assert not (root / "reports" / "eval_order_logs").exists()
    with (root / "reports" / "oos_ledger.md").open("a", encoding="utf-8") as f:
        f.write(f"| 2027-04-01 | v3 Forward の {mark} |\n")
    res = _check(root, "v3", "2027-04-01", run=True)
    assert res["ok"] and (root / res["log"]).is_file()


def test_h006_first_verdict_word_branches(tmp_path):
    """H006 の 1 回目の語の読み分けを変えて、2 回目へ進むときに平場の合わせ方・重賞特化・偏りの印が先に開く、決着しても 2 回目が「行わない」にならない、または知らない語で終わり扱いになったら落ちる。"""
    root = _root(tmp_path)
    for rid in ("h003", "h009b", "v3", "p95"):
        _touch(root, rid)

    def first(v):
        _touch(root, "h006_1", json.dumps({"verdict": v}, ensure_ascii=False))

    first("判定できない(区間が 0 も開発期間の γ も含む)")
    assert _ng(_check(root, "p107", "2027-05-07")) == ["h006_closed"]
    assert _ng(_check(root, "p96", "2027-05-07")) == ["h006_closed"]
    assert _ng(_check(root, "p105_c", "2027-05-07")) == ["h006_closed", "tool:scripts/signal_join.py"]
    assert _check(root, "h006_2", "2027-06-28")["ok"]
    first("合格(確認できた)")
    assert _ng(_check(root, "p105_c", "2027-03-31")) == ["date", "tool:scripts/signal_join.py"]
    assert _ng(_check(root, "p105_c", "2027-04-01")) == ["tool:scripts/signal_join.py"]  # 残るのは道具だけ(一時フォルダに道具を置いていない)
    assert _check(root, "h006_2", "2027-06-28")["state"] == "行わない"  # 済み扱いの行が無くても(設計 D6)
    first("見たことのない語")
    assert _ng(_check(root, "p107", "2027-05-07")) == ["h006_closed"]


def test_waiver_needs_allowed_id_reason_and_date(tmp_path):
    """済み扱い・済みの行の形の確かめを変えて、許していない id や理由・日付の欠けた行で評価が「行わない」「済み」になったら落ちる。"""
    ledger = "\n".join([
        "| phase271 済み扱い: p233 理由=期限切れ ユーザーの決定=2027-12-31 |",
        "| phase271 済み扱い: h003 理由=登録どおり行わない ユーザーの決定=2027-05-01 |",
        "| phase271 済み扱い: h113 理由=期限切れ |",
        "| phase271 済み扱い: k1 ユーザーの決定=2027-03-01 |",
        "| phase271 済み: v3 2027-04-02 |",
    ]) + "\n"
    st = {r["id"]: r["state"] for r in eo.status(_root(tmp_path, ledger), date(2028, 1, 5), TABLE)["rows"]}
    assert st["p233"] == "行わない"
    assert [st[x] for x in ("h003", "h113", "k1", "v3")] == ["開けられる", "件数待ち", "まだ", "まだ"]


def test_earliest_day_and_count_rows(tmp_path):
    """「早くて」の比べを変えて当日が通らない・前日が通る、または件数で動く行が日付で止まる・道具だけで開けられるになったら落ちる。"""
    root = _root(tmp_path)
    assert _ng(_check(root, "stage_b", "2027-03-30")) == ["date"]
    assert _check(root, "stage_b", "2027-03-31")["ok"]
    assert _check(root, "p183", "2026-11-12")["ok"]  # 件数は道具では数えないので、日付では止めない
    row = next(r for r in eo.status(root, date(2026, 11, 12), TABLE)["rows"] if r["id"] == "p183")
    assert (row["state"], row["group"]) == ("件数待ち", "count")


def test_real_table_points_to_real_ids_without_cycles(tmp_path):
    """表の確かめを変えて、無い id を指す行や循環する行を通すようになったら落ちる。"""
    eo.load_table(TABLE)  # 本物の表は通る
    for rid, need in (("review1", "done:no_such_id"), ("stage_b", "done:review1")):  # 2 つ目は review1 → stage_b → review1
        raw = json.loads(TABLE.read_text(encoding="utf-8"))
        next(r for r in raw["rows"] if r["id"] == rid)["needs"].append(need)
        bad = tmp_path / f"{rid}.json"
        bad.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(eo.TableError):
            eo.load_table(bad)


def test_no_result_values_in_status_log_or_page(tmp_path, capsys):
    """道具が出力の中身(成績の値・判定の語の後ろ)を読んで出すように変えられたら、一覧・check の記録・ページのどこかに目印の数字が出て落ちる。"""
    secret = "987654321"
    root = _root(tmp_path)
    for rid in ("h003", "h009b", "p95", "v3", "stage_b"):
        _touch(root, rid, json.dumps({"roi": secret, "verdict": f"合格 {secret}"}, ensure_ascii=False))
    day = date(2027, 5, 7)
    for verdict in (f"合格(回収率 {secret})", f"知らない語 {secret}"):
        _touch(root, "h006_1", json.dumps({"verdict": verdict, "gamma": secret}, ensure_ascii=False))
        eo.main(["status"], root=root, today=day, table=TABLE)
        eo.main(["check", "p96", "--run"], root=root, today=day, table=TABLE)
        eo.main(["check", "p107"], root=root, today=day, table=TABLE)
        pages = {}
        seo.write(tmp_path / "site", lambda t, b, active="": f"<title>{t}</title>{b}", lambda o, n, h: pages.__setitem__(n, h),
                  root=root, today=day, table=TABLE)
        logs = "".join(p.read_text(encoding="utf-8") for p in (root / "reports").glob("eval_order_logs/*.json"))
        assert secret not in capsys.readouterr().out + logs + pages[seo.NAME]
    assert list((root / "reports").glob("eval_order_logs/p96_*.json"))  # 合格のときは p96 の証拠が書かれた
