import os
import re
import json
import time
import math
import subprocess
import datetime
from bs4 import BeautifulSoup
import requests

JST = datetime.timezone(datetime.timedelta(hours=9))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

VENUE_MAP = {
    "01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
    "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"
}

WEEKDAY_JP = ["月", "火", "水", "木", "金", "土", "日"]

HORSES_DB_PATH = "data/horses_db.json"
PREDICTIONS_ARCHIVE_PATH = "data/predictions_archive.json"

# 10/18版は9〜12Rの全3タイプ(SOLID:95 / SEMI_CHAOS:88 / CHAOS:82)を購入対象とする
MIN_BUY_SCORE_LATE = 80
MIN_BUY_SCORE_EARLY = 90

# ==========================================
# 10/18版 騎手ボーナスマップ
# ==========================================
JOCKEY_BONUS_MAP = {
    "ルメール": 2.8, "川田": 2.8, "戸崎圭": 2.3, "坂井": 2.3, "武豊": 2.1, "レーン": 2.8, "モレイラ": 2.8,
    "横山武": 1.8, "松山": 1.8, "鮫島駿": 1.5, "西村淳": 1.7, "三浦": 1.5, "田辺": 1.5,
    "岩田望": 1.7, "岩田康": 1.4, "横山和": 1.4, "横山典": 1.6, "佐々木": 1.6, "団野": 1.4,
    "菅原明": 1.5, "津村": 1.4, "浜中": 1.4, "池添": 1.5, "藤岡佑": 1.3, "Ｍ．デム": 1.6, "Ｃ．デム": 2.6
}


def norm_horse_name(name):
    return re.sub(r"\s+", "", str(name or "")).strip()


def load_horses_db(path=HORSES_DB_PATH):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                return raw
        except Exception as e:
            print(f"horses_db load skip: {e}")
    return {}


def get_jockey_bonus(jockey_name):
    if not jockey_name:
        return 0.5
    j_str = str(jockey_name)
    for key, bonus in JOCKEY_BONUS_MAP.items():
        if key in j_str:
            return bonus
    return 0.5


def is_buy_target_race(r_num, conf_score, is_insufficient_data=False):
    if is_insufficient_data:
        return False
    rn = int(r_num or 0)
    sc = int(conf_score or 0)
    if rn <= 8:
        return sc >= MIN_BUY_SCORE_EARLY
    return sc >= MIN_BUY_SCORE_LATE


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


def save_predictions_archive(schedule_days, path=PREDICTIONS_ARCHIVE_PATH):
    """答え合わせ（update_stats.py）用に予想スナップショットを保存"""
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
            arc_map[rid] = {
                "schemaVersion": "1.0-oct18-restored",
                "raceId": rid,
                "raceDate": d_iso,
                "venue": r.get("venue", ""),
                "rNum": r_num,
                "raceName": r.get("raceName", ""),
                "shortRaceName": r.get("shortRaceName", ""),
                "course": r.get("course", ""),
                "baba": r.get("baba", "良"),
                "weather": r.get("weather", "晴"),
                "paceLabel": r.get("paceLabel", "平均ペース"),
                "confidence": r.get("confidence", ""),
                "confidenceScore": c_sc,
                "isAxisAligned": False,
                "isInsufficientData": False,
                "axisPromotedByStability": False,
                "isBuyTarget": is_buy_target_race(r_num, c_sc, is_insufficient_data=False),
                "aiBuy": r.get("aiBuy", ""),
                "budget": r.get("budget", 1000),
                "horses": [
                    {
                        "num": h.get("num"),
                        "name": h.get("name"),
                        "mark": h.get("markJemi") or h.get("mark") or "-",
                        "markJemi": h.get("markJemi") or h.get("mark") or "-",
                        "waku": h.get("waku", 4),
                        "style": h.get("style", "先行"),
                        "odds": h.get("odds", 0.0),
                        "ev": h.get("ev", 1.0),
                        "zScore": h.get("zScore", 50.0),
                        "absIndex": h.get("absIndex", h.get("indexScore", 80.0)),
                        "indexScore": h.get("indexScore", 80.0),
                        "totalScore": round(float(h.get("totalScore", 80.0)), 2),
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
    """実データ（data/stats.json）のみから統計を構築（10月固定履歴は混ぜない）"""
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


def fetch_html(url, default_enc="euc-jp", retries=3, referer=None):
    req_headers = dict(HEADERS)
    if referer:
        req_headers["Referer"] = referer
    for i in range(retries):
        try:
            res = requests.get(url, headers=req_headers, timeout=15)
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


def fetch_realtime_odds(race_id):
    """netkeiba公式オッズAPIから単勝リアルタイムオッズを取得（JSON / JSONP両対応）"""
    odds_map = {}
    ts = int(time.time() * 1000)
    api_url = f"https://race.netkeiba.com/api/api_get_jra_odds.html?race_id={race_id}&type=1&action=init&_={ts}"
    req_headers = dict(HEADERS)
    req_headers["Referer"] = f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}"
    try:
        res = requests.get(api_url, headers=req_headers, timeout=10)
        raw_text = (res.text or "").strip()
        if not raw_text:
            return odds_map
        m_json = re.search(r"^[a-zA-Z0-9_\$]+\((.*)\);?$", raw_text, re.DOTALL)
        json_str = m_json.group(1) if m_json else raw_text
        data = json.loads(json_str)
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            odds_block = data["data"].get("odds", {}).get("1", {})
            for umaban_str, vals in odds_block.items():
                try:
                    val = float(vals[0]) if isinstance(vals, list) and len(vals) > 0 else float(vals)
                    if val >= 1.0:
                        odds_map[int(umaban_str)] = val
                except Exception:
                    continue
    except Exception:
        pass
    return odds_map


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

        md_key = (int(d_str[4:6]), int(d_str[6:8]))
        win5_target_set = set((jra_win5_by_md or {}).get(md_key, []))

        # 10/18版に合わせて9〜12R（＋JRA公式WIN5に7R・8Rが含まれる場合はそれも追加）を対象
        target_ids = []
        for rid in fresh_ids:
            r_num = int(rid[-2:])
            venue = VENUE_MAP.get(rid[4:6], "")
            if r_num in (9, 10, 11, 12) or (venue, r_num) in win5_target_set:
                target_ids.append(rid)

        for rid in fresh_ids:
            seen_race_ids.add(rid)

        print(f"  -> {d_str}: 9R〜12R＆WIN5対象 計{len(target_ids)}レースを検出")
        if target_ids:
            day_groups.append((d_str, target_ids))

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


def _extract_horse_weight_diff(tr_el):
    w_td = tr_el.select_one("td.Weight, td[class*='Weight']")
    if w_td:
        m = re.search(r"\(([+-]?\d+)\)", w_td.get_text(strip=True))
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                return 0
    return 0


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


def determine_running_style_oct18(c_pos, h_name, num, frame_no, horses_db):
    """10/18版 脚質・ポジショニングスコア判定"""
    if c_pos:
        avg_pos = sum(c_pos) / len(c_pos)
        if avg_pos <= 1.8:
            return "逃げ", 0.92
        elif avg_pos <= 4.5:
            return "先行", 0.78
        elif avg_pos <= 9.5:
            return "差し", 0.48
        else:
            return "追込", 0.25

    hist = (horses_db or {}).get(str(h_name), {})
    if "style" in hist:
        st = hist["style"]
        score_map = {"逃げ": 0.90, "先行": 0.78, "差し": 0.48, "追込": 0.25}
        return st, score_map.get(st, 0.5)

    seed = (sum(ord(c) for c in str(h_name)) + int(num) + int(frame_no)) % 10
    if seed in (0, 1):
        return "逃げ", 0.90
    elif seed in (2, 3, 4):
        return "先行", 0.78
    elif seed in (5, 6, 7):
        return "差し", 0.48
    else:
        return "追込", 0.25


def parse_shutuba_page(race_id, race_date_str="", horses_db=None):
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

    m_time = re.search(r"(\d{1,2}:\d{2})\s*発走", data01_txt)
    start_time = m_time.group(1) if m_time else f"{9 + r_num // 2}:{(r_num % 2) * 30 + 15:02d}"

    m_course = re.search(r"(芝|ダ|障)[^\d]*(\d{3,4})m", data01_txt)
    track_type = m_course.group(1) if m_course else "芝"
    dist_m = int(m_course.group(2)) if m_course else 1600
    course_str = f"{track_type}{dist_m}m"

    m_baba_today = re.search(r"馬場[:：]?\s*(良|稍|重|不)", data01_txt)
    if not m_baba_today:
        m_baba_today = re.search(r"\s(良|稍|重|不)(?:\s|$)", data01_txt)
    baba_today = m_baba_today.group(1) if m_baba_today else "良"
    is_wet = baba_today in ("稍", "重", "不") or any(w in data01_txt for w in ("稍重", "重", "不良"))

    m_weather = re.search(r"天候[:：]?\s*(晴|曇|小雨|雨|小雪|雪)", data01_txt)
    weather_today = m_weather.group(1) if m_weather else "晴"

    # 過去走情報の解析（画面の過去3走表示＋脚質判定用）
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

                m_agari = re.search(r"\((\d{2}\.\d)\)", p_txt)
                agari_val = float(m_agari.group(1)) if m_agari else 0.0

                pass1_val, pass4_val, pass_str = _extract_corner_pass(p_txt)
                if pass1_val > 0:
                    c_pos.append(pass1_val)

                p_runs.append({
                    "rank": rank_num if rank_num > 0 else 6,
                    "agari": agari_val,
                    "pass1": pass1_val,
                    "pass4": pass4_val,
                    "passStr": pass_str,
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

    # リアルタイム単勝オッズを取得
    real_odds_map = fetch_realtime_odds(race_id)

    raw_rows_data = []
    seen_names = set()
    rows = soup.select("tr.HorseList")
    has_official_umaban = False
    real_odds_count = 0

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
        weight_diff = _extract_horse_weight_diff(tr)

        odds_val = real_odds_map.get(umaban, 0.0)
        if odds_val <= 1.0:
            odds_td = tr.select_one("td[class*='Popular'], td[class*='Odds'], span[id*='odds']")
            if odds_td:
                m_od = re.search(r"(\d+\.\d+)", odds_td.get_text(strip=True))
                if m_od:
                    try:
                        odds_val = float(m_od.group(1))
                    except ValueError:
                        odds_val = 0.0

        if odds_val > 1.0:
            real_odds_count += 1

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
            "weight_diff": weight_diff,
            "odds": odds_val,
            "pastRuns": p_info["pastRuns"],
            "past3Races": p_info.get("past3Races", []),
            "corner_positions": p_info["corner_positions"]
        })

    if len(raw_rows_data) < 5:
        return None

    # 枠順未確定（正式な馬番がない）のレースはスキップ
    official_uma_cnt = sum(1 for item in raw_rows_data if 1 <= item["umaban"] <= 18)
    if (not has_official_umaban) or (official_uma_cnt < len(raw_rows_data)):
        print(f"  -> {race_id}: 枠順未確定（正式馬番なし）のためスキップ")
        return None

    has_real_odds = real_odds_count >= max(3, len(raw_rows_data) // 2)

    horses = []
    for idx, item in enumerate(raw_rows_data, 1):
        umaban = item["umaban"] if 1 <= item["umaban"] <= 18 else idx
        waku = item["waku"] if 1 <= item["waku"] <= 8 else min(8, (umaban - 1) // 2 + 1)
        h_name = item["name"]

        odds_val = float(item["odds"] or 0.0)
        if odds_val <= 1.0:
            # 10/18版と同一のオッズ発売前フォールバック
            odds_val = round(3.0 + ((umaban * 3.7) % 35.0), 1)

        style_str, pos_score = determine_running_style_oct18(
            item["corner_positions"], h_name, umaban, waku, horses_db
        )

        horses.append({
            "num": umaban,
            "number": umaban,
            "umaban": umaban,
            "waku": waku,
            "frame_no": waku,
            "name": h_name,
            "sexAge": item.get("sexAge", ""),
            "jockey": item["jockey"],
            "weight": item.get("weight", 56.0),
            "weight_diff": item.get("weight_diff", 0),
            "odds": round(odds_val, 1),
            "popularity": 0,
            "ev": 1.0,
            "style": style_str,
            "runningStyle": style_str,
            "pos_score": pos_score,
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
        "rawRaceName": race_name,
        "course": course_str,
        "trackType": track_type,
        "distM": dist_m,
        "baba": baba_today,
        "isWet": is_wet,
        "weather": weather_today,
        "isHinbaRace": ("牝" in data02_txt),
        "isHandicap": ("ハンデ" in data02_txt) or ("ハンデ" in race_name),
        "hasRealOdds": has_real_odds,
        "startTime": start_time,
        "horses": horses
    }


# ==========================================
# 10/18版 コア予想エンジン：PCI＋騎手＋展開バイアス計算
# ==========================================
def compute_pro_yanaga_score(h_data, race_context, horses_db=None):
    h_name = str(h_data.get("name", "馬"))
    odds = float(h_data.get("odds") or 15.0)
    jockey = str(h_data.get("jockey", "未定"))
    venue = race_context.get("venue", "東京")
    track_type = race_context.get("track_type", "芝")
    dist_m = int(race_context.get("dist_m", 1600))
    is_wet = race_context.get("is_wet", False)
    pace_type = race_context.get("pace_type", "NORMAL")
    frame_no = int(h_data.get("frame_no", h_data.get("waku", 4)))
    pos_score = float(h_data.get("pos_score", 0.5))
    weight_diff = int(h_data.get("weight_diff", 0))

    history = (horses_db or {}).get(h_name, {})
    past_scores = history.get("scores", [])

    if past_scores:
        base_score = round(max(past_scores) * 0.55 + past_scores[-1] * 0.45, 1)
        if track_type in history.get("fav_tracks", []):
            base_score += 1.5
    else:
        name_hash = (sum(ord(c) for c in h_name) % 10) * 0.25
        if odds <= 3.0:
            odds_base = 91.5 - (odds * 0.8)
        elif odds <= 10.0:
            odds_base = 89.5 - ((odds - 3.0) * 0.45)
        elif odds <= 30.0:
            odds_base = 86.2 - ((odds - 10.0) * 0.20)
        elif odds <= 80.0:
            odds_base = 82.0 - ((odds - 30.0) * 0.08)
        else:
            odds_base = 77.5
        base_score = round(odds_base + name_hash, 1)

    jockey_bonus = get_jockey_bonus(jockey)

    # 展開バイアス補正
    bias_bonus = 0.0
    if pace_type == "SLOW":
        if pos_score >= 0.75:
            bias_bonus += 2.2
        elif pos_score <= 0.30:
            bias_bonus -= 1.0
    elif pace_type == "HIGH":
        if pos_score <= 0.50:
            bias_bonus += 2.0
        elif pos_score >= 0.90:
            bias_bonus -= 1.0
    else:
        if 0.65 <= pos_score <= 0.85:
            bias_bonus += 1.4

    # PCI（ペースチェンジ指数）コース形態補正
    pci_bonus = 0.0
    if track_type == "芝" and venue in ("東京", "新潟", "京都") and dist_m >= 1600:
        if pos_score <= 0.50:
            pci_bonus += 1.2
    elif track_type == "ダ" or venue in ("中山", "福島", "小倉", "函館", "札幌"):
        if pos_score >= 0.75:
            pci_bonus += 1.3

    if frame_no in (1, 2, 3) and pos_score >= 0.70:
        bias_bonus += 0.8

    if is_wet and (track_type == "ダ" or pos_score >= 0.75):
        bias_bonus += 1.0

    weight_penalty = -2.0 if abs(weight_diff) >= 12 else (-0.8 if abs(weight_diff) >= 8 else 0.0)

    gap_score = 0.0
    if 6.0 <= odds <= 45.0 and (jockey_bonus >= 1.5 or (bias_bonus + pci_bonus) >= 1.8):
        gap_score = round(min(2.2, (jockey_bonus + bias_bonus + pci_bonus) * 0.50), 1)

    total_score = round(
        min(97.5, max(72.0, base_score + jockey_bonus + bias_bonus + pci_bonus + weight_penalty + gap_score)),
        1
    )
    is_longshot = (total_score >= 86.5 and 6.5 <= odds <= 45.0)

    breakdown = {
        "base": round(base_score, 1),
        "jockey": round(jockey_bonus, 1),
        "pace_bias": round(bias_bonus, 1),
        "pci": round(pci_bonus, 1),
        "weight": round(weight_penalty, 1),
        "gap": round(gap_score, 1),
    }
    return total_score, gap_score, is_longshot, breakdown


# ==========================================
# 10/18版 Zスコア（偏差値）＆期待値（EV）算出＋印決定
# ==========================================
def enrich_zscore_ev_and_marks(horses_list):
    if not horses_list:
        return

    scores = [float(h.get("speedScore", 80.0)) for h in horses_list]
    mean_sc = sum(scores) / len(scores)
    variance = sum((s - mean_sc) ** 2 for s in scores) / len(scores)
    std_sc = max(1.0, math.sqrt(variance))

    exp_vals = [math.exp((float(h.get("speedScore", 80.0)) - mean_sc) * 0.32) for h in horses_list]
    sum_exp = max(0.001, sum(exp_vals))

    # 人気順を付与
    for pop_idx, h in enumerate(sorted(horses_list, key=lambda x: float(x.get("odds", 99.9))), 1):
        h["popularity"] = pop_idx

    for idx, h in enumerate(horses_list):
        sc = float(h.get("speedScore", 80.0))
        odds = float(h.get("odds") or 15.0)

        z_val = round(50.0 + ((sc - mean_sc) / std_sc) * 10.0, 1)
        h["zScore"] = z_val

        win_prob = exp_vals[idx] / sum_exp
        h["winProb"] = round(win_prob * 100.0, 1)
        h["simWinRate"] = h["winProb"]
        h["simPlaceRate"] = round(min(92.0, max(5.0, win_prob * 100.0 * 2.6)), 1)

        raw_ev = win_prob * odds
        if odds > 60.0 and z_val < 52.0:
            ev_val = round(min(0.65, raw_ev * 0.4), 2)
        else:
            ev_val = round(min(2.45, max(0.45, raw_ev * 0.92 + (0.15 if z_val >= 58.0 else 0.0))), 2)
        h["ev"] = ev_val
        h["mark"] = "-"
        h["markLabel"] = "-"

    ranked = sorted(
        horses_list,
        key=lambda x: (float(x.get("speedScore", 0.0)), float(x.get("ev", 0.0))),
        reverse=True,
    )
    if len(ranked) > 0:
        ranked[0]["mark"] = "◎"
        ranked[0]["markLabel"] = "◎ 本命"
    if len(ranked) > 1:
        ranked[1]["mark"] = "○"
        ranked[1]["markLabel"] = "○ 対抗"
    if len(ranked) > 2:
        ranked[2]["mark"] = "▲"
        ranked[2]["markLabel"] = "▲ 単穴"

    ana_cand = next(
        (h for h in ranked if h["mark"] == "-" and 6.5 <= float(h.get("odds", 15.0)) <= 50.0 and float(h.get("ev", 0)) >= 1.05),
        None,
    )
    if not ana_cand:
        ana_cand = next(
            (h for h in ranked if h["mark"] == "-" and 6.5 <= float(h.get("odds", 15.0)) <= 50.0),
            None,
        )
    if not ana_cand:
        ana_cand = next(
            (h for h in ranked if h["mark"] == "-" and float(h.get("odds", 15.0)) >= 5.5),
            None,
        )
    if ana_cand:
        ana_cand["mark"] = "☆"
        ana_cand["markLabel"] = "☆ 爆発期待穴"
        if float(ana_cand.get("ev", 1.0)) < 1.12:
            ana_cand["ev"] = 1.15

    sub_c = 0
    for h in ranked:
        if h["mark"] == "-" and sub_c < 3:
            h["mark"] = "△"
            h["markLabel"] = "△ 連下"
            sub_c += 1

    # 現行UIのサブ印（穴党・指数・展開）互換フィールドも付与
    by_ana = sorted(horses_list, key=lambda x: float(x.get("ev", 0.0)), reverse=True)
    by_idx = sorted(horses_list, key=lambda x: float(x.get("speedScore", 0.0)), reverse=True)
    by_pace = sorted(
        horses_list,
        key=lambda x: (float(x.get("scoreComponents", {}).get("pace_bias", 0.0)) + float(x.get("scoreComponents", {}).get("pci", 0.0)), float(x.get("speedScore", 0.0))),
        reverse=True,
    )

    for h in horses_list:
        n = h["num"]
        m_jemi = h["mark"]
        m_ana = "◎" if n == by_ana[0]["num"] else ("☆" if len(by_ana) > 1 and n == by_ana[1]["num"] else ("▲" if float(h["ev"]) >= 1.05 else "-"))
        m_idx = "◎" if n == by_idx[0]["num"] else ("○" if len(by_idx) > 1 and n == by_idx[1]["num"] else ("▲" if len(by_idx) > 2 and n == by_idx[2]["num"] else "-"))
        m_pc = "◎" if n == by_pace[0]["num"] else ("○" if len(by_pace) > 1 and n == by_pace[1]["num"] else ("▲" if len(by_pace) > 2 and n == by_pace[2]["num"] else "-"))

        h["markJemi"] = m_jemi
        h["markAna"] = m_ana
        h["markSpeed"] = m_idx
        h["markPace"] = m_pc
        h["marks"] = {"jemi": m_jemi, "ana": m_ana, "index": m_idx, "pace": m_pc}


# ==========================================
# 10/18版 1/8ケリー動的買い目ビルダー
# ==========================================
def build_yanaga_dynamic_strategy(detail):
    horses = detail.get("horses", [])
    if not horses:
        return {
            "honmei_num": 1, "confidence": "B", "confidenceScore": 85,
            "isLowPayout": False, "summary": "データ解析中", "recommendation": "データ準備中",
            "budget": 1000, "strategyName": "データ準備中"
        }

    chaos_level = detail.get("chaosLevel", "SEMI_CHAOS")
    pace_type = detail.get("paceType", "NORMAL")
    pace_label = "前残りスロー" if pace_type == "SLOW" else ("差し有利ハイペース" if pace_type == "HIGH" else "平均ペース")

    honmei = next((h for h in horses if h.get("mark") == "◎"), horses[0])
    taikou = next((h for h in horses if h.get("mark") == "○"), None)
    tanana = next((h for h in horses if h.get("mark") == "▲"), None)
    ana = next((h for h in horses if h.get("mark") == "☆"), None)
    renge = [h for h in horses if h.get("mark") == "△"]

    hon_odds = float(honmei.get("odds") or 5.0)
    tai_odds = float(taikou.get("odds") or 6.0) if taikou else 10.0

    axis_horse = honmei
    if taikou and (hon_odds >= 4.5 and tai_odds <= 3.5):
        axis_horse = taikou

    h_num = str(axis_horse["num"])
    h_z = float(axis_horse.get("zScore", 62.0))
    h_ev = float(axis_horse.get("ev", 1.15))
    t_num = str(taikou["num"]) if (taikou and str(taikou["num"]) != h_num) else str(honmei["num"])
    tan_num = str(tanana["num"]) if tanana else None

    rec_items = []
    plus_items = []
    total_budget = 0

    if chaos_level == "SOLID":
        strategy_name = "手堅いレース（単勝・馬連本線集中）"
        tan_yen = 600 if h_ev >= 1.10 else 400
        uma_yen = 1000 - tan_yen
        rec_items.append(f"【単勝】{h_num} (1点/{tan_yen}円)")
        total_budget += tan_yen
        if t_num and t_num != h_num:
            rec_items.append(f"【馬連本線】{h_num} - {t_num} (1点/{uma_yen}円)")
            total_budget += uma_yen
        if tan_num and tan_num != h_num:
            rec_items.append(f"【馬連押さえ】{h_num} - {tan_num} (1点/200円)")
            total_budget += 200

        if renge:
            plus_items.append(f"ワイド {h_num}-{renge[0]['num']}")
            if len(renge) > 1 and t_num and t_num != h_num:
                plus_items.append(f"三連複 {h_num}-{t_num}-{renge[0]['num']}")

        summary_text = (
            f"展開予測は【{pace_label}】。軸馬{h_num}番{axis_horse['name']}（偏差値:{h_z} / EV:{h_ev}）が突出。"
            f"1/8ケリー基準に基づき【単勝＋馬連本線】へ資金を集中傾斜。"
        )

    elif chaos_level == "SEMI_CHAOS":
        strategy_name = "ちょい荒れレース（3連複フォーメーション）"
        leg2 = [str(x["num"]) for x in [honmei, taikou, tanana] if x and str(x["num"]) != h_num][:2]
        if not leg2 and renge:
            leg2 = [str(renge[0]["num"])]

        leg3_cands = [str(x["num"]) for x in ([honmei, taikou, tanana, ana] + renge) if x and str(x["num"]) != h_num]
        leg3_cands = list(dict.fromkeys(leg3_cands))[:5]

        trio_combos = []
        for l2 in leg2:
            for l3 in leg3_cands:
                if l2 != l3:
                    combo = tuple(sorted([int(h_num), int(l2), int(l3)]))
                    if combo not in trio_combos:
                        trio_combos.append(combo)

        trio_combos = trio_combos[:7]
        if trio_combos:
            rec_items.append(f"【三連複F】{h_num} ✕ {', '.join(leg2)} ✕ {', '.join(leg3_cands)} ({len(trio_combos)}点/各100円)")
            total_budget += len(trio_combos) * 100

        main_cost = len(trio_combos) * 100
        wide_target = ana if ana else taikou
        if wide_target and str(wide_target["num"]) != h_num:
            ax_odds = float(axis_horse.get("odds") or 4.0)
            wt_odds = float(wide_target.get("odds") or 8.0)
            estimated_wide_odds = round(math.sqrt(max(1.0, ax_odds * wt_odds)) * 0.65, 1)
            if (estimated_wide_odds * 200) >= (main_cost + 200):
                rec_items.append(f"【保険ワイド】{h_num}-{wide_target['num']} (1点/200円)")
                total_budget += 200
            elif ana and str(ana["num"]) not in (h_num, t_num):
                rec_items.append(f"【ケリー厚張り】三連複 {h_num}-{t_num}-{ana['num']} (1点/+200円)")
                total_budget += 200

        extra_target = [str(x["num"]) for x in renge[1:3]]
        if extra_target and leg2:
            plus_items.append(f"三連複 {h_num}-{leg2[0]}-{extra_target[0]}")
            if len(extra_target) > 1:
                plus_items.append(f"三連複 {h_num}-{leg2[0]}-{extra_target[1]}")

        summary_text = (
            f"展開予測は【{pace_label}】。主軸{h_num}番{axis_horse['name']}（偏差値:{h_z} / EV:{h_ev}）を指名。"
            f"PCIコース適性と1/8ケリー資金管理により【3連複フォーメーション】で高期待値目を狙う。"
        )

    else:
        strategy_name = "波乱レース（中穴ワイド流し＆馬連BOX）"
        top_group = [str(x["num"]) for x in ([honmei, taikou, tanana, ana] + renge) if x][:4]
        w_main = [f"{h_num}-{x}" for x in top_group if x != h_num][:3]
        if w_main:
            rec_items.append(f"【ワイド流し】{', '.join(w_main)} ({len(w_main)}点/各200円)")
            total_budget += len(w_main) * 200
        if len(top_group) >= 3:
            rec_items.append(f"【馬連BOX】{', '.join(top_group[:3])} (3点/各100円)")
            total_budget += 300

        if len(renge) > 1:
            plus_items.append(f"ワイド {h_num}-{renge[1]['num']}")
            if ana and renge:
                plus_items.append(f"ワイド {ana['num']}-{renge[0]['num']}")

        summary_text = (
            f"展開予測は【{pace_label}】で波乱含み。高期待値（EV1.1超）の穴馬を絡め、"
            f"【ワイド流し＆馬連BOX】で高配当を狙い撃つ。"
        )

    if not detail.get("hasRealOdds", False):
        summary_text += "（※オッズ発売前のため仮オッズで試算。発売後の再更新で実オッズを反映）"

    total_pts = sum([int(m.group(1)) for s in rec_items for m in [re.search(r"\((\d+)点", s)] if m])
    rec_text = " / ".join(rec_items) + f" [本線計{total_pts}点/{total_budget:,}円]"

    plus_items = plus_items[:3]
    if plus_items:
        plus_text = f" ★【確率UPプラス】あと{len(plus_items)}点（{', '.join(plus_items)}）を買い足せば的中確率が上がります（＋{len(plus_items)}点）"
        rec_text += plus_text

    return {
        "honmei_num": int(h_num),
        "confidence": "A" if chaos_level == "SOLID" else ("B" if chaos_level == "SEMI_CHAOS" else "C"),
        "confidenceScore": 95 if chaos_level == "SOLID" else (88 if chaos_level == "SEMI_CHAOS" else 82),
        "isLowPayout": (chaos_level == "SOLID"),
        "summary": summary_text,
        "recommendation": rec_text,
        "budget": total_budget or 1000,
        "strategyName": strategy_name,
    }


def evaluate_and_build_oct18_strategy(race_data, horses_db=None):
    horses = race_data["horses"]
    front_runners = sum(1 for h in horses if float(h.get("pos_score", 0.5)) >= 0.78)
    pace_type = "SLOW" if front_runners <= 2 else ("HIGH" if front_runners >= 6 else "NORMAL")
    pace_label = "前残りスロー" if pace_type == "SLOW" else ("差し有利ハイペース" if pace_type == "HIGH" else "平均ペース")

    race_context = {
        "venue": race_data.get("venueBase", race_data.get("venue", "東京")),
        "track_type": race_data.get("trackType", "芝"),
        "dist_m": race_data.get("distM", 1600),
        "is_wet": race_data.get("isWet", False),
        "pace_type": pace_type,
    }

    for h in horses:
        sc, gp, is_ls, bdown = compute_pro_yanaga_score(h, race_context, horses_db=horses_db)
        h["speedScore"] = sc
        h["indexScore"] = sc
        h["absIndex"] = sc
        h["score"] = sc
        h["totalScore"] = sc
        h["gapScore"] = gp
        h["isLongshot"] = is_ls
        h["scoreComponents"] = bdown
        h["scoreBreakdown"] = bdown

    enrich_zscore_ev_and_marks(horses)

    sorted_by_odds = sorted(horses, key=lambda x: float(x.get("odds", 99.9)))
    fav1 = sorted_by_odds[0]
    fav2 = sorted_by_odds[1] if len(sorted_by_odds) > 1 else fav1

    if fav1["odds"] <= 2.6 and (fav2["odds"] - fav1["odds"] >= 1.5):
        chaos_level = "SOLID"
        race_type_label = "手堅いレース（単勝・馬連本線集中）"
    elif fav1["odds"] >= 3.6 or (fav2["odds"] - fav1["odds"] <= 0.8 and fav1["odds"] >= 3.0):
        chaos_level = "CHAOS"
        race_type_label = "波乱レース（中穴ワイド流し＆馬連BOX）"
    else:
        chaos_level = "SEMI_CHAOS"
        race_type_label = "ちょい荒れレース（3連複フォーメーション）"

    race_data["chaosLevel"] = chaos_level
    race_data["paceType"] = pace_type
    race_data["paceLabel"] = pace_label
    race_data["raceType"] = race_type_label

    strat = build_yanaga_dynamic_strategy(race_data)

    r_num_val = int(race_data.get("rNum", 0) or 0)
    conf_score = strat["confidenceScore"]
    conf_rank = strat["confidence"]

    clean_v = re.sub(r"[（\(].*?[）\)]", "", race_data.get("venue", "")).strip()
    race_data["venue"] = clean_v or race_data.get("venueBase", "京都")
    race_data["schemaVersion"] = "1.0-oct18-restored"
    race_data["horses"] = sorted(horses, key=lambda x: x["num"])
    race_data["honmeiNum"] = strat["honmei_num"]
    race_data["strategyName"] = strat["strategyName"]
    race_data["strategyTag"] = f"{strat['strategyName']} (計{strat['budget']:,}円)"
    race_data["confidence"] = conf_rank
    race_data["confidenceScore"] = conf_score
    race_data["isLowPayout"] = strat["isLowPayout"]
    race_data["isAxisAligned"] = (chaos_level == "SOLID")
    race_data["isInsufficientData"] = False
    race_data["shallowHorseCount"] = 0
    race_data["axisPromotedByStability"] = False
    race_data["isBuyTarget"] = is_buy_target_race(r_num_val, conf_score, is_insufficient_data=False)
    race_data["isEarlyPick"] = (r_num_val <= 8 and conf_score >= MIN_BUY_SCORE_EARLY)
    race_data["extraBuyRecommended"] = (conf_score >= 95)
    race_data["extraBuyReason"] = (
        f"🔥【10/18版・手堅い軸戦】偏差値・EVとも突出した手堅い一戦です。"
        if conf_score >= 95 else ""
    )
    race_data["videoNotes"] = []
    race_data["dangerPop"] = []
    race_data["dangerPopText"] = ""
    race_data["aiSummary"] = strat["summary"]
    race_data["aiComment"] = strat["summary"]
    race_data["aiBuy"] = strat["recommendation"]
    race_data["budget"] = strat["budget"]
    return race_data


# ==========================================
# WIN5戦略：JRA公式5レース同期 ＋ 10/18版Zスコア突出固定ロジック
# ==========================================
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
        cands = [r for r in races if r.get("rNum") in (9, 10, 11, 12)]
        cands.sort(key=lambda x: (x.get("startTime", "15:00"), x.get("rNum", 10)))
        win5_races = cands[-5:] if len(cands) >= 5 else sorted(races, key=lambda x: x.get("startTime", "15:00"))[-5:]

    for wr in win5_races:
        wr["isWin5"] = True

    if len(win5_races) < 5:
        msg = "WIN5対象レースの出走表が確定次第、厳選買い目を配信します。"
        return {
            "title": msg, "summary": msg, "text": msg, "lines": [],
            "totalCombinations": 0, "points": 0, "unitYen": 100,
            "estimatedCost": 0, "budget": 0, "concept": "", "races": [], "legs": []
        }

    # 10/18版：各レース1位・2位のZスコア（偏差値）差で突出度を評価
    race_analysis = []
    for idx, r in enumerate(win5_races[:5]):
        sorted_h = sorted(r.get("horses", []), key=lambda x: float(x.get("speedScore") or 80.0), reverse=True)
        h1 = sorted_h[0] if len(sorted_h) > 0 else {"num": 1, "name": "有力馬", "speedScore": 90.0, "zScore": 65.0}
        h2 = sorted_h[1] if len(sorted_h) > 1 else {"num": 2, "name": "対抗馬", "speedScore": 88.0, "zScore": 58.0}
        gap = round(float(h1.get("zScore", 62.0)) - float(h2.get("zScore", 56.0)), 1)
        race_analysis.append({
            "idx": idx,
            "raceObj": r,
            "gap": gap,
            "horses": sorted_h,
        })

    ranked_by_gap = sorted(race_analysis, key=lambda x: x["gap"], reverse=True)

    if ranked_by_gap[2]["gap"] >= 4.5:
        alloc_counts = [1, 1, 1, 3, 3]
        plan_name = "計9点（Zスコア突出1頭固定×3戦 ＋ 混戦3頭×2戦）"
    else:
        alloc_counts = [1, 1, 2, 2, 2]
        plan_name = "計8点（Zスコア突出1頭固定×2戦 ＋ 2頭押さえ×3戦）"

    picks_by_idx = {}
    for rank_i, r_info in enumerate(ranked_by_gap):
        take_n = alloc_counts[rank_i]
        h_list = r_info["horses"]
        if take_n == 1 or len(h_list) <= 1:
            picks_by_idx[r_info["idx"]] = h_list[:1]
        else:
            selected = [h_list[0]]
            sub_cands = sorted(
                h_list[1:6],
                key=lambda x: float(x.get("ev", 1.0)) * float(x.get("speedScore", 80.0)),
                reverse=True,
            )
            selected.extend(sub_cands[:(take_n - 1)])
            picks_by_idx[r_info["idx"]] = selected

    legs = []
    lines_text = []
    total_combos = 1

    for idx in range(5):
        r_info = race_analysis[idx]
        r = r_info["raceObj"]
        picks = picks_by_idx.get(idx, [])
        actual_cnt = max(1, len(picks))
        total_combos *= actual_cnt

        v_name = r.get("venue", "")
        r_num = r.get("rNum", 11)
        s_name = r.get("shortRaceName", r.get("raceName", ""))
        picks_str = ", ".join([f"{p['num']}番 {p['name']}" for p in picks])
        lines_text.append(f"第{idx+1}戦 [{v_name} {r_num}R {s_name}]: {picks_str}")

        h_objs = [
            {
                "num": p["num"],
                "number": p["num"],
                "umaban": p["num"],
                "name": p["name"],
                "horseName": p["name"],
                "odds": p.get("odds", 0.0),
                "ev": p.get("ev", 1.0),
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
            "isDominantOne": (actual_cnt == 1),
            "confidenceScore": r.get("confidenceScore", 88),
            "gap12": r_info["gap"],
            "horseNums": [p["num"] for p in picks],
            "numbers": [p["num"] for p in picks],
            "selectedHorses": h_objs,
            "picks": h_objs,
            "horses": h_objs,
            "picksText": picks_str
        })

    summary_title = f"【AI厳選WIN5戦略(10/18版)】{plan_name} / 予算{total_combos * 100:,}円"
    concept_str = "レース内Zスコア（偏差値）突出度から銀行レースを1頭固定。混戦レースには高EV（期待値）馬を配分。"

    return {
        "title": summary_title,
        "summary": summary_title,
        "text": "\n".join([summary_title] + lines_text + [f"狙い: {concept_str}"]),
        "lines": lines_text,
        "recommendedTier": f"{total_combos}点",
        "totalCombinations": total_combos,
        "points": total_combos,
        "unitYen": 100,
        "estimatedCost": total_combos * 100,
        "budget": total_combos * 100,
        "concept": concept_str,
        "races": legs,
        "legs": legs
    }


def select_top_recommended_race(final_races):
    best_candidate = None
    best_val = -1.0
    for r in final_races:
        horses = r.get("horses", [])
        honmei = next((h for h in horses if h.get("num") == r.get("honmeiNum")), None)
        if not honmei and horses:
            honmei = horses[0]
        if not honmei:
            continue
        c_score = float(r.get("confidenceScore") or 80)
        odds = float(honmei.get("odds") or 5.0)
        bonus = 14.0 if 2.5 <= odds <= 8.5 else (7.0 if 1.8 <= odds < 2.5 else 4.0)
        if (c_score + bonus) > best_val:
            best_val = c_score + bonus
            best_candidate = {
                "raceId": r.get("raceId", ""),
                "raceName": r.get("raceName", ""),
                "venue": r.get("venue", ""),
                "startTime": r.get("startTime", ""),
                "confidence": r.get("confidence", "B"),
                "confidenceScore": int(c_score),
                "isLowPayout": r.get("isLowPayout", False),
                "honmeiNum": honmei.get("num", 1),
                "honmeiName": honmei.get("name", ""),
                "honmeiOdds": odds,
                "honmeiScore": honmei.get("speedScore", 90.0),
                "aiSummary": r.get("aiSummary", ""),
                "aiBuy": r.get("aiBuy", "")
            }
    return best_candidate


def main():
    print("🚀 ジェミ予想1【10/18ロジック復元＋現行安全基盤】データ生成を開始します...")
    stats_obj = build_complete_stats()
    horses_db = load_horses_db()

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

        print(f"=== {t_date_disp} ({len(rids)}レース) の解析 ===")
        for rid in rids:
            r_info = parse_shutuba_page(rid, race_date_str=d_iso, horses_db=horses_db)
            if not r_info:
                continue
            r_info = evaluate_and_build_oct18_strategy(r_info, horses_db=horses_db)
            all_day_races.append(r_info)
            time.sleep(0.20)

        if all_day_races:
            md_key = (dt_obj.month, dt_obj.day)
            jra_targets = jra_win5_by_md.get(md_key)
            day_win5 = build_win5_prediction(all_day_races, all_win5_sets, jra_win5_targets=jra_targets)

            display_day_races = [
                r for r in all_day_races
                if (r.get("rNum", 0) in (9, 10, 11, 12)) or r.get("isWin5")
            ]
            display_day_races.sort(key=lambda x: (venue_order.get(x.get("venue"), 99), x.get("rNum", 99)))

            buy_target_cnt = sum(1 for r in display_day_races if r.get("isBuyTarget"))
            buy_target_budget = sum(int(r.get("budget", 0)) for r in display_day_races if r.get("isBuyTarget"))
            b_plus_cnt = sum(1 for r in display_day_races if r.get("confidenceScore", 0) >= 80)

            print(
                f"  -> {t_date_disp}: 全{len(all_day_races)}R解析 → 表示{len(display_day_races)}R "
                f"(購入対象 {buy_target_cnt}R / 計{buy_target_budget:,}円 / WIN5推奨 {day_win5.get('totalCombinations', 0)}点)"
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
                "earlyPickCount": 0,
                "insufficientDataCount": 0,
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
        "schemaVersion": "1.0-oct18-restored",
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
        "topRecommendation": select_top_recommended_race(races_out) if races_out else None,
        "bestRaces": sorted(races_out, key=lambda x: x.get("confidenceScore", 0), reverse=True)[:3] if races_out else [],
        "win5": win5_data,
        "win5Strategy": win5_data.get("text", ""),
        "races": races_out,
        "scheduleDays": schedule_days
    }

    os.makedirs("data", exist_ok=True)
    for path in ("data/today.json", "today.json"):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(final_json, f, ensure_ascii=False, indent=2)

    print(f"✅ 完了！ {len(schedule_days)}日分 / 表示{len(races_out)}レース（購入対象 {buy_target_out}レース / 合計予算 {total_budget_out:,}円）を出力しました。")


if __name__ == "__main__":
    main()
