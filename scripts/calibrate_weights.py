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
L2_REG = 0.03  # 初期値1.0方向への穏やかな正則化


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


def fetch_race_finish_order(race_id):
    """netkeiba result.html から確定着順マップ {馬番: 着順} を取得する"""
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
    return finish_map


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


def _eval_top3_alignment(races_with_results, weights, venue_bias):
    """現在の重みで再予想したときの『上位3頭(◎○▲)の3着内一致数』と『1着馬の上位5頭カバー率』を計算"""
    total_races = 0
    top3_hits = 0
    winner_in_top3 = 0
    for r, finish_map in races_with_results:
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


def calibrate_from_results(races_with_results, model_state, epochs=6):
    """
    レース確定着順とのズレ（ペアワイズ・ランキング誤差）を最小化するよう、
    思考回路の重み（model_weights.json）と会場別トラックバイアスを安全に補正する。
    """
    weights = dict(model_state["weights"])
    venue_bias = dict(model_state.get("venueBias", {}))

    before_top3, before_win = _eval_top3_alignment(races_with_results, weights, venue_bias)

    for _ in range(epochs):
        grads = {k: 0.0 for k in DEFAULT_WEIGHTS}
        vb_grads = {}
        pair_count = 0

        for r, finish_map in races_with_results:
            horses = [h for h in r.get("horses", []) if h.get("num") in finish_map]
            if len(horses) < 5:
                continue
            avg_idx = sum(float(h.get("absIndex", h.get("indexScore", 70.0))) for h in horses) / len(horses)
            v_key = f"{r.get('venue', '')}_{'ダ' if 'ダ' in str(r.get('course', '')) else '芝'}"
            vb = float(venue_bias.get(v_key, 0.0))

            fvs = {h["num"]: _horse_feature_vector(h, avg_idx) for h in horses}
            scores = {num: _score_horse(fv, weights, vb) for num, fv in fvs.items()}

            # 実際の1〜3着馬 vs 4着以下の馬のペアで「実際の好走馬が上に来るように」勾配を計算
            winners = [h["num"] for h in horses if finish_map[h["num"]] <= 3]
            losers = [h["num"] for h in horses if finish_map[h["num"]] >= 4]
            for w_num in winners:
                w_rk = finish_map[w_num]
                imp = 1.6 if w_rk == 1 else (1.2 if w_rk == 2 else 1.0)
                for l_num in losers:
                    diff = scores[w_num] - scores[l_num]
                    # ロジスティック損失の勾配（予想が逆転しているペアほど強く補正）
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

    after_top3, after_win = _eval_top3_alignment(races_with_results, weights, venue_bias)
    return weights, venue_bias, (before_top3, before_win), (after_top3, after_win)


def main():
    print("🧠 思考回路の自動補正（結果→次回予想フィードバック学習）を開始します...")
    if not os.path.exists(PREDICTIONS_ARCHIVE_PATH):
        print("  -> predictions_archive.json が見つからないためスキップします。")
        return

    with open(PREDICTIONS_ARCHIVE_PATH, "r", encoding="utf-8") as f:
        archive = json.load(f)
    if not isinstance(archive, list) or not archive:
        print("  -> アーカイブが空のためスキップします。")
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
        # 特徴量が保存されているレースを対象（直近の確定レース）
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

    races_with_results = []
    newly_calibrated_ids = []
    for r in target_races[:40]:
        rid = str(r["raceId"])
        fmap = fetch_race_finish_order(rid)
        if len(fmap) >= 5:
            races_with_results.append((r, fmap))
            newly_calibrated_ids.append(rid)
        time.sleep(0.2)

    if not races_with_results:
        print("  -> まだ結果確定済みのレースが取得できませんでした。")
        return

    new_w, new_vb, (b_top3, b_win), (a_top3, a_win) = calibrate_from_results(races_with_results, model_state)
    model_state["weights"] = new_w
    model_state["venueBias"] = new_vb
    model_state["calibratedRaceIds"] = (model_state.get("calibratedRaceIds", []) + newly_calibrated_ids)[-300:]
    model_state["updatedAt"] = now_jst.strftime("%Y-%m-%d %H:%M")
    model_state["history"] = (model_state.get("history", []) + [{
        "date": now_jst.strftime("%Y-%m-%d %H:%M"),
        "racesCount": len(races_with_results),
        "beforeTop3Rate": b_top3,
        "afterTop3Rate": a_top3,
        "beforeWinInTop3": b_win,
        "afterWinInTop3": a_win,
        "weights": new_w,
    }])[-30:]

    os.makedirs(os.path.dirname(MODEL_WEIGHTS_PATH) or ".", exist_ok=True)
    with open(MODEL_WEIGHTS_PATH, "w", encoding="utf-8") as f:
        json.dump(model_state, f, ensure_ascii=False, indent=2)

    print(f"✅ {len(races_with_results)}レースの確定着順から思考回路を補正しました！")
    print(f"  -> 再予想一致率(◎○▲の3着内): {b_top3}% → {a_top3}% / 1着馬カバー率: {b_win}% → {a_win}%")
    print(f"  -> 更新後の重み: {json.dumps(new_w, ensure_ascii=False)}")
    if new_vb:
        print(f"  -> 会場別バイアス(＋先行/－差し): {json.dumps(new_vb, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
