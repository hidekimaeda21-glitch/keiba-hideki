import os
import re
import json
import time
import datetime
from bs4 import BeautifulSoup
import requests

JST = datetime.timezone(datetime.timedelta(hours=9))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

WIN5_DATA_PATH = "data/win5_data.json"
WIN5_LEARNING_PATH = "data/win5_learning.json"
BUDGET_TIERS = [800, 1600, 3600, 7200, 14400]


def fetch_html(url, default_enc="euc-jp", retries=3):
    for i in range(retries):
        try:
            res = requests.get(url, headers=HEADERS, timeout=15)
            if res.status_code >= 400:
                return ""
            raw = res.content
            if b"utf-8" in raw[:1200].lower() or b"utf8" in raw[:1200].lower():
                return raw.decode("utf-8", errors="replace")
            for enc in (default_enc, "cp932", "euc_jp", "utf-8"):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    continue
            return raw.decode(default_enc, errors="replace")
        except Exception as e:
            print(f"  [retry {i+1}/{retries}] {url}: {e}")
            time.sleep(1.0)
    return ""


def _infer_actual_pace(lap_times):
    """ラップタイム配列（秒）から実際のペース（ハイ/スロー/ミドル）を判定"""
    if not lap_times or len(lap_times) < 4:
        return "不明"
    half = len(lap_times) // 2
    first_half = sum(lap_times[:half])
    second_half = sum(lap_times[half:])
    diff = first_half - second_half
    if diff >= 1.2:
        return "ハイペース"
    if diff <= -1.2:
        return "スローペース"
    return "ミドルペース"


def fetch_win5_leg_result(race_id):
    """確定結果ページから1着馬番・1着馬名・実際のペースを取得"""
    url = f"https://race.netkeiba.com/race/result.html?race_id={race_id}"
    html = fetch_html(url, default_enc="euc_jp")
    if not html or "RaceTable01" not in html:
        return None

    soup = BeautifulSoup(html, "html.parser")
    winner_num = None
    winner_name = ""

    for tr in soup.select("table.RaceTable01 tbody tr, table.RaceTable01 tr.HorseList"):
        tds = tr.select("td")
        if len(tds) < 4:
            continue
        rk_txt = tds[0].get_text(strip=True)
        uma_txt = tds[2].get_text(strip=True)
        if rk_txt == "1" and uma_txt.isdigit():
            winner_num = int(uma_txt)
            name_el = tr.select_one(".HorseName a, .Horse_Name a, .HorseName")
            winner_name = re.sub(r"\s+", "", name_el.get_text(strip=True)) if name_el else ""
            break

    if winner_num is None:
        return None

    lap_times = []
    for el in soup.select("table.Race_HaronTime tr td, .RapPace_Table td"):
        for m in re.finditer(r"\b(\d{2}\.\d)\b", el.get_text(" ", strip=True)):
            val = float(m.group(1))
            if 9.5 <= val <= 16.5:
                lap_times.append(val)

    actual_pace = _infer_actual_pace(lap_times)
    return {
        "raceId": race_id,
        "winnerNum": winner_num,
        "winnerName": winner_name,
        "actualPace": actual_pace,
    }


def fetch_official_win5_payout(date_code):
    """netkeibaのWIN5ページから確定払戻金（100円あたり）を取得（未確定時は0）"""
    for url in (
        f"https://race.netkeiba.com/top/win5.html?kaisai_date={date_code}",
        "https://race.netkeiba.com/top/win5.html",
    ):
        html = fetch_html(url, default_enc="euc_jp")
        if not html:
            continue
        m = re.search(r"WIN5[^\d]{0,40}([\d,]+)\s*円", html)
        if m:
            try:
                val = int(m.group(1).replace(",", ""))
                if val >= 100:
                    return val
            except Exception:
                pass
    return 0


def _odds_tier(odds):
    o = float(odds or 0.0)
    if o <= 3.0:
        return "fav_1_3"
    if o <= 7.0:
        return "mid_3_7"
    if o <= 15.0:
        return "hole_7_15"
    return "long_15_plus"


def load_learning_db(path=WIN5_LEARNING_PATH):
    default_db = {
        "updatedAt": "",
        "evaluatedDays": [],
        "styleWinCounts": {"逃げ": 0, "先行": 0, "差し": 0, "追込": 0, "不明": 0},
        "styleTotalRuns": {"逃げ": 0, "先行": 0, "差し": 0, "追込": 0, "不明": 0},
        "styleWinBias": {"逃げ": 0.0, "先行": 0.0, "差し": 0.0, "追込": 0.0},
        "oddsTierWins": {"fav_1_3": 0, "mid_3_7": 0, "hole_7_15": 0, "long_15_plus": 0},
        "oddsTierBias": {"fav_1_3": 0.0, "mid_3_7": 0.0, "hole_7_15": 0.0, "long_15_plus": 0.0},
        "paceHistory": [],
        "records": [],
    }
    if not os.path.exists(path):
        return default_db
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            for k, v in default_db.items():
                if k not in loaded:
                    loaded[k] = v
            return loaded
    except Exception:
        pass
    return default_db


def recalculate_biases(db):
    """蓄積されたWIN5の1着結果から、次回予想用の脚質・オッズ帯バイアスを算出"""
    sw_cnt = db.get("styleWinCounts", {})
    st_tot = db.get("styleTotalRuns", {})
    total_wins = sum(int(sw_cnt.get(s, 0)) for s in ("逃げ", "先行", "差し", "追込"))
    total_runs = sum(int(st_tot.get(s, 0)) for s in ("逃げ", "先行", "差し", "追込"))

    style_bias = {}
    if total_wins >= 5 and total_runs > 0:
        avg_rate = total_wins / total_runs
        for st in ("逃げ", "先行", "差し", "追込"):
            runs_s = int(st_tot.get(st, 0))
            wins_s = int(sw_cnt.get(st, 0))
            if runs_s >= 5:
                rate_s = wins_s / runs_s
                diff_ratio = (rate_s - avg_rate) / max(0.03, avg_rate)
                style_bias[st] = round(max(-1.5, min(1.5, diff_ratio * 1.2)), 3)
            else:
                style_bias[st] = 0.0
    else:
        style_bias = {"逃げ": 0.0, "先行": 0.0, "差し": 0.0, "追込": 0.0}

    ot_wins = db.get("oddsTierWins", {})
    total_ot_wins = sum(int(ot_wins.get(t, 0)) for t in ("fav_1_3", "mid_3_7", "hole_7_15", "long_15_plus"))
    odds_bias = {}
    if total_ot_wins >= 5:
        expected_each = total_ot_wins / 4.0
        for tier in ("fav_1_3", "mid_3_7", "hole_7_15", "long_15_plus"):
            w_t = int(ot_wins.get(tier, 0))
            ratio = (w_t - expected_each) / max(1.0, expected_each)
            odds_bias[tier] = round(max(-1.2, min(1.5, ratio * 1.0)), 3)
    else:
        odds_bias = {"fav_1_3": 0.0, "mid_3_7": 0.0, "hole_7_15": 0.0, "long_15_plus": 0.0}

    db["styleWinBias"] = style_bias
    db["oddsTierBias"] = odds_bias


def build_win5_history_summary(db):
    """data/win5_data.json の history 欄へ書き戻す集計サマリーを生成"""
    records = db.get("records") or []
    total_weeks = len(records)
    hit_weeks = 0
    total_investment = 0
    total_return = 0

    for rec in records:
        rec_key = str(rec.get("recommendedBudget") or 3600)
        b_res = (rec.get("budgetResults") or {}).get(rec_key) or {}
        cost = int(b_res.get("cost") or 0)
        payout = int(b_res.get("payout") or 0)
        is_hit = bool(b_res.get("hit", False))
        total_investment += cost
        total_return += payout
        if is_hit:
            hit_weeks += 1

    roi = round((total_return / total_investment) * 100.0, 1) if total_investment > 0 else None
    return {
        "totalWeeks": total_weeks,
        "hitWeeks": hit_weeks,
        "totalInvestment": total_investment,
        "totalReturn": total_return,
        "roi": roi,
        "records": records,
    }


def main():
    print("🧠 WIN5 結果学習＆履歴自動記録（scripts/update_win5_stats.py）を開始します...")
    if not os.path.exists(WIN5_DATA_PATH):
        print(f"⚠️ {WIN5_DATA_PATH} が見つかりません。終了します。")
        return

    with open(WIN5_DATA_PATH, "r", encoding="utf-8") as f:
        w5_data = json.load(f)

    schedule_days = w5_data.get("scheduleDays") or []
    if not schedule_days and len(w5_data.get("legs") or []) == 5:
        schedule_days = [w5_data]

    db = load_learning_db()
    evaluated_set = set(str(x) for x in db.get("evaluatedDays", []))
    added_days = 0

    for day in schedule_days:
        d_code = str(day.get("dateCode", "")).strip()
        legs = day.get("legs") or []
        if not d_code or len(legs) != 5 or d_code in evaluated_set:
            continue

        leg_results = []
        all_finished = True
        for leg in legs:
            rid = str(leg.get("raceId", ""))
            res = fetch_win5_leg_result(rid)
            if not res:
                all_finished = False
                break
            cands = leg.get("candidates") or []
            w_num = res["winnerNum"]
            matched_c = next((c for c in cands if int(c.get("num", -1)) == w_num), None)
            w_style = matched_c.get("style", "不明") if matched_c else "不明"
            w_odds = float(matched_c.get("odds", 0.0) or 0.0) if matched_c else 0.0
            picked_nums = [int(c.get("num")) for c in cands[:2]]
            is_top2_hit = (w_num in picked_nums)

            leg_results.append({
                "leg": leg.get("leg"),
                "raceId": rid,
                "venue": leg.get("venue", ""),
                "rNum": leg.get("rNum", 0),
                "raceName": leg.get("raceName", ""),
                "winnerNum": w_num,
                "winnerName": res["winnerName"] or (matched_c.get("name", "") if matched_c else ""),
                "winnerStyle": w_style,
                "winnerOdds": w_odds,
                "actualPace": res["actualPace"],
                "hitInTop2": is_top2_hit,
            })

            for c in cands:
                st = str(c.get("style", "不明"))
                if st in db["styleTotalRuns"]:
                    db["styleTotalRuns"][st] += 1
            if w_style in db["styleWinCounts"]:
                db["styleWinCounts"][w_style] += 1
            tier = _odds_tier(w_odds)
            if tier in db["oddsTierWins"]:
                db["oddsTierWins"][tier] += 1

            time.sleep(0.2)

        if not all_finished or len(leg_results) != 5:
            print(f"  -> {d_code}: まだ全5レースが確定していないためスキップします。")
            continue

        official_payout_100 = fetch_official_win5_payout(d_code)
        budgets_map = day.get("budgets") or {}
        rec_budget = int(day.get("recommendedBudget") or 3600)
        budget_results = {}
        hit_budgets = []

        for b_key in [str(x) for x in BUDGET_TIERS]:
            b_obj = budgets_map.get(b_key) or {}
            picks_per_leg = b_obj.get("picksPerLeg") or []
            cost = int(b_obj.get("cost") or int(b_key))
            is_hit = False
            if len(picks_per_leg) == 5:
                is_hit = all(
                    int(leg_results[i]["winnerNum"]) in [int(x) for x in picks_per_leg[i]]
                    for i in range(5)
                )
            if is_hit:
                hit_budgets.append(int(b_key))
            payout = official_payout_100 if (is_hit and official_payout_100 > 0) else 0
            budget_results[b_key] = {
                "cost": cost,
                "hit": is_hit,
                "payout": payout,
            }

        rec_entry = {
            "dateCode": d_code,
            "targetDate": day.get("targetDate", d_code),
            "recommendedBudget": rec_budget,
            "officialPayout100": official_payout_100,
            "winnerNums": [x["winnerNum"] for x in leg_results],
            "hitBudgets": hit_budgets,
            "legs": leg_results,
            "budgetResults": budget_results,
        }
        db["records"].insert(0, rec_entry)
        db["records"] = db["records"][:60]
        evaluated_set.add(d_code)
        added_days += 1
        print(f"  ✅ 記録・学習完了: {rec_entry['targetDate']}（1着馬番: {rec_entry['winnerNums']} / 的中予算帯: {hit_budgets} / 払戻: {official_payout_100:,}円）")

    db["evaluatedDays"] = sorted(list(evaluated_set))
    db["updatedAt"] = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    recalculate_biases(db)

    # 1) 学習DB（data/win5_learning.json）を保存
    os.makedirs(os.path.dirname(WIN5_LEARNING_PATH) or ".", exist_ok=True)
    with open(WIN5_LEARNING_PATH, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)

    # 2) data/win5_data.json の history 欄にも最新履歴を書き戻して保存
    w5_data["history"] = build_win5_history_summary(db)
    with open(WIN5_DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(w5_data, f, ensure_ascii=False, indent=2)

    print(f"🏁 完了: 新規 {added_days}日分を反映 / 累計 {w5_data['history']['totalWeeks']}週分を {WIN5_DATA_PATH} と {WIN5_LEARNING_PATH} に保存しました。")


if __name__ == "__main__":
    main()
