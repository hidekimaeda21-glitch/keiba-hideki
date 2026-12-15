import os
import sys
import re
import json
import time
import math
import subprocess
import datetime
from bs4 import BeautifulSoup
import requests

# scripts/scoring_engine.py を実行ディレクトリに関わらず確実に読み込む
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from scoring_engine import (
    ALL_JRA_VENUES,
    DEFAULT_MODEL_WEIGHTS,
    HORSE_FEATURES_PATH,
    MODEL_WEIGHTS_PATH,
    audit_race_zero_overlap,
    calc_video_qualitative_bonus,
    evaluate_race_components,
    load_model_weights_state,
    norm_horse_name,
    simulate_race_from_scores,
)

JST = datetime.timezone(datetime.timedelta(hours=9))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

VENUE_MAP = {
    "01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
    "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"
}

WEEKDAY_JP = ["月", "火", "水", "木", "金", "土", "日"]

PREDICTIONS_ARCHIVE_PATH = "data/predictions_archive.json"

# 購入対象の最低信頼度スコア
MIN_BUY_SCORE_LATE = 85    # 9〜12R: A+ランク85点以上（3連複1頭軸F・2頭軸F対象）
MIN_BUY_SCORE_EARLY = 90   # 1〜8R:  Sランク（90点以上）のみ表示＆購入対象

# 海外主要競馬場・海外重賞キーワード
OVERSEAS_KEYWORDS = (
    "アスコット", "ヨーク", "ニューマ", "エプソム", "グッドウ", "サンダウ", "ドンカス",
    "ロンシャン", "パリロン", "シャンティ", "サンクル", "ドーヴィ", "カラ", "レパーズ",
    "メイダン", "ドバイ", "キングア", "サウジ", "リヤド", "シャティ", "香港", "ハッピー",
    "デルマー", "チャーチ", "サンタア", "キーンラ", "ベルモン", "サラトガ", "ブリーダー",
    "ランドウ", "フレミン", "コーフィ", "ムーニー", "ローズヒ", "豪", "英", "仏", "愛", "米", "独", "首", "沙"
)


def is_buy_target_race(r_num, conf_score, is_insufficient_data=False):
    if is_insufficient_data:
        return False
    rn = int(r_num or 0)
    sc = int(conf_score or 0)
    if rn <= 8:
        return sc >= MIN_BUY_SCORE_EARLY
    return sc >= MIN_BUY_SCORE_LATE


def _count_sanrenpuku_formation_combos(col1, col2, col3):
    """3連複フォーメーション（1列目-2列目-3列目）の重複なし組み合わせ数を正確に算出する"""
    seen = set()
    for a in col1:
        for b in col2:
            for c in col3:
                if len({a, b, c}) == 3:
                    seen.add(tuple(sorted((a, b, c))))
    return len(seen)


def _is_overseas_run(p_txt):
    t = str(p_txt or "")
    return any(kw in t for kw in OVERSEAS_KEYWORDS)


def _extract_venue_from_text(p_txt):
    t = str(p_txt or "")
    for v_cand in ALL_JRA_VENUES:
        if v_cand in t:
            return v_cand
    return ""


def _infer_past_class_base(p_txt, fallback_base=66.0):
    t = str(p_txt or "")
    is_overseas = _is_overseas_run(t)
    if re.search(r"(?<![A-Za-z])(G1|GI|Jpn1|JpnI)(?![I1-3])", t) or "ジャパンC" in t or "天皇賞" in t or "有馬記念" in t or "宝塚記念" in t or "日本ダービー" in t or "菊花賞" in t or "皐月賞" in t or "オークス" in t or "桜花賞" in t or "秋華賞" in t or "安田記念" in t or "マイルCS" in t or "スプリンターズ" in t or "高松宮記念" in t or "フェブラリー" in t or "チャンピオンズC" in t:
        return 91.5 if is_overseas else 89.2
    if re.search(r"(?<![A-Za-z])(G2|GII|Jpn2|JpnII)(?![I1-3])", t):
        return 85.8 if is_overseas else 84.5
    if re.search(r"(?<![A-Za-z])(G3|GIII|Jpn3|JpnIII)(?![I1-3])", t):
        return 80.0 if is_overseas else 80.5
    if re.search(r"(\(L\)|リステッド|\(OP\)|オープン|OP\b)", t):
        return 77.5
    if "3勝" in t or "1600万" in t:
        return 72.5
    if "2勝" in t or "1000万" in t:
        return 67.0
    if "1勝" in t or "500万" in t:
        return 61.5
    if "未勝利" in t or "新馬" in t:
        return 55.0
    if re.search(r"[ァ-ヶ一-龥]+S\b|[ァ-ヶ一-龥]+ステークス", t):
        return max(71.5, min(77.5, fallback_base))
    if re.search(r"[ァ-ヶ一-龥]+特別|[ァ-ヶ一-龥]+賞", t):
        return max(61.5, min(71.0, fallback_base - 1.0))
    return fallback_base


def _infer_current_race_class_base(race_name, data02_txt="", r_num=10):
    combined = f"{race_name} {data02_txt}"
    if re.search(r"(?<![A-Za-z])(G1|GI)(?![I1-3])", combined) or any(
        k in combined for k in ("ジャパンC", "有馬記念", "天皇賞", "宝塚記念", "ダービー", "菊花賞", "皐月賞", "桜花賞", "オークス", "秋華賞", "マイルCS", "安田記念", "高松宮記念", "スプリンターズ", "フェブラリー", "チャンピオンズC", "エリザベス", "大阪杯", "NHKマイル", "ヴィクトリア", "ホープフル", "朝日杯", "阪神JF")
    ):
        return 88.5
    if re.search(r"(?<![A-Za-z])(G2|GII)(?![I1-3])", combined):
        return 84.0
    if re.search(r"(?<![A-Za-z])(G3|GIII)(?![I1-3])", combined):
        return 81.5
    if "オープン" in combined or "(L)" in combined or "リステッド" in combined or "(OP)" in combined:
        return 77.5
    if "3勝" in combined or "３勝" in combined:
        return 72.5
    if "2勝" in combined or "２勝" in combined:
        return 67.0
    if "1勝" in combined or "１勝" in combined:
        return 61.5
    if "未勝利" in combined or "新馬" in combined:
        return 55.0
    if int(r_num or 10) >= 11:
        return 77.0
    if int(r_num or 10) == 10:
        return 70.0
    if int(r_num or 10) == 9:
        return 65.0
    return 58.0


def _default_tier_stats():
    return {
        "totalBets": 0,
        "hitCount": 0,
        "hitRate": None,
        "recoveryRate": None,
        "totalInvestment": 0,
        "totalReturn": 0,
    }


def _first_not_none(d, keys, default=0):
    for k in keys:
        if k in d and d[k] is not None and d[k] != "":
            return d[k]
    return default


def load_horse_features(path=HORSE_FEATURES_PATH):
    if not os.path.exists(path):
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({}, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"horse_features init skip: {e}")
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return {}
        normalized = {}
        for k, v in raw.items():
            if isinstance(v, dict):
                normalized[norm_horse_name(k)] = v
        print(f"  -> 馬別定性DB読み込み完了: {len(normalized)}頭 ({path})")
        return normalized
    except Exception as e:
        print(f"horse_features load warning ({path}): {e}")
        return {}


def load_model_weights(path=MODEL_WEIGHTS_PATH):
    """共通エンジン（scoring_engine.py）経由で重複ゼロ6重みパラメータを読み込む"""
    state = load_model_weights_state(path=path)
    if not os.path.exists(path):
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    weights = state["weights"]
    venue_bias = state["venueBias"]
    print(f"  -> 学習済み思考回路パラメータ読み込み完了(重複ゼロ6項目): {weights}")
    return weights, venue_bias


def upsert_horse_feature(
    horse_name,
    traffic_disadvantage=0,
    corner_radius=1.0,
    finish_effort=0.0,
    video_bonus=None,
    memo="",
    trouble_flags=None,
    excuse_dates=None,
    path=HORSE_FEATURES_PATH,
):
    db = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    db = loaded
        except Exception:
            db = {}

    key = norm_horse_name(horse_name)
    flags = sorted(set(trouble_flags or []))
    entry = {
        "traffic_disadvantage": int(traffic_disadvantage),
        "corner_radius": float(corner_radius),
        "finish_effort": float(finish_effort),
        "trouble_flags": flags,
        "blocked_in_straight": "blocked_in_straight" in flags,
        "interference": "interference" in flags,
        "excuse_dates": list(excuse_dates or []),
        "memo": str(memo or "").strip(),
        "updated_at": datetime.datetime.now(JST).strftime("%Y-%m-%d"),
    }
    if video_bonus is not None:
        entry["video_bonus"] = round(min(4.0, max(-1.5, float(video_bonus))), 2)
    else:
        entry["video_bonus"] = calc_video_qualitative_bonus(entry)[0]

    db[key] = entry
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    return entry


def save_predictions_archive(schedule_days, path=PREDICTIONS_ARCHIVE_PATH):
    """答え合わせ（update_stats.py）＆自動学習（calibrate_weights.py）用に重複ゼロ内訳込みで保存"""
    existing = []
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    existing = loaded
        except Exception:
            existing = []

    arc_map = {str(item.get("raceId")): item for item in existing if isinstance(item, dict) and item.get("raceId")}

    for day in (schedule_days or []):
        d_str = str(day.get("date", ""))
        d_iso = f"{d_str[:4]}-{d_str[4:6]}-{d_str[6:8]}" if len(d_str) == 8 else ""
        for r in day.get("races", []):
            rid = str(r.get("raceId", ""))
            if not rid:
                continue
            r_num = r.get("rNum", 0)
            c_sc = r.get("confidenceScore", 0)
            is_insuff = bool(r.get("isInsufficientData", False))
            arc_map[rid] = {
                "schemaVersion": "2.1-zero-overlap",
                "raceId": rid,
                "raceDate": d_iso,
                "venue": r.get("venue", ""),
                "rNum": r_num,
                "raceName": r.get("raceName", ""),
                "shortRaceName": r.get("shortRaceName", ""),
                "course": r.get("course", ""),
                "baba": r.get("baba", "良"),
                "weather": r.get("weather", "晴"),
                "paceLabel": r.get("paceLabel", "平均ミドルペース"),
                "raceAvgBase": r.get("raceAvgBase", 68.0),
                "venueBiasKey": r.get("venueBiasKey", ""),
                "confidence": r.get("confidence", ""),
                "confidenceScore": c_sc,
                "isAxisAligned": bool(r.get("isAxisAligned", False)),
                "isInsufficientData": is_insuff,
                "axisPromotedByStability": False,
                "isBuyTarget": is_buy_target_race(r_num, c_sc, is_insufficient_data=is_insuff),
                "aiBuy": r.get("aiBuy", ""),
                "budget": r.get("budget", 0),
                "horses": [
                    {
                        "num": h.get("num"),
                        "name": h.get("name"),
                        "mark": h.get("markJemi") or h.get("mark") or "-",
                        "markJemi": h.get("markJemi") or h.get("mark") or "-",
                        "waku": h.get("waku", 4),
                        "style": h.get("style", "先行"),
                        "absIndex": h.get("absIndex", h.get("indexScore", 70.0)),
                        "indexScore": h.get("indexScore", 70.0),
                        "totalScore": round(float(h.get("totalScore", 70.0)), 2),
                        "axisStabilityScore": h.get("axisStabilityScore", 5.0),
                        "stretchScore": h.get("stretchScore", 5.0),
                        "paceAdj": h.get("paceAdj", 0.0),
                        "simPlaceRate": h.get("simPlaceRate", 20.0),
                        "scoreComponents": h.get("scoreComponents", {}),
                        "scoreBreakdown": h.get("scoreBreakdown", {}),
                    }
                    for h in r.get("horses", [])
                ],
            }

    sorted_items = sorted(arc_map.values(), key=lambda x: str(x.get("raceId", "")), reverse=True)[:300]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sorted_items, f, ensure_ascii=False, indent=2)


def restore_historical_json_from_git():
    found_stats = None
    found_today = None
    for target_file in ("data/stats.json", "stats.json", "data/today.json", "today.json"):
        try:
            commits = subprocess.check_output(
                ["git", "log", "--format=%H", "-n", "100", "--", target_file],
                stderr=subprocess.DEVNULL
            ).decode("utf-8").strip().splitlines()
            for sha in commits[2:]:
                try:
                    raw = subprocess.check_output(
                        ["git", "show", f"{sha}:{target_file}"],
                        stderr=subprocess.DEVNULL
                    ).decode("utf-8", errors="ignore")
                    d = json.loads(raw)
                    if not isinstance(d, dict):
                        continue
                    cand = d.get("stats") if "stats" in d else d
                    if isinstance(cand, dict) and ("markStats" in cand or "hitDetails" in cand or "allBetRaces" in cand):
                        if not found_stats:
                            found_stats = cand
                        if "races" in d and len(d.get("races", [])) > 0 and not found_today:
                            found_today = d
                        if found_stats and found_today:
                            return found_today, found_stats
                except Exception:
                    continue
        except Exception:
            continue
    return found_today, found_stats


def restore_last_valid_today_from_git():
    today_code = datetime.datetime.now(JST).strftime("%Y%m%d")

    for target_file in ("data/today.json", "today.json"):
        if os.path.exists(target_file):
            try:
                with open(target_file, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict) and len(d.get("races", [])) > 0:
                    s_days = d.get("scheduleDays") or []
                    d_code = str(s_days[0].get("date", "")) if s_days else ""
                    if d_code and len(d_code) == 8 and d_code <= today_code:
                        return d
            except Exception:
                pass

    for target_file in ("data/today.json", "today.json"):
        try:
            commits = subprocess.check_output(
                ["git", "log", "--format=%H", "-n", "40", "--", target_file],
                stderr=subprocess.DEVNULL
            ).decode("utf-8").strip().splitlines()
            for sha in commits:
                try:
                    raw = subprocess.check_output(
                        ["git", "show", f"{sha}:{target_file}"],
                        stderr=subprocess.DEVNULL
                    ).decode("utf-8", errors="ignore")
                    d = json.loads(raw)
                    if not isinstance(d, dict) or len(d.get("races", [])) == 0:
                        continue
                    s_days = d.get("scheduleDays") or []
                    d_code = str(s_days[0].get("date", "")) if s_days else ""
                    if d_code and len(d_code) == 8 and d_code > today_code:
                        continue
                    return d
                except Exception:
                    continue
        except Exception:
            continue
    return None


def patch_index_html_defaults(mark_rows):
    if not os.path.exists("index.html"):
        return
    try:
        with open("index.html", "r", encoding="utf-8") as f:
            html = f.read()

        orig_html = html
        for sym, eng, jp, full_lbl, r_val, h_val, t_val in mark_rows:
            pattern = re.compile(
                rf"({re.escape(sym)}\s*{re.escape(jp)}.*?)(--%|(?:\d+\.\d+%))(.*?)(--/--|(?:\d+/\d+))",
                re.DOTALL
            )
            html, _ = pattern.subn(rf"\g<1>{r_val}%\g<3>{h_val}/{t_val}", html, count=1)

        if html != orig_html:
            with open("index.html", "w", encoding="utf-8") as f:
                f.write(html)
            print("  -> index.html の印別複勝圏内率の初期表示を最新数値に同期しました。")
    except Exception as e:
        print("index.html patch skip:", e)


def build_complete_stats():
    """実データ（data/stats.json）のみから統計を構築（ハードコード固定履歴は廃止）"""
    local_stats = {}
    for p in ("data/stats.json", "stats.json"):
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                local_stats = d.get("stats", d) if isinstance(d, dict) else {}
                break
            except Exception:
                pass

    base_stats = {}
    if isinstance(local_stats, dict) and local_stats:
        base_stats.update(local_stats)
    else:
        _, git_stats = restore_historical_json_from_git()
        if isinstance(git_stats, dict):
            for k, v in git_stats.items():
                if v not in (None, [], {}, ""):
                    base_stats[k] = v

    total_bets = int(_first_not_none(base_stats, ("totalBets", "totalRaces", "total_bets"), 0))
    hit_count = int(_first_not_none(base_stats, ("hitCount", "hits", "hit_count"), 0))
    total_inv = int(_first_not_none(base_stats, ("totalInvestment", "totalCost", "invest"), total_bets * 1000))
    total_ret = int(_first_not_none(base_stats, ("totalReturn", "totalPayout", "payout"), 0))

    raw_hit_rate = _first_not_none(base_stats, ("hitRate",), None)
    hit_rate = round(float(raw_hit_rate), 1) if raw_hit_rate is not None else (
        round((hit_count / total_bets) * 100.0, 1) if total_bets > 0 else 0.0
    )

    raw_rec_rate = _first_not_none(base_stats, ("recoveryRate", "roi"), None)
    rec_rate = round(float(raw_rec_rate), 1) if raw_rec_rate is not None else (
        round((total_ret / total_inv) * 100.0, 1) if total_inv > 0 else 0.0
    )

    b_plus_stats = base_stats.get("bPlusStats")
    if not isinstance(b_plus_stats, dict):
        b_plus_stats = _default_tier_stats()

    a_plus_stats = base_stats.get("aPlusStats")
    if not isinstance(a_plus_stats, dict):
        a_plus_stats = _default_tier_stats()

    s_stats = base_stats.get("sStats")
    if not isinstance(s_stats, dict):
        s_stats = _default_tier_stats()

    mark_defs = [
        ("◎", "honmei", "本命", "◎ 本命"),
        ("○", "taikou", "対抗", "○ 対抗"),
        ("▲", "tanana", "単穴", "▲ 単穴"),
        ("☆", "ana",    "穴",   "☆ 穴"),
        ("△", "renka",  "連下", "△ 連下"),
    ]

    old_ms = base_stats.get("markStats") or base_stats.get("mark_stats") or {}
    mark_stats_dict = {}
    mark_stats_list = []
    synced_mark_rows = []

    for idx, (sym, eng, jp, full_lbl) in enumerate(mark_defs):
        src = {}
        if isinstance(old_ms, dict):
            src = old_ms.get(sym) or old_ms.get(eng) or old_ms.get(jp) or old_ms.get(full_lbl) or {}
        elif isinstance(old_ms, list) and idx < len(old_ms) and isinstance(old_ms[idx], dict):
            src = old_ms[idx]

        t_val = int(_first_not_none(src, ("total", "races", "totalBets"), 0))
        h_raw = _first_not_none(src, ("hit", "hits", "in3", "top3"), None)
        if h_raw is None:
            cnt_v = src.get("count")
            h_val = int(cnt_v) if str(cnt_v).isdigit() else 0
        else:
            h_val = int(h_raw)

        r_raw = _first_not_none(src, ("rate", "placeRate", "fukushoRate", "in3Rate", "hitRate"), None)
        if r_raw is not None:
            r_val = round(float(r_raw), 1)
        else:
            r_val = round((h_val / t_val) * 100.0, 1) if t_val > 0 else 0.0

        ratio_str = f"{h_val}/{t_val}"

        entry = dict(src) if isinstance(src, dict) else {}
        entry.update({
            "mark": sym,
            "symbol": sym,
            "key": eng,
            "name": jp,
            "label": full_lbl,
            "rate": r_val,
            "placeRate": r_val,
            "fukushoRate": r_val,
            "in3Rate": r_val,
            "showRate": r_val,
            "top3Rate": r_val,
            "hitRate": r_val,
            "percent": r_val,
            "hit": h_val,
            "hits": h_val,
            "in3": h_val,
            "top3": h_val,
            "win": h_val,
            "count": h_val,
            "total": t_val,
            "races": t_val,
            "totalBets": t_val,
            "trials": t_val,
            "countText": ratio_str,
            "text": ratio_str,
            "detail": ratio_str,
            "sub": ratio_str,
            "ratio": ratio_str
        })
        mark_stats_dict[sym] = entry
        mark_stats_dict[eng] = entry
        mark_stats_dict[jp] = entry
        mark_stats_dict[full_lbl] = entry
        mark_stats_list.append(entry)
        synced_mark_rows.append((sym, eng, jp, full_lbl, r_val, h_val, t_val))

    if any(row[6] > 0 for row in synced_mark_rows):
        patch_index_html_defaults(synced_mark_rows)

    final_mark_stats = mark_stats_list if isinstance(old_ms, list) else mark_stats_dict

    hit_details = base_stats.get("hitDetails") or base_stats.get("history") or []
    if not isinstance(hit_details, list):
        hit_details = []

    all_bet_races = base_stats.get("allBetRaces") or base_stats.get("results") or []
    if not isinstance(all_bet_races, list):
        all_bet_races = []

    stats_result = dict(base_stats)
    stats_result.update({
        "hitRate": hit_rate,
        "recoveryRate": rec_rate,
        "roi": rec_rate,
        "totalBets": total_bets,
        "totalRaces": total_bets,
        "total": total_bets,
        "racesCount": total_bets,
        "hitCount": hit_count,
        "hits": hit_count,
        "hitRaces": hit_count,
        "hitRacesText": f"{total_bets}戦 {hit_count}的中",
        "totalInvestment": total_inv,
        "totalCost": total_inv,
        "totalBetAmount": total_inv,
        "totalReturn": total_ret,
        "totalPayout": total_ret,
        "profit": total_ret - total_inv,
        "bPlusStats": b_plus_stats,
        "aPlusStats": a_plus_stats,
        "sStats": s_stats,
        "markStats": final_mark_stats,
        "markStatsList": mark_stats_list,
        "marks": mark_stats_dict,
        "markRates": mark_stats_dict,
        "hitDetails": hit_details,
        "allBetRaces": all_bet_races,
        "history": hit_details,
        "results": all_bet_races,
        "recentHits": hit_details
    })

    os.makedirs("data", exist_ok=True)
    for sp in ("data/stats.json", "stats.json"):
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(stats_result, f, ensure_ascii=False, indent=2)

    return stats_result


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


def fetch_jra_official_win5_schedule():
    url = "https://www.jra.go.jp/kouza/win5/info/racelist.html"
    html = fetch_html(url, default_enc="cp932")
    if not html:
        print("  -> JRA公式WIN5一覧取得失敗（フォールバックへ）")
        return {}

    soup = BeautifulSoup(html, "html.parser")
    win5_by_md = {}
    for tr in soup.select("table tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.select("th, td")]
        if len(cells) < 7:
            continue
        m_date = re.search(r"(\d{1,2})月\s*(\d{1,2})日", cells[0])
        if not m_date:
            continue
        month, day = int(m_date.group(1)), int(m_date.group(2))
        targets = []
        for cell in cells[2:7]:
            m_r = re.search(r"(札幌|函館|福島|新潟|東京|中山|中京|京都|阪神|小倉)\s*(\d{1,2})R", cell)
            if m_r:
                targets.append((m_r.group(1), int(m_r.group(2))))
        if len(targets) == 5:
            win5_by_md[(month, day)] = targets

    print(f"  -> JRA公式WIN5日程取得完了: {len(win5_by_md)}日分")
    return win5_by_md


def fetch_official_kaisai_dates(cand_dates, jra_win5_by_md=None):
    official_dates = set()
    ym_pairs = sorted({(int(d[:4]), int(d[4:6])) for d in cand_dates if len(d) == 8})

    for y, m in ym_pairs:
        cal_url = f"https://race.netkeiba.com/top/calendar.html?year={y}&month={m}"
        html = fetch_html(cal_url, default_enc="euc_jp")
        if html:
            found = re.findall(r"kaisai_date=(\d{8})", html)
            for fd in found:
                official_dates.add(fd)

    if jra_win5_by_md:
        for d in cand_dates:
            if len(d) == 8:
                md = (int(d[4:6]), int(d[6:8]))
                if md in jra_win5_by_md:
                    official_dates.add(d)

    if not official_dates:
        for d in cand_dates:
            if len(d) != 8:
                continue
            y, mm, dd = d[:4], d[4:6], d[6:8]
            jra_day_url = f"https://www.jra.go.jp/keiba/calendar{y}/{y}/{mm}/{mm}{dd}.html"
            html = fetch_html(jra_day_url, default_enc="cp932", retries=1)
            if html and ("競馬番組" in html or "レース" in html):
                official_dates.add(d)

    print(f"  -> 公式開催日チェック完了: 候補{len(cand_dates)}日中 {len([d for d in cand_dates if d in official_dates])}日が開催日")
    return official_dates


def get_target_dates():
    now = datetime.datetime.now(JST)
    wd = now.weekday()
    if wd == 5:
        if now.hour >= 17:
            dates = [now + datetime.timedelta(days=1), now + datetime.timedelta(days=2)]
        else:
            dates = [now, now + datetime.timedelta(days=1), now + datetime.timedelta(days=2)]
    elif wd == 6:
        if now.hour >= 17:
            dates = [now + datetime.timedelta(days=1), now + datetime.timedelta(days=6), now + datetime.timedelta(days=7)]
        else:
            dates = [now, now + datetime.timedelta(days=1)]
    elif wd == 0 and now.hour < 17:
        days_to_sat = (5 - wd) % 7
        sat = now + datetime.timedelta(days=days_to_sat)
        dates = [now, sat, sat + datetime.timedelta(days=1)]
    else:
        days_to_sat = (5 - wd) % 7
        sat = now + datetime.timedelta(days=days_to_sat)
        sun = sat + datetime.timedelta(days=1)
        mon = sat + datetime.timedelta(days=2)
        dates = [sat, sun, mon]
    return [d.strftime("%Y%m%d") for d in dates]


def discover_all_target_days(jra_win5_by_md=None):
    cand_dates = get_target_dates()
    official_dates = fetch_official_kaisai_dates(cand_dates, jra_win5_by_md=jra_win5_by_md)

    day_groups = []
    seen_dates = set()
    seen_race_ids = set()

    for d_str in cand_dates:
        if d_str in seen_dates:
            continue
        seen_dates.add(d_str)

        if official_dates and d_str not in official_dates:
            print(f"  -> {d_str}: 非開催日のためスキップ")
            continue

        list_url = f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={d_str}"
        html = fetch_html(list_url, default_enc="utf-8")
        if not html:
            print(f"  -> race_list_sub empty for {d_str}")
            continue

        r_ids = re.findall(r"race_id=(\d{12})", html)
        unique_ids = sorted(list(set(r_ids)))

        fresh_ids = [rid for rid in unique_ids if rid not in seen_race_ids]
        if not fresh_ids:
            print(f"  -> {d_str}: 別日レース重複のみのため非開催日扱いでスキップ")
            continue

        all_ids = [rid for rid in fresh_ids if 1 <= int(rid[-2:]) <= 12]

        for rid in fresh_ids:
            seen_race_ids.add(rid)

        print(f"  -> {d_str}: 1R〜12R 全{len(all_ids)}レースを検出")
        if all_ids:
            day_groups.append((d_str, all_ids))

    return day_groups


def fetch_all_official_win5_sets():
    win5_sets = []
    urls = [
        "https://race.netkeiba.com/top/win5.html",
        "https://race.netkeiba.com/top/win5.html?idx=0",
        "https://race.netkeiba.com/top/win5.html?idx=1",
        "https://race.netkeiba.com/top/win5.html?idx=2",
    ]
    for url in urls:
        html = fetch_html(url, default_enc="euc_jp")
        if not html:
            continue
        found = re.findall(r"race_id=(\d{12})", html)
        unique_ordered = []
        for rid in found:
            if rid not in unique_ordered:
                unique_ordered.append(rid)
        if len(unique_ordered) >= 5:
            cand_set = unique_ordered[:5]
            if cand_set not in win5_sets:
                win5_sets.append(cand_set)
    return win5_sets


def _extract_sex_age(tr_el):
    barei_el = tr_el.select_one("td.Barei, td[class*='Barei'], .Barei")
    if barei_el:
        m = re.search(r"(牡|牝|セ|せん)\s*(\d{1,2})", barei_el.get_text(" ", strip=True))
        if m:
            sex = "セ" if m.group(1) == "せん" else m.group(1)
            return f"{sex}{m.group(2)}"
    for td_el in tr_el.select("td"):
        txt = td_el.get_text(strip=True)
        m = re.match(r"^(牡|牝|セ|せん)\s*(\d{1,2})$", txt)
        if m:
            sex = "セ" if m.group(1) == "せん" else m.group(1)
            return f"{sex}{m.group(2)}"
    m = re.search(r"(牡|牝|セ)\s*(\d{1,2})", tr_el.get_text(" ", strip=True))
    if m:
        return f"{m.group(1)}{m.group(2)}"
    return ""


def _extract_weight(tr_el):
    for td_el in tr_el.select("td"):
        txt = td_el.get_text(strip=True)
        if re.match(r"^\d{2}\.\d$", txt):
            val = float(txt)
            if 48.0 <= val <= 64.0:
                return val
    return 56.0


def _extract_corner_pass(p_txt):
    for m in re.finditer(r"(?<![0-9./-])(\d{1,2}(?:-\d{1,2}){1,3})(?![0-9./-])", str(p_txt or "")):
        parts = [int(x) for x in m.group(1).split("-")]
        if all(1 <= x <= 18 for x in parts):
            return parts[0], parts[-1], m.group(1)
    return 0, 0, ""


def _build_real_past3_entry(p_td, idx, p_txt, rank_num, pass_str, agari_val):
    d1_el = p_td.select_one(".Data01")
    d2_el = p_td.select_one(".Data02")
    d3_el = p_td.select_one(".Data03")
    d5_el = p_td.select_one(".Data05")

    date_venue = ""
    if d1_el:
        d1_spans = d1_el.select("span")
        if d1_spans:
            date_venue = d1_spans[0].get_text(" ", strip=True)
        else:
            date_venue = re.sub(r"\s+\d{1,2}$", "", d1_el.get_text(" ", strip=True)).strip()
    if not date_venue:
        m_dv = re.search(r"(\d{4}\.\d{2}\.\d{2}\s*[^\s\d]+)", p_txt)
        date_venue = m_dv.group(1) if m_dv else ""

    race_name = ""
    if d2_el:
        race_name = re.sub(r"\s+", " ", d2_el.get_text(" ", strip=True))
    if not race_name:
        race_name = p_txt[:24]

    condition = ""
    if d5_el:
        condition = re.sub(r"\s+", " ", d5_el.get_text(" ", strip=True))
    else:
        m_c = re.search(r"((?:芝|ダ|障)\s*\d{3,4}[^\s]*(?:\s*\d:\d{2}\.\d)?(?:\s*[良稍重不])?)", p_txt)
        condition = m_c.group(1) if m_c else ""

    detail_parts = []
    if d3_el:
        d3_txt = re.sub(r"\s+", " ", d3_el.get_text(" ", strip=True))
        if d3_txt:
            detail_parts.append(d3_txt)
    if pass_str:
        detail_parts.append(f"通過:{pass_str}")
    if agari_val > 0:
        detail_parts.append(f"上り{agari_val:.1f}")

    return {
        "label": f"{idx}走前",
        "dateVenue": date_venue,
        "raceName": race_name,
        "rank": f"{rank_num}着" if rank_num > 0 else "-",
        "condition": condition,
        "detail": " / ".join(detail_parts) if detail_parts else p_txt[:60],
    }


def parse_shutuba_page(race_id, race_date_str=""):
    url_basic = f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}"
    html = fetch_html(url_basic, default_enc="euc_jp")

    url_past = f"https://race.netkeiba.com/race/shutuba_past.html?race_id={race_id}"
    html_past = fetch_html(url_past, default_enc="euc_jp")

    if not html or "HorseList" not in html:
        html = html_past

    if not html:
        return None

    soup = BeautifulSoup(html, "html.parser")

    v_code = race_id[4:6]
    venue_base = VENUE_MAP.get(v_code, "京都")
    r_num = int(race_id[-2:])

    r_name_el = soup.select_one(".RaceName")
    race_name = r_name_el.get_text(strip=True) if r_name_el else f"{r_num}R"
    race_name = re.sub(r"[\r\n\t]+", "", race_name).strip()

    r_data01 = soup.select_one(".RaceData01")
    data01_txt = r_data01.get_text(" ", strip=True) if r_data01 else ""

    r_data02 = soup.select_one(".RaceData02")
    data02_txt = r_data02.get_text(" ", strip=True) if r_data02 else ""

    current_class_base = _infer_current_race_class_base(race_name, data02_txt, r_num)
    is_handicap = ("ハンデ" in data02_txt) or ("ハンデ" in race_name)

    m_time = re.search(r"(\d{1,2}:\d{2})\s*発走", data01_txt)
    start_time = m_time.group(1) if m_time else f"{9 + r_num // 2}:{(r_num % 2) * 30 + 15:02d}"

    m_course = re.search(r"(芝|ダ|障)[^\d]*(\d{3,4}m)", data01_txt)
    course_str = f"{m_course.group(1)}{m_course.group(2)}" if m_course else "芝1600m"

    m_baba_today = re.search(r"馬場[:：]?\s*(良|稍|重|不)", data01_txt)
    if not m_baba_today:
        m_baba_today = re.search(r"\s(良|稍|重|不)(?:\s|$)", data01_txt)
    baba_today = m_baba_today.group(1) if m_baba_today else "良"

    m_weather = re.search(r"天候[:：]?\s*(晴|曇|小雨|雨|小雪|雪)", data01_txt)
    weather_today = m_weather.group(1) if m_weather else "晴"

    past_map = {}
    if html_past and ("Shutuba_Past5_Table" in html_past or "HorseList" in html_past or "Past" in html_past):
        soup_past = BeautifulSoup(html_past, "html.parser")
        past_rows = soup_past.select("table.Shutuba_Past5_Table tbody tr, table.Shutuba_Past5_Table tr, tr.HorseList")
        for ptr in past_rows:
            p_name_el = ptr.select_one(".Horse02 a, .HorseName a, .Horse_Name a, .HorseName, .Horse_Info a")
            p_name = p_name_el.get_text(strip=True) if p_name_el else ""
            p_name_key = norm_horse_name(p_name)
            if not p_name_key:
                continue
            p_sex_age = _extract_sex_age(ptr)
            p_runs = []
            p_past3 = []
            c_pos = []
            for p_td in ptr.select("td.Past")[:5]:
                p_txt = p_td.get_text(" ", strip=True)
                if not p_txt or len(p_txt) < 6:
                    continue

                rank_num = 0
                rank_el = p_td.select_one(".Num")
                if rank_el and rank_el.get_text(strip=True).isdigit():
                    rank_num = int(rank_el.get_text(strip=True))
                else:
                    d1_spans = p_td.select(".Data01 span")
                    if len(d1_spans) >= 2 and d1_spans[1].get_text(strip=True).isdigit():
                        rank_num = int(d1_spans[1].get_text(strip=True))

                m_dist = re.search(r"(芝|ダ|障)\s*(\d{3,4})", p_txt)
                is_dirt_run = (m_dist.group(1) == "ダ") if m_dist else ("ダ" in p_txt)
                dist_val = int(m_dist.group(2)) if m_dist else 0

                m_baba = re.search(r"(良|稍|重|不)", p_txt)
                baba_val = m_baba.group(1) if m_baba else "良"

                m_time_run = re.search(r"(\d):(\d{2}\.\d)", p_txt)
                time_sec = round(int(m_time_run.group(1)) * 60 + float(m_time_run.group(2)), 1) if m_time_run else 0.0

                m_agari = re.search(r"\((\d{2}\.\d)\)", p_txt)
                agari_val = float(m_agari.group(1)) if m_agari else 0.0

                m_margin = re.search(r"\((-?\d\.\d)\)", p_txt)
                has_margin = m_margin is not None
                margin_val = float(m_margin.group(1)) if m_margin else 0.0

                pass1_val, pass4_val, pass_str = _extract_corner_pass(p_txt)
                if pass1_val > 0:
                    c_pos.append(pass1_val)

                is_overseas = _is_overseas_run(p_txt)
                class_base = _infer_past_class_base(p_txt, fallback_base=current_class_base)

                m_pdate = re.search(r"(\d{4})\.(\d{2})\.(\d{2})", p_txt)
                run_date_str = f"{m_pdate.group(1)}-{m_pdate.group(2)}-{m_pdate.group(3)}" if m_pdate else ""
                run_venue = _extract_venue_from_text(p_txt)
                is_hinba_only_run = ("牝" in p_txt and ("限定" in p_txt or "牝)" in p_txt or "(牝" in p_txt))
                is_steep_hill_run = run_venue in ("中山", "阪神", "中京")

                p_runs.append({
                    "rank": rank_num if rank_num > 0 else 6,
                    "venue": run_venue,
                    "dist": dist_val,
                    "isDirt": is_dirt_run,
                    "baba": baba_val,
                    "timeSec": time_sec,
                    "agari": agari_val,
                    "margin": margin_val,
                    "hasMargin": has_margin,
                    "pass1": pass1_val,
                    "pass4": pass4_val,
                    "passStr": pass_str,
                    "isOverseas": is_overseas,
                    "classBase": class_base,
                    "dateStr": run_date_str,
                    "isHinbaOnly": is_hinba_only_run,
                    "isSteepHill": is_steep_hill_run,
                    "summary": p_txt[:60]
                })

                if len(p_past3) < 3:
                    p_past3.append(
                        _build_real_past3_entry(p_td, len(p_past3) + 1, p_txt, rank_num, pass_str, agari_val)
                    )

            if p_runs or p_sex_age:
                past_map[p_name_key] = {
                    "pastRuns": p_runs,
                    "past3Races": p_past3,
                    "corner_positions": c_pos,
                    "sexAge": p_sex_age
                }

    raw_rows_data = []
    seen_names = set()
    rows = soup.select("tr.HorseList")
    has_official_umaban = False

    for tr in rows:
        if "Cancel" in tr.get("class", []) or "除外" in tr.get_text() or "取消" in tr.get_text():
            continue

        name_el = tr.select_one(".HorseName a, .Horse_Name a, .HorseName")
        h_name = name_el.get_text(strip=True) if name_el else ""
        if not h_name or h_name in seen_names:
            continue
        seen_names.add(h_name)

        if len(raw_rows_data) >= 18:
            break

        uma_td = tr.select_one("td[class*='Umaban']")
        uma_txt = uma_td.get_text(strip=True) if uma_td else ""
        if uma_txt.isdigit() and 1 <= int(uma_txt) <= 18:
            umaban = int(uma_txt)
            has_official_umaban = True
        else:
            umaban = 0

        waku_td = tr.select_one("td[class*='Waku']")
        waku_txt = waku_td.get_text(strip=True) if waku_td else ""
        waku = int(waku_txt) if (waku_txt.isdigit() and 1 <= int(waku_txt) <= 8) else 0

        jockey_el = tr.select_one(".Jockey a, .Jockey")
        jockey = jockey_el.get_text(strip=True) if jockey_el else "未定"
        jockey = re.sub(r"[▲△☆◇★\s]+", "", jockey)[:4] or "未定"

        weight_kg = _extract_weight(tr)

        h_name_key = norm_horse_name(h_name)
        p_info = past_map.get(h_name_key, {"pastRuns": [], "past3Races": [], "corner_positions": [], "sexAge": ""})
        sex_age = _extract_sex_age(tr) or p_info.get("sexAge", "")

        raw_rows_data.append({
            "umaban": umaban,
            "waku": waku,
            "name": h_name,
            "sexAge": sex_age,
            "jockey": jockey,
            "weight": weight_kg,
            "pastRuns": p_info["pastRuns"],
            "past3Races": p_info.get("past3Races", []),
            "corner_positions": p_info["corner_positions"]
        })

    if len(raw_rows_data) < 5:
        return None

    # 枠順未確定（正式な馬番がない）のレースは仮馬番を振らずスキップ
    official_uma_cnt = sum(1 for item in raw_rows_data if 1 <= item["umaban"] <= 18)
    if (not has_official_umaban) or (official_uma_cnt < len(raw_rows_data)):
        print(f"  -> {race_id}: 枠順未確定（正式馬番なし）のためスキップ")
        return None

    horses = []
    for idx, item in enumerate(raw_rows_data, 1):
        umaban = item["umaban"] if 1 <= item["umaban"] <= 18 else idx
        waku = item["waku"] if 1 <= item["waku"] <= 8 else min(8, (umaban - 1) // 2 + 1)
        h_name = item["name"]

        c_pos = item["corner_positions"]
        if c_pos:
            avg_pos = sum(c_pos) / len(c_pos)
            if avg_pos <= 2.2:
                style = "逃げ"
            elif avg_pos <= 5.5:
                style = "先行"
            elif avg_pos <= 10.0:
                style = "差し"
            else:
                style = "追込"
        else:
            style = "差し"

        horses.append({
            "num": umaban,
            "number": umaban,
            "umaban": umaban,
            "waku": waku,
            "name": h_name,
            "sexAge": item.get("sexAge", ""),
            "jockey": item["jockey"],
            "weight": item.get("weight", 56.0),
            "odds": 0.0,
            "popularity": 0,
            "ev": 1.0,
            "style": style,
            "runningStyle": style,
            "pastRuns": item["pastRuns"],
            "past3Races": item.get("past3Races", [])
        })

    return {
        "raceId": race_id,
        "raceDate": race_date_str,
        "venue": venue_base,
        "venueBase": venue_base,
        "rNum": r_num,
        "raceNumber": r_num,
        "raceName": f"{r_num}R {race_name} ({course_str})",
        "shortRaceName": race_name,
        "course": course_str,
        "baba": baba_today,
        "weather": weather_today,
        "isHinbaRace": ("牝" in data02_txt),
        "isHandicap": is_handicap,
        "hasRealOdds": False,
        "classBase": current_class_base,
        "startTime": start_time,
        "horses": horses
    }


def calc_honest_confidence(
    horses,
    ranked,
    pace_pct,
    is_upset_race,
    race_name="",
    is_axis_aligned=False,
    is_axis_misaligned=False,
    is_insufficient_data=False,
):
    """
    第4層（信頼度判定専用）：オッズ一切不使用。
    重複ゼロの総合スコア差と、そこから導出した第4層シミュレーション勝率/複勝率・安定度で厳格判定する。
    """
    if not ranked:
        return "E", 10

    honmei = ranked[0]
    taikou = ranked[1] if len(ranked) > 1 else honmei
    tanana = ranked[2] if len(ranked) > 2 else taikou
    fourth = ranked[3] if len(ranked) > 3 else tanana
    sixth = ranked[5] if len(ranked) > 5 else fourth
    n_horses = len(horses)

    place_r1 = float(honmei.get("simPlaceRate", 30.0))
    win_r1 = float(honmei.get("simWinRate", 10.0))
    place_r2 = float(taikou.get("simPlaceRate", 25.0))
    place_r3 = float(tanana.get("simPlaceRate", 20.0))

    score = 26.0 + (place_r1 - 30.0) * 0.50 + (win_r1 - 10.0) * 0.35
    opp_place_avg = (place_r2 + place_r3) / 2.0
    score += max(-6.0, min(14.0, (opp_place_avg - 30.0) * 0.45))

    idx_gap_1_4 = float(honmei.get("indexScore", 70.0)) - float(fourth.get("indexScore", 70.0))
    tot_gap_1_4 = float(honmei.get("totalScore", 70.0)) - float(fourth.get("totalScore", 70.0))
    top3_avg_tot = (
        float(honmei.get("totalScore", 70.0))
        + float(taikou.get("totalScore", 70.0))
        + float(tanana.get("totalScore", 70.0))
    ) / 3.0
    top3_vs_6th = top3_avg_tot - float(sixth.get("totalScore", 70.0))

    score += max(-4.0, min(10.0, idx_gap_1_4 * 1.4))
    score += max(-5.0, min(12.0, top3_vs_6th * 1.8))

    if tot_gap_1_4 <= 2.5 or top3_vs_6th <= 2.2:
        score -= 22.0
    elif tot_gap_1_4 <= 4.5 or top3_vs_6th <= 3.8:
        score -= 10.0

    dom_pace_pct = max(pace_pct.get("high", 33), pace_pct.get("middle", 34), pace_pct.get("slow", 33))
    if dom_pace_pct >= 62:
        score += 4.0
    elif dom_pace_pct <= 42:
        score -= 7.0

    axis_adj_1 = float(honmei.get("axisAdj", 0.0))
    if axis_adj_1 <= -2.0:
        score -= 7.0
    elif axis_adj_1 <= -1.0:
        score -= 3.5

    axis_stab_1 = float(honmei.get("axisStabilityScore", 5.0))
    if is_axis_misaligned:
        score -= 5.0
    if axis_stab_1 <= 4.2:
        score -= 4.5

    stretch_1 = float(honmei.get("stretchScore", 5.0))
    stretch_2 = float(taikou.get("stretchScore", 5.0))
    if stretch_1 >= 6.8 and stretch_2 >= 6.0:
        score += 5.0
    elif stretch_1 >= 6.0:
        score += 2.0
    elif stretch_1 <= 4.0:
        score -= 8.0

    avg_past = sum(len(h.get("pastRuns", [])) for h in horses) / max(1, n_horses)
    top3_min_past = min(len(honmei.get("pastRuns", [])), len(taikou.get("pastRuns", [])), len(tanana.get("pastRuns", [])))
    if avg_past < 1.8 or top3_min_past < 2:
        score -= 18.0
    elif avg_past < 3.0:
        score -= 8.0

    if n_horses >= 16:
        score -= 6.0
    elif n_horses >= 14:
        score -= 3.0

    r_txt = str(race_name or "")
    if any(k in r_txt for k in ("新馬", "未勝利", "2歳", "２歳")):
        score -= 6.0

    if is_upset_race:
        score -= 5.0

    # キャリア浅馬が半数以上のレースは上限54点（Cランク以下）へ抑制
    if is_insufficient_data:
        score = min(score, 54.0)

    can_be_90plus = (
        (not is_insufficient_data)
        and place_r1 >= 65.0
        and win_r1 >= 25.0
        and opp_place_avg >= 42.0
        and top3_vs_6th >= 4.2
        and tot_gap_1_4 >= 4.8
        and avg_past >= 3.0
        and top3_min_past >= 3
        and stretch_1 >= 5.8
        and axis_adj_1 >= -0.8
        and axis_stab_1 >= 7.2
        and is_axis_aligned
        and (not is_axis_misaligned)
        and not any(k in r_txt for k in ("新馬", "未勝利"))
    )
    if not can_be_90plus:
        score = min(score, 89.0)

    can_be_85plus = (
        (not is_insufficient_data)
        and place_r1 >= 56.0
        and opp_place_avg >= 36.0
        and top3_vs_6th >= 3.2
        and avg_past >= 2.2
        and axis_stab_1 >= 5.0
    )
    if not can_be_85plus:
        score = min(score, 84.0)

    final_score = int(round(min(95.0, max(10.0, score))))

    if final_score >= 90:
        rank = "S"
    elif final_score >= 75:
        rank = "A"
    elif final_score >= 55:
        rank = "B"
    elif final_score >= 35:
        rank = "C"
    elif final_score >= 20:
        rank = "D"
    else:
        rank = "E"

    return rank, final_score


def evaluate_and_build_1000yen_strategy(race_data, horse_features=None, model_weights=None, venue_bias=None):
    horses = race_data["horses"]
    valid_horses = []
    used_nums = set()
    for idx, h in enumerate(horses, 1):
        n = h.get("num", idx)
        if not (1 <= n <= 18) or n in used_nums:
            for cand in range(1, 19):
                if cand not in used_nums:
                    n = cand
                    break
        h["num"] = n
        h["number"] = n
        h["umaban"] = n
        h["odds"] = 0.0
        h["popularity"] = 0
        h["ev"] = 1.0
        used_nums.add(n)
        valid_horses.append(h)
        if len(valid_horses) >= 18:
            break
    race_data["horses"] = valid_horses
    horses = valid_horses
    n_horses = len(horses)

    # キャリア浅馬（過去走3走未満）比率チェック
    shallow_cnt = sum(1 for h in horses if len(h.get("pastRuns", [])) < 3)
    shallow_ratio = shallow_cnt / max(1, n_horses)
    is_insufficient_data = (shallow_ratio >= 0.50)

    # =========================================================================
    # 第1層〜第3層（6項目完全独立）＆第4層安定度を共通エンジンで一括計算
    # =========================================================================
    eval_ctx = evaluate_race_components(
        race_data,
        horse_features=horse_features,
        model_weights=model_weights,
        venue_bias=venue_bias,
    )

    # 再発防止：内訳合計 == 総合スコア の自動検算を実行
    ok_audit, audit_msg = audit_race_zero_overlap(race_data)
    if not ok_audit:
        raise RuntimeError(f"Zero-overlap audit failed on {race_data.get('raceId')}: {audit_msg}")

    course_prof = eval_ctx["courseProf"]
    pace_ctx = eval_ctx["paceCtx"]
    bench = eval_ctx["benchmark"]
    pace_label = pace_ctx["paceLabel"]
    course_profile_label = course_prof["label"]
    front_cnt = pace_ctx["frontCount"]

    # =========================================================================
    # 第4層：確定済み totalScore からの展開試走1,000回（スコアへは絶対に足し戻さない）
    # =========================================================================
    sim_stats, pace_pct = simulate_race_from_scores(race_data, pace_ctx=pace_ctx, n_trials=1000)
    sim_summary = f"展開試走1,000回(ハイ{pace_pct['high']}%/平均{pace_pct['middle']}%/スロー{pace_pct['slow']}%)"

    raw_scores = [float(h["totalScore"]) for h in horses]
    mean_sc = sum(raw_scores) / max(1, len(raw_scores))
    raw_std = math.sqrt(sum((x - mean_sc) ** 2 for x in raw_scores) / max(1, len(raw_scores)))
    std_sc = max(raw_std, 2.5)

    for h in horses:
        z = (float(h["totalScore"]) - mean_sc) / std_sc
        h["zScore"] = round(50.0 + z * 10.0, 1)

        s_info = sim_stats.get(h["num"], {"winProb": 1.0 / max(1, n_horses), "placeProb": 3.0 / max(1, n_horses)})
        win_prob = min(0.85, max(0.005, float(s_info["winProb"])))
        place_prob = min(0.98, max(0.01, float(s_info["placeProb"])))
        h["simWinRate"] = round(win_prob * 100.0, 1)
        h["simPlaceRate"] = round(place_prob * 100.0, 1)

    is_high_pace_collapse = (front_cnt >= 4) and (pace_pct["high"] >= 35 or pace_label == "差し有利ハイペース")

    # =========================================================================
    # 印の選出：重複ゼロの純粋な総合スコア順位（オッズ一切不使用）
    # =========================================================================
    ranked = sorted(horses, key=lambda x: (float(x["totalScore"]), float(x["absIndex"])), reverse=True)

    honmei = ranked[0]
    taikou = ranked[1] if len(ranked) > 1 else honmei
    tanana = ranked[2] if len(ranked) > 2 else taikou
    star_horse = ranked[3] if len(ranked) > 3 else tanana
    himo_horses = ranked[4:8] if len(ranked) > 4 else []

    # 第4層：上位3頭内での安定度整合チェック（信頼度判定・買い目切替のみに使用）
    honmei_stab = float(honmei.get("axisStabilityScore", 5.0))
    honmei_meta = honmei.get("axisStabilityMeta", {}) or {}
    top3_pool = ranked[:min(3, len(ranked))]
    best_top3_stab = max(float(x.get("axisStabilityScore", 5.0)) for x in top3_pool) if top3_pool else honmei_stab

    is_axis_aligned = (
        honmei_stab >= 7.2
        and (best_top3_stab - honmei_stab) <= 0.3
        and int(honmei_meta.get("blowoutRecent3", 0) or 0) == 0
        and int(honmei_meta.get("runs", 0) or 0) >= 3
    )
    is_axis_misaligned = (
        honmei_stab < 5.2
        or (best_top3_stab - honmei_stab) >= 1.2
    )

    by_index = sorted(horses, key=lambda x: float(x["indexScore"]), reverse=True)

    # サブ参考印（ペース印・穴党印：本命◎や買い目には一切影響しない表示専用）
    by_pace = sorted(
        horses,
        key=lambda x: (
            float(x.get("scoreComponents", {}).get("pace", 0.0))
            + float(x.get("scoreComponents", {}).get("course_style", 0.0))
            + float(x.get("scoreComponents", {}).get("stretch", 0.0))
            + float(x.get("indexScore", 70.0)) * 0.25
        ),
        reverse=True,
    )
    by_ana = sorted(
        horses,
        key=lambda x: (
            float(x.get("scoreComponents", {}).get("stretch", 0.0))
            + float(x.get("scoreComponents", {}).get("condition", 0.0))
            + float(x.get("videoBonus", 0.0)) * 0.6
            + float(x.get("indexScore", 70.0)) * 0.20
        ),
        reverse=True,
    )
    top_idx_val = by_index[0]["indexScore"] if by_index else 70.0

    for h in horses:
        n = h["num"]
        if n == honmei["num"]:
            m_jemi = "◎"
        elif n == taikou["num"]:
            m_jemi = "○"
        elif n == tanana["num"]:
            m_jemi = "▲"
        elif n == star_horse["num"]:
            m_jemi = "☆"
        elif any(n == x["num"] for x in himo_horses):
            m_jemi = "△"
        else:
            m_jemi = "-"

        if n == by_ana[0]["num"]:
            m_ana = "◎"
        elif len(by_ana) > 1 and n == by_ana[1]["num"]:
            m_ana = "☆"
        elif len(by_ana) > 2 and n == by_ana[2]["num"]:
            m_ana = "▲"
        elif len(by_ana) > 4 and n in {x["num"] for x in by_ana[3:5]}:
            m_ana = "△"
        else:
            m_ana = "-"

        if n == by_index[0]["num"]:
            m_idx = "◎"
        elif len(by_index) > 1 and n == by_index[1]["num"]:
            m_idx = "○"
        elif len(by_index) > 2 and n == by_index[2]["num"]:
            m_idx = "▲"
        elif h["indexScore"] >= top_idx_val - 4.5:
            m_idx = "△"
        else:
            m_idx = "-"

        if n == by_pace[0]["num"]:
            m_pc = "◎"
        elif len(by_pace) > 1 and n == by_pace[1]["num"]:
            m_pc = "○"
        elif len(by_pace) > 2 and n == by_pace[2]["num"]:
            m_pc = "▲"
        elif float(h.get("scoreComponents", {}).get("pace", 0.0)) > 0.5 or h["indexScore"] >= top_idx_val - 4.5:
            m_pc = "△"
        else:
            m_pc = "-"

        h["mark"] = m_jemi
        h["markJemi"] = m_jemi
        h["markAna"] = m_ana
        h["markSpeed"] = m_idx
        h["markPace"] = m_pc
        h["marks"] = {"jemi": m_jemi, "ana": m_ana, "index": m_idx, "pace": m_pc}

    h1, h2, h3, hs = honmei["num"], taikou["num"], tanana["num"], star_horse["num"]
    himo_nums = [x["num"] for x in himo_horses]

    def _uniq(seq):
        out = []
        for x in seq:
            if x not in out:
                out.append(x)
        return out

    fourth_h = ranked[3] if len(ranked) > 3 else tanana
    top_spread_1_4 = float(honmei["totalScore"]) - float(fourth_h["totalScore"])
    is_upset_race = (top_spread_1_4 <= 2.8) or is_high_pace_collapse

    conf_rank, conf_score = calc_honest_confidence(
        horses, ranked, pace_pct, is_upset_race,
        race_name=race_data.get("raceName", ""),
        is_axis_aligned=is_axis_aligned,
        is_axis_misaligned=is_axis_misaligned,
        is_insufficient_data=is_insufficient_data,
    )

    is_extra_buy = (not is_insufficient_data) and (conf_rank == "S" and conf_score >= 90)
    extra_buy_reason = ""
    if is_extra_buy:
        extra_buy_reason = (
            f"🔥【追加購入推奨・ジェミ特選】信頼度S({conf_score}点)の絶対的自信レース！"
            f"基準馬{bench['name']}(100)比で基礎能力指数{honmei['indexScore']}・近5走安定度{honmei_stab}の◎{h1}番{honmei['name']}が"
            f"能力×安定度とも最上位で、3連複1頭軸フォーメーション(9点/900円)に加えての追加購入をおすすめします。"
        )

    h1_stretch = honmei.get("stretchTag", "直線標準")
    h1_stab_tag = honmei.get("axisStabilityTag", "安定度標準")
    bench_desc = f"基準馬{bench['name']}(100)対比で基礎能力指数{honmei['indexScore']}"

    # =========================================================================
    # 3連複特化 3段階買い目ロジック（キャリア浅レースは見送り専用で買い目出力抑制）
    # =========================================================================
    all_real_ranked = [x["num"] for x in ranked if x["num"] != h1]
    partner_pool = _uniq([x for x in ([h2, h3, hs] + himo_nums + all_real_ranked) if x != h1])

    if is_insufficient_data:
        total_yen = 0
        strategy_name = "データ不足（見送り専用）"
        ai_buy = f"【見送り推奨】過去走3走未満の馬が{shallow_cnt}/{n_horses}頭と半数以上のため買い目生成対象外（印は参考表示）"
        comment = (
            f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
            f"キャリアの浅い馬（過去走3走未満）が{shallow_cnt}/{n_horses}頭を占めるため、基礎能力の推定誤差が大きくなるレース。"
            f"参考印は◎{h1}番{honmei['name']}({bench_desc})を最上位としたが、無駄な投資を防ぐため買い目生成対象外（見送り専用）とする。"
        )
        strategy_tag = f"データ不足（見送り専用・3走未満 {shallow_cnt}/{n_horses}頭）"
    elif conf_score >= 90 and len(partner_pool) >= 5:
        # Sランク（90点以上）：3連複1頭軸フォーメーション（◎ - ○▲☆ - ○▲☆△1△2：計6頭カバー・9点/900円）
        col1 = [h1]
        col2 = partner_pool[:3]
        col3 = partner_pool[:5]
        pts = _count_sanrenpuku_formation_combos(col1, col2, col3)
        total_yen = pts * 100
        strategy_name = f"3連複1頭軸フォーメーション（計6頭・{pts}点）"
        ai_buy = (
            f"【三連複F】{', '.join(str(x) for x in col1)} - "
            f"{', '.join(str(x) for x in col2)} - "
            f"{', '.join(str(x) for x in col3)} "
            f"({pts}点/各100円) [計{pts}点/{total_yen:,}円]"
        )
        comment = (
            f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
            f"信頼度S({conf_score}点)の絶対軸レース！{bench_desc}・{h1_stab_tag}・勢い({h1_stretch})が抜ける◎{h1}番{honmei['name']}({honmei['style']})を不動の1頭軸に固定。"
            f"2列目に実力上位3頭({', '.join(f'{x}番' for x in col2)})、3列目に△2までの5頭({', '.join(f'{x}番' for x in col3)})を置いた【3連複1頭軸フォーメーション({pts}点)】で無駄を省きつつ高効率に的中を狙う。"
        )
        strategy_tag = f"{strategy_name} (計{total_yen:,}円)"
    elif conf_score >= 85 and len(partner_pool) >= 5:
        # A+ランク（85〜89点）：3連複2頭軸フォーメーション（◎○ - ◎○▲ - ▲☆△1△2：計6頭カバー・10点/1,000円）
        col1 = [h1, partner_pool[0]]
        col2 = [h1, partner_pool[0], partner_pool[1]]
        col3 = partner_pool[1:5]
        pts = _count_sanrenpuku_formation_combos(col1, col2, col3)
        total_yen = pts * 100
        strategy_name = f"3連複2頭軸フォーメーション（計6頭・{pts}点）"
        ai_buy = (
            f"【三連複F】{', '.join(str(x) for x in col1)} - "
            f"{', '.join(str(x) for x in col2)} - "
            f"{', '.join(str(x) for x in col3)} "
            f"({pts}点/各100円) [計{pts}点/{total_yen:,}円]"
        )
        comment = (
            f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
            f"信頼度A+({conf_score}点)の上位軸レース！{bench_desc}・{h1_stab_tag}の◎{h1}番{honmei['name']}と対抗○{partner_pool[0]}番{taikou['name']}を2頭軸に指名。"
            f"2列目に▲{partner_pool[1]}番を保険で加えた【3連複2頭軸フォーメーション({pts}点/計6頭カバー)】で、2頭揃い決着から片方崩れのヒモ荒れまで手堅く拾う。"
        )
        strategy_tag = f"{strategy_name} (計{total_yen:,}円)"
    else:
        # 84点以下（メイン）：3連複5頭BOX（◎○▲☆△1：計5頭カバー・10点/1,000円）
        box5 = _uniq([h1] + partner_pool)[:5]
        pts = math.comb(len(box5), 3) if len(box5) >= 3 else 1
        total_yen = pts * 100
        strategy_name = f"3連複{len(box5)}頭BOX（{pts}点）"
        ai_buy = f"【三連複BOX】{', '.join(str(x) for x in box5)} ({pts}点/各100円) [計{pts}点/{total_yen:,}円]"
        comment = (
            f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
            f"{bench_desc}・{h1_stab_tag}の◎{h1}番{honmei['name']}({honmei['style']})を中心に、"
            f"重複ゼロ実力上位{len(box5)}頭({', '.join(f'{x}番' for x in box5)})の【3連複{len(box5)}頭BOX({pts}点)】でタテ目や混戦決着も逃さず拾う。"
        )
        strategy_tag = f"{strategy_name} (計{total_yen:,}円)"

    if (not is_insufficient_data) and is_axis_aligned and conf_score >= 75:
        comment += "（総合実力1位×安定度最上位が揃った堅実軸）"

    if (not is_insufficient_data) and conf_rank in ("C", "D", "E"):
        comment += f"（※信頼度{conf_rank}({conf_score}点)：見送り推奨・データ収集用）"

    h1_plus = honmei.get("axisPlusTags", [])
    h1_minus = honmei.get("axisMinusTags", [])
    if h1_plus:
        comment += f"（好材料: {'・'.join(h1_plus[:2])}）"
    elif (not is_insufficient_data) and (not h1_minus) and len(honmei.get("pastRuns", [])) >= 2:
        comment += "（減点材料が少なく軸としての信頼性が高い）"

    video_notes = []
    for fh in [honmei, taikou, tanana, star_horse]:
        vb = float(fh.get("videoBonus", 0.0))
        vm = str(fh.get("videoMemo", "")).strip()
        if vb >= 1.2 or vm:
            tag_memo = vm or "前走不利・距離ロスによる巻き返し期待"
            video_notes.append(f"【動画・定性特注】{fh['num']}番{fh['name']}({fh['markJemi']} / 定性+{vb:.1f}): {tag_memo}")

    if video_notes:
        comment = comment + "\n" + "\n".join(video_notes)

    clean_v = re.sub(r"[（\(].*?[）\)]", "", race_data.get("venue", "")).strip()
    race_data["venue"] = clean_v or race_data.get("venueBase", "京都")

    r_num_val = int(race_data.get("rNum", 0) or 0)
    race_data["schemaVersion"] = "2.1-zero-overlap"
    race_data["raceAvgBase"] = eval_ctx["raceAvgBase"]
    race_data["venueBiasKey"] = eval_ctx["venueBiasKey"]
    race_data["benchmarkHorse"] = bench["name"]
    race_data["benchmarkLabel"] = bench["label"]
    race_data["paceLabel"] = pace_label
    race_data["horses"] = sorted(horses, key=lambda x: x["num"])
    race_data["strategyName"] = strategy_name
    race_data["strategyTag"] = strategy_tag
    race_data["confidence"] = conf_rank
    race_data["confidenceScore"] = conf_score
    race_data["isAxisAligned"] = is_axis_aligned
    race_data["isInsufficientData"] = is_insufficient_data
    race_data["shallowHorseCount"] = shallow_cnt
    race_data["axisPromotedByStability"] = False
    race_data["isBuyTarget"] = is_buy_target_race(r_num_val, conf_score, is_insufficient_data=is_insufficient_data)
    race_data["isEarlyPick"] = (not is_insufficient_data) and (r_num_val <= 8 and conf_score >= MIN_BUY_SCORE_EARLY)
    race_data["extraBuyRecommended"] = is_extra_buy
    race_data["extraBuyReason"] = extra_buy_reason
    race_data["videoNotes"] = video_notes
    race_data["dangerPop"] = []
    race_data["dangerPopText"] = ""
    race_data["aiSummary"] = comment
    race_data["aiComment"] = comment
    race_data["aiBuy"] = ai_buy
    race_data["budget"] = total_yen
    race_data["topPicks"] = [honmei, taikou, tanana]
    return race_data


def _compute_dynamic_win5_pick_counts(win5_races):
    """
    WIN5対象5レースの信頼度・1位-2位スコア差・安定度から、
    指定の5段階（8点 / 16点 / 32点 / 72点 / 144点）を自動推奨する。
    原則として1頭固定は作らず、「ずば抜け1強」条件を満たすレースがある場合のみ
    8点（1頭固定×2戦）または16点（1頭固定×1戦）を許可する。
    """
    n_legs = len(win5_races)
    if n_legs == 0:
        return [], [], {
            "tierPoints": 0,
            "avgConfidence": 0.0,
            "chaosCount": 0,
            "dominantCount": 0,
            "tierReason": "対象レースなし",
        }

    metrics = []
    for idx, r in enumerate(win5_races):
        ranked_h = sorted(
            r.get("horses", []),
            key=lambda x: (float(x.get("totalScore", 0.0)), float(x.get("absIndex", 0.0))),
            reverse=True,
        )
        s1 = float(ranked_h[0].get("totalScore", 70.0)) if len(ranked_h) >= 1 else 70.0
        s2 = float(ranked_h[1].get("totalScore", s1)) if len(ranked_h) >= 2 else s1
        gap12 = round(max(0.0, s1 - s2), 2)

        idx1 = float(ranked_h[0].get("absIndex", 70.0)) if len(ranked_h) >= 1 else 70.0
        idx2 = float(ranked_h[1].get("absIndex", idx1)) if len(ranked_h) >= 2 else idx1
        idx_gap12 = round(max(0.0, idx1 - idx2), 2)

        conf_sc = float(r.get("confidenceScore", 50.0))
        stab1 = float(ranked_h[0].get("axisStabilityScore", 5.0)) if len(ranked_h) >= 1 else 5.0
        win_r1 = float(ranked_h[0].get("simWinRate", 15.0)) if len(ranked_h) >= 1 else 15.0
        is_insuff = bool(r.get("isInsufficientData", False))

        # 1頭固定を許可する「ずば抜け1強」の厳格条件
        is_dominant = (
            (not is_insuff)
            and conf_sc >= 85.0
            and ((gap12 >= 2.5) or (gap12 >= 1.8 and idx_gap12 >= 3.0))
            and stab1 >= 6.5
        )

        # 混戦（波乱リスク高）判定
        is_chaos = is_insuff or (conf_sc < 60.0) or (gap12 < 0.8)

        # 堅さスコア（高いほど少頭数、低いほど3〜4頭へ厚く配分）
        firmness = round(
            gap12 * 10.0 + conf_sc * 0.55 + stab1 * 3.0 + win_r1 * 0.40 - (15.0 if is_insuff else 0.0),
            2,
        )
        metrics.append({
            "idx": idx,
            "firmness": firmness,
            "gap12": gap12,
            "idxGap12": idx_gap12,
            "confScore": int(round(conf_sc)),
            "stab1": round(stab1, 1),
            "winRate1": round(win_r1, 1),
            "isDominant": is_dominant,
            "isChaos": is_chaos,
        })

    avg_conf = round(sum(m["confScore"] for m in metrics) / max(1, n_legs), 1)
    chaos_cnt = sum(1 for m in metrics if m["isChaos"])
    dom_cnt = sum(1 for m in metrics if m["isDominant"])

    if n_legs != 5:
        return [2] * n_legs, metrics, {
            "tierPoints": 2 ** n_legs,
            "avgConfidence": avg_conf,
            "chaosCount": chaos_cnt,
            "dominantCount": dom_cnt,
            "tierReason": "変則レース数のため全戦2頭配分",
        }

    # ずば抜け1強を最優先したうえで堅さ降順に整列
    ordered = sorted(metrics, key=lambda x: (1 if x["isDominant"] else 0, x["firmness"]), reverse=True)

    # 信頼度＆1強有無に応じた5段階（8 / 16 / 32 / 72 / 144点）の選択
    if dom_cnt >= 2 and avg_conf >= 75.0 and chaos_cnt == 0:
        # 8点 = 1×1×2×2×2
        tier_points = 8
        template = [1, 1, 2, 2, 2]
        tier_reason = f"平均信頼度{avg_conf}点・ずば抜け1強が{dom_cnt}戦あり、2戦1頭固定の厳選8点を推奨"
    elif dom_cnt >= 1 and avg_conf >= 68.0 and chaos_cnt <= 1:
        # 16点 = 1×2×2×2×2
        tier_points = 16
        template = [1, 2, 2, 2, 2]
        tier_reason = f"平均信頼度{avg_conf}点・ずば抜け1強が{dom_cnt}戦あり、1戦のみ1頭固定の16点を推奨"
    elif avg_conf >= 62.0 and chaos_cnt <= 1:
        # 32点 = 2×2×2×2×2（1頭固定なし）
        tier_points = 32
        template = [2, 2, 2, 2, 2]
        tier_reason = f"平均信頼度{avg_conf}点・ずば抜け1強なし（または堅実重視）のため全戦2頭の32点を推奨"
    elif avg_conf >= 50.0 and chaos_cnt <= 3:
        # 72点 = 2×2×2×3×3（1頭固定なし）
        tier_points = 72
        template = [2, 2, 2, 3, 3]
        tier_reason = f"平均信頼度{avg_conf}点・混戦{chaos_cnt}戦を含むため、1頭固定なしで混戦2戦を3頭にする72点を推奨"
    else:
        # 144点 = 2×2×3×3×4（1頭固定なし）
        tier_points = 144
        template = [2, 2, 3, 3, 4]
        tier_reason = f"平均信頼度{avg_conf}点・混戦{chaos_cnt}戦の大波乱気配のため、1頭固定なしで手広く構える144点を推奨"

    counts = [2] * 5
    for rank_pos, m in enumerate(ordered):
        counts[m["idx"]] = template[rank_pos]

    plan_meta = {
        "tierPoints": tier_points,
        "avgConfidence": avg_conf,
        "chaosCount": chaos_cnt,
        "dominantCount": dom_cnt,
        "tierReason": tier_reason,
    }
    return counts, metrics, plan_meta


def build_win5_prediction(races, all_win5_sets=None, jra_win5_targets=None):
    for r in races:
        r["isWin5"] = False

    race_map = {r.get("raceId"): r for r in races}
    vr_map = {(r.get("venue"), r.get("rNum")): r for r in races}
    win5_races = []

    if jra_win5_targets and len(jra_win5_targets) == 5:
        matched = [vr_map[t] for t in jra_win5_targets if t in vr_map]
        if len(matched) == 5:
            win5_races = matched

    if not win5_races and all_win5_sets:
        for w5_rids in all_win5_sets:
            matched = [race_map[rid] for rid in w5_rids if rid in race_map]
            if len(matched) == 5:
                win5_races = matched
                break

    if not win5_races:
        cands = [r for r in races if r.get("rNum") in (7, 8, 9, 10, 11, 12)]
        cands.sort(key=lambda x: (x.get("startTime", "15:00"), x.get("rNum", 10)))
        win5_races = cands[-5:] if len(cands) >= 5 else sorted(races, key=lambda x: x.get("startTime", "15:00"))[-5:]

    for wr in win5_races:
        wr["isWin5"] = True

    pick_counts, leg_metrics, plan_meta = _compute_dynamic_win5_pick_counts(win5_races)

    legs = []
    lines_text = []
    total_combos = 1
    count_hist = {1: 0, 2: 0, 3: 0, 4: 0}

    for idx, r in enumerate(win5_races):
        cnt = pick_counts[idx] if idx < len(pick_counts) else 2
        ranked_all = sorted(
            r.get("horses", []),
            key=lambda x: (float(x.get("totalScore", 0.0)), float(x.get("absIndex", 0.0))),
            reverse=True,
        )
        picks = ranked_all[:cnt]

        actual_cnt = max(1, len(picks))
        total_combos *= actual_cnt
        count_hist[actual_cnt] = count_hist.get(actual_cnt, 0) + 1

        m_info = leg_metrics[idx] if idx < len(leg_metrics) else {
            "gap12": 0.0, "confScore": 0, "isDominant": False
        }
        v_name = r.get("venue", "")
        r_num = r.get("rNum", 11)
        s_name = r.get("shortRaceName", r.get("raceName", ""))
        picks_str = ", ".join([f"{p['num']}番 {p['name']}" for p in picks])

        if actual_cnt == 1:
            role_tag = f"ずば抜け1強・1頭固定 / 信頼度{m_info.get('confScore', 0)}点"
        else:
            role_tag = f"{actual_cnt}頭押さえ / 信頼度{m_info.get('confScore', 0)}点"

        lines_text.append(f"第{idx+1}戦 [{v_name} {r_num}R {s_name}] ({role_tag}): {picks_str}")

        h_objs = [
            {
                "num": p["num"],
                "number": p["num"],
                "umaban": p["num"],
                "name": p["name"],
                "horseName": p["name"],
                "odds": 0.0,
                "ev": 1.0,
                "mark": p.get("mark", "◎")
            }
            for p in picks
        ]

        legs.append({
            "leg": idx + 1,
            "step": idx + 1,
            "raceNumber": r_num,
            "venue": v_name,
            "rNum": r_num,
            "raceName": f"{v_name} {r_num}R {s_name}",
            "shortRaceName": s_name,
            "startTime": r.get("startTime", "15:00"),
            "pickCount": actual_cnt,
            "isDominantOne": bool(m_info.get("isDominant", False)),
            "confidenceScore": m_info.get("confScore", 0),
            "gap12": m_info.get("gap12", 0.0),
            "horseNums": [p["num"] for p in picks],
            "numbers": [p["num"] for p in picks],
            "selectedHorses": h_objs,
            "picks": h_objs,
            "horses": h_objs,
            "picksText": picks_str
        })

    parts = []
    if count_hist.get(1, 0) > 0:
        parts.append(f"ずば抜け1強固定×{count_hist[1]}戦")
    if count_hist.get(2, 0) > 0:
        parts.append(f"2頭×{count_hist[2]}戦")
    if count_hist.get(3, 0) > 0:
        parts.append(f"3頭×{count_hist[3]}戦")
    if count_hist.get(4, 0) > 0:
        parts.append(f"4頭×{count_hist[4]}戦")
    alloc_desc = " + ".join(parts) if parts else "信頼度別配分"

    summary_title = (
        f"【AI厳選WIN5戦略】推奨{total_combos}点 ({alloc_desc}) / 予算{total_combos*100:,}円"
    )
    concept_str = (
        f"{plan_meta.get('tierReason', '')}。"
        "重複ゼロv2.1の完全実力評価に基づき、ずば抜けた1強馬がいる場合のみ1頭固定を許可し、それ以外は2〜4頭で手堅く狙う。"
    )

    return {
        "title": summary_title,
        "summary": summary_title,
        "text": "\n".join([summary_title] + lines_text + [f"狙い: {concept_str}"]),
        "lines": lines_text,
        "recommendedTier": f"{total_combos}点",
        "avgConfidenceScore": plan_meta.get("avgConfidence", 0.0),
        "dominantLegCount": plan_meta.get("dominantCount", 0),
        "chaosLegCount": plan_meta.get("chaosCount", 0),
        "tierReason": plan_meta.get("tierReason", ""),
        "totalCombinations": total_combos,
        "points": total_combos,
        "unitYen": 100,
        "estimatedCost": total_combos * 100,
        "budget": total_combos * 100,
        "concept": concept_str,
        "races": legs,
        "legs": legs
    }


def main():
    print("🚀 ジェミ予想 AI Predictor【重複ゼロ・4層完全分離 v2.1】(3連複特化＋WIN5 5段階推奨＋完全実力評価) を開始します...")
    stats_obj = build_complete_stats()
    horse_features = load_horse_features()
    model_weights, venue_bias = load_model_weights()

    jra_win5_by_md = fetch_jra_official_win5_schedule()
    all_win5_sets = fetch_all_official_win5_sets()
    print(f"  -> netkeiba WIN5補助セット取得数: {len(all_win5_sets)}日分")

    day_groups = discover_all_target_days(jra_win5_by_md=jra_win5_by_md)
    schedule_days = []

    venue_order = {"東京": 1, "中山": 2, "京都": 3, "阪神": 4, "新潟": 5, "中京": 6, "福島": 7, "小倉": 8, "札幌": 9, "函館": 10}

    for d_str, rids in day_groups:
        dt_obj = datetime.datetime.strptime(d_str, "%Y%m%d")
        d_iso = dt_obj.strftime("%Y-%m-%d")
        t_date_disp = f"{dt_obj.year}年{dt_obj.month}月{dt_obj.day}日"
        day_label = f"{dt_obj.month}/{dt_obj.day}({WEEKDAY_JP[dt_obj.weekday()]})"
        all_day_races = []

        print(f"=== {t_date_disp} (全{len(rids)}レース) の解析 ===")
        for rid in rids:
            r_info = parse_shutuba_page(rid, race_date_str=d_iso)
            if not r_info:
                continue
            r_info = evaluate_and_build_1000yen_strategy(
                r_info,
                horse_features=horse_features,
                model_weights=model_weights,
                venue_bias=venue_bias,
            )
            all_day_races.append(r_info)
            time.sleep(0.15)

        if all_day_races:
            md_key = (dt_obj.month, dt_obj.day)
            jra_targets = jra_win5_by_md.get(md_key)
            day_win5 = build_win5_prediction(all_day_races, all_win5_sets, jra_win5_targets=jra_targets)

            display_day_races = [
                r for r in all_day_races
                if (r.get("rNum", 0) in (9, 10, 11, 12))
                or (r.get("rNum", 0) <= 8 and r.get("confidenceScore", 0) >= MIN_BUY_SCORE_EARLY and not r.get("isInsufficientData"))
            ]
            display_day_races.sort(key=lambda x: (venue_order.get(x.get("venue"), 99), x.get("rNum", 99)))

            buy_target_cnt = sum(1 for r in display_day_races if r.get("isBuyTarget"))
            buy_target_budget = sum(int(r.get("budget", 0)) for r in display_day_races if r.get("isBuyTarget"))
            b_plus_cnt = sum(1 for r in display_day_races if r.get("confidenceScore", 0) >= 55)
            early_s_cnt = sum(1 for r in display_day_races if r.get("isEarlyPick"))
            insuff_cnt = sum(1 for r in display_day_races if r.get("isInsufficientData"))

            for r in all_day_races:
                if "topPicks" in r:
                    del r["topPicks"]

            print(
                f"  -> {t_date_disp}: 全{len(all_day_races)}R解析(重複ゼロ検算OK) → 表示{len(display_day_races)}R "
                f"(購入対象 {buy_target_cnt}R / 計{buy_target_budget:,}円 / 1〜8R特選S {early_s_cnt}R / データ不足見送り {insuff_cnt}R / WIN5推奨 {day_win5.get('totalCombinations', 0)}点)"
            )

            schedule_days.append({
                "date": d_str,
                "label": day_label,
                "targetDate": t_date_disp,
                "analyzedCount": len(all_day_races),
                "displayCount": len(display_day_races),
                "aPlusCount": buy_target_cnt,
                "buyTargetCount": buy_target_cnt,
                "totalBudget": buy_target_budget,
                "bPlusCount": b_plus_cnt,
                "earlyPickCount": early_s_cnt,
                "insufficientDataCount": insuff_cnt,
                "minConfidenceScoreLate": MIN_BUY_SCORE_LATE,
                "minConfidenceScoreEarly": MIN_BUY_SCORE_EARLY,
                "races": display_day_races,
                "win5": day_win5,
                "win5Strategy": day_win5.get("text", "")
            })

    if schedule_days:
        save_predictions_archive(schedule_days)
        primary_day = schedule_days[0]
        target_date_display = primary_day["targetDate"]
        races_out = primary_day["races"]
        win5_data = primary_day["win5"]
        analyzed_out = primary_day.get("analyzedCount", len(races_out))
        buy_target_out = primary_day.get("buyTargetCount", 0)
        total_budget_out = primary_day.get("totalBudget", 0)
        b_plus_out = primary_day.get("bPlusCount", 0)
    else:
        print("⏳ 枠順確定待ち（金曜午前更新）のため、前開催分の確定データを維持します。")
        prev_valid = restore_last_valid_today_from_git()
        if prev_valid:
            base_date = re.sub(r"\s*※.*$", "", str(prev_valid.get("targetDate", ""))).strip()
            target_date_display = f"{base_date} ※次週分は枠順確定待ち（金曜午前更新）"
            races_out = prev_valid.get("races", [])
            win5_data = prev_valid.get("win5", {})
            schedule_days = prev_valid.get("scheduleDays", [])
            analyzed_out = prev_valid.get("analyzedCount", len(races_out))
            buy_target_out = prev_valid.get("buyTargetCount", 0)
            total_budget_out = prev_valid.get("totalBudget", 0)
            b_plus_out = prev_valid.get("bPlusCount", 0)
        else:
            target_date_display = "枠順確定待ち（金曜午前更新）"
            races_out = []
            win5_data = {}
            analyzed_out = 0
            buy_target_out = 0
            total_budget_out = 0
            b_plus_out = 0

    now_str = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    final_json = {
        "schemaVersion": "2.1-zero-overlap",
        "targetDate": target_date_display,
        "updatedAt": now_str,
        "budgetPerRace": 1000,
        "totalBudget": total_budget_out,
        "analyzedCount": analyzed_out,
        "displayCount": len(races_out),
        "aPlusCount": buy_target_out,
        "buyTargetCount": buy_target_out,
        "bPlusCount": b_plus_out,
        "minConfidenceScoreLate": MIN_BUY_SCORE_LATE,
        "minConfidenceScoreEarly": MIN_BUY_SCORE_EARLY,
        "stats": stats_obj,
        "hitRate": stats_obj["hitRate"],
        "recoveryRate": stats_obj["recoveryRate"],
        "roi": stats_obj["roi"],
        "totalBets": stats_obj["totalBets"],
        "totalRaces": stats_obj["totalRaces"],
        "hitCount": stats_obj["hitCount"],
        "bPlusStats": stats_obj.get("bPlusStats", _default_tier_stats()),
        "aPlusStats": stats_obj.get("aPlusStats", _default_tier_stats()),
        "sStats": stats_obj.get("sStats", _default_tier_stats()),
        "markStats": stats_obj["markStats"],
        "markStatsList": stats_obj["markStatsList"],
        "hitDetails": stats_obj["hitDetails"],
        "allBetRaces": stats_obj["allBetRaces"],
        "history": stats_obj["hitDetails"],
        "results": stats_obj["allBetRaces"],
        "win5": win5_data,
        "win5Strategy": win5_data.get("text", ""),
        "races": races_out,
        "scheduleDays": schedule_days
    }

    os.makedirs("data", exist_ok=True)
    for path in ("data/today.json", "today.json"):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(final_json, f, ensure_ascii=False, indent=2)

    print(f"✅ 完了！ {len(schedule_days)}日分 / 表示{len(races_out)}レース（うち購入対象 {buy_target_out}レース / 合計予算 {total_budget_out:,}円）を出力しました。")


if __name__ == "__main__":
    main()
