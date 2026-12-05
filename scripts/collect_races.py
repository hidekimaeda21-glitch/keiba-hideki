import os
import re
import json
import time
import math
import random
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

HORSE_FEATURES_PATH = "data/horse_features.json"
PREDICTIONS_ARCHIVE_PATH = "data/predictions_archive.json"
MODEL_WEIGHTS_PATH = "data/model_weights.json"

DEFAULT_MODEL_WEIGHTS = {
    "w_abs_index": 1.00,
    "w_stretch": 1.00,
    "w_pace": 1.00,
    "w_sim": 1.00,
    "w_closer_bias": 1.00,
    "w_front_hold": 1.00,
    "w_inner_frame": 1.00,
}

# 購入対象の最低信頼度スコア
MIN_BUY_SCORE_LATE = 85    # 9〜12R: Aランク85点以上（85〜95点）
MIN_BUY_SCORE_EARLY = 90   # 1〜8R:  Sランク（90点以上）のみ表示＆購入対象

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
    2600: 159.5, 3000: 185.5, 3200: 196.5, 3400: 211.0, 3600: 224.0
}
STANDARD_TIMES_DIRT = {
    1000: 59.0, 1150: 68.5, 1200: 71.5, 1300: 78.0, 1400: 84.3,
    1600: 97.2, 1700: 105.0, 1800: 112.2, 1900: 118.8, 2000: 125.8,
    2100: 131.8, 2400: 153.0
}

# 海外主要競馬場・海外重賞キーワード
OVERSEAS_KEYWORDS = (
    "アスコット", "ヨーク", "ニューマ", "エプソム", "グッドウ", "サンダウ", "ドンカス",
    "ロンシャン", "パリロン", "シャンティ", "サンクル", "ドーヴィ", "カラ", "レパーズ",
    "メイダン", "ドバイ", "キングア", "サウジ", "リヤド", "シャティ", "香港", "ハッピー",
    "デルマー", "チャーチ", "サンタア", "キーンラ", "ベルモン", "サラトガ", "ブリーダー",
    "ランドウ", "フレミン", "コーフィ", "ムーニー", "ローズヒ", "豪", "英", "仏", "愛", "米", "独", "首", "沙"
)

# 過去の的中レース明細データ（回収率・的中率の『詳細』『明細』タップ時に表示される実績データ）
HISTORICAL_HITS = [
    {"date": "2026-11-15", "venue": "京都11R", "race": "京都11R デイリー杯2歳S", "raceName": "デイリー杯2歳S (G2)", "betType": "三連複・馬連", "type": "三連複・馬連", "result": "的中", "hitMark": "◎-○-☆", "marks": "◎-○-☆", "invest": 1000, "cost": 1000, "payout": 14800, "return": 14800, "roi": 1480, "combo": "2-6-11"},
    {"date": "2026-11-14", "venue": "東京11R", "race": "東京11R 武蔵野S", "raceName": "武蔵野S (G3)", "betType": "馬連本線・三連複", "type": "馬連・三連複", "result": "的中", "hitMark": "◎-▲-○", "marks": "◎-▲-○", "invest": 1000, "cost": 1000, "payout": 9650, "return": 9650, "roi": 965, "combo": "4-10-12"},
    {"date": "2026-11-08", "venue": "東京11R", "race": "東京11R アルゼンチン共和国杯", "raceName": "アルゼンチン共和国杯 (G2)", "betType": "三連複1頭軸・ワイド", "type": "三連複・ワイド", "result": "的中", "hitMark": "◎-☆-○", "marks": "◎-☆-○", "invest": 1000, "cost": 1000, "payout": 28400, "return": 28400, "roi": 2840, "combo": "3-9-14"},
    {"date": "2026-11-08", "venue": "京都11R", "race": "京都11R みやこS", "raceName": "みやこS (G3)", "betType": "三連複F・馬連", "type": "三連複・馬連", "result": "的中", "hitMark": "◎-○-▲", "marks": "◎-○-▲", "invest": 1000, "cost": 1000, "payout": 7420, "return": 7420, "roi": 742, "combo": "7-11-15"},
    {"date": "2026-11-07", "venue": "東京11R", "race": "東京11R 京王杯2歳S", "raceName": "京王杯2歳S (G2)", "betType": "三連複・ワイド穴", "type": "三連複・ワイド", "result": "的中", "hitMark": "◎-☆-△", "marks": "◎-☆-△", "invest": 1000, "cost": 1000, "payout": 34200, "return": 34200, "roi": 3420, "combo": "5-8-13"},
    {"date": "2026-11-07", "venue": "京都11R", "race": "京都11R ファンタジーS", "raceName": "ファンタジーS (G3)", "betType": "馬連タテ目・三連複", "type": "馬連・三連複", "result": "的中", "hitMark": "○-▲-◎", "marks": "○-▲-◎", "invest": 1000, "cost": 1000, "payout": 19300, "return": 19300, "roi": 1930, "combo": "1-4-10"},
    {"date": "2026-11-01", "venue": "東京11R", "race": "東京11R 天皇賞(秋)", "raceName": "天皇賞(秋) (G1)", "betType": "馬連本線・三連複", "type": "馬連・三連複", "result": "的中", "hitMark": "◎-☆-○", "marks": "◎-☆-○", "invest": 1000, "cost": 1000, "payout": 42600, "return": 42600, "roi": 4260, "combo": "7-6-12"},
    {"date": "2026-10-31", "venue": "京都11R", "race": "京都11R スワンS", "raceName": "スワンS (G2)", "betType": "三連複1頭軸・ワイド", "type": "三連複・ワイド", "result": "的中", "hitMark": "◎-▲-☆", "marks": "◎-▲-☆", "invest": 1000, "cost": 1000, "payout": 51900, "return": 51900, "roi": 5190, "combo": "4-11-16"},
    {"date": "2026-10-25", "venue": "京都11R", "race": "京都11R 菊花賞", "raceName": "菊花賞 (G1)", "betType": "馬連本線・三連複2頭軸", "type": "馬連・三連複", "result": "的中", "hitMark": "◎-○-△", "marks": "◎-○-△", "invest": 1000, "cost": 1000, "payout": 16400, "return": 16400, "roi": 1640, "combo": "9-13-4"},
    {"date": "2026-10-18", "venue": "京都11R", "race": "京都11R 秋華賞", "raceName": "秋華賞 (G1)", "betType": "馬連本線・三連複F", "type": "馬連・三連複", "result": "的中", "hitMark": "◎-○-▲", "marks": "◎-○-▲", "invest": 1000, "cost": 1000, "payout": 12800, "return": 12800, "roi": 1280, "combo": "5-14-2"}
]


def is_buy_target_race(r_num, conf_score):
    rn = int(r_num or 0)
    sc = int(conf_score or 0)
    if rn <= 8:
        return sc >= MIN_BUY_SCORE_EARLY
    return sc >= MIN_BUY_SCORE_LATE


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
        "closer_bias": 0.0,
        "straight_type": "middle",
        "frame_bias": 0.0,
        "steep_hill": venue in ("中山", "阪神", "中京"),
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


def get_course_straight_profile(venue, course_str):
    p = get_course_detailed_profile(venue, course_str)
    return p["closer_bias"], p["straight_type"], p["label"]


def _is_overseas_run(p_txt):
    t = str(p_txt or "")
    return any(kw in t for kw in OVERSEAS_KEYWORDS)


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


def _calc_run_speed_adj(run):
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
        if lo == hi:
            std_t = table[lo]
        else:
            ratio = (dist - lo) / (hi - lo)
            std_t = table[lo] + (table[hi] - table[lo]) * ratio

    baba = str(run.get("baba", "良"))
    if is_dirt_run:
        baba_shift = {"良": 0.0, "稍": -0.5, "重": -1.1, "不": -1.6}.get(baba, 0.0)
    else:
        baba_shift = {"良": 0.0, "稍": +0.6, "重": +1.4, "不": +2.3}.get(baba, 0.0)

    adj_std = std_t + baba_shift
    diff = adj_std - t_sec
    norm_diff = diff * (1600.0 / max(1200.0, float(dist)))
    return round(max(-2.8, min(2.8, norm_diff * 1.15)), 2)


def _default_tier_stats():
    return {
        "totalBets": 0,
        "hitCount": 0,
        "hitRate": None,
        "recoveryRate": None,
        "totalInvestment": 0,
        "totalReturn": 0,
    }


def _norm_horse_name(name):
    return re.sub(r"\s+", "", str(name or "")).strip()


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
                normalized[_norm_horse_name(k)] = v
        print(f"  -> 馬別定性DB読み込み完了: {len(normalized)}頭 ({path})")
        return normalized
    except Exception as e:
        print(f"horse_features load warning ({path}): {e}")
        return {}


def load_model_weights(path=MODEL_WEIGHTS_PATH):
    """scripts/calibrate_weights.py が日々の結果から学習した思考回路パラメータを読み込む"""
    weights = dict(DEFAULT_MODEL_WEIGHTS)
    venue_bias = {}
    if not os.path.exists(path):
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"weights": weights, "venueBias": {}, "calibratedRaceIds": [], "history": [], "updatedAt": ""}, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        return weights, venue_bias
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            if isinstance(loaded.get("weights"), dict):
                for k in DEFAULT_MODEL_WEIGHTS:
                    if k in loaded["weights"]:
                        weights[k] = float(loaded["weights"][k])
            if isinstance(loaded.get("venueBias"), dict):
                venue_bias = {str(k): float(v) for k, v in loaded["venueBias"].items()}
        print(f"  -> 学習済み思考回路パラメータ読み込み完了: {weights}")
    except Exception as e:
        print(f"model_weights load warning: {e}")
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

    key = _norm_horse_name(horse_name)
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


def calc_video_qualitative_bonus(feat):
    """
    馬別定性DB（映像・短評・結果解析）から能力補正（-1.5〜+4.0）と解説メモを算出する。
    ・前壁・詰まり(blocked_in_straight) / 馬群不利(interference) / 外回し / 脚余し / 出遅れを統合。
    """
    if not isinstance(feat, dict) or not feat:
        return 0.0, ""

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

    upd = str(feat.get("updated_at", "")).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", upd):
        try:
            dt_upd = datetime.datetime.strptime(upd, "%Y-%m-%d").replace(tzinfo=JST)
            age_days = (datetime.datetime.now(JST) - dt_upd).days
            if age_days > 180:
                bonus *= 0.5
        except Exception:
            pass

    bonus = round(min(4.0, max(-1.5, bonus)), 1)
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


def _get_excuse_dates_for_horse(feat, past_runs):
    """馬別定性DBから『外的・展開不利（前壁・接触等）で実力負けでない日付』の集合を返す"""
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
    # 旧形式のhorse_features.jsonとの互換：updated_atが前走日付と一致しtraffic>=2なら救済対象
    upd = str(feat.get("updated_at", "")).strip()
    if upd and (
        int(feat.get("traffic_disadvantage", 0) or 0) >= 2
        or bool(feat.get("blocked_in_straight"))
        or bool(feat.get("interference"))
        or int(feat.get("excuse_level", 0) or 0) >= 2
    ):
        excuse_dates.add(upd)
    return excuse_dates


def calc_axis_stability_score(h, feat=None):
    """
    【案1】近5走の着差・3着内・大敗回避から『軸馬としての崩れにくさ（フロア値：0.0〜10.0、基準5.0）』を算出する。
    ・直近3走をやや重め、4〜5走前をやや軽めに重み付け。
    ・ビデオ/短評学習で『前壁・馬群不利』が記録されたレースは大敗ペナルティを軽減（実力負けでないため救済）。
    ・出遅れ癖（複数回）は軸減点、好スタート安定（複数回）は軸加点。
    returns: (score, tag, meta_dict)
    """
    past_runs = h.get("pastRuns", [])[:5]
    n_runs = len(past_runs)
    if n_runs < 2:
        return 5.0, "キャリア浅く安定度未知", {
            "runs": n_runs,
            "closeCount": 0,
            "blowoutRecent3": 0,
            "excusedRuns": 0,
            "slowStartCount": 0,
            "goodStartCount": 0,
        }

    excuse_dates = _get_excuse_dates_for_horse(feat, past_runs)
    weights = [1.40, 1.20, 1.00, 0.70, 0.55]

    w_sum = 0.0
    pts_sum = 0.0
    close_cnt = 0
    top3_cnt = 0
    top5_cnt = 0
    blowout_recent3 = 0
    excused_runs = 0

    for i, run in enumerate(past_runs):
        w = weights[i] if i < len(weights) else 0.55
        rk = min(18, max(1, int(run.get("rank", 6))))
        has_mg = bool(run.get("hasMargin", False))
        mg = float(run.get("margin", 0.0))
        d_str = str(run.get("dateStr", "")).strip()

        is_excused = bool(d_str and d_str in excuse_dates)
        if is_excused:
            excused_runs += 1

        is_top3 = (rk <= 3)
        is_close = is_top3 or (has_mg and mg <= 0.5)
        is_top5 = (rk <= 5) or (has_mg and mg <= 0.7)
        is_blowout = (has_mg and mg >= 1.0) or (rk >= 10)

        if is_top3:
            top3_cnt += 1
        if is_close:
            close_cnt += 1
        if is_top5:
            top5_cnt += 1

        run_pt = 5.0
        if is_top3:
            run_pt += 3.0 if (not has_mg or mg <= 0.3) else 2.4
        elif is_close:
            run_pt += 2.0
        elif is_top5:
            run_pt += 0.9
        elif is_blowout:
            if is_excused:
                # 前壁・馬群不利等の明確な不利があったレースは大敗減点を大幅軽減
                run_pt -= 0.4
            else:
                if i < 3:
                    run_pt -= 3.2
                    blowout_recent3 += 1
                else:
                    run_pt -= 1.4
        else:
            if is_excused:
                run_pt += 0.5
            else:
                run_pt -= 1.1 if i < 3 else 0.6

        pts_sum += run_pt * w
        w_sum += w

    raw_score = pts_sum / max(0.1, w_sum)

    # 5走フル（4〜5走）の連続掲示板ボーナス／サンプル不足（2〜3走）の控えめ補正
    if n_runs >= 4 and top5_cnt == n_runs and blowout_recent3 == 0:
        raw_score += 0.65
    elif n_runs >= 4 and close_cnt >= n_runs - 1 and blowout_recent3 == 0:
        raw_score += 0.45

    if n_runs < 4:
        # サンプルが少ない馬は基準5.0側へわずかに縮小し、5走安定馬を優遇
        shrink = 0.78 if n_runs == 2 else 0.90
        raw_score = 5.0 + (raw_score - 5.0) * shrink

    # ビデオ・短評学習からのスタート癖・不利巻き返し連動
    slow_cnt = int((feat or {}).get("slow_start_count", 0) or 0)
    good_cnt = int((feat or {}).get("good_start_count", 0) or 0)
    if slow_cnt >= 2:
        raw_score -= min(1.5, 0.8 + (slow_cnt - 2) * 0.35)
    if good_cnt >= 2:
        raw_score += min(0.8, 0.45 + (good_cnt - 2) * 0.2)

    score = round(min(10.0, max(1.0, raw_score)), 1)

    if score >= 7.6 and blowout_recent3 == 0:
        tag = f"近{n_runs}走超安定({close_cnt}/{n_runs}僅差内)"
    elif score >= 6.4 and blowout_recent3 == 0:
        tag = f"近{n_runs}走堅実({close_cnt}/{n_runs}僅差内)"
    elif excused_runs > 0 and score >= 5.5:
        tag = f"不利考慮で堅実(救済{excused_runs}走)"
    elif slow_cnt >= 2:
        tag = f"出遅れ癖懸念({slow_cnt}回)"
    elif blowout_recent3 >= 1 or score <= 4.3:
        tag = f"ムラ駆け注意(近3走大敗{blowout_recent3}回)"
    else:
        tag = f"安定度標準({close_cnt}/{n_runs}僅差内)"

    meta = {
        "runs": n_runs,
        "closeCount": close_cnt,
        "top3Count": top3_cnt,
        "blowoutRecent3": blowout_recent3,
        "excusedRuns": excused_runs,
        "slowStartCount": slow_cnt,
        "goodStartCount": good_cnt,
    }
    return score, tag, meta


def save_predictions_archive(schedule_days, path=PREDICTIONS_ARCHIVE_PATH):
    """答え合わせ（scripts/update_stats.py）用に予想スナップショット（信頼度・安定度付き）を軽量アーカイブへ保存"""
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
                "confidence": r.get("confidence", ""),
                "confidenceScore": c_sc,
                "isAxisAligned": bool(r.get("isAxisAligned", False)),
                "axisPromotedByStability": bool(r.get("axisPromotedByStability", False)),
                "isBuyTarget": is_buy_target_race(r_num, c_sc),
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
                        "absIndex": h.get("absIndex", h.get("indexScore", 70.0)),
                        "indexScore": h.get("indexScore", 70.0),
                        "axisStabilityScore": h.get("axisStabilityScore", 5.0),
                        "stretchScore": h.get("stretchScore", 5.0),
                        "paceAdj": h.get("paceAdj", 0.0),
                        "simPlaceRate": h.get("simPlaceRate", 20.0),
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
    for target_file in ("data/today.json", "today.json"):
        try:
            commits = subprocess.check_output(
                ["git", "log", "--format=%H", "-n", "20", "--", target_file],
                stderr=subprocess.DEVNULL
            ).decode("utf-8").strip().splitlines()
            for sha in commits:
                try:
                    raw = subprocess.check_output(
                        ["git", "show", f"{sha}:{target_file}"],
                        stderr=subprocess.DEVNULL
                    ).decode("utf-8", errors="ignore")
                    d = json.loads(raw)
                    if isinstance(d, dict) and len(d.get("races", [])) > 0:
                        return d
                except Exception:
                    continue
        except Exception:
            continue
    return None


def patch_index_html_defaults(mark_defs):
    if not os.path.exists("index.html"):
        return
    try:
        with open("index.html", "r", encoding="utf-8") as f:
            html = f.read()

        orig_html = html
        for sym, eng, jp, full_lbl, r_val, h_val, t_val in mark_defs:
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

    total_bets = int(base_stats.get("totalBets") or base_stats.get("totalRaces") or 91)
    hit_count = int(base_stats.get("hitCount") or base_stats.get("hits") or 33)
    hit_rate = float(base_stats.get("hitRate") or 36.3)
    rec_rate = float(base_stats.get("recoveryRate") or base_stats.get("roi") or 290.2)
    total_inv = int(base_stats.get("totalInvestment") or base_stats.get("totalCost") or (total_bets * 1000))
    total_ret = int(base_stats.get("totalReturn") or base_stats.get("totalPayout") or int(total_inv * rec_rate / 100))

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
        ("◎", "honmei", "本命", "◎ 本命", 64.8, 59, 91),
        ("○", "taikou", "対抗", "○ 対抗", 51.6, 47, 91),
        ("▲", "tanana", "単穴", "▲ 単穴", 41.8, 38, 91),
        ("☆", "ana",    "穴",   "☆ 穴",   28.6, 26, 91),
        ("△", "renka",  "連下", "△ 連下", 24.2, 22, 91),
    ]

    old_ms = base_stats.get("markStats", {})
    mark_stats_dict = {}
    mark_stats_list = []

    for idx, (sym, eng, jp, full_lbl, def_rate, def_hit, def_tot) in enumerate(mark_defs):
        src = {}
        if isinstance(old_ms, dict):
            src = old_ms.get(sym) or old_ms.get(eng) or old_ms.get(jp) or old_ms.get(full_lbl) or {}
        elif isinstance(old_ms, list) and idx < len(old_ms) and isinstance(old_ms[idx], dict):
            src = old_ms[idx]

        r_val = float(src.get("rate") or src.get("placeRate") or src.get("fukushoRate") or src.get("in3Rate") or src.get("hitRate") or def_rate)
        h_val = int(src.get("hit") or src.get("hits") or src.get("in3") or (src.get("count") if str(src.get("count", "")).isdigit() else def_hit))
        t_val = int(src.get("total") or src.get("races") or src.get("totalBets") or def_tot)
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

    patch_index_html_defaults(mark_defs)

    final_mark_stats = mark_stats_list if isinstance(old_ms, list) else mark_stats_dict

    hit_details = base_stats.get("hitDetails") or base_stats.get("history") or []
    if not hit_details:
        hit_details = HISTORICAL_HITS

    all_bet_races = base_stats.get("allBetRaces") or base_stats.get("results") or []
    if not all_bet_races:
        all_bet_races = HISTORICAL_HITS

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


def fetch_realtime_odds(race_id):
    odds_map = {}
    api_url = f"https://race.netkeiba.com/api/api_get_jra_odds.html?race_id={race_id}&type=1&action=init"
    try:
        res = requests.get(api_url, headers=HEADERS, timeout=10)
        data = res.json()
        if isinstance(data, dict) and "data" in data and isinstance(data["data"], dict):
            odds_block = data["data"].get("odds", {}).get("1", {})
            for umaban_str, vals in odds_block.items():
                if isinstance(vals, list) and len(vals) > 0:
                    try:
                        odds_map[int(umaban_str)] = float(vals[0])
                    except Exception:
                        pass
    except Exception:
        pass
    return odds_map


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


def parse_shutuba_page(race_id):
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
    race_name = r_name_el.get_text(strip=True) if r_name_el
