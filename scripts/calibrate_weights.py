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
LATEST_REVIEW_MD_PATH = "data/latest_review.md"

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
    netkeiba result.html から確定着順・実ペース・実馬場・4角通過順を取得する。
    """
    url = f"https://race.netkeiba.com/race/result.html?race_id={race_id}"
    html = fetch_html(url, default_enc="euc_jp")
    if not html:
        return {}
    soup = BeautifulSoup(html, "html.parser")

    finish_map = {}
    pop_map = {}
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
                pop_el = tr.select_one("td.Odds.Txt_C span, td[class*='Popular'] span, td.Popular")
                if pop_el:
                    p_txt = re.sub(r"[^\d]", "", pop_el.get_text(strip=True))
                    if p_txt.isdigit() and 1 <= int(p_txt) <= 18:
                        pop_map[uma] = int(p_txt)

    if len(finish_map) < 5:
        return {}

    full_txt = soup.get_text(" ", strip=True)
    m_pace = re.search(r"ペース\s*([HMS])", full_txt)
    actual_pace = m_pace.group(1) if m_pace else ""

    m_baba = re.search(r"馬場[:：]?\s*(良|稍|重|不)", full_txt)
    actual_baba = m_baba.group(1) if m_baba else ""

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
        "popMap": pop_map,
        "actualPace": actual_pace,
        "actualBaba": actual_baba,
        "top3Pass4": top3_pass4,
    }


def _horse_feature_vector(h, race_avg_idx, n_horses=14):
    """
    本番 scripts/collect_races.py のスコア計算式と整合する特徴量を取り出す。
    """
    abs_idx = float(h.get("absIndex", h.get("indexScore", race_avg_idx))) - race_avg_idx
    stretch = (float(h.get("stretchScore", 5.0)) - 5.0) * 0.34
    pace_adj = float(h.get("paceAdj", 0.0)) * 0.50
    base_place = 3.0 / max(1, int(n_horses))
    sim_prob = float(h.get("simPlaceRate", base_place * 100.0)) / 100.0
    sim_bonus = (sim_prob - base_place) * 5.5

    style = str(h.get("style", "先行"))
    waku = int(h.get("waku", 4) or 4)
    closer_coeff = 0.45 if style in ("差し", "追込") else (-0.30 if style == "逃げ" else -0.15)
    front_coeff = 0.60 if style in ("逃げ", "先行") else -0.30
    inner_coeff = 0.50 if waku <= 3 else (-0.30 if waku >= 7 else 0.0)

    return {
        "w_abs_index": abs_idx,
        "w_stretch": stretch,
        "w_pace": pace_adj,
        "w_sim": sim_bonus,
        "w_closer_bias": closer_coeff,
        "w_front_hold": front_coeff,
        "w_inner_frame": inner_coeff,
    }


def _score_horse(fv, weights, venue_front_bias=0.0):
    sc = (
        float(weights.get("w_abs_index", 1.0)) * fv["w_abs_index"]
        + float(weights.get("w_stretch", 1.0)) * fv["w_stretch"]
        + float(weights.get("w_pace", 1.0)) * fv["w_pace"]
        + float(weights.get("w_sim", 1.0)) * fv["w_sim"]
        + (float(weights.get("w_closer_bias", 1.0)) - 1.0) * fv["w_closer_bias"]
        + ((float(weights.get("w_front_hold", 1.0)) - 1.0) * 2.0 + float(venue_front_bias)) * fv["w_front_hold"]
        + (float(weights.get("w_inner_frame", 1.0)) - 1.0) * 2.0 * fv["w_inner_frame"]
    )
    return sc


def _parse_bet_buy(race):
    """
    aiBuy 文字列から馬単（1頭軸マルチ／4頭BOX）または3連複（1頭軸流し／5頭BOX）の買い目を解析する。
    """
    ai_buy = str(race.get("aiBuy", "") or "")

    # 1. 馬単1頭軸マルチ（Sランク: 90点以上）
    m_um = re.search(r"馬単1頭軸マルチ】\s*(\d{1,2})\s*(?:⇔|↔|[-ー－]+)\s*([\d,\s]+)", ai_buy)
    if m_um:
        axis_num = int(m_um.group(1))
        opps = []
        for x in re.findall(r"\d{1,2}", m_um.group(2)):
            v = int(x)
            if 1 <= v <= 18 and v != axis_num and v not in opps:
                opps.append(v)
        return {
            "category": "馬単",
            "type": "umatan_multi",
            "label": "馬単1頭軸マルチ",
            "axis": axis_num,
            "opps": opps,
            "covered": [axis_num] + opps,
        }

    # 2. 馬単BOX（A+ランク: 85〜89点）
    m_ub = re.search(r"馬単\d*頭?BOX】\s*([\d,\s]+)", ai_buy)
    if m_ub:
        nums = []
        for x in re.findall(r"\d{1,2}", m_ub.group(1)):
            v = int(x)
            if 1 <= v <= 18 and v not in nums:
                nums.append(v)
        if nums:
            return {
                "category": "馬単",
                "type": "umatan_box",
                "label": f"馬単{len(nums)}頭BOX",
                "axis": nums[0],
                "opps": nums[1:],
                "covered": nums,
            }

    # 3. 3連複1頭軸流し（旧形式互換）
    m_axis = re.search(r"(?:三|3)連複1頭軸】\s*(\d{1,2})\s*[-ー－]\s*([\d,\s]+)", ai_buy)
    if m_axis:
        axis_num = int(m_axis.group(1))
        opps = []
        for x in re.findall(r"\d{1,2}", m_axis.group(2)):
            v = int(x)
            if 1 <= v <= 18 and v != axis_num and v not in opps:
                opps.append(v)
        return {
            "category": "3連複",
            "type": "sanrenpuku_axis",
            "label": "3連複1頭軸流し",
            "axis": axis_num,
            "opps": opps,
            "covered": [axis_num] + opps,
        }

    # 4. 3連複BOX（84点以下）
    m_box = re.search(r"(?:三|3)連複\d*頭?BOX】\s*([\d,\s]+)", ai_buy)
    if m_box:
        nums = []
        for x in re.findall(r"\d{1,2}", m_box.group(1)):
            v = int(x)
            if 1 <= v <= 18 and v not in nums:
                nums.append(v)
        if nums:
            return {
                "category": "3連複",
                "type": "sanrenpuku_box",
                "label": f"3連複{len(nums)}頭BOX",
                "axis": nums[0],
                "opps": nums[1:],
                "covered": nums,
            }

    # フォールバック：印・絶対能力指数と信頼度から買い目を補完
    mark_order = {"◎": 1, "○": 2, "▲": 3, "☆": 4, "△": 5}
    horses = sorted(
        race.get("horses", []),
        key=lambda x: (
            mark_order.get(x.get("markJemi") or x.get("mark") or "-", 9),
            -float(x.get("absIndex", x.get("indexScore", 70.0))),
        ),
    )
    sc = int(race.get("confidenceScore", 0) or 0)
    if sc >= 90 and len(horses) >= 7:
        nums = [int(h["num"]) for h in horses[:7] if h.get("num")]
        return {
            "category": "馬単",
            "type": "umatan_multi",
            "label": "馬単1頭軸マルチ",
            "axis": nums[0],
            "opps": nums[1:],
            "covered": nums,
        }
    if sc >= 85 and len(horses) >= 4:
        nums = [int(h["num"]) for h in horses[:4] if h.get("num")]
        return {
            "category": "馬単",
            "type": "umatan_box",
            "label": "馬単4頭BOX",
            "axis": nums[0],
            "opps": nums[1:],
            "covered": nums,
        }
    fallback_nums = [int(h["num"]) for h in horses[:5] if h.get("num")]
    return {
        "category": "3連複",
        "type": "sanrenpuku_box",
        "label": "3連複5頭BOX",
        "axis": fallback_nums[0] if fallback_nums else 0,
        "opps": fallback_nums[1:],
        "covered": fallback_nums,
    }


def _evaluate_bet_outcome(buy_info, actual_top3):
    """
    馬単（1頭軸マルチ／4頭BOX）および3連複（1頭軸流し／5頭BOX）の的中・惜敗・不的中を判定する。
    """
    if len(actual_top3) < 2:
        return "判定不可", 0

    first = actual_top3[0]
    second = actual_top3[1]
    third = actual_top3[2] if len(actual_top3) >= 3 else 0
    top2_set = {first, second}
    top3_set = set(actual_top3)

    btype = buy_info.get("type", "sanrenpuku_box")
    covered_set = set(buy_info.get("covered", []))

    if btype == "umatan_multi":
        axis_num = buy_info.get("axis", 0)
        opps_set = set(buy_info.get("opps", []))
        top2_hits = len(top2_set & covered_set)
        if axis_num in top2_set:
            other = second if axis_num == first else first
            if other in opps_set:
                return "的中", 2
            if third and third in opps_set:
                return "相手3着抜け（惜敗）", 1
            return "相手抜け", 1
        else:
            if first in opps_set and second in opps_set:
                return ("軸3着タテ目（惜敗）" if axis_num == third else "軸飛びタテ目（惜敗）"), 2
            if axis_num == third and len(top2_set & opps_set) >= 1:
                return "軸3着（惜敗）", 1
            return "軸飛び不的中", top2_hits

    if btype == "umatan_box":
        top2_hits = len(top2_set & covered_set)
        if top2_hits >= 2:
            return "的中", 2
        if first in covered_set and third and third in covered_set:
            return "1・3着抜け（惜敗）", 1
        if second in covered_set and third and third in covered_set:
            return "2・3着抜け（惜敗）", 1
        if top2_hits == 1:
            return "1頭のみ連対", 1
        return "不的中", 0

    if len(top3_set) < 3:
        return "判定不可", 0

    covered_hits = len(top3_set & covered_set)
    if btype == "sanrenpuku_axis":
        axis_num = buy_info.get("axis", 0)
        opps_set = set(buy_info.get("opps", []))
        opp_hits = len(top3_set & opps_set)
        if axis_num in top3_set:
            if opp_hits >= 2:
                return "的中", 3
            if opp_hits == 1:
                return "ヒモ1頭抜け（惜敗）", 2
            return "ヒモ2頭抜け", 1
        else:
            if opp_hits >= 3:
                return "軸飛びタテ目（惜敗）", 3
            if opp_hits == 2:
                return "軸飛び（相手2頭的中）", 2
            return "軸飛び不的中", opp_hits

    if covered_hits >= 3:
        return "的中", 3
    if covered_hits == 2:
        return "1頭抜け（惜敗）", 2
    return "不的中", covered_hits


def _is_near_miss(outcome):
    s = str(outcome or "")
    return ("惜敗" in s) or ("タテ目" in s)


def diagnose_race_gap(race, res_detail):
    """
    『最初の予想（馬単／3連複買い目・印・信頼度）』と『実際の結果』の乖離を徹底分析し、
    評価ミス要因・買い目漏れ激走馬の特徴・軸馬凡走理由を構造化して返す。
    """
    finish_map = res_detail.get("finishMap", {})
    pop_map = res_detail.get("popMap", {})
    actual_pace = res_detail.get("actualPace", "")
    actual_baba = res_detail.get("actualBaba", "")
    top3_pass4 = res_detail.get("top3Pass4", [])

    horses = race.get("horses", [])
    h_by_num = {h.get("num"): h for h in horses}

    by_idx = sorted(horses, key=lambda x: float(x.get("absIndex", x.get("indexScore", 70.0))), reverse=True)
    idx_rank_map = {h.get("num"): i + 1 for i, h in enumerate(by_idx)}

    honmei = next((h for h in horses if (h.get("markJemi") or h.get("mark")) == "◎"), None)
    pred_top3 = [h.get("num") for h in horses if (h.get("markJemi") or h.get("mark")) in ("◎", "○", "▲")]
    actual_top3 = [num for num, rk in sorted(finish_map.items(), key=lambda x: x[1])[:3]]

    honmei_rk = finish_map.get(honmei["num"], 99) if honmei else 99
    hit_cnt = len(set(pred_top3) & set(actual_top3))

    buy_info = _parse_bet_buy(race)
    bet_outcome, covered_hit_cnt = _evaluate_bet_outcome(buy_info, actual_top3)
    bet_category = buy_info.get("category", "3連複")

    # 馬単は1〜2着の漏れ馬、3連複は1〜3着の漏れ馬を評価ミス対象として抽出
    target_finishers = actual_top3[:2] if bet_category == "馬単" else actual_top3
    covered_set = set(buy_info.get("covered", []))
    missed_top3 = []
    miss_tags = []
    avg_p4 = (sum(top3_pass4) / len(top3_pass4)) if top3_pass4 else 0.0

    for num in target_finishers:
        if num in covered_set:
            continue
        mh = h_by_num.get(num, {})
        rk = finish_map.get(num, 99)
        idx_rk = idx_rank_map.get(num, 99)
        m_style = str(mh.get("style", "?"))
        m_waku = int(mh.get("waku", 0) or 0)
        m_idx = float(mh.get("absIndex", mh.get("indexScore", 0.0)) or 0.0)
        m_stab = float(mh.get("axisStabilityScore", 5.0) or 5.0)
        m_pop = pop_map.get(num, 0)

        cause_parts = []
        near_border = (len(covered_set) + 2)
        if idx_rk <= near_border:
            cause_parts.append(f"指数{idx_rk}位の僅差漏れ")
            miss_tags.append("僅差漏れ")
        else:
            cause_parts.append(f"指数{idx_rk}位と過小評価")
            miss_tags.append("能力過小評価")

        if m_style in ("逃げ", "先行") and avg_p4 > 0 and avg_p4 <= 4.5:
            cause_parts.append("前残り恩恵")
            miss_tags.append("前残り見落とし")
        elif m_style in ("差し", "追込") and avg_p4 >= 7.5:
            cause_parts.append("差し展開恩恵")
            miss_tags.append("差し台頭見落とし")

        if m_waku in (1, 2, 3):
            cause_parts.append("内枠ロスなし")
        elif m_waku in (7, 8):
            cause_parts.append("外枠好走")

        pop_str = f"/{m_pop}人気" if m_pop > 0 else ""
        missed_top3.append({
            "num": num,
            "name": mh.get("name", f"{num}番"),
            "rank": rk,
            "pop": m_pop,
            "idxRank": idx_rk,
            "absIndex": m_idx,
            "stability": m_stab,
            "style": m_style,
            "waku": m_waku,
            "cause": "・".join(cause_parts),
            "label": f"{num}番{mh.get('name', '')}({rk}着{pop_str}/指数{idx_rk}位:{m_idx}/脚質:{m_style}/枠:{m_waku})",
        })

    reasons = []
    pred_pace_lbl = str(race.get("paceLabel", ""))
    if actual_pace == "H" and "ハイ" not in pred_pace_lbl:
        reasons.append(f"ペース想定ズレ（予想:{pred_pace_lbl or '平均'} → 実際:ハイペースで前崩れ・差し有利）")
    elif actual_pace == "S" and "スロー" not in pred_pace_lbl:
        reasons.append(f"ペース想定ズレ（予想:{pred_pace_lbl or '平均'} → 実際:スローペースで逃げ・先行残り）")

    if top3_pass4:
        if avg_p4 <= 3.5:
            reasons.append(f"前残り決着（1〜3着の4角平均{avg_p4:.1f}番手で先行馬が粘り込み）")
        elif avg_p4 >= 8.0:
            reasons.append(f"差し・追込決着（1〜3着の4角平均{avg_p4:.1f}番手で後方勢が台頭）")

    pred_baba = str(race.get("baba", "良"))
    if actual_baba and actual_baba != pred_baba:
        reasons.append(f"馬場変化（予想時:{pred_baba} → 確定:{actual_baba}）")
    elif actual_baba in ("重", "不"):
        reasons.append(f"道悪馬場({actual_baba})による適性差")

    top3_wakus = [int(h_by_num[n].get("waku", 4)) for n in actual_top3 if n in h_by_num]
    if top3_wakus:
        avg_waku = sum(top3_wakus) / len(top3_wakus)
        if avg_waku <= 3.0:
            reasons.append("内枠有利の馬場バイアス（1〜3着が内枠集中）")
        elif avg_waku >= 6.5:
            reasons.append("外枠有利の馬場バイアス（1〜3着が外枠集中）")

    if honmei and honmei_rk >= (3 if buy_info.get("type") == "umatan_multi" else 4):
        h_style = str(honmei.get("style", ""))
        if h_style in ("逃げ", "先行") and actual_pace == "H":
            reasons.append(f"◎{honmei['num']}番({honmei_rk}着)がハイペースで先行消耗")
        elif h_style in ("差し", "追込") and actual_pace == "S":
            reasons.append(f"◎{honmei['num']}番({honmei_rk}着)がスローペースで届かず")

    if not reasons:
        if bet_outcome == "的中":
            reasons.append(f"実力評価・買い目構成ともに結果と整合（{bet_category}的中）")
        elif honmei_rk <= 3 and hit_cnt >= 2:
            reasons.append("軸・相手上位は概ね整合もあと1頭が評価僅差で漏れ")
        else:
            reasons.append("上位僅差の展開アヤ・個別馬の当日デキ差")

    orig_top_idx_num = by_idx[0]["num"] if by_idx else 0
    orig_top_idx_rk = finish_map.get(orig_top_idx_num, 99) if orig_top_idx_num else 99

    return {
        "raceId": race.get("raceId"),
        "raceDate": race.get("raceDate", ""),
        "race": f"{race.get('venue', '')}{race.get('rNum', '')}R {race.get('shortRaceName', '')}",
        "confidence": race.get("confidence", "-"),
        "confidenceScore": int(race.get("confidenceScore", 0) or 0),
        "isBuyTarget": bool(race.get("isBuyTarget", False)),
        "isAxisAligned": bool(race.get("isAxisAligned", False)),
        "axisPromotedByStability": bool(race.get("axisPromotedByStability", False)),
        "betCategory": bet_category,
        "buyType": buy_info.get("label", "3連複5頭BOX"),
        "coveredNums": buy_info.get("covered", []),
        "betOutcome": bet_outcome,
        "coveredHitCount": covered_hit_cnt,
        "predTop3": pred_top3,
        "actualTop3": actual_top3,
        "honmei": f"{honmei['num']}番{honmei['name']}({honmei_rk}着)" if honmei else "-",
        "honmeiRank": honmei_rk,
        "origTopIdxRank": orig_top_idx_rk,
        "hitInTop3": hit_cnt,
        "actualPace": actual_pace or "-",
        "actualBaba": actual_baba or pred_baba,
        "missedTop3": missed_top3,
        "missTags": miss_tags,
        "gapReasons": reasons,
    }


def build_review_summary_and_suggestions(race_diagnostics, weight_deltas, new_vb):
    """
    レース群の診断結果を集計し、馬単・3連複別の実績、信頼度別実績、評価ミス傾向、システム改善提案を生成する。
    """
    total = len(race_diagnostics)
    if total == 0:
        return {}, []

    honmei_in2 = sum(1 for d in race_diagnostics if int(d.get("honmeiRank", 99)) <= 2)
    honmei_in3 = sum(1 for d in race_diagnostics if int(d.get("honmeiRank", 99)) <= 3)
    total_hits = sum(1 for d in race_diagnostics if d.get("betOutcome") == "的中")
    near_miss = sum(1 for d in race_diagnostics if _is_near_miss(d.get("betOutcome", "")))

    umatan_races = [d for d in race_diagnostics if d.get("betCategory") == "馬単"]
    sanren_races = [d for d in race_diagnostics if d.get("betCategory") != "馬単"]

    umatan_hits = sum(1 for d in umatan_races if d.get("betOutcome") == "的中")
    umatan_near = sum(1 for d in umatan_races if _is_near_miss(d.get("betOutcome", "")))
    sanren_hits = sum(1 for d in sanren_races if d.get("betOutcome") == "的中")
    sanren_near = sum(1 for d in sanren_races if _is_near_miss(d.get("betOutcome", "")))

    # 信頼度ランク別集計（S:馬単マルチ / A+:馬単4BOX / 84点以下:3連複5BOX）
    conf_buckets = {}
    for d in race_diagnostics:
        sc = int(d.get("confidenceScore", 0) or 0)
        rk = str(d.get("confidence", "-") or "-")
        if sc >= 90:
            key = "S(90+/馬単マルチ)"
        elif sc >= 85:
            key = "A+(85-89/馬単4BOX)"
        elif sc >= 75:
            key = "A(75-84/3連複BOX)"
        elif sc >= 55:
            key = "B(55-74/3連複BOX)"
        else:
            key = f"{rk}(〜54/見送り)"
        b = conf_buckets.setdefault(key, {"races": 0, "honmeiIn2": 0, "honmeiIn3": 0, "hits": 0, "nearMiss": 0})
        b["races"] += 1
        if int(d.get("honmeiRank", 99)) <= 2:
            b["honmeiIn2"] += 1
        if int(d.get("honmeiRank", 99)) <= 3:
            b["honmeiIn3"] += 1
        if d.get("betOutcome") == "的中":
            b["hits"] += 1
        elif _is_near_miss(d.get("betOutcome", "")):
            b["nearMiss"] += 1

    s_multi_races = [d for d in race_diagnostics if d.get("buyType") == "馬単1頭軸マルチ"]
    aplus_box_races = [d for d in race_diagnostics if d.get("buyType") == "馬単4頭BOX"]

    # 安定度繰り上げ検証
    promoted = [d for d in race_diagnostics if d.get("axisPromotedByStability")]
    promo_good = sum(1 for d in promoted if int(d.get("honmeiRank", 99)) <= 3)
    promo_orig_good = sum(1 for d in promoted if int(d.get("origTopIdxRank", 99)) <= 3)

    miss_counter = {}
    reason_counter = {"ペース想定ズレ": 0, "前残り決着": 0, "差し・追込決着": 0, "内枠有利": 0, "外枠有利": 0, "馬場変化": 0}
    for d in race_diagnostics:
        for t in d.get("missTags", []):
            miss_counter[t] = miss_counter.get(t, 0) + 1
        for r_txt in d.get("gapReasons", []):
            for k in reason_counter:
                if k in r_txt:
                    reason_counter[k] += 1

    suggestions = []
    # 1. Sランク（馬単1頭軸マルチ）の◎連対率チェック
    if len(s_multi_races) >= 3:
        s_in2_rate = sum(1 for d in s_multi_races if int(d.get("honmeiRank", 99)) <= 2) / len(s_multi_races) * 100.0
        if s_in2_rate < 45.0:
            suggestions.append(
                f"【Sランク軸選定の見直し候補】馬単1頭軸マルチ（90点以上）の◎連対率（2着内率）が {s_in2_rate:.1f}% と低めです。"
                f"複数週続く場合は、Sランクでも馬単4頭BOXへ寄せるか、軸安定度の要件強化を検討してください。"
            )

    # 2. A+ランク（馬単4頭BOX）の取りこぼし傾向チェック
    if len(aplus_box_races) >= 3:
        box_3rd_miss = sum(1 for d in aplus_box_races if "3着抜け" in str(d.get("betOutcome", "")))
        if box_3rd_miss >= max(2, int(len(aplus_box_races) * 0.45)):
            suggestions.append(
                f"【馬単4頭BOXの惜敗傾向】85〜89点レース {len(aplus_box_races)}戦中 {box_3rd_miss}戦で1・3着/2・3着抜けが発生しています。"
                f"5番手（△1）の2着食い込みが多い場合は、馬単フォーメーション（◎○▲→◎○▲☆△1：12点）への切替候補です。"
            )

    # 3. 安定度繰り上げの効果チェック
    if len(promoted) >= 3 and promo_good < promo_orig_good:
        suggestions.append(
            f"【◎繰り上げ条件の見直し候補】近5走安定度で◎へ繰り上げた {len(promoted)}戦中、"
            f"繰り上げ馬の3着内 {promo_good}回に対し元の能力1位が {promo_orig_good}回好走しています。"
            f"繰り上げ許容差（現在1.8pt）を狭める候補です。"
        )

    # 4. 展開・バイアス傾向チェック
    if reason_counter["前残り決着"] >= max(3, int(total * 0.35)):
        suggestions.append(
            f"【前残り傾向の検出】全{total}戦中{reason_counter['前残り決着']}戦で前残り決着。"
            f"会場別トラックバイアス（venueBias）を自動補正済みですが、継続する場合は先行粘り係数の強化が有効です。"
        )
    if reason_counter["差し・追込決着"] >= max(3, int(total * 0.35)):
        suggestions.append(
            f"【差し決着傾向の検出】全{total}戦中{reason_counter['差し・追込決着']}戦で後方差し決着。"
            f"トラックバイアスを自動補正済みです。"
        )
    if miss_counter.get("僅差漏れ", 0) >= max(3, int(total * 0.30)):
        suggestions.append(
            f"【惜敗（僅差漏れ）多数】買い目外から好走した馬のうち、僅差漏れが {miss_counter['僅差漏れ']}頭ありました。"
            f"評価の方向性自体は合っており、重み付けの自動微調整で精度向上の余地があります。"
        )
    if miss_counter.get("能力過小評価", 0) >= max(4, int(total * 0.40)):
        suggestions.append(
            f"【過小評価馬の多発】下位指数からの好走が {miss_counter['能力過小評価']}頭発生しています。"
            f"該当馬の共通点（距離短縮・格上転戦・休み明け・斤量等）を数週分集めて計算式の改善候補に挙げましょう。"
        )

    if not suggestions:
        suggestions.append(
            "現時点で大きな構造的歪みは検出されていません。自動微調整されたパラメータ（model_weights.json）のまま次週の検証を継続してください。"
        )

    summary = {
        "totalRaces": total,
        "honmeiIn2Count": honmei_in2,
        "honmeiIn2Rate": round(honmei_in2 / total * 100.0, 1),
        "honmeiIn3Count": honmei_in3,
        "honmeiIn3Rate": round(honmei_in3 / total * 100.0, 1),
        "totalHitCount": total_hits,
        "totalHitRate": round(total_hits / total * 100.0, 1),
        "nearMissCount": near_miss,
        "umatanTotalCount": len(umatan_races),
        "umatanHitCount": umatan_hits,
        "umatanHitRate": round(umatan_hits / len(umatan_races) * 100.0, 1) if umatan_races else 0.0,
        "umatanNearMissCount": umatan_near,
        "sanrenpukuTotalCount": len(sanren_races),
        "sanrenpukuHitCount": sanren_hits,
        "sanrenpukuHitRate": round(sanren_hits / len(sanren_races) * 100.0, 1) if sanren_races else 0.0,
        "sanrenpukuNearMissCount": sanren_near,
        "stabilityPromotionCheck": {
            "count": len(promoted),
            "promotedIn3": promo_good,
            "origTopIdxIn3": promo_orig_good,
        },
        "confidenceBreakdown": conf_buckets,
        "missTagCounts": miss_counter,
        "gapReasonCounts": reason_counter,
        "weightChanges": weight_deltas,
        "venueBias": new_vb,
    }
    return summary, suggestions


def write_markdown_review(report_entry, path=LATEST_REVIEW_MD_PATH):
    """
    最終レース後にスマホ・GitHub上でそのまま読める検証＆改善レポート（Markdown）を出力する。
    """
    sm = report_entry.get("summary", {}) or {}
    diags = report_entry.get("raceDiagnostics", []) or []
    sugs = report_entry.get("improvementSuggestions", []) or []

    lines = [
        "# 🏁 最終レース後 予想検証＆システム改善レポート",
        f"- 更新日時: {report_entry.get('date', '')} (JST)",
        f"- 対象レース数: **{report_entry.get('racesEvaluated', 0)}レース**（馬単 {sm.get('umatanTotalCount', 0)}戦 / 3連複 {sm.get('sanrenpukuTotalCount', 0)}戦）",
        f"- ◎本命 成績: 連対率(2着内) **{sm.get('honmeiIn2Rate', 0.0)}%** ({sm.get('honmeiIn2Count', 0)}/{sm.get('totalRaces', 0)}) / 3着内率 **{sm.get('honmeiIn3Rate', 0.0)}%** ({sm.get('honmeiIn3Count', 0)}/{sm.get('totalRaces', 0)})",
        f"- 買い目 的中合計: **{sm.get('totalHitCount', 0)}的中** ({sm.get('totalHitRate', 0.0)}%) 〔馬単 {sm.get('umatanHitCount', 0)}/{sm.get('umatanTotalCount', 0)}・3連複 {sm.get('sanrenpukuHitCount', 0)}/{sm.get('sanrenpukuTotalCount', 0)}〕 / 惜敗: **{sm.get('nearMissCount', 0)}戦**",
        f"- 自動学習による再予想一致率（◎○▲の3着内）: **{report_entry.get('beforeTop3Rate', 0.0)}% → {report_entry.get('afterTop3Rate', 0.0)}%**",
        "",
        "## 💡 システム改善ポイント・自動診断",
    ]
    for s in sugs:
        lines.append(f"- {s}")

    conf_bd = sm.get("confidenceBreakdown", {}) or {}
    if conf_bd:
        lines += [
            "",
            "## 📊 信頼度ランク別の検証結果",
            "| 信頼度区分 | 対象R | ◎2着内 | ◎3着内 | 的中 | 惜敗 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: |",
        ]
        for k, v in conf_bd.items():
            lines.append(
                f"| {k} | {v.get('races', 0)} | {v.get('honmeiIn2', 0)} | {v.get('honmeiIn3', 0)} | {v.get('hits', 0)} | {v.get('nearMiss', 0)} |"
            )

    lines += [
        "",
        "## 🔧 今回自動更新した重みパラメータ",
        f"- 変更量: `{json.dumps(report_entry.get('weightChanges', {}), ensure_ascii=False)}`",
        f"- 最新重み: `{json.dumps(report_entry.get('updatedWeights', {}), ensure_ascii=False)}`",
        f"- 会場別トラックバイアス(＋前残り/－差し): `{json.dumps(report_entry.get('venueBias', {}), ensure_ascii=False)}`",
        "",
        "## 🔍 レース別の乖離・評価ミス明細",
    ]
    for d in diags:
        outcome = d.get("betOutcome", "-")
        mark_icon = "🎯" if outcome == "的中" else ("⚠️" if _is_near_miss(outcome) else "❌")
        cat = d.get("betCategory", "3連複")
        lines.append(
            f"### {mark_icon} {d.get('race', '')} 〔信頼度{d.get('confidence', '-')}:{d.get('confidenceScore', 0)}点 / {d.get('buyType', '')}〕 → **{outcome}**"
        )
        lines.append(
            f"- {cat}買い目: `{d.get('coveredNums', [])}` / 結果1〜3着: `{d.get('actualTop3', [])}` / ◎本命: {d.get('honmei', '-')}"
        )
        lines.append(f"- 乖離・展開要因: {' / '.join(d.get('gapReasons', []))}")
        missed = d.get("missedTop3", []) or []
        if missed:
            miss_scope = "1〜2着馬" if cat == "馬単" else "3着内馬"
            lines.append(f"- **買い目から漏れた{miss_scope}（評価ミス確認用）**:")
            for m in missed:
                lines.append(f"  - {m.get('label', '')} → 要因: {m.get('cause', '')}")
        lines.append("")

    md_text = "\n".join(lines).strip() + "\n"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(md_text)

    step_summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if step_summary_path:
        try:
            with open(step_summary_path, "a", encoding="utf-8") as sf:
                sf.write(md_text + "\n")
        except Exception as e:
            print(f"GITHUB_STEP_SUMMARY write skip: {e}")


def _eval_top3_alignment(races_with_details, weights, venue_bias):
    total_races = 0
    top3_hits = 0
    winner_in_top3 = 0
    for r, res_detail in races_with_details:
        finish_map = res_detail["finishMap"]
        horses = [h for h in r.get("horses", []) if h.get("num") in finish_map]
        if len(horses) < 5:
            continue
        n_horses = len(horses)
        avg_idx = sum(float(h.get("absIndex", h.get("indexScore", 70.0))) for h in horses) / n_horses
        v_key = f"{r.get('venue', '')}_{'ダ' if 'ダ' in str(r.get('course', '')) else '芝'}"
        vb = float(venue_bias.get(v_key, 0.0))

        scored = []
        for h in horses:
            fv = _horse_feature_vector(h, avg_idx, n_horses=n_horses)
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
    weights = dict(model_state["weights"])
    venue_bias = dict(model_state.get("venueBias", {}))

    before_top3, before_win = _eval_top3_alignment(races_with_details, weights, venue_bias)

    grad_scales = {
        "w_abs_index": 1.0,
        "w_stretch": 1.0,
        "w_pace": 1.0,
        "w_sim": 1.0,
        "w_closer_bias": 1.0,
        "w_front_hold": 2.0,
        "w_inner_frame": 2.0,
    }

    for _ in range(epochs):
        grads = {k: 0.0 for k in DEFAULT_WEIGHTS}
        vb_grads = {}
        pair_count = 0

        for r, res_detail in races_with_details:
            finish_map = res_detail["finishMap"]
            horses = [h for h in r.get("horses", []) if h.get("num") in finish_map]
            if len(horses) < 5:
                continue
            n_horses = len(horses)
            avg_idx = sum(float(h.get("absIndex", h.get("indexScore", 70.0))) for h in horses) / n_horses
            v_key = f"{r.get('venue', '')}_{'ダ' if 'ダ' in str(r.get('course', '')) else '芝'}"
            vb = float(venue_bias.get(v_key, 0.0))

            fvs = {h["num"]: _horse_feature_vector(h, avg_idx, n_horses=n_horses) for h in horses}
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
                        grads[k] += imp * prob_err * grad_scales[k] * (fvs[w_num][k] - fvs[l_num][k])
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
    print("🧠 最終レース後 予想検証＆思考回路自動補正（馬単・3連複両対応・評価ミス分析・改善提案付き）を開始します...")
    archive = []
    if os.path.exists(PREDICTIONS_ARCHIVE_PATH):
        try:
            with open(PREDICTIONS_ARCHIVE_PATH, "r", encoding="utf-8") as f:
                loaded_arc = json.load(f)
                if isinstance(loaded_arc, list):
                    archive = loaded_arc
        except Exception:
            archive = []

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
        print("  -> 新規に検証・学習対象となる確定レースはまだありません（次回の開催終了後に自動実行されます）。")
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
    summary, suggestions = build_review_summary_and_suggestions(race_diagnostics, weight_deltas, new_vb)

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
        "totalHitRate": summary.get("totalHitRate", 0.0),
        "umatanHitRate": summary.get("umatanHitRate", 0.0),
        "sanrenpukuHitRate": summary.get("sanrenpukuHitRate", 0.0),
        "honmeiIn2Rate": summary.get("honmeiIn2Rate", 0.0),
        "honmeiIn3Rate": summary.get("honmeiIn3Rate", 0.0),
        "weights": new_w,
        "weightDeltas": weight_deltas,
    }])[-30:]

    os.makedirs(os.path.dirname(MODEL_WEIGHTS_PATH) or ".", exist_ok=True)
    with open(MODEL_WEIGHTS_PATH, "w", encoding="utf-8") as f:
        json.dump(model_state, f, ensure_ascii=False, indent=2)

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
        "summary": summary,
        "improvementSuggestions": suggestions,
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

    write_markdown_review(report_entry, path=LATEST_REVIEW_MD_PATH)

    print(f"✅ {len(races_with_details)}レースの確定結果から検証＆思考回路の自動補正を完了しました！")
    print(
        f"  -> ◎連対率: {summary.get('honmeiIn2Rate', 0.0)}% / ◎3着内率: {summary.get('honmeiIn3Rate', 0.0)}% | "
        f"的中: {summary.get('totalHitCount', 0)}戦({summary.get('totalHitRate', 0.0)}%) "
        f"[馬単{summary.get('umatanHitCount', 0)}/{summary.get('umatanTotalCount', 0)}・3連複{summary.get('sanrenpukuHitCount', 0)}/{summary.get('sanrenpukuTotalCount', 0)}] / "
        f"惜敗: {summary.get('nearMissCount', 0)}戦"
    )
    print(f"  -> 再予想一致率(◎○▲の3着内): {b_top3}% → {a_top3}% / 1着馬カバー率: {b_win}% → {a_win}%")
    print(f"  -> パラメータ補正量: {json.dumps(weight_deltas, ensure_ascii=False)}")
    if new_vb:
        print(f"  -> 会場別トラックバイアス(＋前残り/－差し): {json.dumps(new_vb, ensure_ascii=False)}")
    print("  --- システム改善提案 ---")
    for s in suggestions:
        print(f"  ・{s}")
    print("  --- レース別の整合性・評価ミス診断 ---")
    for d in race_diagnostics:
        miss_txt = f" | 漏れ馬:{', '.join(m['label'] for m in d['missedTop3'])}" if d["missedTop3"] else ""
        print(f"  [{d['race']}] ({d['buyType']}) {d['betOutcome']} | 買い目{d['coveredNums']} vs 結果{d['actualTop3']} | ◎:{d['honmei']} | 要因: {' / '.join(d['gapReasons'])}{miss_txt}")


if __name__ == "__main__":
    main()
