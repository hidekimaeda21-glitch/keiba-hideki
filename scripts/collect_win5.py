import os
import re
import json
import time
import random
import subprocess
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

# 既存ジェミ予想とは完全分離。horse_features.json / model_weights.json / win5_learning.json を読み取り専用で参照。
HORSE_FEATURES_PATH = "data/horse_features.json"
MODEL_WEIGHTS_PATH = "data/model_weights.json"
WIN5_LEARNING_PATH = "data/win5_learning.json"
WIN5_DATA_PATH = "data/win5_data.json"
BUDGET_TIERS = [800, 1600, 3600, 7200, 14400]

TOP_JOCKEYS_S = ("ルメール", "川田", "モレイラ", "レーン", "ムーア", "Ｃデムー", "Cデムー")
TOP_JOCKEYS_A = ("戸崎", "松山", "坂井", "横山武", "武豊", "岩田望", "Ｍデムー", "Mデムー", "マーカン", "菅原明", "西村淳", "鮫島駿", "横山典")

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


def _calc_feature_decay(feat, now_dt=None):
    """
    古い不利データの期限設定（タイムディケイ）：
    updated_at または memo内の日付から経過日数を算出し、
    60日以内=1.0、61〜90日=0.5、91日以上=0.0（無効）を返す。
    """
    if not isinstance(feat, dict) or not feat:
        return 0.0
    now = now_dt or datetime.datetime.now(JST)
    dt_feat = None

    upd = str(feat.get("updated_at", "") or "").strip()
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", upd)
    if m_iso:
        try:
            dt_feat = datetime.datetime(
                int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)), tzinfo=JST
            )
        except Exception:
            dt_feat = None

    if dt_feat is None:
        memo = str(feat.get("memo", "") or "")
        m_md = re.search(r"(\d{2})/(\d{2})", memo)
        if m_md:
            mm, dd = int(m_md.group(1)), int(m_md.group(2))
            yy = now.year
            try:
                cand = datetime.datetime(yy, mm, dd, tzinfo=JST)
                if cand > now + datetime.timedelta(days=2):
                    cand = datetime.datetime(yy - 1, mm, dd, tzinfo=JST)
                dt_feat = cand
            except Exception:
                dt_feat = None

    if dt_feat is None:
        return 0.5

    days_old = (now - dt_feat).days
    if days_old <= 60:
        return 1.0
    if days_old <= 90:
        return 0.5
    return 0.0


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


def load_venue_bias_readonly(path=MODEL_WEIGHTS_PATH):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict) and isinstance(raw.get("venueBias"), dict):
            vb = {str(k): float(v) for k, v in raw["venueBias"].items()}
            print(f"  -> 学習済み馬場バイアス読み込み完了: {len(vb)}コース")
            return vb
    except Exception:
        pass
    return {}


def load_win5_learning_readonly(path=WIN5_LEARNING_PATH):
    """WIN5専用学習DB（data/win5_learning.json）から脚質の学習補正を読み込む（オッズ補正は不使用）"""
    default_learn = {
        "styleWinBias": {"逃げ": 0.0, "先行": 0.0, "差し": 0.0, "追込": 0.0},
    }
    if not os.path.exists(path):
        return default_learn
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            st_b = dict(default_learn["styleWinBias"])
            if isinstance(raw.get("styleWinBias"), dict):
                for k in st_b:
                    if k in raw["styleWinBias"]:
                        st_b[k] = float(raw["styleWinBias"][k])
            print(f"  -> WIN5学習DB読み込み完了: 脚質補正={st_b}")
            return {"styleWinBias": st_b}
    except Exception:
        pass
    return default_learn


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


def load_last_confirmed_win5(today_code, path=WIN5_DATA_PATH):
    """本日以前の確定済みWIN5データ（前開催分）を取得する"""
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and len(d.get("legs") or []) == 5:
                dc = str(d.get("dateCode", ""))
                if dc and len(dc) == 8 and dc <= today_code:
                    return d
        except Exception:
            pass
    try:
        commits = subprocess.check_output(
            ["git", "log", "--format=%H", "-n", "40", "--", path],
            stderr=subprocess.DEVNULL
        ).decode("utf-8").strip().splitlines()
        for sha in commits:
            try:
                raw = subprocess.check_output(
                    ["git", "show", f"{sha}:{path}"],
                    stderr=subprocess.DEVNULL
                ).decode("utf-8", errors="ignore")
                d = json.loads(raw)
                if isinstance(d, dict) and len(d.get("legs") or []) == 5:
                    dc = str(d.get("dateCode", ""))
                    if dc and len(dc) == 8 and dc <= today_code:
                        return d
            except Exception:
                continue
    except Exception:
        pass
    return None


def get_course_detailed_profile(venue, course_str):
    c_str = str(course_str or "芝1600m")
    is_dirt = "ダ" in c_str
    m_dist = re.search(r"(\d{3,4})", c_str)
    dist = int(m_dist.group(1)) if m_dist else 1600

    prof = {
        "closer_bias": 0.0,
        "straight_type": "middle",
        "frame_bias": 0.0,
        "steep_hill": venue in ("中山", "阪神", "中京"),
        "turf_start": False,
    }

    if not is_dirt:
        if venue == "東京":
            if dist == 1400:
                prof.update({"closer_bias": -0.3, "straight_type": "long", "frame_bias": 0.3})
            elif dist == 1600:
                prof.update({"closer_bias": 1.0, "straight_type": "long", "frame_bias": 0.2})
            elif dist == 1800:
                prof.update({"closer_bias": 0.7, "straight_type": "long", "frame_bias": 0.2})
            elif dist == 2000:
                prof.update({"closer_bias": -0.6, "straight_type": "long", "frame_bias": 1.0})
            elif dist == 2400:
                prof.update({"closer_bias": 0.5, "straight_type": "long", "frame_bias": 0.5})
            elif dist >= 2500:
                prof.update({"closer_bias": 0.9, "straight_type": "long", "frame_bias": 0.2})
            else:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.3})
        elif venue == "中山":
            if dist == 1200:
                prof.update({"closer_bias": -0.7, "straight_type": "short", "frame_bias": 0.8})
            elif dist == 1600:
                prof.update({"closer_bias": -0.6, "straight_type": "short", "frame_bias": 1.0})
            elif dist == 1800:
                prof.update({"closer_bias": -1.1, "straight_type": "short", "frame_bias": 1.0})
            elif dist == 2000:
                prof.update({"closer_bias": 0.4, "straight_type": "short", "frame_bias": 0.4})
            elif dist == 2200:
                prof.update({"closer_bias": -0.2, "straight_type": "short", "frame_bias": 0.3})
            elif dist >= 2500:
                prof.update({"closer_bias": -0.4, "straight_type": "short", "frame_bias": 0.8})
            else:
                prof.update({"closer_bias": -0.7, "straight_type": "short", "frame_bias": 0.6})
        elif venue == "阪神":
            if dist == 1200:
                prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": 0.9})
            elif dist == 1400:
                prof.update({"closer_bias": -0.6, "straight_type": "middle", "frame_bias": 0.8})
            elif dist == 1600:
                prof.update({"closer_bias": -0.2, "straight_type": "long", "frame_bias": 0.2})
            elif dist == 1800:
                prof.update({"closer_bias": 0.5, "straight_type": "long", "frame_bias": 0.0})
            elif dist == 2000:
                prof.update({"closer_bias": -0.8, "straight_type": "short", "frame_bias": 0.8})
            elif dist == 2200:
                prof.update({"closer_bias": 0.5, "straight_type": "middle", "frame_bias": 0.2})
            elif dist >= 2400:
                prof.update({"closer_bias": 1.0, "straight_type": "long", "frame_bias": 0.1})
            else:
                prof.update({"closer_bias": 0.2, "straight_type": "middle", "frame_bias": 0.3})
        elif venue == "中京":
            if dist == 1200:
                prof.update({"closer_bias": -0.3, "straight_type": "long", "frame_bias": 0.8})
            elif dist == 1400:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.8})
            elif dist == 1600:
                prof.update({"closer_bias": -0.4, "straight_type": "long", "frame_bias": 0.9})
            elif dist == 2000:
                prof.update({"closer_bias": -0.9, "straight_type": "long", "frame_bias": 0.7})
            elif dist >= 2200:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.5})
            else:
                prof.update({"closer_bias": 0.4, "straight_type": "long", "frame_bias": 0.7})
        elif venue == "京都":
            if dist == 1200:
                prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": 0.9})
            elif dist == 1400:
                prof.update({"closer_bias": 0.3, "straight_type": "long", "frame_bias": 0.3})
            elif dist == 1600:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.4})
            elif dist == 1800:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.1})
            elif dist == 2000:
                prof.update({"closer_bias": -0.9, "straight_type": "short", "frame_bias": 0.8})
            elif dist in (2200, 2400):
                prof.update({"closer_bias": 0.4, "straight_type": "long", "frame_bias": 0.2})
            elif dist >= 3000:
                prof.update({"closer_bias": 0.0, "straight_type": "long", "frame_bias": 1.0})
            else:
                prof.update({"closer_bias": 0.2, "straight_type": "middle", "frame_bias": 0.3})
        elif venue == "新潟":
            prof.update({"closer_bias": 1.1 if dist >= 1600 else 0.5, "straight_type": "long", "frame_bias": 0.1})
        elif venue in ("福島", "小倉", "札幌", "函館"):
            prof.update({"closer_bias": -0.9, "straight_type": "short", "frame_bias": 0.7})
    else:
        if venue == "東京":
            if dist == 1300:
                prof.update({"closer_bias": -0.9, "straight_type": "long", "frame_bias": 0.6})
            elif dist == 1400:
                prof.update({"closer_bias": 0.7, "straight_type": "long", "frame_bias": -0.2})
            elif dist == 1600:
                prof.update({"closer_bias": 0.4, "straight_type": "long", "frame_bias": -0.9, "turf_start": True})
            elif dist >= 2100:
                prof.update({"closer_bias": -0.7, "straight_type": "long", "frame_bias": 0.2})
            else:
                prof.update({"closer_bias": 0.3, "straight_type": "long", "frame_bias": -0.4})
        elif venue == "中山":
            if dist == 1200:
                prof.update({"closer_bias": -0.8, "straight_type": "short", "frame_bias": -1.0, "turf_start": True})
            elif dist == 1800:
                prof.update({"closer_bias": -0.5, "straight_type": "short", "frame_bias": -0.4})
            else:
                prof.update({"closer_bias": -0.6, "straight_type": "short", "frame_bias": -0.3})
        elif venue == "阪神":
            if dist == 1200:
                prof.update({"closer_bias": -1.1, "straight_type": "short", "frame_bias": -0.9})
            elif dist == 1400:
                prof.update({"closer_bias": 0.6, "straight_type": "middle", "frame_bias": -1.0, "turf_start": True})
            elif dist == 1800:
                prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": -0.5})
            elif dist >= 2000:
                prof.update({"closer_bias": -0.4, "straight_type": "middle", "frame_bias": -0.9, "turf_start": True})
        elif venue == "中京":
            if dist == 1200:
                prof.update({"closer_bias": -0.2, "straight_type": "long", "frame_bias": 0.8})
            elif dist == 1400:
                prof.update({"closer_bias": 0.7, "straight_type": "long", "frame_bias": -0.7, "turf_start": True})
            elif dist == 1800:
                prof.update({"closer_bias": -0.8, "straight_type": "long", "frame_bias": 0.7})
            elif dist >= 1900:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.5})
        elif venue == "京都":
            if dist == 1200:
                prof.update({"closer_bias": -0.9, "straight_type": "short", "frame_bias": -0.3})
            elif dist == 1400:
                prof.update({"closer_bias": 0.2, "straight_type": "middle", "frame_bias": -0.9, "turf_start": True})
            elif dist == 1800:
                prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": -0.2})
            elif dist >= 1900:
                prof.update({"closer_bias": 0.8, "straight_type": "middle", "frame_bias": -0.3})
        elif venue in ("福島", "小倉", "札幌", "函館"):
            prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": -0.4})
        elif venue == "新潟":
            prof.update({"closer_bias": -0.3, "straight_type": "middle", "frame_bias": -0.4})

    return prof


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
    """走破時計の基準差補正（高速馬場・時期差による過剰評価を抑えるため ±1.8pt 上限に適正化）"""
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
    return round(max(-1.8, min(1.8, norm_diff * 0.85)), 2)


def _extract_corner_pass(txt):
    for m in re.finditer(r"(?<![0-9./-])(\d{1,2}(?:-\d{1,2}){1,3})(?![0-9./-])", str(txt or "")):
        parts = [int(x) for x in m.group(1).split("-")]
        if all(1 <= x <= 18 for x in parts):
            return parts[0], parts[-1]
    return 0, 0


def _extract_weight(tr_el):
    for td in tr_el.select("td"):
        txt = td.get_text(strip=True)
        if re.match(r"^\d{2}\.\d$", txt):
            val = float(txt)
            if 48.0 <= val <= 64.0:
                return val
    return 56.0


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
    is_handicap = ("ハンデ" in data02) or ("ハンデ" in r_name)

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
                is_steep = any(v in pt for v in ("中山", "阪神", "中京"))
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
                    "isSteepHill": is_steep,
                })
            if runs:
                past_map[nm] = {"runs": runs, "c_pos": c_pos}

    odds_map = fetch_realtime_odds(race_id)
    has_real_odds = len(odds_map) >= 3
    horses = []
    seen = set()
    official_uma_cnt = 0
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
        uma_txt = uma_el.get_text(strip=True) if uma_el else ""
        if uma_txt.isdigit() and 1 <= int(uma_txt) <= 18:
            uma = int(uma_txt)
            official_uma_cnt += 1
        else:
            uma = 0
        waku_el = tr.select_one("td[class*='Waku']")
        waku = int(waku_el.get_text(strip=True)) if (waku_el and waku_el.get_text(strip=True).isdigit()) else min(8, max(1, (uma - 1) // 2 + 1))
        j_el = tr.select_one(".Jockey a, .Jockey")
        jockey = re.sub(r"[▲△☆◇★\s]+", "", j_el.get_text(strip=True))[:4] if j_el else "未定"
        weight_kg = _extract_weight(tr)

        # 表示用のオッズ取得（予想ロジック・選出馬には一切使用しない）
        odds = odds_map.get(uma, 0.0)
        if odds <= 0:
            o_el = tr.select_one("td[class*='Popular'] span, span[id*='odds']")
            try:
                parsed_o = float(o_el.get_text(strip=True)) if o_el else 0.0
                if parsed_o > 0:
                    odds = parsed_o
                    has_real_odds = True
            except Exception:
                odds = 0.0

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
            "weight": weight_kg,
            "odds": round(odds, 1),
            "style": style,
            "pastRuns": pinfo["runs"],
        })

    # 枠順未確定（正式な馬番がない）のレースは仮馬番を振らずスキップ
    if len(horses) < 5 or official_uma_cnt < len(horses):
        print(f"  -> {race_id}: 枠順未確定（正式馬番なし）のためスキップ")
        return None

    return {
        "raceId": race_id,
        "venue": venue,
        "rNum": r_num,
        "raceName": r_name,
        "course": course_str,
        "baba": baba,
        "classBase": class_base,
        "isHandicap": is_handicap,
        "hasRealOdds": has_real_odds,
        "startTime": start_time,
        "horses": horses,
    }


def calc_win5_course_and_cond_adj(h, race_data, n_horses, nige_cnt):
    venue = race_data.get("venue", "東京")
    course_str = race_data.get("course", "芝1600m")
    baba_today = race_data.get("baba", "良")
    race_class_base = float(race_data.get("classBase", 74.0))
    is_handicap = bool(race_data.get("isHandicap", False))

    c_prof = get_course_detailed_profile(venue, course_str)
    is_dirt = "ダ" in course_str
    m_dist = re.search(r"(\d{3,4})", course_str)
    curr_dist = int(m_dist.group(1)) if m_dist else 1600

    waku = int(h.get("waku", 4) or 4)
    num = int(h.get("num", 1) or 1)
    style = str(h.get("style", "先行"))
    jockey = str(h.get("jockey", ""))
    weight = float(h.get("weight", 56.0) or 56.0)
    runs = h.get("pastRuns", [])
    fb = float(c_prof.get("frame_bias", 0.0))

    adj = 0.0
    extra_tags = []

    if fb >= 0.6:
        if waku <= 3:
            adj += 0.75 * fb
            extra_tags.append("内枠有利")
        elif waku >= 7 or (n_horses >= 16 and num >= 13):
            adj -= 0.95 * fb
    elif fb <= -0.6:
        abs_fb = abs(fb)
        if waku >= 6:
            adj += 0.80 * abs_fb
            extra_tags.append("外枠有利")
        elif waku <= 2 and style != "逃げ":
            adj -= 0.85 * abs_fb

    if c_prof.get("steep_hill") and runs:
        if any(bool(r.get("isSteepHill")) and int(r.get("rank", 9)) <= 3 for r in runs):
            adj += 0.35

    if any(k in jockey for k in TOP_JOCKEYS_S):
        adj += 0.90
        extra_tags.append("トップ騎手")
    elif any(k in jockey for k in TOP_JOCKEYS_A):
        adj += 0.45

    if is_handicap:
        if weight <= 53.0:
            adj += 0.65
            extra_tags.append(f"軽斤量({weight:.0f}kg)")
        elif weight >= 58.5:
            adj -= 0.70

    if baba_today in ("稍", "重", "不") and runs:
        heavy_runs = [r for r in runs if str(r.get("baba", "良")) in ("稍", "重", "不")]
        if heavy_runs:
            h_pts = 0.0
            for r in heavy_runs[:4]:
                rk = int(r.get("rank", 6))
                mg = float(r.get("margin", 0.5))
                has_mg = bool(r.get("hasMargin", False))
                if rk <= 2:
                    h_pts += 1.3
                elif rk == 3 or (has_mg and mg <= 0.4):
                    h_pts += 0.6
                elif (has_mg and mg >= 1.2) or ((not has_mg) and rk >= 8):
                    h_pts -= 0.9
            mult = 1.2 if baba_today in ("重", "不") else 0.8
            baba_adj = max(-1.5, min(1.8, (h_pts / len(heavy_runs)) * mult))
            adj += baba_adj
            if baba_adj >= 0.8:
                extra_tags.append("道悪巧者")

    if runs:
        last = runs[0]
        last_dist = int(last.get("dist", 0) or 0)
        last_rk = int(last.get("rank", 6) or 6)
        last_has_mg = bool(last.get("hasMargin", False))
        last_mg = float(last.get("margin", 0.0))
        last_baba = str(last.get("baba", "良"))
        last_class = float(last.get("classBase", race_class_base))
        last_p1 = int(last.get("pass1", 0) or 0)

        # 距離変更ローテ：近5走以内に今回距離（±100m）の好走歴があれば「適距離復帰」として延長減点を免除
        has_curr_dist_good = any(
            int(r.get("dist", 0) or 0) > 0
            and abs(int(r.get("dist", 0) or 0) - curr_dist) <= 100
            and (int(r.get("rank", 9)) <= 3 or (bool(r.get("hasMargin", False)) and float(r.get("margin", 9.9)) <= 0.4))
            for r in runs
        )
        if last_dist > 0:
            diff = curr_dist - last_dist
            if diff <= -400:
                adj += 0.9
                extra_tags.append("距離短縮")
            elif diff <= -200:
                adj += 0.45
            elif diff >= 400:
                if has_curr_dist_good:
                    adj += 0.2
                    extra_tags.append("適距離復帰")
                else:
                    adj -= 0.95
            elif diff >= 200:
                if has_curr_dist_good:
                    adj += 0.15
                    extra_tags.append("適距離復帰")
                else:
                    adj -= 0.40

        # 昇級初戦は「圧勝昇級か辛勝昇級か」で区別し、現級で僅差善戦済みならクラス慣れ加点
        if last_class < race_class_base - 1.5 and last_rk == 1:
            if last_has_mg and last_mg <= -0.3:
                adj += 0.25
                extra_tags.append("圧勝昇級")
            else:
                adj -= 0.85
        elif last_class >= race_class_base - 1.0:
            if (last_has_mg and max(0.0, last_mg) <= 0.5) or ((not last_has_mg) and last_rk <= 4):
                adj += 0.45
                extra_tags.append("現級メド")

        same_surf = [r for r in runs if bool(r.get("isDirt", False)) == is_dirt]
        if len(same_surf) == 0:
            adj -= 1.2 if not is_dirt else (0.2 if waku >= 6 else 0.9)

        if last_p1 == 1 and last_rk <= 3 and nige_cnt >= 2:
            adj -= 0.8

        if last_baba in ("重", "不") and last_rk <= 3 and baba_today == "良":
            adj -= 0.6

        d_str = str(last.get("dateStr", ""))
        if re.match(r"^\d{4}-\d{2}-\d{2}$", d_str):
            try:
                dt_last = datetime.datetime.strptime(d_str, "%Y-%m-%d").replace(tzinfo=JST)
                if (datetime.datetime.now(JST) - dt_last).days >= 180:
                    adj -= 0.9
            except Exception:
                pass

    return round(max(-4.0, min(3.0, adj)), 2), extra_tags


def calc_win5_victory_index(h, race_data, n_horses, nige_cnt, horse_features=None, learned_front_bias=0.0, win5_learn=None):
    """
    WIN5専用「勝ち切り指数」を算出する（オッズ完全非依存）。
    ・着順の壁を撤廃し、2着以下は着差（秒）ベースの連続評価へ変更。
    ・格上戦（G1等）からの転戦も着差に応じて滑らかに引き戻し、7着と8着の異常な段差を解消。
    """
    race_class_base = float(race_data.get("classBase", 74.0))
    is_dirt = "ダ" in race_data.get("course", "")
    runs = h.get("pastRuns", [])[:5]
    feat = (horse_features or {}).get(_norm_name(h.get("name", "")), {})

    decay = _calc_feature_decay(feat)
    v_bonus = round(float(feat.get("video_bonus", 0.0) or 0.0) * decay, 2)
    v_memo = str(feat.get("memo", "")).strip() if decay > 0.0 else ""

    excuse_dates = set()
    if decay > 0.0:
        excuse_dates = set(str(d) for d in (feat.get("excuse_dates") or []))
        if feat.get("updated_at") and (feat.get("blocked_in_straight") or feat.get("interference") or int(feat.get("traffic_disadvantage", 0) or 0) >= 2):
            excuse_dates.add(str(feat["updated_at"]))

    cond_adj, extra_tags = calc_win5_course_and_cond_adj(h, race_data, n_horses, nige_cnt)

    style = str(h.get("style", "先行"))
    vb_adj = (0.7 if style in ("逃げ", "先行") else -0.4) * learned_front_bias * 2.0

    # WIN5過去結果から学習した脚質傾向のみ反映（オッズ帯バイアスは不使用）
    w_learn = win5_learn or {}
    st_learned = float((w_learn.get("styleWinBias") or {}).get(style, 0.0))
    learn_adj = round(max(-1.2, min(1.2, st_learned)), 2)

    if not runs:
        sc = round(min(99.5, max(45.0, race_class_base - 2.0 + min(1.0, v_bonus * 0.35) + cond_adj + vb_adj + learn_adj)), 1)
        return sc, 0, v_memo, (extra_tags[:2] or ["データ少"])

    weights = [1.5, 1.25, 1.0, 0.7, 0.55]
    w_sum = 0.0
    r_sum = 0.0
    peak_rating = 0.0
    win_cnt = 0
    decisive_wins = 0

    for i, run in enumerate(runs):
        w = weights[i] if i < len(weights) else 0.5
        rk = min(18, max(1, int(run.get("rank", 6))))
        has_mg = bool(run.get("hasMargin", False))
        mg = float(run.get("margin", 0.0))
        mg_pos = max(0.0, mg)
        c_base = float(run.get("classBase", race_class_base))
        is_excused = bool(run.get("dateStr") and run["dateStr"] in excuse_dates)

        # 着差ベースの滑らかな評価（WIN5向けに1着・圧勝はしっかり加点しつつ、3着と4着の段差を解消）
        if rk == 1:
            win_cnt += 1
            perf = 3.6
            if has_mg and mg <= -0.2:
                perf += min(2.0, abs(mg) * 2.8)
                decisive_wins += 1
        elif has_mg:
            rank_bonus = 0.40 if rk == 2 else (0.15 if rk == 3 else 0.0)
            perf = max(-7.5, min(1.5, 1.4 - mg_pos * 4.0)) + rank_bonus
            if is_excused and perf < 0:
                perf *= 0.55
        else:
            if rk == 2:
                perf = 1.0
            elif rk == 3:
                perf = 0.2
            elif rk <= 5:
                perf = -0.6 - (rk - 3) * 0.50
            else:
                perf = -1.6 - min(5.5, (rk - 5) * 0.65)
            if is_excused and perf < 0:
                perf *= 0.55

        # クラス補正：格上戦の着差連動引き戻し＆昇級馬の勝ち方区別
        eff_base = c_base
        if c_base > race_class_base:
            class_premium = c_base - race_class_base
            if has_mg:
                if rk <= 3 or mg_pos <= 0.4:
                    eff_base = race_class_base + class_premium * 0.85
                elif mg_pos <= 0.8 or is_excused:
                    eff_base = race_class_base + class_premium * 0.60
                elif mg_pos <= 1.2:
                    eff_base = race_class_base + class_premium * 0.30
                elif mg_pos <= 1.6:
                    eff_base = race_class_base + class_premium * 0.05
                else:
                    eff_base = race_class_base - 1.2
            else:
                if rk <= 3:
                    eff_base = race_class_base + class_premium * 0.85
                elif rk <= 6 or is_excused:
                    eff_base = race_class_base + class_premium * 0.55
                elif rk <= 9:
                    eff_base = race_class_base + class_premium * 0.20
                else:
                    eff_base = race_class_base - 1.2
        elif c_base < race_class_base:
            step_up_gap = race_class_base - c_base
            if rk == 1:
                if has_mg and mg <= -0.3:
                    eff_base = c_base + min(7.0, step_up_gap * 0.82)
                else:
                    eff_base = c_base + min(5.5, step_up_gap * 0.68)
            elif rk == 2 and (not has_mg or mg_pos <= 0.2):
                eff_base = c_base + min(4.5, step_up_gap * 0.55)

        sp_adj = _calc_speed_adj(run)
        ag = float(run.get("agari", 0.0))
        ag_adj = 0.0
        if 28.0 <= ag <= 46.0:
            ref = 37.2 if bool(run.get("isDirt", is_dirt)) else 34.8
            ag_adj = max(-1.0, min(1.2, (ref - ag) * 0.65))

        rating = eff_base + perf + sp_adj + ag_adj
        r_sum += rating * w
        w_sum += w
        if rating > peak_rating:
            peak_rating = rating

    avg_r = r_sum / max(0.1, w_sum)
    blended = avg_r * 0.55 + peak_rating * 0.45

    win_bonus = min(3.2, win_cnt * 0.95 + decisive_wins * 0.65)
    rebound_bonus = min(1.8, max(0.0, v_bonus) * 0.45)
    if decay > 0.0 and int(feat.get("slow_start_count", 0) or 0) >= 2:
        rebound_bonus -= 0.9

    score = round(min(99.5, max(45.0, blended + win_bonus + rebound_bonus + cond_adj + vb_adj + learn_adj)), 1)

    tags = []
    if decisive_wins >= 1:
        tags.append(f"圧勝歴あり(近5走{win_cnt}勝)")
    elif win_cnt >= 2:
        tags.append(f"勝ち切り優秀(近5走{win_cnt}勝)")
    elif win_cnt == 1:
        tags.append("近5走1勝")
    if v_bonus >= 1.5:
        tags.append("前走不利巻き返し")
    if st_learned >= 0.4:
        tags.append("WIN5実績脚質")
    for et in extra_tags:
        if et not in tags and len(tags) < 3:
            tags.append(et)
    if not tags:
        tags.append("善戦・相手候補")

    return score, win_cnt, v_memo, tags


def evaluate_win5_leg(race_data, horse_features=None, venue_bias=None, win5_learn=None):
    horses = race_data["horses"]
    n_horses = len(horses)
    venue = race_data.get("venue", "東京")
    course = race_data.get("course", "芝1600m")
    is_dirt = "ダ" in course
    has_real_odds = bool(race_data.get("hasRealOdds", False))
    rid = str(race_data.get("raceId", "0"))
    rng = random.Random(int(rid[-6:]) if rid[-6:].isdigit() else 77)

    c_prof = get_course_detailed_profile(venue, course)
    closer_bias = float(c_prof.get("closer_bias", 0.0))
    vb_key = f"{venue}_{'ダ' if is_dirt else '芝'}"
    learned_front_bias = float((venue_bias or {}).get(vb_key, 0.0))
    nige_cnt = sum(1 for h in horses if h.get("style") == "逃げ")

    for h in horses:
        w_idx, w_cnt, v_memo, tags = calc_win5_victory_index(
            h, race_data, n_horses, nige_cnt,
            horse_features=horse_features,
            learned_front_bias=learned_front_bias,
            win5_learn=win5_learn,
        )
        h["winIndex"] = w_idx
        h["winCount5"] = w_cnt
        h["videoMemo"] = v_memo
        h["tags"] = tags

    n_trials = 1000
    win_counts = {h["num"]: 0 for h in horses}
    pace_mean = (nige_cnt - 1) * 0.55

    for _ in range(n_trials):
        pace = max(-2.0, min(2.0, pace_mean + rng.gauss(0.0, 1.0)))
        best_val = -1e9
        best_num = horses[0]["num"]
        for h in horses:
            st = h.get("style", "先行")
            if st == "逃げ":
                p_eff = -pace * 0.75 - closer_bias * 0.35 + learned_front_bias * 1.2
            elif st == "先行":
                p_eff = -pace * 0.25 - closer_bias * 0.15 + learned_front_bias * 0.8
            else:
                p_eff = pace * 0.60 + closer_bias * 0.45 - learned_front_bias * 0.8
            val = h["winIndex"] + p_eff + rng.gauss(0.0, 3.8)
            if val > best_val:
                best_val = val
                best_num = h["num"]
        win_counts[best_num] += 1

    for h in horses:
        h["winProb"] = round(win_counts[h["num"]] / n_trials, 4)
        h["winRate"] = round(h["winProb"] * 100.0, 1)
        if has_real_odds and float(h.get("odds", 0.0) or 0.0) > 0:
            eff_odds = min(float(h["odds"]), 40.0)
            h["ev"] = round(h["winProb"] * eff_odds, 2)
        else:
            h["ev"] = 1.0

    ranked = sorted(horses, key=lambda x: (x["winProb"], x["winIndex"]), reverse=True)
    top1 = ranked[0]
    top2 = ranked[1] if len(ranked) > 1 else top1
    gap12 = round(top1["winIndex"] - top2["winIndex"], 1)

    # 超1強判定もオッズに左右されない純粋実力基準（試走1着率45%以上・指数差+4.2pt以上・近5走2勝以上）
    is_super_lock = (
        top1["winRate"] >= 45.0
        and gap12 >= 4.2
        and top1["winCount5"] >= 2
    )
    super_lock_reason = ""
    if is_super_lock:
        odds_note = f"（単勝{top1['odds']}倍）" if (has_real_odds and float(top1.get("odds", 0.0) or 0.0) > 0) else ""
        super_lock_reason = (
            f"{top1['num']}番{top1['name']}{odds_note}が試走1着率{top1['winRate']}%・"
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
        "venue": venue,
        "rNum": race_data["rNum"],
        "raceName": race_data["raceName"],
        "course": course,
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
                "ev": h["ev"],
                "winCount5": h["winCount5"],
                "tags": h["tags"],
                "videoMemo": h["videoMemo"],
            }
            for h in ranked[:6]
        ],
    }


def _select_horses_for_leg(leg, k, budget_yen):
    """
    オッズ・EVによる差し替えを行わず、純粋な勝ち切り実力上位k頭をそのまま選出する。
    """
    cands = leg.get("candidates", [])
    return cands[:k]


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
            joint_p_eval = joint_p * 0.97 if (not is_small_budget and (1 in alloc)) else joint_p

            if joint_p_eval > best_prob or (abs(joint_p_eval - best_prob) < 1e-6 and pts < best_pts):
                best_prob = joint_p_eval
                best_alloc = alloc
                best_pts = pts

        if best_alloc is None:
            best_alloc = (2, 2, 2, 2, 2) if not is_small_budget else (2, 2, 2, 1, 1)
            best_pts = best_alloc[0] * best_alloc[1] * best_alloc[2] * best_alloc[3] * best_alloc[4]

        picks_per_leg = []
        lines = []
        single_pick_reasons = []
        true_joint_p = 1.0

        for idx, leg in enumerate(legs):
            k = best_alloc[idx]
            chosen = _select_horses_for_leg(leg, k, b_yen)
            leg_p = min(0.95, sum(float(c.get("winProb", 0.05)) for c in chosen))
            true_joint_p *= max(0.02, leg_p)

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
    print("🏆 WIN5専用AIエンジン（着差ベース・格上戦段差解消・昇級精密化・オッズ非依存版）を開始します...")
    horse_features = load_horse_features_readonly()
    venue_bias = load_venue_bias_readonly()
    win5_learn = load_win5_learning_readonly()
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
            leg_eval = evaluate_win5_leg(
                r_raw,
                horse_features=horse_features,
                venue_bias=venue_bias,
                win5_learn=win5_learn,
            )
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
        print("⏳ 枠順確定待ち（金曜午前更新）のため、前開催分の確定WIN5データを維持します。")
        prev_w5 = load_last_confirmed_win5(today_code)
        if prev_w5:
            out_obj = dict(prev_w5)
            out_obj["updatedAt"] = updated_str
            out_obj["weekVerdict"] = "⏳ 次週分は枠順確定待ち（金曜午前更新）※現在は前開催分の確定データを表示中"
            out_obj["history"] = history
        else:
            out_obj = {
                "targetDate": "枠順確定待ち（金曜午前更新）",
                "dateCode": today_code,
                "updatedAt": updated_str,
                "carryoverYen": carryover,
                "weekGrade": "C",
                "weekVerdict": "⏳ 枠順確定待ち（金曜午前更新）",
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
