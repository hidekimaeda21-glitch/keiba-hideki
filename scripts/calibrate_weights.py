import os
import re
import json
import time
import math
import datetime
from bs4 import BeautifulSoup
import requests

JST = datetime.timezone(datetime.timedelta(hours=9))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

PREDICTIONS_ARCHIVE_PATH = "data/predictions_archive.json"
MODEL_WEIGHTS_PATH = "data/model_weights.json"
CALIBRATION_REPORT_PATH = "data/calibration_report.json"

DEFAULT_WEIGHTS = {
    "w_abs_index": 1.00,    # 全クラス共通・絶対能力指数の重み
    "w_stretch": 1.00,      # 4角以降の勢い（伸び・粘り）の重み
    "w_pace": 1.00,         # ペース＆脚質適性の重み
    "w_sim": 1.00,          # 展開試走1,000回の重み
    "w_closer_bias": 1.00,  # コース直線・差し有利バイアスの重み
    "w_front_hold": 1.00,   # 逃げ・先行の前残り補正の重み
    "w_inner_frame": 1.00,  # 内枠有利補正の重み
}

# 過学習（1日の大波乱への過剰反応）を防ぐ安全レンジ
MIN_WEIGHT = 0.65
MAX_WEIGHT = 1.40
WEIGHT_BOUNDS = {
    "w_abs_index": (0.85, 1.25),  # メイン軸の絶対能力指数は崩れすぎないよう保護
}
LEARNING_RATE = 0.025
L2_REG = 0.03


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
            print(f"Fetch retry ({i+1}/{retries}) for {url}: {e}")
            time.sleep(1.0)
    return ""


def load_model_weights(path=MODEL_WEIGHTS_PATH):
    base = {
        "weights": dict(DEFAULT_WEIGHTS),
        "venueBias": {},
        "calibratedRaceIds": [],
        "history": [],
        "updatedAt": "",
    }
    if not os.path.exists(path):
        return base
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            w = dict(DEFAULT_WEIGHTS)
            if isinstance(loaded.get("weights"), dict):
                for k in DEFAULT_WEIGHTS:
                    if k in loaded["weights"]:
                        w[k] = float(loaded["weights"][k])
            base["weights"] = w
            base["venueBias"] = loaded.get("venueBias", {}) if isinstance(loaded.get("venueBias"), dict) else {}
            base["calibratedRaceIds"] = list(loaded.get("calibratedRaceIds", []))
            base["history"] = list(loaded.get("history", []))
            base["updatedAt"] = str(loaded.get("updatedAt", ""))
    except Exception as e:
        print(f"load_model_weights warning: {e}")
    return base


def fetch_race_result_details(race_id):
    """
    netkeiba result.html から以下を取得する:
    - finishMap: {馬番: 着順}
    - actualPace: 'H' | 'M' | 'S' | ''
    - actualBaba: '良' | '稍' | '重' | '不' | ''
    - top3Pass4: 上位3頭の4コーナー通過位置リスト
    """
    url = f"https://race.netkeiba.com/race/result.html?race_id={race_id}"
    html = fetch_html(url, default_enc="euc_jp")
    if not html:
        return {}
    soup = BeautifulSoup(html, "html.parser")

    finish_map = {}
    for tr in soup.select("table.RaceTable01 tr.HorseList, table#All_Result_Table tr"):
        rk_el = tr.select_one("td.Result_Num .Rank, td.Result_Num, td:first-child")
        uma_el = tr.select_one("td.Num.Txt_C, td[class*='Umaban'], td.Umaban")
        if not rk_el or not uma_el:
            tds = tr.select("td")
            if len(tds) >= 3:
                rk_txt = tds[0].get_text(strip=True)
                uma_txt = tds[2].get_text(strip=True)
            else:
                continue
        else:
            rk_txt = rk_el.get_text(strip=True)
            uma_txt = uma_el.get_text(strip=True)

        if rk_txt.isdigit() and uma_txt.isdigit():
            rk = int(rk_txt)
            uma = int(uma_txt)
            if 1 <= rk <= 18 and 1 <= uma <= 18:
                finish_map[uma] = rk

    if len(finish_map) < 5:
        return {}

    full_txt = soup.get_text(" ", strip=True)
    m_pace = re.search(r"ペース\s*([HMS])", full_txt)
    actual_pace = m_pace.group(1) if m_pace else ""

    m_baba = re.search(r"馬場[:：]?\s*(良|稍|重|不)", full_txt)
    actual_baba = m_baba.group(1) if m_baba else ""

    # 4コーナー通過順から上位3頭の位置を推定
    pass4_order = []
    m_c4 = re.search(r"4コーナー\s*([0-9,()\-=*]+)", full_txt)
    if m_c4:
        nums_in_c4 = [int(x) for x in re.findall(r"\d{1,2}", m_c4.group(1))]
        pass4_order = [n for n in nums_in_c4 if 1 <= n <= 18]

    top3_nums = [num for num, rk in sorted(finish_map.items(), key=lambda x: x[1])[:3]]
    top3_pass4 = []
    for num in top3_nums:
        if num in pass4_order:
            top3_pass4.append(pass4_order.index(num) + 1)

    return {
        "finishMap": finish_map,
        "actualPace": actual_pace,
        "actualBaba": actual_baba,
        "top3Pass4": top3_pass4,
    }


def _horse_feature_vector(h, race_avg_idx):
    """アーカイブ保存された馬データから思考回路パラメータ用の特徴量を取り出す"""
    abs_idx = float(h.get("absIndex", h.get("indexScore", race_avg_idx))) - race_avg_idx
    stretch = float(h.get("stretchScore", 5.0)) - 5.0
    pace_adj = float(h.get("paceAdj", 0.0))
    sim_place = (float(h.get("simPlaceRate", 20.0)) - 20.0) / 10.0
    style = str(h.get("style", "先行"))
    waku = int(h.get("waku", 4) or 4)
    closer_flag = 1.0 if style in ("差し", "追込") else (-1.0 if style == "逃げ" else -0.4)
    front_flag = 1.0 if style in ("逃げ", "先行") else -0.5
    inner_flag = 1.0 if waku <= 3 else (-0.6 if waku >= 7 else 0.0)
    return {
        "w_abs_index": abs_idx,
        "w_stretch": stretch * 0.6,
        "w_pace": pace_adj * 0.6,
        "w_sim": sim_place * 0.8,
        "w_closer_bias": closer_flag * 0.8,
        "w_front_hold": front_flag * 0.8,
        "w_inner_frame": inner_flag * 0.6,
    }


def _score_horse(fv, weights, venue_front_bias=0.0):
    sc = 0.0
    for k, val in fv.items():
        sc += float(weights.get(k, 1.0)) * val
    sc += venue_front_bias * fv["w_front_hold"]
    return sc


def diagnose_race_gap(race, res_detail):
    """
    『最初の予想』と『実際の結果』の違いがなぜ起きたのかを要因分析し、整合性コメントを返す。
    """
    finish_map = res_detail.get("finishMap", {})
    actual_pace = res_detail.get("actualPace", "")
    actual_baba = res_detail.get("actualBaba", "")
    top3_pass4 = res_detail.get("top3Pass4", [])

    horses = race.get("horses", [])
    h_by_num = {h.get("num"): h for h in horses}

    honmei = next((h for h in horses if h.get("markJemi") == "◎" or h.get("mark") == "◎"), None)
    pred_top3 = [h.get("num") for h in horses if (h.get("markJemi") or h.get("mark")) in ("◎", "○", "▲")]
    actual_top3 = [num for num, rk in sorted(finish_map.items(), key=lambda x: x[1])[:3]]

    honmei_rk = finish_map.get(honmei["num"], 99) if honmei else 99
    hit_cnt = len(set(pred_top3) & set(actual_top3))

    reasons = []
    # 1. ペース想定と実ペースのズレ
    pred_pace_lbl = str(race.get("paceLabel", ""))
    if actual_pace == "H" and "ハイ" not in pred_pace_lbl:
        reasons.append(f"ペース想定ズレ（予想:{pred_pace_lbl or '平均'} → 実際:ハイペースで前崩れ・差し有利）")
    elif actual_pace == "S" and "スロー" not in pred_pace_lbl:
        reasons.append(f"ペース想定ズレ（予想:{pred_pace_lbl or '平均'} → 実際:スローペースで逃げ・先行残り）")

    # 2. 4角位置による決着傾向（前残り vs 差し決着）
    if top3_pass4:
        avg_p4 = sum(top3_pass4) / len(top3_pass4)
        if avg_p4 <= 3.5:
            reasons.append(f"前残り決着（1〜3着の4角平均{avg_p4:.1f}番手で先行馬が粘り込み）")
        elif avg_p4 >= 8.0:
            reasons.append(f"差し・追込決着（1〜3着の4角平均{avg_p4:.1f}番手で後方勢が台頭）")

    # 3. 馬場状態のズレ・道悪影響
    pred_baba = str(race.get("baba", "良"))
    if actual_baba and actual_baba != pred_baba:
        reasons.append(f"馬場変化（予想時:{pred_baba} → 確定:{actual_baba}）")
    elif actual_baba in ("重", "不"):
        reasons.append(f"道悪馬場({actual_baba})による適性差")

    # 4. 枠順傾向
    top3_wakus = [int(h_by_num[n].get("waku", 4)) for n in actual_top3 if n in h_by_num]
    if top3_wakus:
        avg_waku = sum(top3_wakus) / len(top3_wakus)
        if avg_waku <= 3.0:
            reasons.append("内枠有利の馬場バイアス（1〜3着が内枠集中）")
        elif avg_waku >= 6.5:
            reasons.append("外枠有利の馬場バイアス（1〜3着が外枠集中）")

    if not reasons:
        if honmei_rk <= 3 and hit_cnt >= 2:
            reasons.append("絶対能力指数・展開読みともに結果と整合")
        else:
            reasons.append("上位僅差の展開アヤ・個別馬の当日デキ差")

    return {
        "raceId": race.get("raceId"),
        "race": f"{race.get('venue', '')}{race.get('rNum', '')}R {race.get('shortRaceName', '')}",
        "predTop3": pred_top3,
        "actualTop3": actual_top3,
        "honmei": f"{honmei['num']}番{honmei['name']}({honmei_rk}着)" if honmei else "-",
        "hitInTop3": hit_cnt,
        "actualPace": actual_pace or "-",
        "actualBaba": actual_baba or pred_baba,
        "gapReasons": reasons,
    }


def _eval_top3_alignment(races_with_details, weights, venue_bias):
    total_races = 0
    top3_hits = 0
    winner_in_top3 = 0
    for r, res_detail in races_with_details:
        finish_map = res_detail["finishMap"]
        horses = [h for h in r.get("horses", []) if h.get("num") in finish_map]
        if len(horses) < 5:
            continue
        avg_idx = sum(float(h.get("absIndex", h.get("indexScore", 70.0))) for h in horses) / len(horses)
        v_key = f"{r.get('venue', '')}_{'ダ' if 'ダ' in str(r.get('course', '')) else '芝'}"
        vb = float(venue_bias.get(v_key, 0.0))

        scored = []
        for h in horses:
            fv = _horse_feature_vector(h, avg_idx)
            scored.append((_score_horse(fv, weights, vb), h["num"]))
        scored.sort(key=lambda x: x[0], reverse=True)
        pred_top3 = {num for _, num in scored[:3]}
        actual_top3 = {num for num, rk in finish_map.items() if rk <= 3}
        actual_win = {num for num, rk in finish_map.items() if rk == 1}

        total_races += 1
        top3_hits += len(pred_top3 & actual_top3)
        if pred_top3 & actual_win:
            winner_in_top3 += 1

    if total_races == 0:
        return 0.0, 0.0
    return round(top3_hits / (total_races * 3) * 100.0, 1), round(winner_in_top3 / total_races * 100.0, 1)


def calibrate_from_results(races_with_details, model_state, epochs=6):
    """
    確定着順とのズレ（ペアワイズ誤差）を最小化するよう、
    思考回路パラメータ（model_weights.json）と会場別トラックバイアスを安全に補正する。
    """
    weights = dict(model_state["weights"])
    venue_bias = dict(model_state.get("venueBias", {}))

    before_top3, before_win = _eval_top3_alignment(races_with_details, weights, venue_bias)

    for _ in range(epochs):
        grads = {k: 0.0 for k in DEFAULT_WEIGHTS}
        vb_grads = {}
        pair_count = 0

        for r, res_detail in races_with_details:
            finish_map = res_detail["finishMap"]
            horses = [h for h in r.get("horses", []) if h.get("num") in finish_map]
            if len(horses) < 5:
                continue
            avg_idx = sum(float(h.get("absIndex", h.get("indexScore", 70.0))) for h in horses) / len(horses)
            v_key = f"{r.get('venue', '')}_{'ダ' if 'ダ' in str(r.get('course', '')) else '芝'}"
            vb = float(venue_bias.get(v_key, 0.0))

            fvs = {h["num"]: _horse_feature_vector(h, avg_idx) for h in horses}
            scores = {num: _score_horse(fv, weights, vb) for num, fv in fvs.items()}

            winners = [h["num"] for h in horses if finish_map[h["num"]] <= 3]
            losers = [h["num"] for h in horses if finish_map[h["num"]] >= 4]
            for w_num in winners:
                w_rk = finish_map[w_num]
                imp = 1.6 if w_rk == 1 else (1.2 if w_rk == 2 else 1.0)
                for l_num in losers:
                    diff = scores[w_num] - scores[l_num]
                    prob_err = 1.0 / (1.0 + math.exp(max(-10.0, min(10.0, diff))))
                    if prob_err < 0.05:
                        continue
                    for k in DEFAULT_WEIGHTS:
                        grads[k] += imp * prob_err * (fvs[w_num][k] - fvs[l_num][k])
                    vb_grads[v_key] = vb_grads.get(v_key, 0.0) + imp * prob_err * (fvs[w_num]["w_front_hold"] - fvs[l_num]["w_front_hold"])
                    pair_count += 1

        if pair_count == 0:
            break

        for k in DEFAULT_WEIGHTS:
            step = LEARNING_RATE * (grads[k] / pair_count) - L2_REG * (weights[k] - DEFAULT_WEIGHTS[k])
            lo, hi = WEIGHT_BOUNDS.get(k, (MIN_WEIGHT, MAX_WEIGHT))
            weights[k] = round(min(hi, max(lo, weights[k] + step)), 3)

        for v_key, g_val in vb_grads.items():
            cur = float(venue_bias.get(v_key, 0.0))
            step_vb = 0.12 * (g_val / max(1, pair_count)) - 0.05 * cur
            venue_bias[v_key] = round(min(1.2, max(-1.2, cur + step_vb)), 3)

    after_top3, after_win = _eval_top3_alignment(races_with_details, weights, venue_bias)
    return weights, venue_bias, (before_top3, before_win), (after_top3, after_win)


def main():
    print("🧠 思考回路の自動補正＆整合性レポート作成（結果＝予想フィードバック学習）を開始します...")
    archive = []
    if os.path.exists(PREDICTIONS_ARCHIVE_PATH):
        try:
            with open(PREDICTIONS_ARCHIVE_PATH, "r", encoding="utf-8") as f:
                loaded_arc = json.load(f)
                if isinstance(loaded_arc, list):
                    archive = loaded_arc
        except Exception:
            archive = []

    # predictions_archive.json が未コミットでも data/today.json / today.json から自動フォールバック読み込み
    if not archive:
        for tp in ("data/today.json", "today.json"):
            if not os.path.exists(tp):
                continue
            try:
                with open(tp, "r", encoding="utf-8") as f:
                    td = json.load(f)
                if not isinstance(td, dict):
                    continue
                seen_rids = set()
                for day in td.get("scheduleDays", []):
                    d_str = str(day.get("date", ""))
                    d_iso = f"{d_str[:4]}-{d_str[4:6]}-{d_str[6:8]}" if len(d_str) == 8 else ""
                    for r in day.get("races", []):
                        rid = str(r.get("raceId", ""))
                        if rid and rid not in seen_rids:
                            seen_rids.add(rid)
                            item = dict(r)
                            item["raceDate"] = d_iso
                            archive.append(item)
                for r in td.get("races", []):
                    rid = str(r.get("raceId", ""))
                    if rid and rid not in seen_rids:
                        seen_rids.add(rid)
                        archive.append(dict(r))
                if archive:
                    print(f"  -> {tp} から {len(archive)}レースの予想データをフォールバック読み込みしました。")
                    break
            except Exception as e:
                print(f"  -> {tp} 読み込みスキップ: {e}")

    if not archive:
        print("  -> 予想データ（predictions_archive.json / today.json）が見つからないためスキップします。")
        return

    model_state = load_model_weights()
    already_done = set(model_state.get("calibratedRaceIds", []))

    now_jst = datetime.datetime.now(JST)
    cutoff_date = (now_jst - datetime.timedelta(days=14)).strftime("%Y-%m-%d")

    target_races = []
    for r in archive:
        rid = str(r.get("raceId", ""))
        rdate = str(r.get("raceDate", ""))
        if not rid or rid in already_done:
            continue
        if rdate and rdate < cutoff_date:
            continue
        horses = r.get("horses", [])
        if not horses or not any("absIndex" in h or "indexScore" in h for h in horses):
            continue
        target_races.append(r)

    if not target_races:
        print("  -> 新規に学習対象となる確定レースはまだありません（次回の開催終了後に自動補正されます）。")
        os.makedirs(os.path.dirname(MODEL_WEIGHTS_PATH) or ".", exist_ok=True)
        if not os.path.exists(MODEL_WEIGHTS_PATH):
            model_state["updatedAt"] = now_jst.strftime("%Y-%m-%d %H:%M")
            with open(MODEL_WEIGHTS_PATH, "w", encoding="utf-8") as f:
                json.dump(model_state, f, ensure_ascii=False, indent=2)
        return

    races_with_details = []
    newly_calibrated_ids = []
    for r in target_races[:40]:
        rid = str(r["raceId"])
        res_detail = fetch_race_result_details(rid)
        if res_detail and len(res_detail.get("finishMap", {})) >= 5:
            races_with_details.append((r, res_detail))
            newly_calibrated_ids.append(rid)
        time.sleep(0.2)

    if not races_with_details:
        print("  -> まだ結果確定済みのレースが取得できませんでした。")
        return

    old_weights = dict(model_state["weights"])
    new_w, new_vb, (b_top3, b_win), (a_top3, a_win) = calibrate_from_results(races_with_details, model_state)

    race_diagnostics = [diagnose_race_gap(r, det) for r, det in races_with_details]
    weight_deltas = {k: round(new_w[k] - old_weights.get(k, 1.0), 3) for k in DEFAULT_WEIGHTS}

    model_state["weights"] = new_w
    model_state["venueBias"] = new_vb
    model_state["calibratedRaceIds"] = (model_state.get("calibratedRaceIds", []) + newly_calibrated_ids)[-300:]
    model_state["updatedAt"] = now_jst.strftime("%Y-%m-%d %H:%M")
    model_state["history"] = (model_state.get("history", []) + [{
        "date": now_jst.strftime("%Y-%m-%d %H:%M"),
        "racesCount": len(races_with_details),
        "beforeTop3Rate": b_top3,
        "afterTop3Rate": a_top3,
        "beforeWinInTop3": b_win,
        "afterWinInTop3": a_win,
        "weights": new_w,
        "weightDeltas": weight_deltas,
    }])[-30:]

    os.makedirs(os.path.dirname(MODEL_WEIGHTS_PATH) or ".", exist_ok=True)
    with open(MODEL_WEIGHTS_PATH, "w", encoding="utf-8") as f:
        json.dump(model_state, f, ensure_ascii=False, indent=2)

    # 整合性レポート（最初の予想と実際の結果の違い＆補正内容）を保存
    report_entry = {
        "date": now_jst.strftime("%Y-%m-%d %H:%M"),
        "racesEvaluated": len(races_with_details),
        "beforeTop3Rate": b_top3,
        "afterTop3Rate": a_top3,
        "beforeWinInTop3": b_win,
        "afterWinInTop3": a_win,
        "weightChanges": weight_deltas,
        "updatedWeights": new_w,
        "venueBias": new_vb,
        "raceDiagnostics": race_diagnostics,
    }
    reports = []
    if os.path.exists(CALIBRATION_REPORT_PATH):
        try:
            with open(CALIBRATION_REPORT_PATH, "r", encoding="utf-8") as f:
                loaded_rep = json.load(f)
                if isinstance(loaded_rep, list):
                    reports = loaded_rep
        except Exception:
            reports = []
    reports = ([report_entry] + reports)[:20]
    with open(CALIBRATION_REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(reports, f, ensure_ascii=False, indent=2)

    print(f"✅ {len(races_with_details)}レースの確定結果から思考回路を補正しました！")
    print(f"  -> 再予想一致率(◎○▲の3着内): {b_top3}% → {a_top3}% / 1着馬カバー率: {b_win}% → {a_win}%")
    print(f"  -> パラメータ補正量: {json.dumps(weight_deltas, ensure_ascii=False)}")
    if new_vb:
        print(f"  -> 会場別トラックバイアス(＋前残り/－差し): {json.dumps(new_vb, ensure_ascii=False)}")
    print("  --- レース別の整合性診断（最初の予想 vs 実際の結果） ---")
    for d in race_diagnostics:
        print(f"  [{d['race']}] 予想上位{d['predTop3']} vs 結果{d['actualTop3']} | ◎:{d['honmei']} | 要因: {' / '.join(d['gapReasons'])}")


if __name__ == "__main__":
    main()
