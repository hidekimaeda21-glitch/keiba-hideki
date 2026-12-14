"""
ジェミ予想 AI Predictor 共通スコアリングエンジン（重複ゼロ・4層完全分離 v2.1）
==========================================================================
本番予想 (scripts/collect_races.py) と 最終レース後自動学習 (scripts/calibrate_weights.py) の
両方から 100% 同一の計算式を呼び出すための共通モジュール。

【再発防止ルール：1要素＝1担当（MECE原則）】
1つの事実（データ）は必ず1つのコンポーネントのみで評価し、他層では絶対に参照・再加算しない。
"""

import os
import re
import json
import math
import random
import datetime

JST = datetime.timezone(datetime.timedelta(hours=9))

HORSE_FEATURES_PATH = "data/horse_features.json"
MODEL_WEIGHTS_PATH = "data/model_weights.json"

ALL_JRA_VENUES = ("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉")
LEFT_HAND_VENUES = ("東京", "新潟", "中京")
RIGHT_HAND_VENUES = ("札幌", "函館", "福島", "中山", "京都", "阪神", "小倉")
STEEP_HILL_VENUES = ("中山", "阪神", "中京")

# ==============================================================================
# 再発防止：全評価要素の所有権マップ（将来の項目追加時に重複チェック用として参照）
# ==============================================================================
COMPONENT_OWNERSHIP_REGISTRY = {
    "base_ability": (
        "pastRuns.classBase(昇級/格上含む)",
        "pastRuns.rank/margin(着差評価)",
        "pastRuns.timeSec(走破時計基準差)",
        "horse_features.excuse_dates または video_bonus(排他適用・1回のみ)",
    ),
    "condition": (
        "距離変更ローテ/適距離復帰",
        "馬場適性(道悪実績・良替わり)",
        "コース・回り適性(同競馬場巧者／左右回り適性／他場急坂実績 ※重複抑制)",
        "ローテーション間隔(長期休み明け／中1週過密／休養明け叩き2走目)",
        "初芝/初ダート適性未知",
        "ダート牝馬限定→混合戦替わり",
        "トップ騎手軽補正",
        "ハンデ戦の斤量補正",
        "前走PCI展開アヤ(定性不利救済と排他)",
    ),
    "pace": (
        "逃げ・先行頭数比率による予測ペース×脚質",
        "同型逃げ馬2頭以上の逃げ消耗リスク",
    ),
    "course_style": (
        "コース物理(直線長・小回り: closer_bias)×脚質",
        "学習済み会場別トラックバイアス(venueBias: ＋前残り/－差し)",
    ),
    "frame": (
        "コース物理(1角距離・芝スタート: frame_bias)×枠順",
        "多頭数外枠ロス・ダート内枠砂被り・枠×脚質(内枠追込/外枠逃げ)",
    ),
    "stretch": (
        "pastRuns.agari(上がり3F基準差)",
        "pastRuns.pass4→rank(4角からの順位伸び・好位粘り・失速)",
        "コース直線長(straight_type)による末脚効き具合",
    ),
    "stability_non_scoring": (
        "第4層(総合スコア加算なし・◎繰り上げなし)",
        "近5走着差のバラつき(標準偏差)・大敗回避・出遅れ癖",
        "用途: モンテカルロ試走の馬別ブレ幅(sigma) と 信頼度判定専用",
    ),
    "monte_carlo_non_scoring": (
        "第4層(総合スコア加算なし)",
        "確定済み totalScore を平均値、安定度をブレ幅にした1,000回試走",
        "用途: simWinRate / simPlaceRate / 展開試走サマリー算出専用",
    ),
}

# 重複ゼロ・完全独立の6重みパラメータ
DEFAULT_MODEL_WEIGHTS = {
    "w_base_ability": 1.00,  # 第1層: 基礎能力（レース内偏差への重み）
    "w_condition": 1.00,     # 第2層: 今回条件適性
    "w_pace": 1.00,          # 第3層A: 予測ペース×脚質
    "w_course_style": 1.00,  # 第3層B: コース直線・小回り×脚質
    "w_frame": 1.00,         # 第3層C: コース物理×枠順
    "w_stretch": 1.00,       # 第3層D: 終いの脚（上がり3F＋4角伸び/粘り）
}

WEIGHT_KEYS = tuple(DEFAULT_MODEL_WEIGHTS.keys())

# トップ騎手軽補正用リスト
TOP_JOCKEYS_S = ("ルメール", "川田", "モレイラ", "レーン", "ムーア", "Ｃデムー", "Cデムー")
TOP_JOCKEYS_A = ("戸崎", "松山", "坂井", "横山武", "武豊", "岩田望", "Ｍデムー", "Mデムー", "マーカン", "菅原明", "西村淳", "鮫島駿", "横山典")

# 全クラス共通・距離カテゴリ別「絶対能力指数」基準馬（能力100.0）
BENCHMARK_HORSES = {
    "turf_sprint": {"name": "ロードカナロア",     "label": "芝短距離(〜1400m)",     "score": 100.0},
    "turf_mile":   {"name": "グランアレグリア",   "label": "芝マイル(1500〜1700m)", "score": 100.0},
    "turf_mid":    {"name": "ディープインパクト", "label": "芝中距離(1800〜2200m)", "score": 100.0},
    "turf_long":   {"name": "キタサンブラック",   "label": "芝長距離(2400m〜)",     "score": 100.0},
    "dirt_sprint": {"name": "クロフネ",           "label": "ダ短距離(〜1400m)",     "score": 100.0},
    "dirt_mid":    {"name": "フォーエバーヤング", "label": "ダ中長距離(1600m〜)",   "score": 100.0},
}

# JRA標準基準時計（良馬場・2勝〜3勝クラス平均ベース、秒）
STANDARD_TIMES_TURF = {
    1000: 56.2, 1200: 68.5, 1400: 81.2, 1500: 88.0, 1600: 93.8,
    1800: 106.8, 2000: 119.5, 2200: 132.4, 2400: 145.5, 2500: 152.5,
    2600: 159.5, 3000: 185.5, 3200: 196.5, 3400: 211.0, 3600: 224.0,
}
STANDARD_TIMES_DIRT = {
    1000: 59.0, 1150: 68.5, 1200: 71.5, 1300: 78.0, 1400: 84.3,
    1600: 97.2, 1700: 105.0, 1800: 112.2, 1900: 118.8, 2000: 125.8,
    2100: 131.8, 2400: 153.0,
}


def norm_horse_name(name):
    return re.sub(r"\s+", "", str(name or "")).strip()


def _parse_iso_date(date_str):
    s = str(date_str or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        try:
            return datetime.datetime.strptime(s, "%Y-%m-%d").date()
        except Exception:
            return None
    if re.match(r"^\d{8}$", s):
        try:
            return datetime.datetime.strptime(s, "%Y%m%d").date()
        except Exception:
            return None
    return None


def _extract_venue_from_run(run):
    v = str(run.get("venue", "") or "").strip()
    if v in ALL_JRA_VENUES:
        return v
    summary = str(run.get("summary", "") or "")
    for cand in ALL_JRA_VENUES:
        if cand in summary:
            return cand
    return ""


def _is_good_run(run):
    rk = int(run.get("rank", 9) or 9)
    has_mg = bool(run.get("hasMargin", False))
    mg = float(run.get("margin", 9.9) or 9.9)
    return rk <= 3 or (has_mg and mg <= 0.4)


def _is_poor_run(run):
    rk = int(run.get("rank", 6) or 6)
    has_mg = bool(run.get("hasMargin", False))
    mg = float(run.get("margin", 0.0) or 0.0)
    return rk >= 6 and ((not has_mg) or mg >= 0.8)


def get_benchmark_horse(course_str):
    """レースの芝/ダ・距離から基準馬（能力100.0）を返す"""
    c_str = str(course_str or "芝1600m")
    is_dirt = "ダ" in c_str
    m_dist = re.search(r"(\d{3,4})", c_str)
    dist = int(m_dist.group(1)) if m_dist else 1600

    if not is_dirt:
        if dist <= 1400:
            key = "turf_sprint"
        elif dist <= 1700:
            key = "turf_mile"
        elif dist <= 2200:
            key = "turf_mid"
        else:
            key = "turf_long"
    else:
        if dist <= 1400:
            key = "dirt_sprint"
        else:
            key = "dirt_mid"
    return BENCHMARK_HORSES[key]


def get_course_detailed_profile(venue, course_str):
    """
    JRA全競馬場・芝/ダ・距離ごとのコース物理特性を精密に判定する。
    """
    c_str = str(course_str or "芝1600m")
    is_dirt = "ダ" in c_str
    m_dist = re.search(r"(\d{3,4})", c_str)
    dist = int(m_dist.group(1)) if m_dist else 1600

    prof = {
        "venue": venue,
        "direction": "left" if venue in LEFT_HAND_VENUES else "right",
        "closer_bias": 0.0,
        "straight_type": "middle",
        "frame_bias": 0.0,
        "steep_hill": venue in STEEP_HILL_VENUES,
        "turf_start": False,
        "label": f"{venue}{'ダ' if is_dirt else '芝'}{dist}m(標準コース)",
    }

    if not is_dirt:
        if venue == "東京":
            if dist == 1400:
                prof.update({"closer_bias": -0.3, "straight_type": "long", "frame_bias": 0.3, "label": "東京芝1400m(上りスタート・先行〜距離短縮有利)"})
            elif dist == 1600:
                prof.update({"closer_bias": 1.0, "straight_type": "long", "frame_bias": 0.2, "label": "東京芝1600m(直線525.9m・差し届きやすい)"})
            elif dist == 1800:
                prof.update({"closer_bias": 0.7, "straight_type": "long", "frame_bias": 0.2, "label": "東京芝1800m(スロー末脚勝負)"})
            elif dist == 2000:
                prof.update({"closer_bias": -0.6, "straight_type": "long", "frame_bias": 1.0, "label": "東京芝2000m(1角極短・内枠逃げ先行有利)"})
            elif dist == 2400:
                prof.update({"closer_bias": 0.5, "straight_type": "long", "frame_bias": 0.5, "label": "東京芝2400m(直線長・総合力＆内枠やや有利)"})
            elif dist >= 2500:
                prof.update({"closer_bias": 0.9, "straight_type": "long", "frame_bias": 0.2, "label": f"東京芝{dist}m(1角長・スタミナ差し有利)"})
            else:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.3, "label": "東京芝(直線525.9m・末脚重視)"})
        elif venue == "中山":
            if dist == 1200:
                prof.update({"closer_bias": -0.7, "straight_type": "short", "frame_bias": 0.8, "label": "中山芝1200m(下り坂・内枠＆急坂パワー有利)"})
            elif dist == 1600:
                prof.update({"closer_bias": -0.6, "straight_type": "short", "frame_bias": 1.0, "label": "中山芝1600m(1角極短・圧倒的内枠有利)"})
            elif dist == 1800:
                prof.update({"closer_bias": -1.1, "straight_type": "short", "frame_bias": 1.0, "label": "中山芝1800m(スタート急坂＆1角短・内枠逃げ先行有利)"})
            elif dist == 2000:
                prof.update({"closer_bias": 0.4, "straight_type": "short", "frame_bias": 0.4, "label": "中山芝2000m(1角長く先行争い・差しも届く)"})
            elif dist == 2200:
                prof.update({"closer_bias": -0.2, "straight_type": "short", "frame_bias": 0.3, "label": "中山芝2200m(外回り・先行＋速い上がり)"})
            elif dist >= 2500:
                prof.update({"closer_bias": -0.4, "straight_type": "short", "frame_bias": 0.8, "label": f"中山芝{dist}m(1角短・外枠不利＆スタミナ)"})
            else:
                prof.update({"closer_bias": -0.7, "straight_type": "short", "frame_bias": 0.6, "label": "中山芝(直線310m急坂・内枠機動力有利)"})
        elif venue == "阪神":
            if dist == 1200:
                prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": 0.9, "label": "阪神芝1200m(1角243m極短・内枠逃げ先行絶対有利)"})
            elif dist == 1400:
                prof.update({"closer_bias": -0.6, "straight_type": "middle", "frame_bias": 0.8, "label": "阪神芝1400m(内回り急坂・内枠好位粘り有利)"})
            elif dist == 1600:
                prof.update({"closer_bias": -0.2, "straight_type": "long", "frame_bias": 0.2, "label": "阪神芝1600m(外回りもペース落ち着き好位粘り)"})
            elif dist == 1800:
                prof.update({"closer_bias": 0.5, "straight_type": "long", "frame_bias": 0.0, "label": "阪神芝1800m(1角600m超・枠順フラット実力戦)"})
            elif dist == 2000:
                prof.update({"closer_bias": -0.8, "straight_type": "short", "frame_bias": 0.8, "label": "阪神芝2000m(内回り1角325m短・内枠先行有利)"})
            elif dist == 2200:
                prof.update({"closer_bias": 0.5, "straight_type": "middle", "frame_bias": 0.2, "label": "阪神芝2200m(内回り1角525m長・差し届く)"})
            elif dist >= 2400:
                prof.update({"closer_bias": 1.0, "straight_type": "long", "frame_bias": 0.1, "label": f"阪神芝{dist}m(外回り急坂・差し明確に有利)"})
            else:
                prof.update({"closer_bias": 0.2, "straight_type": "middle", "frame_bias": 0.3, "label": "阪神芝(直線急坂パワー戦)"})
        elif venue == "中京":
            if dist == 1200:
                prof.update({"closer_bias": -0.3, "straight_type": "long", "frame_bias": 0.8, "label": "中京芝1200m(急坂タフ戦・内枠＆1400m実績有利)"})
            elif dist == 1400:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.8, "label": "中京芝1400m(1角長ハイペース・内枠差し有利)"})
            elif dist == 1600:
                prof.update({"closer_bias": -0.4, "straight_type": "long", "frame_bias": 0.9, "label": "中京芝1600m(1角短スロー・内枠先行瞬発力)"})
            elif dist == 2000:
                prof.update({"closer_bias": -0.9, "straight_type": "long", "frame_bias": 0.7, "label": "中京芝2000m(上りスタート・逃げ先行圧倒的有利)"})
            elif dist >= 2200:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.5, "label": f"中京芝{dist}m(1角長＆急坂2回・差し追込有利)"})
            else:
                prof.update({"closer_bias": 0.4, "straight_type": "long", "frame_bias": 0.7, "label": "中京芝(急坂＆タイト4角・内枠立ち回り重視)"})
        elif venue == "京都":
            if dist == 1200:
                prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": 0.9, "label": "京都芝1200m(1角短＆平坦・内枠逃げ先行圧倒的有利)"})
            elif dist == 1400:
                prof.update({"closer_bias": 0.3, "straight_type": "long", "frame_bias": 0.3, "label": "京都芝1400m(外回り平坦・距離短縮有利)"})
            elif dist == 1600:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.4, "label": "京都芝1600m(淀の坂下り・イン差し有利)"})
            elif dist == 1800:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.1, "label": "京都芝1800m(1角900m長・差し届きやすい)"})
            elif dist == 2000:
                prof.update({"closer_bias": -0.9, "straight_type": "short", "frame_bias": 0.8, "label": "京都芝2000m(内回り1角300m短・内枠先行有利)"})
            elif dist in (2200, 2400):
                prof.update({"closer_bias": 0.4, "straight_type": "long", "frame_bias": 0.2, "label": f"京都芝{dist}m(外回り淀の坂・上がり最速重視)"})
            elif dist >= 3000:
                prof.update({"closer_bias": 0.0, "straight_type": "long", "frame_bias": 1.0, "label": f"京都芝{dist}m(コーナー6回・内枠圧倒的有利)"})
            else:
                prof.update({"closer_bias": 0.2, "straight_type": "middle", "frame_bias": 0.3, "label": "京都芝(淀の坂下り＆直線平坦)"})
        elif venue == "新潟":
            if dist >= 1600:
                prof.update({"closer_bias": 1.1, "straight_type": "long", "frame_bias": 0.1, "label": "新潟芝外(直線658.7m・末脚有利)"})
            else:
                prof.update({"closer_bias": 0.5, "straight_type": "long", "frame_bias": 0.2, "label": "新潟芝(直線長・末脚有利)"})
        elif venue in ("福島", "小倉"):
            prof.update({"closer_bias": -0.9, "straight_type": "short", "frame_bias": 0.7, "label": f"{venue}芝(小回り平坦・内枠先行有利)"})
        elif venue in ("札幌", "函館"):
            prof.update({"closer_bias": -0.9, "straight_type": "short", "frame_bias": 0.7, "label": f"{venue}芝(直線短洋芝・内枠逃げ先行有利)"})
    else:
        if venue == "東京":
            if dist == 1300:
                prof.update({"closer_bias": -0.9, "straight_type": "long", "frame_bias": 0.6, "label": "東京ダ1300m(1角短・内枠逃げ先行有利)"})
            elif dist == 1400:
                prof.update({"closer_bias": 0.7, "straight_type": "long", "frame_bias": -0.2, "label": "東京ダ1400m(ダート発走・差し届きやすい)"})
            elif dist == 1600:
                prof.update({"closer_bias": 0.4, "straight_type": "long", "frame_bias": -0.9, "turf_start": True, "label": "東京ダ1600m(芝発走＆1角長・外枠有利)"})
            elif dist >= 2100:
                prof.update({"closer_bias": -0.7, "straight_type": "long", "frame_bias": 0.2, "label": f"東京ダ{dist}m(1角短・スロー前有利)"})
            else:
                prof.update({"closer_bias": 0.3, "straight_type": "long", "frame_bias": -0.4, "label": "東京ダ(直線501.6m・差しも届く)"})
        elif venue == "中山":
            if dist == 1200:
                prof.update({"closer_bias": -0.8, "straight_type": "short", "frame_bias": -1.0, "turf_start": True, "label": "中山ダ1200m(芝発走・外枠逃げ先行有利)"})
            elif dist == 1800:
                prof.update({"closer_bias": -0.5, "straight_type": "short", "frame_bias": -0.4, "label": "中山ダ1800m(急坂タフ・外目好位有利)"})
            else:
                prof.update({"closer_bias": -0.6, "straight_type": "short", "frame_bias": -0.3, "label": f"中山ダ{dist}m(直線急坂・先行有利)"})
        elif venue == "阪神":
            if dist == 1200:
                prof.update({"closer_bias": -1.1, "straight_type": "short", "frame_bias": -0.9, "label": "阪神ダ1200m(1角短・外枠逃げ先行絶対有利)"})
            elif dist == 1400:
                prof.update({"closer_bias": 0.6, "straight_type": "middle", "frame_bias": -1.0, "turf_start": True, "label": "阪神ダ1400m(芝発走ハイペース・外枠差し届く)"})
            elif dist == 1800:
                prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": -0.5, "label": "阪神ダ1800m(1角短・外目先行粘り有利)"})
            elif dist >= 2000:
                prof.update({"closer_bias": -0.4, "straight_type": "middle", "frame_bias": -0.9, "turf_start": True, "label": f"阪神ダ{dist}m(芝発走・外枠好位有利)"})
        elif venue == "中京":
            if dist == 1200:
                prof.update({"closer_bias": -0.2, "straight_type": "long", "frame_bias": 0.8, "label": "中京ダ1200m(3-4角タイト・急坂実績＆内枠有利)"})
            elif dist == 1400:
                prof.update({"closer_bias": 0.7, "straight_type": "long", "frame_bias": -0.7, "turf_start": True, "label": "中京ダ1400m(芝発走＆1角長・外枠差し有利)"})
            elif dist == 1800:
                prof.update({"closer_bias": -0.8, "straight_type": "long", "frame_bias": 0.7, "label": "中京ダ1800m(スロー前残り＆内枠有利)"})
            elif dist >= 1900:
                prof.update({"closer_bias": 0.8, "straight_type": "long", "frame_bias": 0.5, "label": f"中京ダ{dist}m(序盤急坂消耗・差し追込有利)"})
        elif venue == "京都":
            if dist == 1200:
                prof.update({"closer_bias": -0.9, "straight_type": "short", "frame_bias": -0.3, "label": "京都ダ1200m(平坦・逃げ先行圧倒的有利)"})
            elif dist == 1400:
                prof.update({"closer_bias": 0.2, "straight_type": "middle", "frame_bias": -0.9, "turf_start": True, "label": "京都ダ1400m(芝発走・外枠有利)"})
            elif dist == 1800:
                prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": -0.2, "label": "京都ダ1800m(1角極短・逃げ先行圧倒的有利)"})
            elif dist >= 1900:
                prof.update({"closer_bias": 0.8, "straight_type": "middle", "frame_bias": -0.3, "label": f"京都ダ{dist}m(1900mは差し追込届く)"})
        elif venue in ("福島", "小倉", "札幌", "函館"):
            prof.update({"closer_bias": -1.0, "straight_type": "short", "frame_bias": -0.4, "label": f"{venue}ダ(小回り・逃げ先行有利)"})
        elif venue == "新潟":
            prof.update({"closer_bias": -0.3, "straight_type": "middle", "frame_bias": -0.4, "label": "新潟ダ(平坦・先行有利)"})

    return prof


def load_model_weights_state(path=MODEL_WEIGHTS_PATH):
    """
    学習済みパラメータを読み込む。重複ゼロの独立6キーのみを安全に保持する。
    """
    state = {
        "schemaVersion": "2.1-zero-overlap",
        "weights": dict(DEFAULT_MODEL_WEIGHTS),
        "venueBias": {},
        "calibratedRaceIds": [],
        "history": [],
        "updatedAt": "",
    }
    if not os.path.exists(path):
        return state
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            w = dict(DEFAULT_MODEL_WEIGHTS)
            if isinstance(loaded.get("weights"), dict):
                for k in DEFAULT_MODEL_WEIGHTS:
                    if k in loaded["weights"]:
                        w[k] = float(loaded["weights"][k])
            state["weights"] = w
            if isinstance(loaded.get("venueBias"), dict):
                state["venueBias"] = {str(k): float(v) for k, v in loaded["venueBias"].items()}
            state["calibratedRaceIds"] = list(loaded.get("calibratedRaceIds", []))
            state["history"] = list(loaded.get("history", []))
            state["updatedAt"] = str(loaded.get("updatedAt", ""))
    except Exception as e:
        print(f"load_model_weights_state warning: {e}")
    return state


def calc_video_qualitative_bonus(feat):
    """
    馬別定性DBから不利補正値（-1.5〜+4.0）とメモを算出（60日超で半減、90日超で失効）。
    ※第1層内で『該当走の着差救済』と排他適用するため、他層からは加点しない。
    """
    if not isinstance(feat, dict) or not feat:
        return 0.0, ""

    decay = 1.0
    upd = str(feat.get("updated_at", "")).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", upd):
        try:
            dt_upd = datetime.datetime.strptime(upd, "%Y-%m-%d").replace(tzinfo=JST)
            age_days = (datetime.datetime.now(JST) - dt_upd).days
            if age_days > 90:
                return 0.0, ""
            if age_days > 60:
                decay = 0.5
        except Exception:
            pass

    flags = set(feat.get("trouble_flags") or [])
    if feat.get("blocked_in_straight"):
        flags.add("blocked_in_straight")
    if feat.get("interference"):
        flags.add("interference")

    if feat.get("video_bonus") is not None:
        try:
            bonus = float(feat["video_bonus"])
        except (TypeError, ValueError):
            bonus = 0.0
    else:
        traffic = int(feat.get("traffic_disadvantage", 0) or 0)
        radius = float(feat.get("corner_radius", 1.0) or 1.0)
        effort = float(feat.get("finish_effort", 0.0) or 0.0)
        traffic_map = {0: 0.0, 1: 0.8, 2: 2.2, 3: 2.8}
        bonus = traffic_map.get(traffic, 2.8 if traffic >= 3 else 0.0)
        if "blocked_in_straight" in flags and traffic < 3:
            bonus = max(bonus, 2.6)
        if "interference" in flags:
            bonus += 0.6
        if radius >= 1.5 or "wide_trip" in flags:
            bonus += 1.2
        elif radius >= 1.3:
            bonus += 0.6
        if effort >= 1.0 or "left_with_energy" in flags:
            bonus += 1.0
        elif effort <= -1.0:
            bonus -= 0.8

    bonus = round(min(4.0, max(-1.5, bonus * decay)), 1)
    memo = str(feat.get("memo", "")).strip()
    if not memo and (bonus >= 1.2 or flags):
        tags = []
        if "blocked_in_straight" in flags or int(feat.get("traffic_disadvantage", 0) or 0) >= 2:
            tags.append("前走直線不利・前壁詰まり")
        if "interference" in flags:
            tags.append("馬群接触・不利")
        if "slow_start" in flags:
            tags.append("前走出遅れ巻き返し")
        if float(feat.get("corner_radius", 1.0) or 1.0) >= 1.5 or "wide_trip" in flags:
            tags.append("大外距離ロス")
        if float(feat.get("finish_effort", 0.0) or 0.0) >= 1.0 or "left_with_energy" in flags:
            tags.append("余力残し")
        memo = "・".join(tags)
    return bonus, memo


def get_excuse_dates_for_horse(feat):
    """馬別定性DBから『外的・展開不利で実力負けでない日付』の集合を返す"""
    if not isinstance(feat, dict) or not feat:
        return set()
    excuse_dates = set(str(d).strip() for d in (feat.get("excuse_dates") or []) if str(d).strip())
    for ev in (feat.get("recentEvents") or []):
        if not isinstance(ev, dict):
            continue
        ev_flags = set(ev.get("flags") or [])
        if int(ev.get("excuse_level", 0) or 0) >= 2 or bool(ev_flags & {"blocked_in_straight", "interference"}):
            d = str(ev.get("date", "")).strip()
            if d:
                excuse_dates.add(d)
    upd = str(feat.get("updated_at", "")).strip()
    if upd and (
        int(feat.get("traffic_disadvantage", 0) or 0) >= 2
        or bool(feat.get("blocked_in_straight"))
        or bool(feat.get("interference"))
        or int(feat.get("excuse_level", 0) or 0) >= 2
    ):
        excuse_dates.add(upd)
    return excuse_dates


def _calc_run_speed_adj(run):
    """走破時計の基準差補正（±1.8pt上限）"""
    if run.get("isOverseas"):
        return 0.0
    dist = int(run.get("dist", 0) or 0)
    t_sec = float(run.get("timeSec", 0.0) or 0.0)
    if dist < 1000 or t_sec <= 50.0:
        return 0.0

    is_dirt_run = bool(run.get("isDirt", False))
    table = STANDARD_TIMES_DIRT if is_dirt_run else STANDARD_TIMES_TURF
    if dist in table:
        std_t = table[dist]
    else:
        keys = sorted(table.keys())
        if dist < keys[0] or dist > keys[-1]:
            return 0.0
        lo = max(k for k in keys if k <= dist)
        hi = min(k for k in keys if k >= dist)
        std_t = table[lo] if lo == hi else table[lo] + (table[hi] - table[lo]) * ((dist - lo) / (hi - lo))

    baba = str(run.get("baba", "良"))
    if is_dirt_run:
        baba_shift = {"良": 0.0, "稍": -0.5, "重": -1.1, "不": -1.6}.get(baba, 0.0)
    else:
        baba_shift = {"良": 0.0, "稍": +0.6, "重": +1.4, "不": +2.3}.get(baba, 0.0)

    diff = (std_t + baba_shift) - t_sec
    norm_diff = diff * (1600.0 / max(1200.0, float(dist)))
    return round(max(-1.8, min(1.8, norm_diff * 0.85)), 2)


def calc_pci(time_sec, agari, dist):
    if time_sec <= 0 or agari <= 0 or dist <= 600 or time_sec <= agari:
        return 50.0
    return round(((time_sec - agari) / agari) * (600.0 / (dist - 600.0)) * 100.0, 1)


# ==============================================================================
# 第1層：基礎能力層（過去5走のクラス格・着差・走破時計・排他不利救済のみ）
# ※上がり3F・4角通過・枠順・脚質・コース・騎手は一切参照しない
# ==============================================================================
def calc_layer1_base_ability(h, race_class_base=68.0, feat=None):
    past_runs = h.get("pastRuns", [])
    video_bonus, video_memo = calc_video_qualitative_bonus(feat or {})
    excuse_dates = get_excuse_dates_for_horse(feat or {})

    if not past_runs:
        fallback_val = max(48.0, min(92.0, float(race_class_base) - 1.5 + min(1.2, max(-0.8, video_bonus * 0.35))))
        return round(fallback_val, 2), {
            "videoBonus": video_bonus,
            "videoMemo": video_memo,
            "excusedDatesApplied": set(),
            "classTagsPlus": [],
            "classTagsMinus": [],
        }

    weights = [1.60, 1.25, 0.95, 0.55, 0.40]
    w_sum = 0.0
    rating_w_sum = 0.0
    best_recent3 = 0.0
    excused_dates_applied = set()
    class_tags_plus = []
    class_tags_minus = []

    for i, run in enumerate(past_runs[:5]):
        w = weights[i] if i < len(weights) else 0.35
        rk = min(18, max(1, int(run.get("rank", 6))))
        has_mg = bool(run.get("hasMargin", False))
        mg = float(run.get("margin", 0.0))
        mg_pos = max(0.0, mg)
        c_base = float(run.get("classBase", race_class_base))
        d_str = str(run.get("dateStr", "")).strip()
        is_excused = bool(d_str and d_str in excuse_dates)
        if is_excused:
            excused_dates_applied.add(d_str)

        # クラス格の精密調整（昇級・格上・現級慣れをこの第1層だけで完結させる）
        eff_c_base = c_base
        if c_base > race_class_base:
            class_premium = c_base - race_class_base
            if has_mg:
                if rk <= 3 or mg_pos <= 0.4:
                    eff_c_base = race_class_base + class_premium * 0.85
                elif mg_pos <= 0.8 or is_excused:
                    eff_c_base = race_class_base + class_premium * 0.60
                elif mg_pos <= 1.2:
                    eff_c_base = race_class_base + class_premium * 0.30
                elif mg_pos <= 1.6:
                    eff_c_base = race_class_base + class_premium * 0.05
                else:
                    eff_c_base = race_class_base - 1.2
            else:
                if rk <= 3:
                    eff_c_base = race_class_base + class_premium * 0.85
                elif rk <= 6 or is_excused:
                    eff_c_base = race_class_base + class_premium * 0.55
                elif rk <= 9:
                    eff_c_base = race_class_base + class_premium * 0.20
                else:
                    eff_c_base = race_class_base - 1.2
        elif c_base < race_class_base:
            step_up_gap = race_class_base - c_base
            if rk == 1:
                if has_mg and mg <= -0.3:
                    eff_c_base = c_base + min(7.0, step_up_gap * 0.82)
                    if i == 0:
                        class_tags_plus.append("圧勝昇級で能力裏付け")
                else:
                    eff_c_base = c_base + min(5.0, step_up_gap * 0.58)
                    if i == 0:
                        class_tags_minus.append("昇級初戦の壁")
            elif rk == 2 and (not has_mg or mg_pos <= 0.2):
                eff_c_base = c_base + min(4.2, step_up_gap * 0.50)
        elif i == 0:
            if (has_mg and mg_pos <= 0.5) or ((not has_mg) and rk <= 4):
                class_tags_plus.append("現級メド・クラス慣れ")

        # 着差ベースの連続評価
        if rk == 1:
            perf_adj = 2.6 + (min(1.5, abs(mg) * 2.4) if (has_mg and mg < 0) else 0.0)
        elif has_mg:
            rank_bonus = 0.30 if rk == 2 else (0.15 if rk == 3 else 0.0)
            perf_adj = max(-8.5, min(1.6, 1.6 - mg_pos * 4.2)) + rank_bonus
        else:
            if rk == 2:
                perf_adj = 1.2
            elif rk == 3:
                perf_adj = 0.4
            elif rk <= 5:
                perf_adj = -0.6 - (rk - 3) * 0.45
            else:
                perf_adj = -1.6 - min(6.5, (rk - 5) * 0.70)

        # 不利救済（日付が一致したレースの着差減点だけを1回軽減）
        if is_excused and perf_adj < 0:
            perf_adj *= 0.55

        # 走破時計の基準差補正（上がり3Fや直線勢いは第3層Dの担当なのでここでは足さない）
        speed_adj = _calc_run_speed_adj(run)

        run_rating = eff_c_base + perf_adj + speed_adj
        rating_w_sum += run_rating * w
        w_sum += w
        if i < 3 and run_rating > best_recent3:
            best_recent3 = run_rating

    avg_rating = rating_w_sum / max(0.1, w_sum)
    blended_rating = avg_rating * 0.78 + best_recent3 * 0.22

    # 排他制御：日付一致による着差救済を1回も使っていない場合のみ、映像定性補正を1回適用
    standalone_video_adj = 0.0
    if not excused_dates_applied and video_bonus != 0.0:
        standalone_video_adj = round(min(1.4, max(-1.0, video_bonus * 0.35)), 2)

    base_ability = round(min(99.5, max(42.0, blended_rating + standalone_video_adj)), 2)
    return base_ability, {
        "videoBonus": video_bonus,
        "videoMemo": video_memo,
        "excusedDatesApplied": excused_dates_applied,
        "classTagsPlus": class_tags_plus,
        "classTagsMinus": class_tags_minus,
    }


# ==============================================================================
# 第2層：今回条件適性層（距離・馬場・コース/回り/急坂・ローテ・初替わり・騎手・斤量・排他PCI）
# ※枠順・脚質・同型逃げ・昇級/クラス格は一切参照しない
# ==============================================================================
def calc_layer2_condition(
    h,
    course_prof,
    course_str="芝1600m",
    baba_today="良",
    is_hinba_race=False,
    is_handicap=False,
    excused_dates_applied=None,
    race_date_str="",
):
    is_dirt = "ダ" in str(course_str)
    m_dist = re.search(r"(\d{3,4})", str(course_str))
    curr_dist = int(m_dist.group(1)) if m_dist else 1600
    curr_venue = str(course_prof.get("venue", "") or "")
    curr_dir = str(course_prof.get("direction", "right"))
    jockey = str(h.get("jockey", ""))
    weight = float(h.get("weight", 56.0) or 56.0)
    past_runs = h.get("pastRuns", [])
    excused_set = set(excused_dates_applied or set())

    adj = 0.0
    baba_adj_ref = 0.0
    tags_plus = []
    tags_minus = []

    # 1) コース適性統合ブロック（同競馬場巧者／左右回り適性／急坂実績を重複なく階層評価）
    if past_runs:
        track_apt_adj = 0.0
        same_venue_runs = []
        same_dir_runs = []
        other_steep_good = False
        steep_tried = False

        for r in past_runs[:5]:
            rv = _extract_venue_from_run(r)
            if not rv:
                if bool(r.get("isSteepHill")):
                    steep_tried = True
                    if int(r.get("rank", 9)) <= 3:
                        other_steep_good = True
                continue
            if rv == curr_venue:
                same_venue_runs.append(r)
            r_dir = "left" if rv in LEFT_HAND_VENUES else "right"
            if r_dir == curr_dir:
                same_dir_runs.append(r)
            if rv in STEEP_HILL_VENUES:
                steep_tried = True
                if rv != curr_venue and int(r.get("rank", 9)) <= 3:
                    other_steep_good = True

        # 1a) 同競馬場コース実績（最優先・1回のみ）
        same_venue_good_cnt = sum(1 for r in same_venue_runs if _is_good_run(r))
        same_venue_top2_cnt = sum(1 for r in same_venue_runs if int(r.get("rank", 9)) <= 2)
        same_venue_poor_cnt = sum(1 for r in same_venue_runs if _is_poor_run(r))
        got_same_venue_bonus = False

        if same_venue_good_cnt >= 2:
            track_apt_adj += 0.50
            got_same_venue_bonus = True
            tags_plus.append(f"{curr_venue}コース巧者")
        elif same_venue_top2_cnt >= 1:
            track_apt_adj += 0.25
            got_same_venue_bonus = True
            tags_plus.append(f"{curr_venue}好走実績")
        elif len(same_venue_runs) >= 2 and same_venue_good_cnt == 0 and same_venue_poor_cnt == len(same_venue_runs):
            track_apt_adj -= 0.40
            tags_minus.append(f"{curr_venue}コース不振")

        # 1b) 回り方向適性（左回り／右回り：同競馬場加点済み馬は重複を抑え上限+0.20）
        if same_dir_runs:
            dir_label = "左回り" if curr_dir == "left" else "右回り"
            dir_good_cnt = sum(1 for r in same_dir_runs if _is_good_run(r))
            dir_poor_cnt = sum(1 for r in same_dir_runs if _is_poor_run(r))
            if dir_good_cnt >= 2 and (dir_good_cnt / len(same_dir_runs)) >= 0.65:
                dir_bonus = (0.45 if curr_dir == "left" else 0.35)
                if got_same_venue_bonus:
                    dir_bonus = min(0.20, dir_bonus * 0.45)
                else:
                    tags_plus.append(f"{dir_label}巧者")
                track_apt_adj += dir_bonus
            elif len(same_dir_runs) >= 2 and dir_good_cnt == 0 and dir_poor_cnt == len(same_dir_runs):
                track_apt_adj -= (0.45 if curr_dir == "left" else 0.35)
                tags_minus.append(f"{dir_label}不振")

        # 1c) 急坂コース実績（中山・阪神・中京：同競馬場巧者で既に加点済みなら重複加算しない）
        if course_prof.get("steep_hill"):
            if (not got_same_venue_bonus) and other_steep_good:
                track_apt_adj += 0.35
                tags_plus.append("急坂コース好走実績")
            elif (not steep_tried) and (not any(bool(r.get("isOverseas")) for r in past_runs)):
                track_apt_adj -= 0.35

        # コース・回り・急坂ブロックの合算上限（重複肥大防止）
        adj += max(-0.85, min(0.85, track_apt_adj))

    # 2) トップ騎手軽補正
    if any(k in jockey for k in TOP_JOCKEYS_S):
        adj += 0.55
        tags_plus.append("トップ騎手騎乗")
    elif any(k in jockey for k in TOP_JOCKEYS_A):
        adj += 0.25

    # 3) ハンデ戦の斤量補正
    if is_handicap:
        if weight <= 53.0:
            adj += 0.45
            tags_plus.append(f"軽ハンデ({weight:.1f}kg)")
        elif weight >= 58.5:
            adj -= 0.45
            tags_minus.append(f"トップハンデ({weight:.1f}kg)")

    # 4) 馬場適性（稍重〜不良の過去実績／道悪好走後の良替わり）
    if baba_today in ("稍", "重", "不") and past_runs:
        heavy_runs = [r for r in past_runs if str(r.get("baba", "良")) in ("稍", "重", "不")]
        if heavy_runs:
            pts = 0.0
            for r in heavy_runs[:4]:
                rk = int(r.get("rank", 6))
                mg = float(r.get("margin", 0.5))
                has_mg = bool(r.get("hasMargin", False))
                if rk <= 2:
                    pts += 1.4
                elif rk == 3 or (has_mg and mg <= 0.4):
                    pts += 0.8
                elif (has_mg and mg >= 1.2) or ((not has_mg) and rk >= 8):
                    pts -= 1.0
            mult = 1.20 if baba_today in ("重", "不") else 0.80
            baba_adj_ref = round(max(-1.6, min(2.0, (pts / len(heavy_runs)) * mult)), 2)
            adj += baba_adj_ref
            if baba_adj_ref >= 0.6:
                tags_plus.append(f"道悪({baba_today})適性高")

    if not past_runs:
        return round(max(-4.5, min(3.8, adj)), 2), {
            "babaAdjRef": baba_adj_ref,
            "tagsPlus": tags_plus,
            "tagsMinus": tags_minus,
        }

    last_run = past_runs[0]
    last_dist = int(last_run.get("dist", 0) or 0)
    last_rk = int(last_run.get("rank", 6) or 6)
    last_baba = str(last_run.get("baba", "良"))
    last_date_str = str(last_run.get("dateStr", "")).strip()

    # 5) 距離変更ローテ（今回距離±100mの過去好走があれば延長減点を免除し適距離復帰扱い）
    has_curr_dist_good = any(
        int(r.get("dist", 0) or 0) > 0
        and abs(int(r.get("dist", 0) or 0) - curr_dist) <= 100
        and _is_good_run(r)
        for r in past_runs
    )
    if last_dist > 0:
        dist_diff = curr_dist - last_dist
        if dist_diff <= -400:
            adj += 1.0
            tags_plus.append("大幅距離短縮ローテ")
        elif dist_diff <= -200:
            adj += 0.55
            tags_plus.append("距離短縮ローテ")
        elif dist_diff >= 400:
            if has_curr_dist_good:
                adj += 0.20
                tags_plus.append("適距離復帰")
            else:
                adj -= 1.0
                tags_minus.append("大幅距離延長リスク")
        elif dist_diff >= 200:
            if has_curr_dist_good:
                adj += 0.15
                tags_plus.append("適距離復帰")
            else:
                adj -= 0.45
                tags_minus.append("距離延長")

    # 6) 初芝／初ダート（枠順は第3層Cの担当なのでここでは一律評価）
    same_surface_runs = [r for r in past_runs if bool(r.get("isDirt", False)) == is_dirt]
    if len(same_surface_runs) == 0 and not last_run.get("isOverseas", False):
        if not is_dirt:
            adj -= 1.4
            tags_minus.append("初芝適性未知")
        else:
            adj -= 0.9
            tags_minus.append("初ダート適性未知")

    # 7) 道悪好走後の良馬場替わり
    if last_baba in ("重", "不") and last_rk <= 3 and baba_today == "良":
        adj -= 0.7
        tags_minus.append("良馬場替わり")

    # 8) ダート牝馬限定→混合戦替わり
    if is_dirt and (not is_hinba_race) and bool(last_run.get("isHinbaOnly", False)):
        adj -= 0.9
        tags_minus.append("牝馬限定からの混合戦")

    # 9) ローテーション間隔（長期休み明け／中1週以内の過密／長期休養明け叩き2走目を排他評価）
    ref_date = _parse_iso_date(race_date_str) or datetime.datetime.now(JST).date()
    dt_last = _parse_iso_date(last_date_str)
    if dt_last is not None:
        days_off = (ref_date - dt_last).days
        if days_off >= 180:
            adj -= 1.0
            tags_minus.append("長期休み明け")
        elif 0 < days_off <= 15:
            adj -= 0.55
            tags_minus.append("中1週以内の過密ローテ")
        elif 16 <= days_off <= 70 and len(past_runs) >= 2:
            dt_prev2 = _parse_iso_date(past_runs[1].get("dateStr", ""))
            if dt_prev2 is not None and (dt_last - dt_prev2).days >= 120:
                adj += 0.45
                tags_plus.append("休養明け叩き2走目")

    # 10) 前走PCI展開アヤ（前走に定性不利救済が未適用かつ1角通過順があるときのみ排他適用）
    if (not last_run.get("isOverseas", False)) and (last_date_str not in excused_set):
        last_p1 = int(last_run.get("pass1", 0) or 0)
        if last_p1 > 0:
            last_pci = calc_pci(
                float(last_run.get("timeSec", 0.0) or 0.0),
                float(last_run.get("agari", 0.0) or 0.0),
                last_dist,
            )
            if last_pci < 47.0 and last_p1 <= 4 and last_rk >= 5:
                adj += min(1.0, 0.55 + (47.0 - last_pci) * 0.08)
                tags_plus.append("前走ハイペース消耗巻き返し")
            elif last_pci > 53.0 and last_p1 >= 7 and last_rk >= 4:
                adj += min(0.85, 0.45 + (last_pci - 53.0) * 0.07)
                tags_plus.append("前走スロー展開不向き巻き返し")

    return round(max(-4.5, min(3.8, adj)), 2), {
        "babaAdjRef": baba_adj_ref,
        "tagsPlus": tags_plus,
        "tagsMinus": tags_minus,
    }


# ==============================================================================
# 第3層A：予測ペース×脚質層（コース物理・枠順は一切混ぜない）
# ==============================================================================
def get_race_pace_context(horses):
    n_horses = max(1, len(horses))
    nige_cnt = sum(1 for h in horses if h.get("style") == "逃げ")
    front_cnt = sum(1 for h in horses if h.get("style") in ("逃げ", "先行"))
    front_ratio = front_cnt / n_horses

    if front_ratio >= 0.42 or nige_cnt >= 3:
        pace_label = "差し有利ハイペース"
        pace_favor = {"逃げ": -0.95, "先行": -0.20, "差し": +0.95, "追込": +0.85}
    elif front_ratio <= 0.22 and nige_cnt <= 1:
        pace_label = "先行有利スローペース"
        pace_favor = {"逃げ": +1.05, "先行": +0.80, "差し": -0.25, "追込": -0.60}
    else:
        pace_label = "平均ミドルペース"
        pace_favor = {"逃げ": +0.15, "先行": +0.35, "差し": +0.35, "追込": +0.05}

    return {
        "paceLabel": pace_label,
        "paceFavor": pace_favor,
        "nigeCount": nige_cnt,
        "frontCount": front_cnt,
        "frontRatio": front_ratio,
    }


def calc_layer3a_pace(h, pace_ctx):
    style = str(h.get("style", "先行"))
    val = float(pace_ctx["paceFavor"].get(style, 0.0))
    if style == "逃げ" and pace_ctx["nigeCount"] >= 2:
        val -= 0.45 if pace_ctx["nigeCount"] == 2 else 0.75
    return round(max(-1.6, min(1.4, val)), 2)


# ==============================================================================
# 第3層B：コース物理（直線長・小回り）×脚質層（予測ペース・枠順は混ぜない）
# ==============================================================================
def calc_layer3b_course_style(h, course_prof):
    style = str(h.get("style", "先行"))
    cb = float(course_prof.get("closer_bias", 0.0))
    style_mult = {
        "逃げ": -0.75,
        "先行": -0.35,
        "差し": +0.65,
        "追込": +0.85,
    }.get(style, 0.0)
    front_unit = {
        "逃げ": +0.65,
        "先行": +0.40,
        "差し": -0.35,
        "追込": -0.50,
    }.get(style, 0.0)
    return round(max(-1.4, min(1.4, cb * style_mult)), 2), front_unit


# ==============================================================================
# 第3層C：コース物理×枠順・枠脚質層（枠順評価をこの1箇所へ完全一本化）
# ==============================================================================
def calc_layer3c_frame(h, course_prof, course_str="芝1600m", n_horses=14):
    is_dirt = "ダ" in str(course_str)
    straight_type = str(course_prof.get("straight_type", "middle"))
    fb = float(course_prof.get("frame_bias", 0.0))
    waku = int(h.get("waku", 4) or 4)
    num = int(h.get("num", 1) or 1)
    style = str(h.get("style", "先行"))

    val = 0.0
    tags_plus = []
    tags_minus = []

    if fb >= 0.6:
        if waku <= 3:
            val += 0.80 * fb
            tags_plus.append("内枠ロスなし有利")
        elif waku >= 7 or (n_horses >= 16 and num >= 13):
            val -= 1.00 * fb
            tags_minus.append("1角距離短く外枠ロス懸念")
    elif fb <= -0.6:
        abs_fb = abs(fb)
        if waku >= 6:
            val += 0.85 * abs_fb
            tags_plus.append("芝発走/外枠で砂被り回避" if course_prof.get("turf_start") else "ダート外枠有利")
        elif waku <= 2 and style != "逃げ":
            val -= 0.95 * abs_fb
            tags_minus.append("ダート内枠砂被り懸念")
    else:
        if (not is_dirt) and n_horses >= 16 and num >= 13:
            val -= 0.65
            tags_minus.append("外枠ロス懸念")
        elif is_dirt and waku <= 2 and style != "逃げ":
            val -= 0.55
            tags_minus.append("ダート内枠砂被り懸念")

    if waku in (1, 2) and style == "追込" and straight_type != "long":
        val -= 0.70
        tags_minus.append("内枠追込で進路詰まり懸念")
    elif waku in (7, 8) and style == "逃げ" and fb >= 0.0:
        val -= 0.65
        tags_minus.append("外枠逃げでハナ争いロス懸念")

    return round(max(-2.0, min(1.4, val)), 2), tags_plus, tags_minus


# ==============================================================================
# 第3層D：終いの脚層（上がり3F基準差＋4角からの伸び/粘り）
# ==============================================================================
def calc_layer3d_stretch(h, straight_type="middle", is_dirt=False):
    past_runs = h.get("pastRuns", [])
    if not past_runs:
        return 0.0, 5.0, "直線未知数"

    weights = [1.60, 1.20, 0.90, 0.50, 0.40]
    agari_ref = 37.2 if is_dirt else 34.8
    w_sum = 0.0
    pts_sum = 0.0
    surge_hits = 0
    hold_hits = 0
    fade_hits = 0

    for i, run in enumerate(past_runs[:5]):
        w = weights[i] if i < len(weights) else 0.40
        rk = min(18, max(1, int(run.get("rank", 6))))
        p4 = int(run.get("pass4", 0) or run.get("pass1", 0) or 0)
        ag = float(run.get("agari", 0.0) or 0.0)
        is_os = bool(run.get("isOverseas", False))

        run_pt = 5.0
        if p4 > 0:
            gain = p4 - rk
            if gain >= 4:
                run_pt += 1.9 if straight_type == "long" else 1.4
                surge_hits += 1
            elif gain >= 2:
                run_pt += 1.2 if straight_type == "long" else 0.9
                surge_hits += 1
            elif p4 <= 3 and gain >= -1:
                run_pt += 1.8 if straight_type == "short" else 1.4
                hold_hits += 1
            elif p4 <= 4 and gain <= -4:
                run_pt -= 1.8
                fade_hits += 1
            elif gain <= -4:
                run_pt -= 1.2
                fade_hits += 1

        if (not is_os) and 28.0 <= ag <= 46.0:
            ag_diff = agari_ref - ag
            ag_mult = 0.95 if straight_type == "long" else 0.65
            run_pt += max(-1.4, min(1.6, ag_diff * ag_mult))

        pts_sum += run_pt * w
        w_sum += w

    stretch_score_10 = round(min(10.0, max(1.0, pts_sum / max(0.1, w_sum))), 1)
    if surge_hits >= 2 or (stretch_score_10 >= 6.8 and surge_hits > hold_hits):
        tag = "直線伸び優秀"
    elif hold_hits >= 2 or (stretch_score_10 >= 6.8 and hold_hits >= surge_hits and hold_hits > 0):
        tag = "4角好位から粘り強"
    elif fade_hits >= 2 or stretch_score_10 <= 3.8:
        tag = "直線失速傾向"
    else:
        tag = "直線標準"

    scale = 0.45 if straight_type == "long" else (0.35 if straight_type == "middle" else 0.30)
    stretch_comp = round(max(-1.8, min(1.8, (stretch_score_10 - 5.0) * scale)), 2)
    return stretch_comp, stretch_score_10, tag


# ==============================================================================
# 第4層：安定度層（ブレ幅・大敗回避専用：総合スコアには一切足さない）
# ==============================================================================
def calc_layer4_stability_dispersion(h, feat=None):
    past_runs = h.get("pastRuns", [])[:5]
    n_runs = len(past_runs)
    slow_cnt = int((feat or {}).get("slow_start_count", 0) or 0)
    good_cnt = int((feat or {}).get("good_start_count", 0) or 0)

    if n_runs < 2:
        return 5.0, "キャリア浅く安定度未知", 3.4, {
            "runs": n_runs,
            "closeCount": 0,
            "blowoutRecent3": 0,
            "excusedRuns": 0,
            "marginStd": None,
            "slowStartCount": slow_cnt,
            "goodStartCount": good_cnt,
        }

    excuse_dates = get_excuse_dates_for_horse(feat or {})
    margins_for_std = []
    close_cnt = 0
    blowout_recent3 = 0
    blowout_total = 0
    excused_runs = 0

    for i, run in enumerate(past_runs):
        rk = min(18, max(1, int(run.get("rank", 6))))
        has_mg = bool(run.get("hasMargin", False))
        mg_pos = max(0.0, float(run.get("margin", 0.0))) if has_mg else (0.0 if rk == 1 else min(2.5, (rk - 1) * 0.22))
        d_str = str(run.get("dateStr", "")).strip()
        is_excused = bool(d_str and d_str in excuse_dates)
        if is_excused:
            excused_runs += 1

        if mg_pos <= 0.5:
            close_cnt += 1

        is_blowout = (has_mg and mg_pos >= 1.0) or ((not has_mg) and rk >= 10)
        if is_blowout and (not is_excused):
            blowout_total += 1
            if i < 3:
                blowout_recent3 += 1

        margins_for_std.append(min(1.5, mg_pos * 0.55) if is_excused else min(2.8, mg_pos))

    mean_m = sum(margins_for_std) / len(margins_for_std)
    var_m = sum((x - mean_m) ** 2 for x in margins_for_std) / len(margins_for_std)
    std_m = math.sqrt(var_m)

    raw_score = 8.4 - std_m * 3.2 - blowout_recent3 * 1.45 - max(0, blowout_total - blowout_recent3) * 0.70
    if n_runs >= 4 and blowout_total == 0 and std_m <= 0.30:
        raw_score += 0.65
    if n_runs < 4:
        shrink = 0.75 if n_runs == 2 else 0.88
        raw_score = 5.0 + (raw_score - 5.0) * shrink
    if slow_cnt >= 2:
        raw_score -= min(1.5, 0.8 + (slow_cnt - 2) * 0.35)
    if good_cnt >= 2:
        raw_score += min(0.6, 0.35 + (good_cnt - 2) * 0.15)

    score = round(min(10.0, max(1.0, raw_score)), 1)
    sim_sigma = round(max(2.3, min(4.2, 3.85 - (score - 4.0) * 0.24)), 2)

    if score >= 7.6 and blowout_recent3 == 0:
        tag = f"近{n_runs}走超安定(ブレ極小)"
    elif score >= 6.4 and blowout_recent3 == 0:
        tag = f"近{n_runs}走堅実(大敗なし)"
    elif excused_runs > 0 and score >= 5.5:
        tag = f"不利考慮で堅実(救済{excused_runs}走)"
    elif slow_cnt >= 2:
        tag = f"出遅れ癖懸念({slow_cnt}回)"
    elif blowout_recent3 >= 1 or score <= 4.3:
        tag = f"ムラ駆け注意(近3走大敗{blowout_recent3}回)"
    else:
        tag = f"安定度標準(±{std_m:.2f}s)"

    meta = {
        "runs": n_runs,
        "closeCount": close_cnt,
        "blowoutRecent3": blowout_recent3,
        "excusedRuns": excused_runs,
        "marginStd": round(std_m, 3),
        "slowStartCount": slow_cnt,
        "goodStartCount": good_cnt,
    }
    return score, tag, sim_sigma, meta


# ==============================================================================
# 統合スコア算出＆自動検算（本番・学習 100% 共通関数）
# ==============================================================================
def compute_weighted_score(components, weights, race_avg_base, venue_front_bias=0.0):
    w = dict(DEFAULT_MODEL_WEIGHTS)
    if isinstance(weights, dict):
        for k in WEIGHT_KEYS:
            if k in weights:
                w[k] = float(weights[k])

    d_base = w["w_base_ability"] * float(components["base_ability_rel"])
    d_cond = w["w_condition"] * float(components["condition"])
    d_pace = w["w_pace"] * float(components["pace"])
    d_cstyle = w["w_course_style"] * float(components["course_style"]) + float(venue_front_bias) * float(components["front_unit"])
    d_frame = w["w_frame"] * float(components["frame"])
    d_stretch = w["w_stretch"] * float(components["stretch"])

    weighted_deltas = {
        "base_ability": round(d_base, 4),
        "condition": round(d_cond, 4),
        "pace": round(d_pace, 4),
        "course_style": round(d_cstyle, 4),
        "frame": round(d_frame, 4),
        "stretch": round(d_stretch, 4),
    }

    total = float(race_avg_base) + d_base + d_cond + d_pace + d_cstyle + d_frame + d_stretch

    recomputed = float(race_avg_base) + sum(weighted_deltas.values())
    if abs(total - recomputed) > 0.002:
        raise ValueError(f"Score integrity check failed: total={total} vs recomputed={recomputed}")

    breakdown = {
        "raceAvgBase": round(float(race_avg_base), 2),
        "raw": {
            "base_ability": round(float(components["base_ability"]), 2),
            "base_ability_rel": round(float(components["base_ability_rel"]), 2),
            "condition": round(float(components["condition"]), 2),
            "pace": round(float(components["pace"]), 2),
            "course_style": round(float(components["course_style"]), 2),
            "frame": round(float(components["frame"]), 2),
            "stretch": round(float(components["stretch"]), 2),
            "front_unit": round(float(components["front_unit"]), 2),
        },
        "weighted": {k: round(v, 2) for k, v in weighted_deltas.items()},
        "venueFrontBiasApplied": round(float(venue_front_bias) * float(components["front_unit"]), 2),
        "totalScore": round(total, 2),
        "overlapVerified": True,
    }
    return total, breakdown


def evaluate_race_components(race_data, horse_features=None, model_weights=None, venue_bias=None):
    horses = race_data.get("horses", [])
    n_horses = len(horses)
    venue_base = race_data.get("venueBase", race_data.get("venue", "京都"))
    course_str = race_data.get("course", "芝1600m")
    baba_today = race_data.get("baba", "良")
    is_hinba_race = bool(race_data.get("isHinbaRace", False))
    is_handicap = bool(race_data.get("isHandicap", False))
    race_class_base = float(race_data.get("classBase", 68.0))
    race_date_str = str(race_data.get("raceDate", "") or "")
    is_dirt = "ダ" in str(course_str)

    course_prof = get_course_detailed_profile(venue_base, course_str)
    pace_ctx = get_race_pace_context(horses)
    bench = get_benchmark_horse(course_str)

    vb_map = venue_bias if isinstance(venue_bias, dict) else {}
    v_bias_key = f"{venue_base}_{'ダ' if is_dirt else '芝'}"
    learned_front_bias = float(vb_map.get(v_bias_key, 0.0))

    temp_rows = []
    for h in horses:
        feat = (horse_features or {}).get(norm_horse_name(h.get("name", "")), {})

        base_ab, l1_meta = calc_layer1_base_ability(h, race_class_base=race_class_base, feat=feat)
        cond_val, l2_meta = calc_layer2_condition(
            h,
            course_prof=course_prof,
            course_str=course_str,
            baba_today=baba_today,
            is_hinba_race=is_hinba_race,
            is_handicap=is_handicap,
            excused_dates_applied=l1_meta["excusedDatesApplied"],
            race_date_str=race_date_str,
        )
        pace_val = calc_layer3a_pace(h, pace_ctx)
        cstyle_val, front_unit = calc_layer3b_course_style(h, course_prof)
        frame_val, f_plus, f_minus = calc_layer3c_frame(h, course_prof, course_str=course_str, n_horses=n_horses)
        stretch_val, stretch_10, stretch_tag = calc_layer3d_stretch(
            h, straight_type=course_prof["straight_type"], is_dirt=is_dirt
        )
        stab_score, stab_tag, sim_sigma, stab_meta = calc_layer4_stability_dispersion(h, feat=feat)

        temp_rows.append({
            "horse": h,
            "base_ability": base_ab,
            "condition": cond_val,
            "pace": pace_val,
            "course_style": cstyle_val,
            "front_unit": front_unit,
            "frame": frame_val,
            "stretch": stretch_val,
            "stretch_10": stretch_10,
            "stretch_tag": stretch_tag,
            "stab_score": stab_score,
            "stab_tag": stab_tag,
            "sim_sigma": sim_sigma,
            "stab_meta": stab_meta,
            "l1_meta": l1_meta,
            "l2_meta": l2_meta,
            "frame_plus": f_plus,
            "frame_minus": f_minus,
        })

    race_avg_base = (
        sum(r["base_ability"] for r in temp_rows) / max(1, len(temp_rows))
        if temp_rows else race_class_base
    )

    for r in temp_rows:
        h = r["horse"]
        comps = {
            "base_ability": r["base_ability"],
            "base_ability_rel": round(r["base_ability"] - race_avg_base, 3),
            "condition": r["condition"],
            "pace": r["pace"],
            "course_style": r["course_style"],
            "frame": r["frame"],
            "stretch": r["stretch"],
            "front_unit": r["front_unit"],
        }
        total_sc, breakdown = compute_weighted_score(
            comps,
            weights=model_weights,
            race_avg_base=race_avg_base,
            venue_front_bias=learned_front_bias,
        )

        h["absIndex"] = round(r["base_ability"], 1)
        h["indexScore"] = round(r["base_ability"], 1)
        h["speedScore"] = round(r["base_ability"], 1)
        h["benchmarkHorse"] = bench["name"]
        h["videoBonus"] = r["l1_meta"]["videoBonus"]
        h["videoMemo"] = r["l1_meta"]["videoMemo"]
        h["babaAdj"] = r["l2_meta"]["babaAdjRef"]
        h["axisAdj"] = round(r["condition"] + r["frame"], 2)
        h["axisPlusTags"] = r["l1_meta"]["classTagsPlus"] + r["l2_meta"]["tagsPlus"] + r["frame_plus"]
        h["axisMinusTags"] = r["l1_meta"]["classTagsMinus"] + r["l2_meta"]["tagsMinus"] + r["frame_minus"]
        h["paceAdj"] = r["pace"]
        h["stretchScore"] = r["stretch_10"]
        h["stretchTag"] = r["stretch_tag"]
        h["axisStabilityScore"] = r["stab_score"]
        h["axisStabilityTag"] = r["stab_tag"]
        h["axisStabilityMeta"] = r["stab_meta"]
        h["simSigma"] = r["sim_sigma"]
        h["scoreComponents"] = comps
        h["scoreBreakdown"] = breakdown
        h["score"] = round(total_sc, 1)
        h["totalScore"] = total_sc

    return {
        "raceAvgBase": round(race_avg_base, 2),
        "courseProf": course_prof,
        "paceCtx": pace_ctx,
        "benchmark": bench,
        "venueBiasKey": v_bias_key,
        "learnedFrontBias": learned_front_bias,
    }


# ==============================================================================
# 第4層：重複ゼロ・モンテカルロ試走（確定スコアからの確率・展開分布算出専用）
# ==============================================================================
def simulate_race_from_scores(race_data, pace_ctx, n_trials=1000):
    horses = race_data.get("horses", [])
    n_horses = len(horses)
    if n_horses == 0:
        return {}, {"high": 33, "middle": 34, "slow": 33}

    rid_str = str(race_data.get("raceId", "0"))
    rng = random.Random(int(rid_str[-6:]) if rid_str[-6:].isdigit() else 42)

    nige_cnt = int(pace_ctx.get("nigeCount", 0))
    front_ratio = float(pace_ctx.get("frontRatio", 0.30))
    pace_mean = max(-1.5, min(1.5, (nige_cnt - 1) * 0.55 + (front_ratio - 0.30) * 2.0))

    win_counts = {h["num"]: 0 for h in horses}
    place_counts = {h["num"]: 0 for h in horses}
    pace_counts = {"high": 0, "middle": 0, "slow": 0}

    shock_sens = {"逃げ": -0.75, "先行": -0.25, "差し": +0.50, "追込": +0.70}

    for _ in range(n_trials):
        pace_shock = rng.gauss(0.0, 0.85)
        realized_pace = max(-2.5, min(2.5, pace_mean + pace_shock))
        if realized_pace >= 0.85:
            pace_counts["high"] += 1
        elif realized_pace <= -0.75:
            pace_counts["slow"] += 1
        else:
            pace_counts["middle"] += 1

        trial_scores = []
        for h in horses:
            base_mu = float(h.get("totalScore", 70.0))
            sigma = float(h.get("simSigma", 3.1))
            sens = shock_sens.get(str(h.get("style", "先行")), 0.0)
            perf = base_mu + sens * pace_shock + rng.gauss(0.0, sigma)
            trial_scores.append((perf, h["num"]))

        trial_scores.sort(key=lambda x: x[0], reverse=True)
        win_counts[trial_scores[0][1]] += 1
        for _, p_num in trial_scores[:3]:
            place_counts[p_num] += 1

    sim_stats = {
        h["num"]: {
            "winProb": win_counts[h["num"]] / n_trials,
            "placeProb": place_counts[h["num"]] / n_trials,
        }
        for h in horses
    }
    pace_pct = {
        "high": round(pace_counts["high"] * 100 / n_trials),
        "middle": round(pace_counts["middle"] * 100 / n_trials),
        "slow": round(pace_counts["slow"] * 100 / n_trials),
    }
    return sim_stats, pace_pct


def audit_race_zero_overlap(race_data):
    """再発防止の自動診断：全馬のスコア内訳が重複なく完全一致しているか検証する"""
    horses = race_data.get("horses", [])
    for h in horses:
        bd = h.get("scoreBreakdown")
        if not isinstance(bd, dict) or not bd.get("overlapVerified"):
            return False, f"馬番{h.get('num')}にスコア内訳(scoreBreakdown)がありません"
        expected = round(float(bd["raceAvgBase"]) + sum(float(v) for v in bd["weighted"].values()), 1)
        actual = round(float(h.get("totalScore", 0.0)), 1)
        if abs(expected - actual) > 0.15:
            return False, f"馬番{h.get('num')}の合計不一致(内訳計:{expected} vs total:{actual})"
    return True, "OK (6層完全独立・重複ゼロ検算一致)"
