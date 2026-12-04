import os
import re
import sys
import json
import time
import argparse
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

HORSE_FEATURES_PATH = "data/horse_features.json"

# レース短評・備考・パトロール情報から「前壁・馬群不利・出遅れ・好スタート・外回し・掛かり・脚余し」を判定するキーワード
KW_BLOCKED = (
    "前が壁", "前が塞", "前がふさ", "進路がなくな", "進路を失", "進路狭",
    "進路が狭", "詰ま", "ドン詰", "どん詰", "行き場", "捌けず", "さばけず",
    "追い出し遅", "追い出しを待", "ブレーキ", "手綱を引", "スペースがな", "壁にな"
)
KW_INTERFERENCE = (
    "不利", "挟まれ", "接触", "ぶつか", "寄られ", "狭くな", "バランスを崩",
    "スムーズさを欠", "ゴチャつ", "ごちゃつ", "アオられ", "煽られ", "カットされ"
)
KW_SLOW_START = (
    "出遅", "出負け", "ダッシュつかず", "ダッシュがつかず", "躓", "つまず",
    "アオる", "あおる", "ゲート悪", "スタート悪", "スタートで後手", "後手を踏",
    "立ち遅", "一息入れ"
)
KW_GOOD_START = (
    "好発", "好スタート", "ポンと出", "ぽんと出", "好ダッシュ", "ロケットスタート",
    "五分以上", "スッと好位", "抜群のスタート"
)
KW_WIDE_TRIP = (
    "外を回", "大外", "外々", "距離ロス", "外を通り", "外から押し上げ"
)
KW_KEEN = (
    "掛か", "かか", "行きたが", "力み", "折り合いを欠", "折り合い欠", "頭を上げ"
)
KW_ENERGY_LEFT = (
    "脚を余", "余力", "不完全燃焼", "伸び切れず", "脚色良く", "手応え十分", "脚は余"
)


def _norm_name(name):
    return re.sub(r"\s+", "", str(name or "")).strip()


def fetch_html(url, default_enc="euc-jp", retries=3):
    for i in range(retries):
        try:
            res = requests.get(url, headers=HEADERS, timeout=15)
            if res.status_code >= 400:
                return ""
            raw = res.content
            if b"utf-8" in raw[:1000].lower() or b"utf8" in raw[:1000].lower():
                return raw.decode("utf-8", errors="replace")
            for enc in (default_enc, "euc_jp", "cp932", "utf-8"):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    continue
            return raw.decode(default_enc, errors="replace")
        except Exception as e:
            print(f"  [retry {i+1}/{retries}] {url}: {e}")
            time.sleep(1.2)
    return ""


def calc_pci(time_sec, agari, dist):
    if time_sec <= 0 or agari <= 0 or dist <= 600 or time_sec <= agari:
        return 50.0
    return round(((time_sec - agari) / agari) * (600.0 / (dist - 600.0)) * 100.0, 1)


def parse_time_sec(txt):
    m = re.search(r"(\d):(\d{2}\.\d)", str(txt or ""))
    if m:
        return round(int(m.group(1)) * 60 + float(m.group(2)), 1)
    m2 = re.search(r"(\d{2}\.\d)", str(txt or ""))
    if m2:
        return float(m2.group(1))
    return 0.0


def load_existing_db(path=HORSE_FEATURES_PATH):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_db(db, path=HORSE_FEATURES_PATH):
    cutoff = (datetime.datetime.now(JST) - datetime.timedelta(days=365)).strftime("%Y-%m-%d")
    cleaned = {}
    for k, v in db.items():
        if not isinstance(v, dict):
            continue
        upd = str(v.get("updated_at", ""))
        if v.get("source") != "manual" and re.match(r"^\d{4}-\d{2}-\d{2}$", upd) and upd < cutoff:
            continue
        cleaned[k] = v

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cleaned, f, ensure_ascii=False, indent=2)
    return len(cleaned)


def collect_race_ids_for_date(d_str, target_rnums):
    url = f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={d_str}"
    html = fetch_html(url, default_enc="utf-8")
    if not html:
        return []
    r_ids = sorted(list(set(re.findall(r"race_id=(\d{12})", html))))
    return [rid for rid in r_ids if int(rid[-2:]) in target_rnums]


def _extract_horse_notes_from_html(html, horse_names):
    """
    レース結果ページやdb.netkeiba.comの短評・備考・制裁テキストから
    各馬に関する記述を抽出する。
    """
    notes_map = {h: [] for h in horse_names}
    if not html:
        return notes_map

    soup = BeautifulSoup(html, "html.parser")

    # 1. テーブル行内の備考欄・コメント欄（db.netkeiba.com / race.netkeiba.com）
    for tr in soup.select("table.race_table_01 tr, table.RaceTable01 tr"):
        row_txt = tr.get_text(" ", strip=True)
        if not row_txt:
            continue
        matched_horse = None
        for h in horse_names:
            if h and h in row_txt:
                matched_horse = h
                break
        if not matched_horse:
            continue
        # 備考セルやコメント用セルを抽出
        for td in tr.select("td.Notes, td.Remark, td[class*='Comment'], td[class*='Note']"):
            t = re.sub(r"\s+", " ", td.get_text(" ", strip=True))
            if t:
                notes_map[matched_horse].append(t)

    # 2. レース短評・パトロール/制裁・コメントブロックから馬名を含む文を抽出
    comment_selectors = (
        ".Result_Pay_Back", ".Race_Comment", ".RaceComment", ".ShortComment",
        ".result_info", ".race_result_comment", ".diary_snap_cut", "table.result_table_02"
    )
    text_blocks = []
    for sel in comment_selectors:
        for el in soup.select(sel):
            t = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
            if t and len(t) >= 8:
                text_blocks.append(t)

    # ページ内の制裁・短評系テキストを含む段落も補助取得
    for p in soup.select("p, dd, td"):
        t = re.sub(r"\s+", " ", p.get_text(" ", strip=True))
        if 12 <= len(t) <= 600 and any(k in t for k in ("不利", "出遅", "詰ま", "壁", "進路", "好発", "好スタート", "接触", "外を回", "掛か")):
            text_blocks.append(t)

    seen_sentences = set()
    for blk in text_blocks:
        for sent in re.split(r"[。！？\n]", blk):
            s = sent.strip()
            if len(s) < 6 or s in seen_sentences:
                continue
            seen_sentences.add(s)
            for h in horse_names:
                if h and h in s:
                    notes_map[h].append(s)

    return {h: " / ".join(dict.fromkeys(v)) for h, v in notes_map.items() if v}


def _detect_flags_from_text(note_txt):
    t = str(note_txt or "")
    if not t:
        return set()
    flags = set()
    if any(k in t for k in KW_BLOCKED):
        flags.add("blocked_in_straight")
    if any(k in t for k in KW_INTERFERENCE):
        flags.add("interference")
    if any(k in t for k in KW_SLOW_START):
        flags.add("slow_start")
    if any(k in t for k in KW_GOOD_START):
        flags.add("good_start")
    if any(k in t for k in KW_WIDE_TRIP):
        flags.add("wide_trip")
    if any(k in t for k in KW_KEEN):
        flags.add("keen")
    if any(k in t for k in KW_ENERGY_LEFT):
        flags.add("left_with_energy")
    return flags


def merge_horse_event(prev_entry, new_event):
    """
    既存の馬別定性レコードへ新しいレース解析イベントを履歴統合（最大5走分保持）。
    ・出遅れ回数 / 好スタート回数 / 不利救済対象日(excuse_dates)を自動集計。
    ・既存の traffic_disadvantage / corner_radius / finish_effort / video_bonus / memo と完全互換。
    """
    prev_events = []
    if isinstance(prev_entry, dict) and isinstance(prev_entry.get("recentEvents"), list):
        prev_events = [e for e in prev_entry["recentEvents"] if isinstance(e, dict)]

    ev_key = str(new_event.get("raceId") or new_event.get("date") or "")
    merged_events = [new_event]
    for pe in prev_events:
        pk = str(pe.get("raceId") or pe.get("date") or "")
        if pk and pk == ev_key:
            continue
        merged_events.append(pe)

    merged_events.sort(key=lambda x: (str(x.get("date", "")), str(x.get("raceId", ""))), reverse=True)
    merged_events = merged_events[:5]

    slow_start_cnt = sum(1 for e in merged_events if "slow_start" in (e.get("flags") or []))
    good_start_cnt = sum(1 for e in merged_events if "good_start" in (e.get("flags") or []))
    excuse_dates = []
    for e in merged_events:
        e_flags = set(e.get("flags") or [])
        if int(e.get("excuse_level", 0) or 0) >= 2 or bool(e_flags & {"blocked_in_straight", "interference"}):
            d = str(e.get("date", "")).strip()
            if d and d not in excuse_dates:
                excuse_dates.append(d)

    latest = merged_events[0]
    latest_flags = list(latest.get("flags") or [])

    return {
        "traffic_disadvantage": int(latest.get("traffic_disadvantage", 0) or 0),
        "corner_radius": float(latest.get("corner_radius", 1.0) or 1.0),
        "finish_effort": float(latest.get("finish_effort", 0.0) or 0.0),
        "video_bonus": float(latest.get("video_bonus", 0.0) or 0.0),
        "trouble_flags": latest_flags,
        "excuse_level": int(latest.get("excuse_level", 0) or 0),
        "excuse_dates": excuse_dates,
        "slow_start_count": slow_start_cnt,
        "good_start_count": good_start_cnt,
        "blocked_in_straight": "blocked_in_straight" in latest_flags,
        "interference": "interference" in latest_flags,
        "memo": str(latest.get("memo", "")).strip(),
        "recentEvents": merged_events,
        "source": str(latest.get("source", "auto_result")),
        "updated_at": str(latest.get("date", "")),
    }


def analyze_race_result(race_id, race_date_iso, html_result=None, html_db=None):
    """
    レース結果（race.netkeiba.com）＋短評・備考（db.netkeiba.com）を統合解析し、
    着順・位置取りだけでなく「前壁・詰まり・馬群不利・出遅れ・好スタート・外回し」を検出する。
    """
    if html_result is None:
        url = f"https://race.netkeiba.com/race/result.html?race_id={race_id}"
        html_result = fetch_html(url, default_enc="euc_jp")
    if not html_result or "RaceTable01" not in html_result:
        return {}

    soup = BeautifulSoup(html_result, "html.parser")
    v_name = VENUE_MAP.get(race_id[4:6], "")
    r_num = int(race_id[-2:])
    r_name_el = soup.select_one(".RaceName")
    r_name = re.sub(r"\s+", "", r_name_el.get_text(strip=True)) if r_name_el else f"{r_num}R"

    data01_el = soup.select_one(".RaceData01")
    data01_txt = data01_el.get_text(" ", strip=True) if data01_el else ""
    m_dist = re.search(r"(?:芝|ダ|障)[^\d]*(\d{3,4})", data01_txt)
    dist = int(m_dist.group(1)) if m_dist else 1600

    rows = soup.select("table.RaceTable01 tbody tr, table.RaceTable01 tr.HorseList")
    finishers = []
    for tr in rows:
        tds = tr.select("td")
        if len(tds) < 12:
            continue
        rk_txt = tds[0].get_text(strip=True)
        if not rk_txt.isdigit():
            continue
        rank = int(rk_txt)
        waku_txt = tds[1].get_text(strip=True)
        waku = int(waku_txt) if waku_txt.isdigit() else 4

        name_el = tr.select_one(".Horse_Name a, .HorseName a") or tds[3]
        h_name = _norm_name(name_el.get_text(strip=True))
        if not h_name:
            continue

        time_sec = parse_time_sec(tds[7].get_text(strip=True))
        agari_txt = tds[11].get_text(strip=True)
        try:
            agari = float(agari_txt)
        except Exception:
            agari = 0.0

        pass_txt = tds[12].get_text(strip=True) if len(tds) > 12 else ""
        pass_nums = [int(x) for x in re.findall(r"\d+", pass_txt)]
        pass1 = pass_nums[0] if pass_nums else 0
        pass4 = pass_nums[-1] if pass_nums else 0

        pop_val = 99
        pop_el = tr.select_one("td.Odds, span.OddsPeople")
        if pop_el:
            m_pop = re.search(r"(\d+)", pop_el.get_text(strip=True))
            if m_pop:
                pop_val = int(m_pop.group(1))
        elif len(tds) > 9 and tds[9].get_text(strip=True).isdigit():
            pop_val = int(tds[9].get_text(strip=True))

        finishers.append({
            "name": h_name,
            "rank": rank,
            "waku": waku,
            "pop": pop_val,
            "timeSec": time_sec,
            "agari": agari,
            "pass1": pass1,
            "pass4": pass4,
        })

    if len(finishers) < 6:
        return {}

    horse_names = [f["name"] for f in finishers]
    notes_res = _extract_horse_notes_from_html(html_result, horse_names)

    # db.netkeiba.com からも備考・レース短評を補完取得（前壁・出遅れ・不利の記載率が高い）
    if html_db is None:
        db_url = f"https://db.netkeiba.com/race/{race_id}/"
        html_db = fetch_html(db_url, default_enc="euc_jp", retries=2)
    notes_db = _extract_horse_notes_from_html(html_db, horse_names)

    n_runners = len(finishers)
    winner_time = min((f["timeSec"] for f in finishers if f["timeSec"] > 0), default=0.0)
    valid_agari = sorted(set(f["agari"] for f in finishers if 28.0 <= f["agari"] <= 46.0))
    agari_rank_map = {val: idx + 1 for idx, val in enumerate(valid_agari)}

    extracted = {}
    short_date = race_date_iso[5:].replace("-", "/")

    for f in finishers:
        h_name = f["name"]
        rank = f["rank"]
        time_diff = round(max(0.0, f["timeSec"] - winner_time), 1) if (f["timeSec"] > 0 and winner_time > 0) else 0.5
        agari = f["agari"]
        agari_rk = agari_rank_map.get(agari, 99)
        pci = calc_pci(f["timeSec"], agari, dist)
        pass1, pass4, waku, pop = f["pass1"], f["pass4"], f["waku"], f["pop"]

        combined_note = " / ".join(x for x in (notes_res.get(h_name, ""), notes_db.get(h_name, "")) if x)
        flags = _detect_flags_from_text(combined_note)

        traffic_disadv = 0
        corner_radius = 1.0
        finish_effort = 0.0
        excuse_level = 0
        bonus = 0.0
        reasons = []

        # --- A. 前が壁・詰まり（テキスト検出＋統計補完：上がりが落ちた詰まりも拾う） ---
        inferred_box_block = (
            rank >= 4
            and time_diff <= 0.6
            and waku <= 4
            and 3 <= pass4 <= 9
            and pop <= 5
            and rank > pass4
            and agari_rk <= 6
        )
        if "blocked_in_straight" in flags:
            traffic_disadv = 3
            finish_effort = max(finish_effort, 1.0)
            excuse_level = max(excuse_level, 3)
            bonus += 2.8 if rank >= 3 else 1.2
            reasons.append(f"直線前壁・進路詰まり({rank}着/{time_diff:.1f}秒差)")
        elif inferred_box_block:
            flags.add("blocked_in_straight")
            traffic_disadv = max(traffic_disadv, 2)
            finish_effort = max(finish_effort, 1.0)
            excuse_level = max(excuse_level, 2)
            bonus += 2.0
            reasons.append(f"内馬群で進路窮屈・脚余し({rank}着/{time_diff:.1f}秒差)")

        # --- B. 馬群の不利・接触・挟まれ ---
        if "interference" in flags:
            traffic_disadv = max(traffic_disadv, 2)
            excuse_level = max(excuse_level, 2)
            bonus += 2.2 if rank >= 3 else 1.0
            reasons.append(f"道中・直線で不利/接触({rank}着)")

        # --- C. 出遅れ・好スタート（テキスト検出＋通過順リカバリー検出） ---
        if "slow_start" not in flags and n_runners >= 10 and pass1 >= max(10, n_runners - 3) and pass4 > 0 and (pass1 - pass4) >= 4 and rank <= 7:
            flags.add("slow_start")
        if "good_start" not in flags and "slow_start" not in flags and 1 <= pass1 <= 3 and rank <= 3 and time_diff <= 0.3:
            flags.add("good_start")

        if "slow_start" in flags:
            excuse_level = max(excuse_level, 2 if rank >= 4 else 1)
            if rank >= 3 and time_diff <= 0.9:
                bonus += 1.4
                reasons.append(f"出遅れながら{time_diff:.1f}秒差({rank}着)")
            elif rank >= 4:
                bonus += 0.7
                reasons.append(f"出遅れ響く({rank}着)")

        if "good_start" in flags:
            reasons.append("好スタートで先行安定")

        # --- D. 上がり上位の脚余し・不発 ---
        if rank >= 3 and agari_rk <= 3 and time_diff <= 0.9:
            flags.add("left_with_energy")
            finish_effort = max(finish_effort, 1.0)
            if agari_rk == 1 and rank >= 5 and time_diff <= 0.6:
                traffic_disadv = max(traffic_disadv, 2)
                excuse_level = max(excuse_level, 2)
                bonus += 2.2
                reasons.append(f"上がり最速({agari}秒)も{rank}着・脚余し")
            elif rank >= 4:
                traffic_disadv = max(traffic_disadv, 1)
                excuse_level = max(excuse_level, 1)
                bonus += 1.5
                reasons.append(f"上がり{agari_rk}位({agari}秒)も{rank}着・不発")
        elif "left_with_energy" in flags and rank >= 3:
            finish_effort = max(finish_effort, 1.0)
            bonus += 1.2
            reasons.append(f"手応え・脚余し({rank}着)")

        # --- E. ペース展開負け ---
        if pci < 47.0 and (1 <= pass1 <= 4) and rank >= 5 and time_diff <= 1.6:
            flags.add("pace_disadv")
            excuse_level = max(excuse_level, 2)
            bonus += 2.0
            reasons.append(f"超ハイ(PCI:{pci})先行で展開負け")

        if pci > 53.0 and (pass1 >= 8 or pass4 >= 8) and rank >= 4 and time_diff <= 0.8:
            flags.add("pace_disadv")
            finish_effort = max(finish_effort, 1.0)
            excuse_level = max(excuse_level, 1)
            bonus += 1.8
            reasons.append(f"ドスロー(PCI:{pci})後方届かず")

        # --- F. 外回し距離ロス ---
        if "wide_trip" in flags or (waku in (7, 8) and 4 <= rank <= 7 and time_diff <= 0.5):
            flags.add("wide_trip")
            corner_radius = max(corner_radius, 1.5)
            excuse_level = max(excuse_level, 1)
            bonus += 1.3
            reasons.append(f"{waku}枠外回りロスも{time_diff:.1f}秒差")

        # --- G. 掛かり（折り合い欠き） ---
        if "keen" in flags and rank >= 4:
            reasons.append("道中掛かりロス")

        # 保存判定：従来の高ボーナス馬に加えて、不利・出遅れ・好スタートの学習価値がある馬も記録
        should_record = (
            bonus >= 1.2
            or bool(flags & {"blocked_in_straight", "interference", "slow_start", "good_start"})
        )
        if should_record:
            final_bonus = round(min(4.0, max(0.0, bonus)), 1)
            extracted[h_name] = {
                "raceId": str(race_id),
                "date": race_date_iso,
                "venue": v_name,
                "rNum": r_num,
                "raceName": r_name,
                "rank": rank,
                "timeDiff": time_diff,
                "traffic_disadvantage": traffic_disadv,
                "corner_radius": corner_radius,
                "finish_effort": finish_effort,
                "video_bonus": final_bonus,
                "flags": sorted(flags),
                "excuse_level": excuse_level,
                "memo": f"{short_date} {v_name}{r_num}R({r_name}): " + "・".join(dict.fromkeys(reasons[:2])) if reasons else f"{short_date} {v_name}{r_num}R({r_name})",
                "source": "auto_result",
            }

    return extracted


def register_manual_video_note(
    horse_name,
    race_date_iso,
    race_label="",
    flags=None,
    excuse_level=3,
    video_bonus=2.8,
    memo="",
    path=HORSE_FEATURES_PATH,
):
    """
    レース映像を目視確認した不利（例: マスカレードボールの前壁など）を手動登録して即時学習させるヘルパー。
    """
    db = load_existing_db(path)
    key = _norm_name(horse_name)
    flag_list = sorted(set(flags or ["blocked_in_straight", "left_with_energy"]))
    ev = {
        "raceId": f"manual_{race_date_iso}",
        "date": race_date_iso,
        "raceName": race_label,
        "traffic_disadvantage": 3 if "blocked_in_straight" in flag_list else (2 if "interference" in flag_list else 0),
        "corner_radius": 1.5 if "wide_trip" in flag_list else 1.0,
        "finish_effort": 1.0 if ("left_with_energy" in flag_list or "blocked_in_straight" in flag_list) else 0.0,
        "video_bonus": round(min(4.0, max(-1.5, float(video_bonus))), 1),
        "flags": flag_list,
        "excuse_level": int(excuse_level),
        "memo": memo or f"{race_date_iso} {race_label}: 映像確認・前走不利",
        "source": "manual",
    }
    db[key] = merge_horse_event(db.get(key), ev)
    save_db(db, path)
    return db[key]


def main():
    parser = argparse.ArgumentParser(description="JRAレース結果＋短評から馬別定性DB（data/horse_features.json）を自動更新")
    parser.add_argument("--days", type=int, default=7, help="遡る日数（週明け自動収集=7 / 1年分バックフィル=365）")
    args = parser.parse_args()

    days = max(1, min(366, args.days))
    target_rnums = (9, 10, 11, 12) if days <= 14 else (11,)

    print(f"🔍 過去{days}日間のレース結果・短評から定性DB（不利・出遅れ・好発含む）を自動更新します（対象R: {target_rnums}）...")
    db = load_existing_db()
    now = datetime.datetime.now(JST)

    total_races = 0
    updated_horses = 0

    for offset in range(0, days):
        dt = now - datetime.timedelta(days=offset)
        if dt.weekday() not in (5, 6, 0):
            continue
        d_str = dt.strftime("%Y%m%d")
        d_iso = dt.strftime("%Y-%m-%d")

        rids = collect_race_ids_for_date(d_str, target_rnums)
        if not rids:
            continue

        print(f"  📅 {d_iso}: {len(rids)}レースを解析中...")
        for rid in rids:
            events = analyze_race_result(rid, d_iso)
            total_races += 1
            for h_name, ev in events.items():
                prev = db.get(h_name)
                if isinstance(prev, dict) and prev.get("source") == "manual" and str(prev.get("updated_at", "")) >= d_iso:
                    continue
                db[h_name] = merge_horse_event(prev, ev)
                updated_horses += 1
            time.sleep(0.25)

    total_saved = save_db(db)
    print(f"✅ 完了！ {total_races}レース解析 / {updated_horses}頭を新規・更新（DB総数: {total_saved}頭）")


if __name__ == "__main__":
    main()
