import os
import re
import json
import time
import math
import random
import datetime
import itertools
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

# 既存ジェミ予想（today.json / stats.json等）とは完全分離。horse_features.jsonのみ読み取り専用で参照。
HORSE_FEATURES_PATH = "data/horse_features.json"
WIN5_DATA_PATH = "data/win5_data.json"
BUDGET_TIERS = [800, 1600, 3600, 7200, 14400]

STANDARD_TIMES_TURF = {
    1000: 56.2, 1200: 68.5, 1400: 81.2, 1500: 88.0, 1600: 93.8,
    1800: 106.8, 2000: 119.5, 2200: 132.4, 2400: 145.5, 2500: 152.5,
    2600: 159.5, 3000: 185.5, 3200: 196.5, 3400: 211.0, 3600: 224.0
}
STANDARD_TIMES_DIRT = {
    1000: 59.0, 1150: 68.5, 1200: 71.5, 1300: 78.0, 1400: 84.3,
    1600: 97.2, 1700: 105.0, 1800: 112.2, 1900: 118.8, 2000: 125.8,
    2100: 131.8, 2400: 153.0
}


def _norm_name(name):
    return re.sub(r"\s+", "", str(name or "")).strip()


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
            print(f"Fetch retry ({i+1}/{retries}) {url}: {e}")
            time.sleep(1.0)
    return ""


def load_horse_features_readonly(path=HORSE_FEATURES_PATH):
    """既存の前走不利DBを読み取り専用で参照（書き込みは一切行わない）"""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return {}
        return {_norm_name(k): v for k, v in raw.items() if isinstance(v, dict)}
    except Exception:
        return {}


def load_existing_win5_history(path=WIN5_DATA_PATH):
    default_hist = {
        "totalWeeks": 0,
        "hitWeeks": 0,
        "totalInvestment": 0,
        "totalReturn": 0,
        "roi": None,
        "records": []
    }
    if not os.path.exists(path):
        return default_hist
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("history"), dict):
            return d["history"]
    except Exception:
        pass
    return default_hist


def fetch_jra_win5_schedule():
    url = "https://www.jra.go.jp/kouza/win5/info/racelist.html"
    html = fetch_html(url, default_enc="cp932")
    if not html:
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
    return win5_by_md


def fetch_netkeiba_win5_info():
    """netkeiba WIN5ページから対象5レースIDとキャリーオーバー金額（あれば）を取得"""
    carryover = 0
    win5_sets = []
    for url in (
        "https://race.netkeiba.com/top/win5.html",
        "https://race.netkeiba.com/top/win5.html?idx=0",
        "https://race.netkeiba.com/top/win5.html?idx=1",
    ):
        html = fetch_html(url, default_enc="euc_jp")
        if not html:
            continue
        if carryover == 0:
            m_co = re.search(r"キャリーオーバー[^\d]{0,15}([\d,]+)\s*円", html)
            if m_co:
                try:
                    carryover = int(m_co.group(1).replace(",", ""))
                except Exception:
                    pass
        found = re.findall(r"race_id=(\d{12})", html)
        uniq = []
        for rid in found:
            if rid not in uniq:
                uniq.append(rid)
        if len(uniq) >= 5:
            cand = uniq[:5]
            if cand not in win5_sets:
                win5_sets.append(cand)
    return win5_sets, carryover


def get_target_win5_dates(jra_by_md=None, max_days=3):
    """
    2026年4月からのWIN5土曜日通年発売・祝日開催に対応。
    今日から直近のWIN5発売開催日（最大3日分）をリストで返す。
    """
    now = datetime.datetime.now(JST)
    results = []

    if jra_by_md:
        for offset in range(0, 15):
            cand = now + datetime.timedelta(days=offset)
            if (cand.month, cand.day) in jra_by_md:
                results.append((cand.strftime("%Y%m%d"), cand))
                if len(results) >= max_days:
                    break

    if not results:
        for offset in range(0, 10):
            cand = now + datetime.timedelta(days=offset)
            if cand.weekday() in (5, 6):
                results.append((cand.strftime("%Y%m%d"), cand))
                if len(results) >= max_days:
                    break

    if not results:
        results.append((now.strftime("%Y%m%d"), now))

    return results


def discover_win5_days():
    """直近の複数開催日（土・日・祝）のWIN5対象レースIDをまとめて検出"""
    jra_by_md = fetch_jra_win5_schedule()
    nk_sets, carryover = fetch_netkeiba_win5_info()
    target_dates = get_target_win5_dates(jra_by_md=jra_by_md, max_days=3)

    day_list = []
    seen_race_ids = set()

    for d_str, dt_obj in target_dates:
        list_url = f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={d_str}"
        html = fetch_html(list_url, default_enc="utf-8")
        r_ids = sorted(list(set(re.findall(r"race_id=(\d{12})", html or ""))))
        fresh_ids = [rid for rid in r_ids if rid not in seen_race_ids]
        if not fresh_ids:
            continue

        day_id_set = set(fresh_ids)
        matched_ids = []

        md_key = (dt_obj.month, dt_obj.day)
        jra_targets = jra_by_md.get(md_key)
        if jra_targets and len(jra_targets) == 5:
            vr_map = {(VENUE_MAP.get(rid[4:6], ""), int(rid[-2:])): rid for rid in fresh_ids}
            matched = [vr_map[t] for t in jra_targets if t in vr_map]
            if len(matched) == 5:
                matched_ids = matched

        if not matched_ids and nk_sets:
            for cand in nk_sets:
                if len(cand) == 5 and all(rid in day_id_set for rid in cand):
                    matched_ids = cand
                    break

        if not matched_ids:
            cands = [rid for rid in fresh_ids if int(rid[-2:]) in (10, 11)]
            cands.sort(key=lambda x: (int(x[-2:]), x))
            if len(cands) >= 5:
                matched_ids = cands[-5:]

        if len(matched_ids) == 5:
            for rid in fresh_ids:
                seen_race_ids.add(rid)
            day_list.append((d_str, dt_obj, matched_ids))

    return day_list, carryover


def fetch_realtime_odds(race_id):
    odds_map = {}
    api_url = f"https://race.netkeiba.com/api/api_get_jra_odds.html?race_id={race_id}&type=1&action=init"
    try:
        res = requests.get(api_url, headers=HEADERS, timeout=10)
        data = res.json()
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            odds_block = data["data"].get("odds", {}).get("1", {})
            for uma_s, vals in odds_block.items():
                if isinstance(vals, list) and vals:
                    try:
                        odds_map[int(uma_s)] = float(vals[0])
                    except Exception:
                        pass
    except Exception:
        pass
    return odds_map


def _infer_class_base(txt, fallback=72.0):
    t = str(txt or "")
    if re.search(r"(?<![A-Za-z])(G1|GI|Jpn1)(?![I1-3])", t):
        return 90.0
    if re.search(r"(?<![A-Za-z])(G2|GII|Jpn2)(?![I1-3])", t):
        return 85.0
    if re.search(r"(?<![A-Za-z])(G3|GIII|Jpn3)(?![I1-3])", t):
        return 81.5
    if any(k in t for k in ("(L)", "リステッド", "(OP)", "オープン")):
        return 78.0
    if "3勝" in t or "1600万" in t:
        return 73.0
    if "2勝" in t or "1000万" in t:
        return 67.5
    if "1勝" in t or "500万" in t:
        return 62.0
    return fallback


def _calc_speed_adj(run):
    dist = int(run.get("dist", 0) or 0)
    t_sec = float(run.get("timeSec", 0.0) or 0.0)
    if dist < 1000 or t_sec <= 50.0:
        return 0.0
    is_dirt = bool(run.get("isDirt", False))
    table = STANDARD_TIMES_DIRT if is_dirt else STANDARD_TIMES_TURF
    keys = sorted(table.keys())
    if dist < keys[0] or dist > keys[-1]:
        return 0.0
    lo = max(k for k in keys if k <= dist)
    hi = min(k for k in keys if k >= dist)
    std_t = table[lo] if lo == hi else table[lo] + (table[hi] - table[lo]) * ((dist - lo) / (hi - lo))
    baba = str(run.get("baba", "良"))
    shift = ({"良": 0.0, "稍": -0.5, "重": -1.1, "不": -1.6} if is_dirt else {"良": 0.0, "稍": 0.6, "重": 1.4, "不": 2.3}).get(baba, 0.0)
    diff = (std_t + shift) - t_sec
    norm_diff = diff * (1600.0 / max(1200.0, float(dist)))
    return round(max(-2.8, min(2.8, norm_diff * 1.15)), 2)


def _extract_corner_pass(txt):
    for m in re.finditer(r"(?<![0-9./-])(\d{1,2}(?:-\d{1,2}){1,3})(?![0-9./-])", str(txt or "")):
        parts = [int(x) for x in m.group(1).split("-")]
        if all(1 <= x <= 18 for x in parts):
            return parts[0], parts[-1]
    return 0, 0


def parse_win5_race(race_id):
    url_basic = f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}"
    html = fetch_html(url_basic, default_enc="euc_jp")
    url_past = f"https://race.netkeiba.com/race/shutuba_past.html?race_id={race_id}"
    html_past = fetch_html(url_past, default_enc="euc_jp")

    if not html or "HorseList" not in html:
        html = html_past
    if not html:
        return None

    soup = BeautifulSoup(html, "html.parser")
    venue = VENUE_MAP.get(race_id[4:6], "東京")
    r_num = int(race_id[-2:])
    r_name_el = soup.select_one(".RaceName")
    r_name = re.sub(r"[\r\n\t]+", "", r_name_el.get_text(strip=True)).strip() if r_name_el else f"{r_num}R"
    data01 = soup.select_one(".RaceData01").get_text(" ", strip=True) if soup.select_one(".RaceData01") else ""
    data02 = soup.select_one(".RaceData02").get_text(" ", strip=True) if soup.select_one(".RaceData02") else ""
    class_base = _infer_class_base(f"{r_name} {data02}", fallback=77.0 if r_num >= 11 else 71.0)

    m_time = re.search(r"(\d{1,2}:\d{2})\s*発走", data01)
    start_time = m_time.group(1) if m_time else f"{14 + (r_num - 10)}:50"
    m_course = re.search(r"(芝|ダ|障)[^\d]*(\d{3,4}m)", data01)
    course_str = f"{m_course.group(1)}{m_course.group(2)}" if m_course else "芝1600m"
    m_baba = re.search(r"馬場[:：]?\s*(良|稍|重|不)", data01)
    baba = m_baba.group(1) if m_baba else "良"

    past_map = {}
    if html_past:
        soup_p = BeautifulSoup(html_past, "html.parser")
        for ptr in soup_p.select("table.Shutuba_Past5_Table tbody tr, table.Shutuba_Past5_Table tr, tr.HorseList"):
            el = ptr.select_one(".Horse02 a, .HorseName a, .Horse_Name a, .HorseName")
            nm = _norm_name(el.get_text(strip=True)) if el else ""
            if not nm:
                continue
            runs = []
            c_pos = []
            for td in ptr.select("td.Past")[:5]:
                pt = td.get_text(" ", strip=True)
                if len(pt) < 6:
                    continue
                rk = 6
                rk_el = td.select_one(".Num")
                if rk_el and rk_el.get_text(strip=True).isdigit():
                    rk = int(rk_el.get_text(strip=True))
                m_d = re.search(r"(芝|ダ|障)\s*(\d{3,4})", pt)
                is_d = (m_d.group(1) == "ダ") if m_d else ("ダ" in pt)
                dist = int(m_d.group(2)) if m_d else 0
                m_t = re.search(r"(\d):(\d{2}\.\d)", pt)
                t_sec = round(int(m_t.group(1)) * 60 + float(m_t.group(2)), 1) if m_t else 0.0
                m_ag = re.search(r"\((\d{2}\.\d)\)", pt)
                ag = float(m_ag.group(1)) if m_ag else 0.0
                m_mg = re.search(r"\((-?\d\.\d)\)", pt)
                has_mg = m_mg is not None
                mg = float(m_mg.group(1)) if m_mg else 0.0
                p1, p4 = _extract_corner_pass(pt)
                if p1 > 0:
                    c_pos.append(p1)
                m_dt = re.search(r"(\d{4})\.(\d{2})\.(\d{2})", pt)
                d_iso = f"{m_dt.group(1)}-{m_dt.group(2)}-{m_dt.group(3)}" if m_dt else ""
                m_bb = re.search(r"(良|稍|重|不)", pt)
                runs.append({
                    "rank": rk,
                    "dist": dist,
                    "isDirt": is_d,
                    "baba": m_bb.group(1) if m_bb else "良",
                    "timeSec": t_sec,
                    "agari": ag,
                    "margin": mg,
                    "hasMargin": has_mg,
                    "pass1": p1,
                    "pass4": p4,
                    "classBase": _infer_class_base(pt, fallback=class_base),
                    "dateStr": d_iso,
                })
            if runs:
                past_map[nm] = {"runs": runs, "c_pos": c_pos}

    odds_map = fetch_realtime_odds(race_id)
    horses = []
    seen = set()
    for idx, tr in enumerate(soup.select("tr.HorseList"), 1):
        if "Cancel" in tr.get("class", []) or "除外" in tr.get_text() or "取消" in tr.get_text():
            continue
        nm_el = tr.select_one(".HorseName a, .Horse_Name a, .HorseName")
        h_name = nm_el.get_text(strip=True) if nm_el else ""
        key = _norm_name(h_name)
        if not key or key in seen:
            continue
        seen.add(key)
        uma_el = tr.select_one("td[class*='Umaban']")
        uma = int(uma_el.get_text(strip=True)) if (uma_el and uma_el.get_text(strip=True).isdigit()) else idx
        waku_el = tr.select_one("td[class*='Waku']")
        waku = int(waku_el.get_text(strip=True)) if (waku_el and waku_el.get_text(strip=True).isdigit()) else min(8, (uma - 1) // 2 + 1)
        j_el = tr.select_one(".Jockey a, .Jockey")
        jockey = re.sub(r"[▲△☆◇★\s]+", "", j_el.get_text(strip=True))[:4] if j_el else "未定"
        odds = odds_map.get(uma, 0.0)
        if odds <= 0:
            o_el = tr.select_one("td[class*='Popular'] span, span[id*='odds']")
            try:
                odds = float(o_el.get_text(strip=True)) if o_el else 10.0
            except Exception:
                odds = 10.0

        pinfo = past_map.get(key, {"runs": [], "c_pos": []})
        c_pos = pinfo["c_pos"]
        if c_pos:
            avg_p = sum(c_pos) / len(c_pos)
            style = "逃げ" if avg_p <= 2.2 else ("先行" if avg_p <= 5.5 else ("差し" if avg_p <= 10.0 else "追込"))
        else:
            style = "差し"

        horses.append({
            "num": uma,
            "waku": waku,
            "name": h_name,
            "jockey": jockey,
            "odds": round(odds, 1),
            "style": style,
            "pastRuns": pinfo["runs"],
        })

    if len(horses) < 5:
        return None

    return {
        "raceId": race_id,
        "venue": venue,
        "rNum": r_num,
        "raceName": r_name,
        "course": course_str,
        "baba": baba,
        "classBase": class_base,
        "startTime": start_time,
        "horses": horses,
    }


def calc_win5_victory_index(h, race_class_base=74.0, is_dirt=False, horse_features=None):
    """
    WIN5専用『1着勝ち切り指数』：
    ・ピーク上限値（45%ブレンド）・近5走の1着勝ち切り実績・上がり鋭さ/押し切り力・前走不利の巻き返しを重視。
    ・前走不利加点は差し馬偏重を防ぐため係数0.45・上限+1.8ptに適正化。
    """
    runs = h.get("pastRuns", [])[:5]
    feat = (horse_features or {}).get(_norm_name(h.get("name", "")), {})
    v_bonus = float(feat.get("video_bonus", 0.0) or 0.0)
    v_memo = str(feat.get("memo", "")).strip()
    excuse_dates = set(str(d) for d in (feat.get("excuse_dates") or []))
    if feat.get("updated_at") and (feat.get("blocked_in_straight") or feat.get("interference") or int(feat.get("traffic_disadvantage", 0) or 0) >= 2):
        excuse_dates.add(str(feat["updated_at"]))

    if not runs:
        return round(race_class_base - 2.0 + min(1.0, v_bonus * 0.35), 1), 0, v_memo, ["データ少"]

    weights = [1.5, 1.25, 1.0, 0.7, 0.55]
    w_sum = 0.0
    r_sum = 0.0
    peak_rating = 0.0
    win_cnt = 0
    decisive_wins = 0

    for i, run in enumerate(runs):
        w = weights[i] if i < len(weights) else 0.5
        rk = int(run.get("rank", 6))
        has_mg = bool(run.get("hasMargin", False))
        mg = float(run.get("margin", 0.0))
        c_base = float(run.get("classBase", race_class_base))
        is_excused = bool(run.get("dateStr") and run["dateStr"] in excuse_dates)

        if rk == 1:
            win_cnt += 1
            perf = 3.8
            if has_mg and mg <= -0.2:
                perf += min(2.2, abs(mg) * 3.0)
                decisive_wins += 1
        elif rk == 2:
            perf = 1.0 if (not has_mg or mg <= 0.2) else 0.2
        elif rk == 3:
            perf = 0.0 if (not has_mg or mg <= 0.3) else -0.7
        else:
            perf = -1.6 - (min(6.0, max(0.0, mg) * 3.2) if has_mg else min(5.5, (rk - 4) * 0.65))
            if is_excused:
                perf *= 0.55

        eff_base = c_base
        if c_base < race_class_base and rk == 1:
            eff_base = c_base + min(6.5, (race_class_base - c_base) * 0.78)
        elif c_base > race_class_base and rk >= 8 and not is_excused:
            eff_base = race_class_base - 1.5

        sp_adj = _calc_speed_adj(run)
        ag = float(run.get("agari", 0.0))
        ag_adj = 0.0
        if 28.0 <= ag <= 46.0:
            ref = 37.2 if bool(run.get("isDirt", is_dirt)) else 34.8
            ag_adj = max(-1.2, min(1.8, (ref - ag) * 0.9))

        rating = eff_base + perf + sp_adj + ag_adj
        r_sum += rating * w
        w_sum += w
        if rating > peak_rating:
            peak_rating = rating

    avg_r = r_sum / max(0.1, w_sum)
    blended = avg_r * 0.55 + peak_rating * 0.45

    win_bonus = min(3.2, win_cnt * 0.95 + decisive_wins * 0.65)
    rebound_bonus = min(1.8, max(0.0, v_bonus) * 0.45)
    if int(feat.get("slow_start_count", 0) or 0) >= 2:
        rebound_bonus -= 0.9

    score = round(min(99.5, max(45.0, blended + win_bonus + rebound_bonus)), 1)

    tags = []
    if decisive_wins >= 1:
        tags.append(f"圧勝歴あり(近5走{win_cnt}勝)")
    elif win_cnt >= 2:
        tags.append(f"勝ち切り優秀(近5走{win_cnt}勝)")
    elif win_cnt == 1:
        tags.append("近5走1勝")
    if v_bonus >= 1.5:
        tags.append("前走不利巻き返し")
    if not tags:
        tags.append("善戦・相手候補")

    return score, win_cnt, v_memo, tags


def evaluate_win5_leg(race_data, horse_features=None):
    horses = race_data["horses"]
    is_dirt = "ダ" in race_data.get("course", "")
    class_base = float(race_data.get("classBase", 74.0))
    rid = str(race_data.get("raceId", "0"))
    rng = random.Random(int(rid[-6:]) if rid[-6:].isdigit() else 77)

    for h in horses:
        w_idx, w_cnt, v_memo, tags = calc_win5_victory_index(
            h, race_class_base=class_base, is_dirt=is_dirt, horse_features=horse_features
        )
        h["winIndex"] = w_idx
        h["winCount5"] = w_cnt
        h["videoMemo"] = v_memo
        h["tags"] = tags

    n_trials = 1000
    win_counts = {h["num"]: 0 for h in horses}
    nige_cnt = sum(1 for h in horses if h.get("style") == "逃げ")
    pace_mean = (nige_cnt - 1) * 0.55

    for _ in range(n_trials):
        pace = max(-2.0, min(2.0, pace_mean + rng.gauss(0.0, 1.0)))
        best_val = -1e9
        best_num = horses[0]["num"]
        for h in horses:
            st = h.get("style", "先行")
            p_eff = (-pace * 0.7 if st == "逃げ" else (-pace * 0.25 if st == "先行" else pace * 0.6))
            val = h["winIndex"] + p_eff + rng.gauss(0.0, 3.0)
            if val > best_val:
                best_val = val
                best_num = h["num"]
        win_counts[best_num] += 1

    for h in horses:
        h["winProb"] = round(win_counts[h["num"]] / n_trials, 4)
        h["winRate"] = round(h["winProb"] * 100.0, 1)

    ranked = sorted(horses, key=lambda x: (x["winProb"], x["winIndex"]), reverse=True)
    top1 = ranked[0]
    top2 = ranked[1] if len(ranked) > 1 else top1
    gap12 = round(top1["winIndex"] - top2["winIndex"], 1)

    odds_sorted = sorted(horses, key=lambda x: x["odds"] if x["odds"] > 0 else 999.0)
    odds_rank_map = {h["num"]: i + 1 for i, h in enumerate(odds_sorted)}
    top1_odds = float(top1.get("odds", 99.0) or 99.0)
    top1_odds_rank = odds_rank_map.get(top1["num"], 99)

    # 超1強ゲート：単勝3.5倍以下かつオッズ2番人気以内を必須条件に追加
    is_super_lock = (
        top1["winRate"] >= 45.0
        and gap12 >= 4.0
        and top1["winCount5"] >= 2
        and 0.0 < top1_odds <= 3.5
        and top1_odds_rank <= 2
    )
    super_lock_reason = ""
    if is_super_lock:
        super_lock_reason = (
            f"{top1['num']}番{top1['name']}（単勝{top1_odds}倍・{top1_odds_rank}番人気）が試走1着率{top1['winRate']}%・"
            f"2位との勝ち切り指数差+{gap12}pt・近5走{top1['winCount5']}勝と頭一つ抜けた超1強のため、例外的に1点固定を許容"
        )

    if is_super_lock:
        difficulty = "超1強（1点固定候補）"
        diff_level = "solid"
    elif top1["winRate"] >= 28.0 and gap12 >= 1.8:
        difficulty = "上位拮抗（2〜3頭推奨）"
        diff_level = "normal"
    else:
        difficulty = "波乱・大混戦"
        diff_level = "chaotic"

    return {
        "raceId": race_data["raceId"],
        "venue": race_data["venue"],
        "rNum": race_data["rNum"],
        "raceName": race_data["raceName"],
        "course": race_data["course"],
        "baba": race_data["baba"],
        "startTime": race_data["startTime"],
        "difficulty": difficulty,
        "diffLevel": diff_level,
        "isSuperLock": is_super_lock,
        "superLockReason": super_lock_reason,
        "topGap": gap12,
        "candidates": [
            {
                "num": h["num"],
                "waku": h["waku"],
                "name": h["name"],
                "jockey": h["jockey"],
                "odds": h["odds"],
                "style": h["style"],
                "winIndex": h["winIndex"],
                "winRate": h["winRate"],
                "winProb": h["winProb"],
                "winCount5": h["winCount5"],
                "tags": h["tags"],
                "videoMemo": h["videoMemo"],
            }
            for h in ranked[:6]
        ],
    }


def optimize_win5_allocations(legs, budget_tiers=BUDGET_TIERS):
    if len(legs) != 5:
        return {}

    cum_probs = []
    for leg in legs:
        cands = leg.get("candidates", [])
        row = {}
        acc = 0.0
        for k in range(1, 6):
            if k <= len(cands):
                acc = min(0.95, acc + float(cands[k - 1].get("winProb", 0.05)))
            row[k] = max(0.02, acc)
        cum_probs.append(row)

    budgets_out = {}

    for b_yen in budget_tiers:
        max_pts = max(1, b_yen // 100)
        is_small_budget = (max_pts < 32)

        leg_ranges = []
        for leg in legs:
            if is_small_budget:
                leg_ranges.append(range(1, 5))
            elif leg.get("isSuperLock"):
                leg_ranges.append(range(1, 6))
            else:
                leg_ranges.append(range(2, 6))

        best_alloc = None
        best_prob = -1.0
        best_pts = 1

        for alloc in itertools.product(*leg_ranges):
            pts = alloc[0] * alloc[1] * alloc[2] * alloc[3] * alloc[4]
            if pts > max_pts:
                continue
            joint_p = (
                cum_probs[0][alloc[0]]
                * cum_probs[1][alloc[1]]
                * cum_probs[2][alloc[2]]
                * cum_probs[3][alloc[3]]
                * cum_probs[4][alloc[4]]
            )
            if not is_small_budget and (1 in alloc):
                joint_p_eval = joint_p * 0.97
            else:
                joint_p_eval = joint_p

            if joint_p_eval > best_prob or (abs(joint_p_eval - best_prob) < 1e-6 and pts < best_pts):
                best_prob = joint_p_eval
                best_alloc = alloc
                best_pts = pts

        if best_alloc is None:
            best_alloc = (2, 2, 2, 2, 2) if not is_small_budget else (2, 2, 2, 1, 1)
            best_pts = best_alloc[0] * best_alloc[1] * best_alloc[2] * best_alloc[3] * best_alloc[4]

        true_joint_p = (
            cum_probs[0][best_alloc[0]]
            * cum_probs[1][best_alloc[1]]
            * cum_probs[2][best_alloc[2]]
            * cum_probs[3][best_alloc[3]]
            * cum_probs[4][best_alloc[4]]
        )

        picks_per_leg = []
        lines = []
        single_pick_reasons = []

        for idx, leg in enumerate(legs):
            k = best_alloc[idx]
            chosen = leg["candidates"][:k]
            picks_per_leg.append([c["num"] for c in chosen])
            p_txt = ", ".join(f"{c['num']}番{c['name']}" for c in chosen)
            lines.append(f"第{idx+1}戦 [{leg['venue']}{leg['rNum']}R {leg['raceName']}]: {p_txt}")

            if k == 1 and chosen:
                c1 = chosen[0]
                if leg.get("isSuperLock") and leg.get("superLockReason"):
                    reason_str = f"第{idx+1}戦({leg['venue']}{leg['rNum']}R): {leg['superLockReason']}"
                else:
                    reason_str = (
                        f"第{idx+1}戦({leg['venue']}{leg['rNum']}R): 予算{b_yen:,}円（{max_pts}点上限）の少額枠のため、"
                        f"5戦中で1着信頼度が上位の{c1['num']}番{c1['name']}（試走1着率{c1['winRate']}%・2位と指数差+{leg.get('topGap', 0.0)}pt）を1点固定"
                    )
                single_pick_reasons.append({"leg": idx + 1, "reason": reason_str})

        cost = best_pts * 100
        form_str = " × ".join(str(x) for x in best_alloc)
        all_min2 = all(x >= 2 for x in best_alloc)

        copy_lines = [
            f"【WIN5 AI 買い目】{form_str} = 計{best_pts}点 / {cost:,}円 (理論的中率 {true_joint_p*100:.1f}%)"
        ] + lines
        if single_pick_reasons:
            copy_lines.append("※1点固定理由: " + " / ".join(x["reason"] for x in single_pick_reasons))

        budgets_out[str(b_yen)] = {
            "targetBudget": b_yen,
            "points": best_pts,
            "cost": cost,
            "formation": list(best_alloc),
            "formationText": form_str,
            "allMin2": all_min2,
            "estHitRate": round(true_joint_p * 100.0, 2),
            "picksPerLeg": picks_per_leg,
            "singlePickReasons": single_pick_reasons,
            "copyText": "\n".join(copy_lines),
        }

    return budgets_out


def judge_week_grade(legs, budgets_out, carryover=0):
    solid_cnt = sum(1 for l in legs if l.get("isSuperLock"))
    chaotic_cnt = sum(1 for l in legs if l.get("diffLevel") == "chaotic")
    hit36 = float((budgets_out.get("3600") or {}).get("estHitRate", 0.0))

    if carryover >= 100_000_000:
        return "S", f"🔥 キャリーオーバー発生({carryover:,}円)！7,200〜14,400円で厚め勝負推奨", 7200
    if solid_cnt >= 2 or hit36 >= 6.5:
        return "S", f"🔥 勝負週：超1強候補が{solid_cnt}戦あり、3,600〜7,200円で好機", 3600
    if solid_cnt == 1 and chaotic_cnt <= 2:
        return "A", "🎯 通常参戦：基本は全戦2頭以上の3,600〜7,200円帯がバランス良", 3600
    if chaotic_cnt >= 4:
        return "C", "⏸️ 見送り／少額推奨：5戦中4戦以上が大混戦。800円で様子見が安全", 800
    return "B", "⚠️ 混戦気味：基本は全戦2頭以上（3,600円）か少額（800〜1,600円）で手堅く", 3600


def main():
    print("🏆 WIN5専用AIエンジン（scripts/collect_win5.py・複数日切替対応）を開始します...")
    horse_features = load_horse_features_readonly()
    history = load_existing_win5_history()

    day_list, carryover = discover_win5_days()
    now = datetime.datetime.now(JST)
    today_code = now.strftime("%Y%m%d")
    updated_str = now.strftime("%Y-%m-%d %H:%M")

    schedule_days = []
    for d_str, dt_obj, rids in day_list:
        target_date_disp = f"{dt_obj.year}年{dt_obj.month}月{dt_obj.day}日({WEEKDAY_JP[dt_obj.weekday()]})"
        short_label = f"{dt_obj.month}/{dt_obj.day}({WEEKDAY_JP[dt_obj.weekday()]})"
        print(f"  -> 対象日: {target_date_disp} / 検出レース数: {len(rids)} / CO: {carryover:,}円")

        legs = []
        for idx, rid in enumerate(rids[:5], 1):
            r_raw = parse_win5_race(rid)
            if not r_raw:
                continue
            leg_eval = evaluate_win5_leg(r_raw, horse_features=horse_features)
            leg_eval["leg"] = idx
            legs.append(leg_eval)
            time.sleep(0.2)

        if len(legs) == 5:
            budgets_out = optimize_win5_allocations(legs, BUDGET_TIERS)
            grade, verdict, rec_budget = judge_week_grade(legs, budgets_out, carryover=carryover)
            schedule_days.append({
                "dateCode": d_str,
                "label": short_label,
                "targetDate": target_date_disp,
                "carryoverYen": carryover,
                "weekGrade": grade,
                "weekVerdict": verdict,
                "recommendedBudget": rec_budget,
                "budgets": budgets_out,
                "legs": legs,
            })

    # 16時以降は翌開催日があればそちらを初期表示（ボタンで当日にも切替可能）
    default_idx = 0
    if len(schedule_days) >= 2 and now.hour >= 16 and schedule_days[0]["dateCode"] == today_code:
        default_idx = 1

    if schedule_days:
        primary = schedule_days[default_idx]
        out_obj = {
            "targetDate": primary["targetDate"],
            "dateCode": primary["dateCode"],
            "updatedAt": updated_str,
            "carryoverYen": primary["carryoverYen"],
            "weekGrade": primary["weekGrade"],
            "weekVerdict": primary["weekVerdict"],
            "recommendedBudget": primary["recommendedBudget"],
            "budgetTiers": BUDGET_TIERS,
            "budgets": primary["budgets"],
            "legs": primary["legs"],
            "defaultDayIndex": default_idx,
            "scheduleDays": schedule_days,
            "history": history,
        }
    else:
        out_obj = {
            "targetDate": f"{now.year}年{now.month}月{now.day}日({WEEKDAY_JP[now.weekday()]})",
            "dateCode": today_code,
            "updatedAt": updated_str,
            "carryoverYen": carryover,
            "weekGrade": "C",
            "weekVerdict": "出馬表確定待ち（金曜夕方〜当日朝に自動更新されます）",
            "recommendedBudget": 3600,
            "budgetTiers": BUDGET_TIERS,
            "budgets": {},
            "legs": [],
            "defaultDayIndex": 0,
            "scheduleDays": [],
            "history": history,
        }

    os.makedirs("data", exist_ok=True)
    with open(WIN5_DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(out_obj, f, ensure_ascii=False, indent=2)

    print(f"✅ 完了！ {WIN5_DATA_PATH} を出力しました（収録日数: {len(schedule_days)}日 / 初期表示: {out_obj['targetDate']}）")


if __name__ == "__main__":
    main()
