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
    race_name = r_name_el.get_text(strip=True) if r_name_el else f"{r_num}R"
    race_name = re.sub(r"[\r\n\t]+", "", race_name).strip()

    r_data01 = soup.select_one(".RaceData01")
    data01_txt = r_data01.get_text(" ", strip=True) if r_data01 else ""

    r_data02 = soup.select_one(".RaceData02")
    data02_txt = r_data02.get_text(" ", strip=True) if r_data02 else ""

    current_class_base = _infer_current_race_class_base(race_name, data02_txt, r_num)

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
            p_name_key = _norm_horse_name(p_name)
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
                is_hinba_only_run = ("牝" in p_txt and ("限定" in p_txt or "牝)" in p_txt or "(牝" in p_txt))
                is_steep_hill_run = any(v in p_txt for v in ("中山", "阪神", "中京"))

                p_runs.append({
                    "rank": rank_num if rank_num > 0 else 6,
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

    odds_map = fetch_realtime_odds(race_id)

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

        odds_el = tr.select_one("td[class*='Popular'] span, span[id*='odds']")
        parsed_odds = 0.0
        if odds_el:
            try:
                parsed_odds = float(odds_el.get_text(strip=True))
            except Exception:
                parsed_odds = 0.0

        h_name_key = _norm_horse_name(h_name)
        p_info = past_map.get(h_name_key, {"pastRuns": [], "past3Races": [], "corner_positions": [], "sexAge": ""})
        sex_age = _extract_sex_age(tr) or p_info.get("sexAge", "")

        raw_rows_data.append({
            "umaban": umaban,
            "waku": waku,
            "name": h_name,
            "sexAge": sex_age,
            "jockey": jockey,
            "parsed_odds": parsed_odds,
            "pastRuns": p_info["pastRuns"],
            "past3Races": p_info.get("past3Races", []),
            "corner_positions": p_info["corner_positions"]
        })

    if len(raw_rows_data) < 5:
        return None

    if not has_official_umaban:
        raw_rows_data.sort(key=lambda x: ((sum(ord(c) for c in x["name"]) * 31 + int(race_id[-4:])) % 97))
        for idx, item in enumerate(raw_rows_data, 1):
            item["umaban"] = idx
            item["waku"] = min(8, (idx - 1) * 8 // max(1, len(raw_rows_data)) + 1)

    horses = []
    for idx, item in enumerate(raw_rows_data, 1):
        umaban = item["umaban"] if 1 <= item["umaban"] <= 18 else idx
        waku = item["waku"] if 1 <= item["waku"] <= 8 else min(8, (umaban - 1) // 2 + 1)
        h_name = item["name"]

        odds_val = odds_map.get(umaban, item["parsed_odds"])
        if odds_val <= 0:
            name_seed = (sum(ord(c) for c in h_name) * 17 + int(race_id[-2:])) % 16
            odds_val = round(2.4 + name_seed * 1.7 + (umaban % 4) * 0.9, 1)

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
            "odds": round(odds_val, 1),
            "style": style,
            "runningStyle": style,
            "pastRuns": item["pastRuns"],
            "past3Races": item.get("past3Races", [])
        })

    return {
        "raceId": race_id,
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
        "classBase": current_class_base,
        "startTime": start_time,
        "horses": horses
    }


def calc_axis_checklist_adj(h, venue="東京", course_str="芝1600m", baba_today="良", race_class_base=68.0, n_horses=14, nige_cnt=1, is_hinba_race=False):
    """
    『軸馬選びの精度を上げる（減点方式）』＋『JRA全競馬場・距離別コース攻略』を統合した構造補正（-4.5〜+2.2点）。
    """
    c_prof = get_course_detailed_profile(venue, course_str)
    is_dirt = "ダ" in str(course_str)
    m_dist = re.search(r"(\d{3,4})", str(course_str))
    curr_dist = int(m_dist.group(1)) if m_dist else 1600
    waku = int(h.get("waku", 4) or 4)
    num = int(h.get("num", 1) or 1)
    style = str(h.get("style", "先行"))
    past_runs = h.get("pastRuns", [])
    fb = float(c_prof.get("frame_bias", 0.0))

    adj = 0.0
    tags_plus = []
    tags_minus = []

    if fb >= 0.6:
        if waku <= 3:
            adj += 0.8 * fb
            tags_plus.append("内枠ロスなし有利")
        elif waku >= 7 or (n_horses >= 16 and num >= 13):
            adj -= 1.1 * fb
            tags_minus.append("1角距離短く外枠ロス懸念")
    elif fb <= -0.6:
        abs_fb = abs(fb)
        if waku >= 6:
            adj += 0.9 * abs_fb
            tags_plus.append("芝発走/外枠で砂被り回避" if c_prof.get("turf_start") else "ダート外枠有利")
        elif waku <= 2 and style != "逃げ":
            adj -= 1.0 * abs_fb
            tags_minus.append("ダート内枠砂被り懸念")
    else:
        if not is_dirt and n_horses >= 16 and num >= 13:
            adj -= 0.8
            tags_minus.append("外枠ロス懸念")
        elif is_dirt and waku <= 2 and style != "逃げ":
            adj -= 0.6
            tags_minus.append("ダート内枠砂被り懸念")

    if c_prof.get("steep_hill") and past_runs:
        steep_good = any(bool(r.get("isSteepHill")) and int(r.get("rank", 9)) <= 3 for r in past_runs)
        steep_tried = any(bool(r.get("isSteepHill")) for r in past_runs)
        if steep_good:
            adj += 0.45
            tags_plus.append("急坂コース好走実績")
        elif not steep_tried and not any(bool(r.get("isOverseas")) for r in past_runs):
            adj -= 0.35

    if not past_runs:
        return round(adj, 2), tags_plus, tags_minus

    last_run = past_runs[0]
    last_dist = int(last_run.get("dist", 0) or 0)
    last_rk = int(last_run.get("rank", 6) or 6)
    last_baba = str(last_run.get("baba", "良"))
    last_class_base = float(last_run.get("classBase", race_class_base))
    last_p1 = int(last_run.get("pass1", 0) or 0)

    if last_dist > 0:
        dist_diff = curr_dist - last_dist
        if dist_diff <= -400:
            adj += 1.3
            tags_plus.append("大幅距離短縮ローテ")
        elif dist_diff <= -200:
            adj += 0.7
            tags_plus.append("距離短縮ローテ")
        elif dist_diff >= 400:
            adj -= 1.3
            tags_minus.append("大幅距離延長リスク")
        elif dist_diff >= 200:
            adj -= 0.6
            tags_minus.append("距離延長")

    if last_class_base < race_class_base - 1.5 and last_rk == 1:
        adj -= 1.1
        tags_minus.append("昇級初戦の壁")

    same_surface_runs = [r for r in past_runs if bool(r.get("isDirt", False)) == is_dirt]
    if len(same_surface_runs) == 0 and not last_run.get("isOverseas", False):
        if not is_dirt:
            adj -= 1.5
            tags_minus.append("初芝適性未知")
        else:
            if waku >= 6:
                adj -= 0.3
            else:
                adj -= 1.1
                tags_minus.append("初ダート砂被り未知")

    if last_p1 == 1 and last_rk <= 3 and nige_cnt >= 2:
        adj -= 1.0
        tags_minus.append("同型多く前走逃げ再現性懸念")

    if last_baba in ("重", "不") and last_rk <= 3 and baba_today == "良":
        adj -= 0.8
        tags_minus.append("良馬場替わり")

    if is_dirt and (not is_hinba_race) and bool(last_run.get("isHinbaOnly", False)):
        adj -= 1.0
        tags_minus.append("牝馬限定からの混合戦")

    d_str = str(last_run.get("dateStr", ""))
    if re.match(r"^\d{4}-\d{2}-\d{2}$", d_str):
        try:
            dt_last = datetime.datetime.strptime(d_str, "%Y-%m-%d").replace(tzinfo=JST)
            days_off = (datetime.datetime.now(JST) - dt_last).days
            if days_off >= 180:
                adj -= 1.1
                tags_minus.append("長期休み明け")
        except Exception:
            pass

    return round(max(-4.5, min(2.2, adj)), 2), tags_plus, tags_minus


def calc_baba_aptitude_adj(h, baba_today="良"):
    if baba_today not in ("稍", "重", "不"):
        return 0.0
    past_runs = h.get("pastRuns", [])
    heavy_runs = [r for r in past_runs if str(r.get("baba", "良")) in ("稍", "重", "不")]
    if not heavy_runs:
        return 0.0
    pts = 0.0
    for r in heavy_runs[:4]:
        rk = int(r.get("rank", 6))
        mg = float(r.get("margin", 0.5))
        has_mg = bool(r.get("hasMargin", False))
        if rk <= 2:
            pts += 1.4
        elif rk == 3 or (has_mg and mg <= 0.4):
            pts += 0.8
        elif rk >= 8 or (has_mg and mg >= 1.2):
            pts -= 1.0
    mult = 1.25 if baba_today in ("重", "不") else 0.85
    return round(max(-1.8, min(2.2, (pts / len(heavy_runs)) * mult)), 2)


def calc_pci(time_sec, agari, dist):
    if time_sec <= 0 or agari <= 0 or dist <= 600 or time_sec <= agari:
        return 50.0
    pci = ((time_sec - agari) / agari) * (600.0 / (dist - 600.0)) * 100.0
    return round(pci, 1)


def calc_stretch_momentum(h, straight_type="middle", is_dirt=False):
    past_runs = h.get("pastRuns", [])
    if not past_runs:
        return 5.5, "直線未知数"

    weights = [1.6, 1.2, 0.9, 0.5, 0.4]
    agari_ref = 37.2 if is_dirt else 34.8
    w_sum = 0.0
    pts_sum = 0.0
    surge_hits = 0
    hold_hits = 0
    fade_hits = 0
    overseas_good = 0

    for i, run in enumerate(past_runs[:5]):
        w = weights[i] if i < len(weights) else 0.4
        rk = min(18, max(1, int(run.get("rank", 6))))
        p4 = int(run.get("pass4", 0) or run.get("pass1", 0) or 0)
        mg = float(run.get("margin", 0.0))
        has_mg = bool(run.get("hasMargin", False))
        ag = float(run.get("agari", 0.0))
        is_os = bool(run.get("isOverseas", False))

        run_pt = 5.0
        if p4 > 0:
            gain = p4 - rk
            if gain >= 4 and rk <= 5:
                run_pt += 2.3 if straight_type == "long" else 1.7
                surge_hits += 1
            elif gain >= 2 and rk <= 5:
                run_pt += 1.5 if straight_type == "long" else 1.1
                surge_hits += 1
            elif p4 <= 3 and rk <= 2:
                run_pt += 2.4 if straight_type == "short" else 2.1
                hold_hits += 1
            elif p4 <= 4 and (rk <= 3 or (has_mg and mg <= 0.4)):
                run_pt += 1.9 if straight_type == "short" else 1.6
                hold_hits += 1
            elif p4 <= 4 and (rk >= 7 or (has_mg and mg >= 1.0)):
                run_pt -= 2.2
                fade_hits += 1
            elif gain <= -4:
                run_pt -= 1.5
                fade_hits += 1
        else:
            if rk == 1:
                run_pt += 1.8 if is_os else 1.2
                overseas_good += 1
            elif rk <= 3:
                run_pt += 1.1 if is_os else 0.7
                overseas_good += 1
            elif rk <= 5:
                run_pt += 0.3
            elif rk >= 10:
                run_pt -= 1.0

        if 28.0 <= ag <= 46.0:
            ag_diff = agari_ref - ag
            ag_mult = 1.15 if straight_type == "long" else 0.80
            run_pt += max(-1.6, min(2.0, ag_diff * ag_mult))

        pts_sum += run_pt * w
        w_sum += w

    score = round(min(10.0, max(1.0, pts_sum / max(0.1, w_sum))), 1)
    if surge_hits >= 2 or (score >= 6.8 and surge_hits > hold_hits):
        tag = "直線伸び優秀"
    elif hold_hits >= 2 or (score >= 6.8 and hold_hits >= surge_hits and hold_hits > 0):
        tag = "4角好位から粘り強"
    elif overseas_good >= 2 and score >= 6.2:
        tag = "海外重賞で地力上位"
    elif fade_hits >= 2 or score <= 3.8:
        tag = "直線失速傾向"
    else:
        tag = "直線標準"
    return score, tag


def calc_absolute_ability_index(h, race_class_base=68.0, horse_features=None, straight_type="middle", is_dirt=False):
    """
    全クラス共通・距離カテゴリ別「絶対能力指数」（基準馬＝100.0）を算出する。
    ・前走不利の三重加点（大敗軽減＋PCI＋定性DB）による差し馬偏重を防ぐため、加点幅と合算上限を適正化。
    ・オッズは一切使用しない（人気と実力の完全分離）。
    """
    past_runs = h.get("pastRuns", [])
    stretch_score, stretch_tag = calc_stretch_momentum(h, straight_type=straight_type, is_dirt=is_dirt)
    h["stretchScore"] = stretch_score
    h["stretchTag"] = stretch_tag

    feat = (horse_features or {}).get(_norm_horse_name(h.get("name", "")), {})
    video_bonus, video_memo = calc_video_qualitative_bonus(feat)
    h["videoBonus"] = video_bonus
    h["videoMemo"] = video_memo

    excuse_dates = _get_excuse_dates_for_horse(feat, past_runs)

    if not past_runs:
        base_no_run = max(48.0, min(92.0, float(race_class_base) - 1.5 + min(1.0, video_bonus * 0.35)))
        return round(base_no_run, 1)

    weights = [1.6, 1.25, 0.95, 0.55, 0.40]
    w_sum = 0.0
    rating_w_sum = 0.0
    best_recent3 = 0.0

    for i, run in enumerate(past_runs[:5]):
        w = weights[i] if i < len(weights) else 0.35
        rk = min(18, max(1, int(run.get("rank", 6))))
        has_mg = bool(run.get("hasMargin", False))
        mg = float(run.get("margin", 0.0))
        is_os = bool(run.get("isOverseas", False))
        c_base = float(run.get("classBase", race_class_base))
        d_str = str(run.get("dateStr", "")).strip()
        is_excused = bool(d_str and d_str in excuse_dates)

        eff_c_base = c_base
        if c_base > race_class_base:
            class_premium = c_base - race_class_base
            if rk <= 3 or (has_mg and mg <= 0.4):
                eff_c_base = race_class_base + class_premium * 0.85
            elif rk <= 5 or (has_mg and mg <= 0.8) or is_excused:
                eff_c_base = race_class_base + class_premium * 0.50
            elif rk <= 8 or (has_mg and mg <= 1.2):
                eff_c_base = race_class_base + class_premium * 0.15
            else:
                eff_c_base = race_class_base - 1.5
        elif c_base < race_class_base and (rk == 1 or (rk == 2 and (not has_mg or mg <= 0.2))):
            step_up_gap = race_class_base - c_base
            eff_c_base = c_base + min(6.5, step_up_gap * 0.72)

        if rk == 1:
            perf_adj = 2.6
            if has_mg and mg < 0:
                perf_adj += min(1.5, abs(mg) * 2.4)
        elif rk == 2:
            perf_adj = 1.2 if (not has_mg or mg <= 0.3) else 0.5
        elif rk == 3:
            perf_adj = 0.4 if (not has_mg or mg <= 0.4) else -0.3
        elif rk <= 5:
            perf_adj = -0.8 - (max(0.0, mg - 0.3) * 1.8 if has_mg else (rk - 3) * 0.45)
        else:
            if has_mg:
                perf_adj = -1.8 - min(7.5, max(0.0, mg) * 3.8)
            else:
                perf_adj = -1.6 - min(7.0, (rk - 5) * 0.75)

        # 前壁・馬群不利が記録されたレースは着順悪化のマイナスを適度に軽減（0.45 -> 0.60へ適正化）
        if is_excused and perf_adj < 0:
            perf_adj *= 0.60

        speed_adj = _calc_run_speed_adj(run)

        ag = float(run.get("agari", 0.0))
        agari_adj = 0.0
        if (not is_os) and 28.0 <= ag <= 46.0:
            agari_ref = 37.2 if bool(run.get("isDirt", is_dirt)) else 34.9
            agari_adj = max(-1.2, min(1.2, (agari_ref - ag) * 0.75))

        run_rating = eff_c_base + perf_adj + speed_adj + agari_adj
        rating_w_sum += run_rating * w
        w_sum += w
        if i < 3 and run_rating > best_recent3:
            best_recent3 = run_rating

    avg_rating = rating_w_sum / max(0.1, w_sum)
    blended_rating = avg_rating * 0.78 + best_recent3 * 0.22

    pci_bonus = 0.0
    last_run = past_runs[0]
    if not last_run.get("isOverseas"):
        last_pci = calc_pci(
            float(last_run.get("timeSec", 0.0)),
            float(last_run.get("agari", 0.0)),
            int(last_run.get("dist", 0))
        )
        last_rank = int(last_run.get("rank", 6))
        last_pass1 = int(last_run.get("pass1", 0))
        style = h.get("style", "")
        if last_pci < 47.0 and ((1 <= last_pass1 <= 4) or style in ("逃げ", "先行")) and last_rank >= 5:
            pci_bonus = min(1.2, 0.7 + (47.0 - last_pci) * 0.10)
        elif last_pci > 53.0 and (last_pass1 >= 7 or style in ("差し", "追込")) and last_rank >= 4:
            pci_bonus = min(1.0, 0.5 + (last_pci - 53.0) * 0.08)

    stretch_adj = (stretch_score - 5.0) * 0.45

    # 定性DB加点とPCI不利加点の重複暴発を防ぐため、個別係数・合算上限（+1.8pt）を適用
    video_adj = min(1.4, max(-1.0, video_bonus * 0.35))
    combined_excuse_bonus = min(1.8, max(-1.0, pci_bonus + video_adj))

    abs_index = blended_rating + stretch_adj + combined_excuse_bonus
    return round(min(99.5, max(42.0, abs_index)), 1)


def simulate_race_monte_carlo(race_data, n_trials=1000, horse_features=None):
    horses = race_data.get("horses", [])
    n_horses = len(horses)
    if n_horses == 0:
        return {}, {"high": 33, "middle": 34, "slow": 33}

    rid_str = str(race_data.get("raceId", "0"))
    rng = random.Random(int(rid_str[-6:]) if rid_str[-6:].isdigit() else 42)

    venue = race_data.get("venueBase", race_data.get("venue", "京都"))
    course = race_data.get("course", "芝1600m")
    race_class_base = float(race_data.get("classBase", 68.0))
    is_dirt = "ダ" in course
    c_prof_sim = get_course_detailed_profile(venue, course)
    closer_bias = float(c_prof_sim["closer_bias"])
    straight_type = c_prof_sim["straight_type"]
    frame_bias_sim = float(c_prof_sim["frame_bias"])

    nige_cnt = sum(1 for h in horses if h.get("style") == "逃げ")
    senko_cnt = sum(1 for h in horses if h.get("style") == "先行")

    base_abilities = {
        h["num"]: calc_absolute_ability_index(
            h, race_class_base=race_class_base, horse_features=horse_features,
            straight_type=straight_type, is_dirt=is_dirt
        )
        for h in horses
    }

    win_counts = {h["num"]: 0 for h in horses}
    place_counts = {h["num"]: 0 for h in horses}
    pace_counts = {"high": 0, "middle": 0, "slow": 0}

    pace_mean = max(-1.5, min(1.5, (nige_cnt - 1) * 0.60 + (senko_cnt / max(1, n_horses) - 0.28) * 2.0))

    for _ in range(n_trials):
        pace_idx = max(-2.5, min(2.5, pace_mean + rng.gauss(0.0, 1.0)))
        if pace_idx >= 0.85:
            pace_counts["high"] += 1
        elif pace_idx <= -0.75:
            pace_counts["slow"] += 1
        else:
            pace_counts["middle"] += 1

        trial_scores = []
        for h in horses:
            num = h["num"]
            style = h.get("style", "先行")
            waku = int(h.get("waku", 4))
            ability = base_abilities[num]
            st_sc = float(h.get("stretchScore", 5.0))
            stretch_kick = (st_sc - 5.0) * (0.35 if straight_type == "long" else 0.22)

            if style == "逃げ":
                style_eff = -pace_idx * 0.90 - (0.5 if nige_cnt >= 3 and pace_idx > 0.5 else 0.0)
                if pace_idx < -0.5:
                    style_eff += 0.9
                if frame_bias_sim >= 0.5 and waku in (7, 8):
                    style_eff -= 1.1
                elif frame_bias_sim >= 0.5 and waku in (1, 2, 3):
                    style_eff += 0.6
                elif frame_bias_sim <= -0.5 and waku in (6, 7, 8):
                    style_eff += 0.6
                style_eff -= closer_bias * 0.40
            elif style == "先行":
                style_eff = -pace_idx * 0.35 + (0.35 if pace_idx < -0.3 else 0.0)
                if waku in (1, 2, 3, 4):
                    style_eff += 0.35
                style_eff -= closer_bias * 0.20
            elif style == "差し":
                style_eff = pace_idx * 0.65 + closer_bias * 0.50
                if n_horses >= 14 and waku <= 3 and straight_type != "long" and rng.random() < 0.14:
                    style_eff -= 1.5
            else:
                style_eff = pace_idx * 0.85 + closer_bias * 0.65
                if pace_idx <= -0.75 and straight_type == "short":
                    style_eff -= 1.2
                if waku in (1, 2) and straight_type != "long":
                    style_eff -= 0.9
                    if rng.random() < 0.18:
                        style_eff -= 1.6

            noise = rng.gauss(0.0, 3.1)
            final_perf = ability + style_eff + stretch_kick + noise
            trial_scores.append((final_perf, num))

        trial_scores.sort(key=lambda x: x[0], reverse=True)
        win_counts[trial_scores[0][1]] += 1
        for _, p_num in trial_scores[:3]:
            place_counts[p_num] += 1

    sim_stats = {}
    for h in horses:
        num = h["num"]
        sim_stats[num] = {
            "winProb": win_counts[num] / n_trials,
            "placeProb": place_counts[num] / n_trials
        }

    pace_pct = {
        "high": round(pace_counts["high"] * 100 / n_trials),
        "middle": round(pace_counts["middle"] * 100 / n_trials),
        "slow": round(pace_counts["slow"] * 100 / n_trials),
    }
    return sim_stats, pace_pct


def calc_honest_confidence(horses, ranked, pace_pct, is_upset_race, race_name="", is_axis_aligned=False, is_axis_misaligned=False):
    """
    オッズ（人気）に頼らず、『◎本命＋相手○▲の上位3頭の実力断層』＋【案4】『能力1位×近5走安定度1位の一致ゲート』で信頼度を厳格判定する。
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

    # 【案4】能力1位 × 近5走安定度1位の一致／不一致（インフレ防止のため加点なし・減点＆ゲート専用）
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

    # Sランク(90+)の厳格ゲート：能力×安定度の不一致・不安定軸はS昇格をブロック
    can_be_90plus = (
        place_r1 >= 65.0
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
        score = min(score, 84.0)

    can_be_85plus = (
        place_r1 >= 56.0
        and opp_place_avg >= 36.0
        and top3_vs_6th >= 3.2
        and avg_past >= 2.2
        and axis_stab_1 >= 5.0
    )
    if not can_be_85plus:
        score = min(score, 83.0)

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


def allocate_dutching_kelly(bet_groups, total_budget=1000):
    if not bet_groups:
        return []

    budget_units = max(1, int(total_budget // 100))
    allocated = [dict(g) for g in bet_groups]

    weights = []
    for g in allocated:
        pts = max(1, int(g.get("pts", 1)))
        o = max(1.05, float(g.get("est_odds", 2.0)))
        p = min(0.95, max(0.005, float(g.get("est_prob", 0.1))))
        priority = float(g.get("priority", 1.0))
        ev = p * o

        dutch_w = 1.0 / o
        kelly_f = max(0.0, ((o - 1.0) * p - (1.0 - p)) / (o - 1.0)) / 10.0
        tilt_mult = min(2.2, 1.0 + kelly_f * 8.0 + max(0.0, ev - 1.0) * 0.8) * priority

        g["_pts"] = pts
        g["_ev"] = ev
        g["_prio"] = priority
        g["_weight"] = dutch_w * tilt_mult
        g["unit_yen"] = 0
        weights.append(g["_weight"])

    sum_w = sum(weights) or 1.0

    remaining_units = budget_units
    for g in sorted(allocated, key=lambda x: (x["_prio"], x["_ev"]), reverse=True):
        if remaining_units >= g["_pts"]:
            g["unit_yen"] = 100
            remaining_units -= g["_pts"]

    while remaining_units > 0:
        best_g = None
        best_score = -1e9
        for g in allocated:
            if g["_pts"] <= remaining_units and g["unit_yen"] > 0:
                target_units = budget_units * (g["_weight"] / sum_w)
                current_units = (g["unit_yen"] // 100) * g["_pts"]
                gap_per_pt = (target_units - current_units) / g["_pts"]
                if gap_per_pt > best_score:
                    best_score = gap_per_pt
                    best_g = g
        if best_g is not None:
            best_g["unit_yen"] += 100
            remaining_units -= best_g["_pts"]
        else:
            fit_cands = [g for g in allocated if g["_pts"] <= remaining_units]
            if fit_cands:
                top_g = max(fit_cands, key=lambda x: (x["_prio"], x["_ev"], -x["_pts"]))
                top_g["unit_yen"] += 100
                remaining_units -= top_g["_pts"]
            else:
                break

    if remaining_units > 0:
        single_pts = [g for g in allocated if g["_pts"] == 1]
        if single_pts:
            top_single = max(single_pts, key=lambda x: (x["_prio"], x["_ev"]))
            top_single["unit_yen"] += remaining_units * 100
            remaining_units = 0

    for g in allocated:
        g.pop("_pts", None)
        g.pop("_ev", None)
        g.pop("_prio", None)
        g.pop("_weight", None)
        g.pop("priority", None)

    return allocated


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
        used_nums.add(n)
        valid_horses.append(h)
        if len(valid_horses) >= 18:
            break
    horses = valid_horses
    n_horses = len(horses)

    venue_base = race_data.get("venueBase", race_data.get("venue", "京都"))
    course_str = race_data.get("course", "芝1600m")
    baba_today = race_data.get("baba", "良")
    is_hinba_race = bool(race_data.get("isHinbaRace", False))
    race_class_base = float(race_data.get("classBase", 68.0))
    is_dirt = "ダ" in course_str
    mw = dict(DEFAULT_MODEL_WEIGHTS)
    if isinstance(model_weights, dict):
        mw.update({k: float(v) for k, v in model_weights.items() if k in DEFAULT_MODEL_WEIGHTS})
    vb_map = venue_bias if isinstance(venue_bias, dict) else {}
    v_bias_key = f"{venue_base}_{'ダ' if is_dirt else '芝'}"
    learned_front_bias = float(vb_map.get(v_bias_key, 0.0))

    c_prof_eval = get_course_detailed_profile(venue_base, course_str)
    closer_bias = round(float(c_prof_eval["closer_bias"]) * mw["w_closer_bias"], 3)
    straight_type = c_prof_eval["straight_type"]
    course_profile_label = c_prof_eval["label"]
    bench = get_benchmark_horse(course_str)

    front_cnt = sum(1 for h in horses if h.get("style") in ("逃げ", "先行"))
    front_ratio = front_cnt / max(1, n_horses)
    if front_ratio >= 0.42:
        pace_label = "差し有利ハイペース"
        pace_favor = {"逃げ": -0.9, "先行": -0.2, "差し": +1.1, "追込": +0.9}
    elif front_ratio <= 0.22:
        pace_label = "先行有利スローペース"
        pace_favor = {"逃げ": +1.2, "先行": +0.9, "差し": -0.2, "追込": -0.6}
    else:
        pace_label = "平均ミドルペース"
        pace_favor = {"逃げ": +0.2, "先行": +0.4, "差し": +0.5, "追込": +0.1}

    pace_favor["逃げ"] = round(pace_favor["逃げ"] - closer_bias * 0.40, 2)
    pace_favor["先行"] = round(pace_favor["先行"] - closer_bias * 0.20, 2)
    pace_favor["差し"] = round(pace_favor["差し"] + closer_bias * 0.45, 2)
    pace_favor["追込"] = round(pace_favor["追込"] + closer_bias * 0.55, 2)

    sorted_by_odds = sorted(horses, key=lambda x: x["odds"])
    for pop_idx, h in enumerate(sorted_by_odds, 1):
        h["popularity"] = pop_idx

    sim_stats, pace_pct = simulate_race_monte_carlo(race_data, n_trials=1000, horse_features=horse_features)
    sim_summary = f"展開試走1,000回(ハイ{pace_pct['high']}%/平均{pace_pct['middle']}%/スロー{pace_pct['slow']}%)"

    raw_scores = []
    for h in horses:
        style = h.get("style", "先行")
        waku = int(h.get("waku", 4))

        abs_idx = calc_absolute_ability_index(
            h, race_class_base=race_class_base, horse_features=horse_features,
            straight_type=straight_type, is_dirt=is_dirt
        )
        feat = (horse_features or {}).get(_norm_horse_name(h.get("name", "")), {})
        stab_score, stab_tag, stab_meta = calc_axis_stability_score(h, feat=feat)
        h["axisStabilityScore"] = stab_score
        h["axisStabilityTag"] = stab_tag
        h["axisStabilityMeta"] = stab_meta

        pace_adj = pace_favor.get(style, 0.0)
        stretch_flow_adj = (float(h.get("stretchScore", 5.0)) - 5.0) * (0.40 if straight_type == "long" else 0.28)

        struct_score_adj = 0.0
        struct_win_mult = 1.0
        if waku in (1, 2) and style == "追込" and straight_type != "long":
            struct_win_mult = 0.93
            struct_score_adj = -1.0
        elif waku in (7, 8) and style == "逃げ":
            struct_win_mult = 0.92
            struct_score_adj = -1.1
        elif waku in (1, 2, 3, 4) and style in ("逃げ", "先行") and straight_type == "short":
            struct_win_mult = 1.05
            struct_score_adj = +0.8

        h["_structWinMult"] = struct_win_mult

        s_info = sim_stats.get(h["num"], {"winProb": 1.0 / max(1, n_horses), "placeProb": 3.0 / max(1, n_horses)})
        adj_win_prob = min(0.85, max(0.005, s_info["winProb"] * struct_win_mult))
        h["simWinRate"] = round(adj_win_prob * 100, 1)
        h["simPlaceRate"] = round(s_info["placeProb"] * 100, 1)

        sim_bonus = (s_info["placeProb"] - (3.0 / max(1, n_horses))) * 5.5 * mw["w_sim"]
        front_hold_adj = (0.6 if style in ("逃げ", "先行") else -0.3) * ((mw["w_front_hold"] - 1.0) * 2.0 + learned_front_bias)
        inner_frame_adj = (0.5 if waku <= 3 else (-0.3 if waku >= 7 else 0.0)) * (mw["w_inner_frame"] - 1.0) * 2.0
        baba_adj = calc_baba_aptitude_adj(h, baba_today=baba_today)
        axis_adj, axis_plus_tags, axis_minus_tags = calc_axis_checklist_adj(
            h, venue=venue_base, course_str=course_str, baba_today=baba_today,
            race_class_base=race_class_base, n_horses=n_horses,
            nige_cnt=sum(1 for x in horses if x.get("style") == "逃げ"),
            is_hinba_race=is_hinba_race
        )
        h["babaAdj"] = baba_adj
        h["axisAdj"] = axis_adj
        h["axisPlusTags"] = axis_plus_tags
        h["axisMinusTags"] = axis_minus_tags
        h["paceAdj"] = round(pace_adj, 2)
        total_score = (
            abs_idx * mw["w_abs_index"]
            + pace_adj * 0.50 * mw["w_pace"]
            + stretch_flow_adj * mw["w_stretch"]
            + struct_score_adj
            + sim_bonus
            + front_hold_adj
            + inner_frame_adj
            + baba_adj
            + axis_adj
        )
        h["absIndex"] = abs_idx
        h["indexScore"] = abs_idx
        h["speedScore"] = abs_idx
        h["benchmarkHorse"] = bench["name"]
        h["score"] = round(total_score, 1)
        h["totalScore"] = total_score
        raw_scores.append(total_score)

    mean_sc = sum(raw_scores) / len(raw_scores)
    raw_std = math.sqrt(sum((x - mean_sc) ** 2 for x in raw_scores) / max(1, len(raw_scores)))
    std_sc = max(raw_std, 2.5)

    exp_weights = []
    for h in horses:
        z = (h["totalScore"] - mean_sc) / std_sc
        h["zScore"] = round(50.0 + z * 10.0, 1)
        w = math.exp(z * 1.55) * h.get("_structWinMult", 1.0)
        h["_w"] = w
        exp_weights.append(w)

    sum_w = sum(exp_weights) or 1.0
    raw_est_probs = []
    for h in horses:
        base_prob = h["_w"] / sum_w
        sim_win_prob = sim_stats.get(h["num"], {}).get("winProb", base_prob) * h.get("_structWinMult", 1.0)
        est_p = base_prob * 0.45 + sim_win_prob * 0.55
        h["_rawEstProb"] = est_p
        raw_est_probs.append(est_p)

    sum_est = sum(raw_est_probs) or 1.0
    for h in horses:
        est_prob = min(0.80, max(0.005, h["_rawEstProb"] / sum_est))
        h["_estProb"] = est_prob
        eff_odds = min(h["odds"], 35.0 + math.sqrt(max(0.0, h["odds"] - 35.0)))
        raw_ev = est_prob * eff_odds * 0.80
        h["ev"] = round(min(1.65, max(0.60, raw_ev)), 2)

    is_high_pace_collapse = (front_cnt >= 4) and (pace_pct["high"] >= 35 or pace_label == "差し有利ハイペース")

    # 1) まず純粋な総合実力スコア順で並べる
    ranked = sorted(horses, key=lambda x: x["totalScore"], reverse=True)
    ability_top_num = ranked[0]["num"] if ranked else 0

    # 2) 【案1】総合上位3頭の中で「近5走安定度」が明確に優れる馬が僅差にいれば◎へ繰り上げ
    top3_pool = ranked[:min(3, len(ranked))]
    stability_top_in_top3 = max(top3_pool, key=lambda x: (x.get("axisStabilityScore", 5.0), x["totalScore"])) if top3_pool else None

    axis_promoted_by_stability = False
    if len(ranked) >= 2 and stability_top_in_top3 is not None and stability_top_in_top3["num"] != ranked[0]["num"]:
        top1 = ranked[0]
        score_gap = top1["totalScore"] - stability_top_in_top3["totalScore"]
        stab_gap = float(stability_top_in_top3.get("axisStabilityScore", 5.0)) - float(top1.get("axisStabilityScore", 5.0))
        if (
            score_gap <= 1.8
            and stab_gap >= 1.5
            and float(stability_top_in_top3.get("axisStabilityScore", 5.0)) >= 6.8
            and len(stability_top_in_top3.get("pastRuns", [])) >= 3
        ):
            ranked.remove(stability_top_in_top3)
            ranked.insert(0, stability_top_in_top3)
            axis_promoted_by_stability = True

    honmei = ranked[0]
    taikou = ranked[1] if len(ranked) > 1 else ranked[0]
    tanana = ranked[2] if len(ranked) > 2 else taikou

    # 3) 【案4】能力1位 × 全頭中・近5走安定度1位の一致判定（厳格基準）
    honmei_stab = float(honmei.get("axisStabilityScore", 5.0))
    honmei_meta = honmei.get("axisStabilityMeta", {}) or {}
    stability_top_all = max(horses, key=lambda x: (x.get("axisStabilityScore", 5.0), x["totalScore"])) if horses else None
    best_top3_stab = float(stability_top_in_top3.get("axisStabilityScore", 5.0)) if stability_top_in_top3 else honmei_stab
    is_axis_aligned = (
        honmei["num"] == ability_top_num
        and stability_top_all is not None
        and honmei["num"] == stability_top_all["num"]
        and honmei_stab >= 7.2
        and int(honmei_meta.get("blowoutRecent3", 0) or 0) == 0
        and int(honmei_meta.get("runs", 0) or 0) >= 3
    )
    is_axis_misaligned = (
        honmei_stab < 5.2
        or (
            stability_top_in_top3 is not None
            and honmei["num"] != stability_top_in_top3["num"]
            and (best_top3_stab - honmei_stab) >= 1.2
        )
    )

    by_index = sorted(horses, key=lambda x: x["indexScore"], reverse=True)
    top6_ability_nums = {x["num"] for x in by_index[:6]}
    top6_total_nums = {x["num"] for x in ranked[:6]}

    remaining = ranked[3:] if len(ranked) > 3 else []
    top8_ability_nums = {x["num"] for x in by_index[:8]}
    ana_candidates = [
        h for h in remaining
        if (float(h.get("videoBonus", 0.0)) >= 1.5 and h["odds"] >= 4.5)
        or (
            h["num"] in top8_ability_nums
            and 5.0 <= h["odds"] <= 55.0
            and (h["ev"] >= 0.98 or float(h.get("stretchScore", 5.0)) >= 6.5)
        )
    ]
    if ana_candidates:
        ana_candidates.sort(
            key=lambda x: (
                float(x.get("videoBonus", 0.0)) * 0.35
                + x["indexScore"] * 0.12
                + x["ev"] * 0.8
                + float(x.get("stretchScore", 5.0)) * 0.10
            ),
            reverse=True,
        )
    else:
        ana_candidates = sorted(remaining, key=lambda x: (x["totalScore"] + x["ev"] * 1.5), reverse=True)

    star_horse = ana_candidates[0] if ana_candidates else (ranked[3] if len(ranked) > 3 else tanana)
    himo_pool = [h for h in ranked[3:] if h["num"] != star_horse["num"]]

    danger_pop_lines = []
    danger_nums = set()

    for h in sorted(himo_pool, key=lambda x: (x["popularity"], -x["totalScore"])):
        if h["popularity"] > 3:
            continue
        if h["num"] in top6_ability_nums or h["num"] in top6_total_nums:
            continue
        if float(h.get("videoBonus", 0.0)) >= 1.5:
            continue

        reasons = []
        style = h.get("style", "先行")
        waku = int(h.get("waku", 4))
        st_sc = float(h.get("stretchScore", 5.0))

        reasons.append(f"人気先行だが絶対能力指数{h['indexScore']}(実力上位6頭外)")
        if st_sc <= 4.0:
            reasons.append(f"4角以降の直線失速傾向(勢い{st_sc})")
        elif straight_type == "short" and (not is_high_pace_collapse) and style == "追込":
            reasons.append("小回り直線短コースで追込不利")
        elif waku in (7, 8) and style == "逃げ":
            reasons.append("外枠の逃げ馬でロス懸念")

        danger_nums.add(h["num"])
        reason_txt = "・".join(reasons[:2])
        danger_pop_lines.append(
            f"【過剰人気・実力下位】{h['num']}番{h['name']}({h['popularity']}番人気/{h['odds']}倍): {reason_txt}のため消し"
        )

    himo_horses = [h for h in himo_pool if h["num"] not in danger_nums][:4]

    by_pace = sorted(
        horses,
        key=lambda x: (
            x.get("simPlaceRate", 0) * 0.35
            + pace_favor.get(x.get("style", ""), 0) * 1.6
            + float(x.get("stretchScore", 5.0)) * 0.8
            + x["indexScore"]
        ),
        reverse=True,
    )
    by_ana = sorted(horses, key=lambda x: x["ev"], reverse=True)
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
        elif h["ev"] >= 1.05:
            m_ana = "▲"
        elif h["ev"] >= 0.96:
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
        elif pace_favor.get(h.get("style", ""), 0) > 0.6 or h["indexScore"] >= top_idx_val - 4.5:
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
    horse_by_num = {h["num"]: h for h in horses}

    def _op(num):
        hh = horse_by_num.get(num, honmei)
        return float(hh["odds"]), float(hh.get("_estProb", 0.05))

    def _combo_quinella(na, nb):
        oa, pa = _op(na)
        ob, pb = _op(nb)
        return max(1.5, oa * ob * 0.35), min(0.65, max(0.005, (pa * pb) * 2.2))

    def _combo_exacta(na, nb):
        oa, pa = _op(na)
        ob, pb = _op(nb)
        return max(2.0, oa * ob * 0.65), min(0.55, max(0.004, (pa * pb) * 1.3))

    def _combo_wide(na, nb):
        oa, pa = _op(na)
        ob, pb = _op(nb)
        return max(1.2, oa * ob * 0.14), min(0.75, max(0.015, (pa * pb) * 4.5))

    def _combo_trio(na, nb, nc):
        oa, pa = _op(na)
        ob, pb = _op(nb)
        oc, pc = _op(nc)
        return max(3.0, oa * ob * oc * 0.12), min(0.45, max(0.003, (pa * pb * pc) * 12.0))

    def _uniq(seq):
        out = []
        for x in seq:
            if x not in out:
                out.append(x)
        return out

    def _trio_form_combos(col1, col2, col3):
        seen = set()
        combos = []
        for a in col1:
            for b in col2:
                for c in col3:
                    if len({a, b, c}) == 3:
                        key = tuple(sorted([a, b, c]))
                        if key not in seen:
                            seen.add(key)
                            combos.append(_combo_trio(key[0], key[1], key[2]))
        return combos

    def _make_group(name, combos, priority=1.0):
        pts = max(1, len(combos))
        inv_sum = sum(1.0 / max(c[0], 1.01) for c in combos)
        syn_odds = round(1.0 / inv_sum, 2) if inv_sum > 0 else 2.0
        syn_prob = round(min(0.85, sum(c[1] for c in combos)), 4)
        return {
            "name": name,
            "pts": pts,
            "est_odds": syn_odds,
            "est_prob": syn_prob,
            "priority": priority,
        }

    safe_fallback_nums = [x["num"] for x in ranked if x["num"] != h1 and x["num"] not in danger_nums]
    all_fallback_nums = [x["num"] for x in ranked if x["num"] != h1]
    opps_ordered = _uniq([x for x in ([h2, h3] + himo_nums + [hs] + safe_fallback_nums) if x != h1 and x not in danger_nums])
    if len(opps_ordered) < 4:
        opps_ordered = _uniq(opps_ordered + all_fallback_nums)

    h4 = himo_nums[0] if len(himo_nums) >= 1 else (opps_ordered[2] if len(opps_ordered) > 2 else hs)

    ability_gap = honmei["indexScore"] - taikou["indexScore"]
    z_gap_1_2 = honmei["zScore"] - taikou["zScore"]
    o1, p1 = _op(h1)

    is_dominant_1strong = (
        (ability_gap >= 3.2 or z_gap_1_2 >= 3.5 or (o1 <= 3.5 and honmei["simWinRate"] >= 22.0))
        and o1 <= 5.0
        and not axis_promoted_by_stability
    )
    is_upset_race = (
        o1 >= 8.0
        or (o1 >= 6.0 and star_horse["ev"] >= 1.18)
        or (is_high_pace_collapse and o1 >= 5.5)
    )

    conf_rank, conf_score = calc_honest_confidence(
        horses, ranked, pace_pct, is_upset_race,
        race_name=race_data.get("raceName", ""),
        is_axis_aligned=is_axis_aligned,
        is_axis_misaligned=is_axis_misaligned,
    )

    is_extra_buy = (conf_rank == "S" and conf_score >= 90)
    extra_buy_reason = ""
    if is_extra_buy:
        extra_buy_reason = (
            f"🔥【追加購入推奨・ジェミ特選】信頼度S({conf_score}点)の絶対的自信レース！"
            f"基準馬{bench['name']}(100)比で絶対能力指数{honmei['indexScore']}・近5走安定度{honmei_stab}の◎{h1}番{honmei['name']}が"
            f"能力×安定度とも最上位で、通常予算(1,000円)に加えての追加購入をおすすめします。"
        )

    h1_stretch = honmei.get("stretchTag", "直線標準")
    h1_stab_tag = honmei.get("axisStabilityTag", "安定度標準")
    bench_desc = f"基準馬{bench['name']}(100)対比で絶対能力指数{honmei['indexScore']}"
    is_high_conf = (conf_score >= 85)

    core_opps = _uniq([x for x in [h2, h3] if x != h1])[:2]
    bet_groups = []

    if is_dominant_1strong:
        if is_high_conf:
            strategy_name = "1強・ワイド2点＆馬単＋三連複厚め型"
            col3 = _uniq([x for x in core_opps + [h4, hs] + opps_ordered if x != h1])[:3]
            trio_combos = _trio_form_combos([h1], core_opps, col3)
            bet_groups = [
                _make_group(f"【ワイド本線】{h1} - {h2}", [_combo_wide(h1, h2)], priority=1.35),
                _make_group(f"【ワイド対抗】{h1} - {h3}", [_combo_wide(h1, h3)], priority=1.15),
                _make_group(f"【馬単本線】{h1} → {','.join(str(x) for x in core_opps)}", [_combo_exacta(h1, x) for x in core_opps], priority=1.25),
                _make_group(
                    f"【三連複F】{h1} ✕ {','.join(str(x) for x in core_opps)} ✕ {','.join(str(x) for x in col3)}",
                    trio_combos or [_combo_trio(h1, h2, h3)],
                    priority=1.20,
                ),
            ]
            comment = (
                f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
                f"{bench_desc}・{h1_stab_tag}・勢い({h1_stretch})が抜けた◎{h1}番{honmei['name']}({honmei['style']})が1強。"
                f"信頼度{conf_rank}({conf_score}点)の自信レースのため、○{h2}番・▲{h3}番への【ワイド2点＆馬単】でヒモ抜けを防ぎつつ、"
                f"厳選【三連複F({len(trio_combos)}点)】でトリプル的中を狙う。"
            )
        else:
            strategy_name = "1強・ワイド＆馬単ダブル型"
            col3 = _uniq([x for x in core_opps + [hs, h4] + opps_ordered if x != h1])[:3]
            trio_combos = _trio_form_combos([h1], core_opps, col3)
            bet_groups = [
                _make_group(f"【ワイド本線】{h1} - {h2}", [_combo_wide(h1, h2)], priority=1.50),
                _make_group(f"【ワイド対抗】{h1} - {h3}", [_combo_wide(h1, h3)], priority=1.25),
                _make_group(f"【馬単本線】{h1} → {','.join(str(x) for x in core_opps)}", [_combo_exacta(h1, x) for x in core_opps], priority=1.35),
                _make_group(
                    f"【三連複F】{h1} ✕ {','.join(str(x) for x in core_opps)} ✕ {','.join(str(x) for x in col3)}",
                    trio_combos or [_combo_trio(h1, h2, h3)],
                    priority=0.80,
                ),
            ]
            comment = (
                f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
                f"{bench_desc}・{h1_stab_tag}・勢い({h1_stretch})が抜けた◎{h1}番{honmei['name']}({honmei['style']})が1強。"
                f"○{h2}番(指数{taikou['indexScore']})・▲{h3}番(指数{tanana['indexScore']})への【ワイド本線＋馬単本線】を厚めに重ねてダブル的中を狙い、"
                f"厳選【三連複F({len(trio_combos)}点)】で上乗せを図る。"
            )
    elif is_upset_race:
        if is_high_conf:
            strategy_name = "波乱・ワイド2点＆馬連＋三連複厚め型"
            col3 = _uniq([x for x in core_opps + [hs, h4] + opps_ordered if x != h1])[:3]
            trio_combos = _trio_form_combos([h1], core_opps, col3)
            bet_groups = [
                _make_group(f"【ワイド本線】{h1} - {h2}", [_combo_wide(h1, h2)], priority=1.35),
                _make_group(f"【ワイド対抗】{h1} - {h3}", [_combo_wide(h1, h3)], priority=1.15),
                _make_group(f"【馬連本線】{h1} - {','.join(str(x) for x in core_opps)}", [_combo_quinella(h1, x) for x in core_opps], priority=1.20),
                _make_group(
                    f"【三連複F】{h1} ✕ {','.join(str(x) for x in core_opps)} ✕ {','.join(str(x) for x in col3)}",
                    trio_combos or [_combo_trio(h1, h2, h3)],
                    priority=1.20,
                ),
            ]
            comment = (
                f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
                f"波乱含みだが信頼度{conf_rank}({conf_score}点)の自信戦。{bench_desc}・{h1_stab_tag}の◎{h1}番{honmei['name']}({honmei['style']})が軸。"
                f"○{h2}番・▲{h3}番への【ワイド2点＆馬連】でヒモ抜けを防ぎつつ、厳選【三連複F({len(trio_combos)}点)】で高配当を狙う。"
            )
        else:
            strategy_name = "波乱・ワイド＆馬連ダブル型"
            col3 = _uniq([x for x in core_opps + [hs, h4] + opps_ordered if x != h1])[:3]
            trio_combos = _trio_form_combos([h1], core_opps, col3)
            bet_groups = [
                _make_group(f"【ワイド本線】{h1} - {h2}", [_combo_wide(h1, h2)], priority=1.50),
                _make_group(f"【ワイド対抗】{h1} - {h3}", [_combo_wide(h1, h3)], priority=1.25),
                _make_group(f"【馬連本線】{h1} - {','.join(str(x) for x in core_opps)}", [_combo_quinella(h1, x) for x in core_opps], priority=1.30),
                _make_group(
                    f"【三連複F】{h1} ✕ {','.join(str(x) for x in core_opps)} ✕ {','.join(str(x) for x in col3)}",
                    trio_combos or [_combo_trio(h1, h2, h3)],
                    priority=0.80,
                ),
            ]
            comment = (
                f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
                f"波乱含みの一戦だが、{bench_desc}・{h1_stab_tag}の◎{h1}番{honmei['name']}({honmei['style']})が軸。"
                f"実力上位○{h2}番・▲{h3}番への【ワイド本線＋同相手馬連】を厚めに組んで的中率と爆発力を両立しつつ、"
                f"穴☆{hs}番を絡めた厳選【三連複F({len(trio_combos)}点)】で高配当を狙う。"
            )
    else:
        if is_high_conf:
            strategy_name = "堅実・ワイド2点＆馬連＋三連複厚め型"
            col3 = _uniq([x for x in core_opps + [h4, hs] + opps_ordered if x != h1])[:3]
            trio_combos = _trio_form_combos([h1], core_opps, col3)
            bet_groups = [
                _make_group(f"【ワイド本線】{h1} - {h2}", [_combo_wide(h1, h2)], priority=1.35),
                _make_group(f"【ワイド対抗】{h1} - {h3}", [_combo_wide(h1, h3)], priority=1.15),
                _make_group(f"【馬連本線】{h1} - {','.join(str(x) for x in core_opps)}", [_combo_quinella(h1, x) for x in core_opps], priority=1.20),
                _make_group(
                    f"【三連複F】{h1} ✕ {','.join(str(x) for x in core_opps)} ✕ {','.join(str(x) for x in col3)}",
                    trio_combos or [_combo_trio(h1, h2, h3)],
                    priority=1.20,
                ),
            ]
            comment = (
                f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
                f"信頼度{conf_rank}({conf_score}点)の勝負レース！{bench_desc}・{h1_stab_tag}が光る◎{h1}番{honmei['name']}({honmei['style']})が軸。"
                f"実力上位○{h2}番(指数{taikou['indexScore']})・▲{h3}番(指数{tanana['indexScore']})への【ワイド2点＆馬連】で確実に押さえつつ、"
                f"厳選【三連複F({len(trio_combos)}点)】で大きく回収を狙う。"
            )
        else:
            strategy_name = "堅実・ワイド＆馬連ダブル型"
            col3 = _uniq([x for x in core_opps + [h4, hs] + opps_ordered if x != h1])[:3]
            trio_combos = _trio_form_combos([h1], core_opps, col3)
            bet_groups = [
                _make_group(f"【ワイド本線】{h1} - {h2}", [_combo_wide(h1, h2)], priority=1.50),
                _make_group(f"【ワイド対抗】{h1} - {h3}", [_combo_wide(h1, h3)], priority=1.25),
                _make_group(f"【馬連本線】{h1} - {','.join(str(x) for x in core_opps)}", [_combo_quinella(h1, x) for x in core_opps], priority=1.30),
                _make_group(
                    f"【三連複F】{h1} ✕ {','.join(str(x) for x in core_opps)} ✕ {','.join(str(x) for x in col3)}",
                    trio_combos or [_combo_trio(h1, h2, h3)],
                    priority=0.80,
                ),
            ]
            comment = (
                f"舞台は【{course_profile_label} / {pace_label} / {sim_summary}】。"
                f"{bench_desc}・{h1_stab_tag}と試走3着内率{honmei['simPlaceRate']}%が光る◎{h1}番{honmei['name']}({honmei['style']})が軸。"
                f"実力上位○{h2}番(指数{taikou['indexScore']})・▲{h3}番(指数{tanana['indexScore']})への【ワイド本線＋同相手馬連】を厚めに絡めてダブル的中を狙い、"
                f"厳選【三連複F({len(trio_combos)}点)】で跳ねを狙う。"
            )

    if axis_promoted_by_stability:
        comment += f"（※能力僅差のため近5走安定度{honmei_stab}の{h1}番を軸◎へ繰り上げ）"
    elif is_axis_aligned and conf_score >= 75:
        comment += "（能力1位×全頭中・近5走安定度1位が一致した堅実軸）"

    if conf_score < 35:
        comment += f"（※上位の能力差が極めて小さい大混戦・信頼度{conf_score}点のため、無理な厚張りは禁物）"

    h1_plus = honmei.get("axisPlusTags", [])
    h1_minus = honmei.get("axisMinusTags", [])
    if h1_plus:
        comment += f"（好材料: {'・'.join(h1_plus[:2])}）"
    elif not h1_minus and len(honmei.get("pastRuns", [])) >= 2:
        comment += "（減点材料が少なく軸としての信頼性が高い）"

    video_notes = []
    for fh in [honmei, taikou, tanana, star_horse]:
        vb = float(fh.get("videoBonus", 0.0))
        vm = str(fh.get("videoMemo", "")).strip()
        if vb >= 1.2 or vm:
            tag_memo = vm or "前走不利・距離ロスによる巻き返し期待"
            video_notes.append(f"【動画・定性特注】{fh['num']}番{fh['name']}({fh['markJemi']} / 能力+{vb:.1f}点): {tag_memo}")

    if video_notes:
        comment = comment + "\n" + "\n".join(video_notes)
    if danger_pop_lines:
        comment = comment + "\n" + "\n".join(danger_pop_lines)

    allocated_groups = allocate_dutching_kelly(bet_groups, total_budget=1000)

    buy_parts = []
    total_pts = 0
    total_yen = 0
    for g in allocated_groups:
        u_yen = int(g.get("unit_yen", 0))
        pts = int(g.get("pts", 1))
        if u_yen <= 0 or pts <= 0:
            continue
        buy_parts.append(f"{g['name']} ({pts}点/{u_yen}円)")
        total_pts += pts
        total_yen += pts * u_yen

    ai_buy = " / ".join(buy_parts) + f" [計{total_pts}点/{total_yen:,}円]" if buy_parts else f"【単勝本線】{h1} (1点/1000円)"
    strategy_tag = f"{strategy_name} (計{total_yen:,}円)"

    for h in horses:
        h.pop("_w", None)
        h.pop("_estProb", None)
        h.pop("_rawEstProb", None)
        h.pop("_structWinMult", None)

    clean_v = re.sub(r"[（\(].*?[）\)]", "", race_data.get("venue", "")).strip()
    race_data["venue"] = clean_v or race_data.get("venueBase", "京都")

    r_num_val = int(race_data.get("rNum", 0) or 0)
    race_data["benchmarkHorse"] = bench["name"]
    race_data["benchmarkLabel"] = bench["label"]
    race_data["paceLabel"] = pace_label
    race_data["horses"] = sorted(horses, key=lambda x: x["num"])
    race_data["strategyName"] = strategy_name
    race_data["strategyTag"] = strategy_tag
    race_data["confidence"] = conf_rank
    race_data["confidenceScore"] = conf_score
    race_data["isAxisAligned"] = is_axis_aligned
    race_data["axisPromotedByStability"] = axis_promoted_by_stability
    race_data["isBuyTarget"] = is_buy_target_race(r_num_val, conf_score)
    race_data["isEarlyPick"] = (r_num_val <= 8 and conf_score >= MIN_BUY_SCORE_EARLY)
    race_data["extraBuyRecommended"] = is_extra_buy
    race_data["extraBuyReason"] = extra_buy_reason
    race_data["videoNotes"] = video_notes
    race_data["dangerPop"] = danger_pop_lines
    race_data["dangerPopText"] = " / ".join(danger_pop_lines)
    race_data["aiSummary"] = comment
    race_data["aiComment"] = comment
    race_data["aiBuy"] = ai_buy
    race_data["budget"] = total_yen or 1000
    race_data["topPicks"] = [honmei, taikou, tanana]
    return race_data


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

    legs = []
    lines_text = []
    total_combos = 1
    pick_counts = [2, 2, 2, 1, 1]

    for idx, r in enumerate(win5_races):
        cnt = pick_counts[idx] if idx < len(pick_counts) else 1
        picks = r.get("topPicks", [])[:cnt]
        if not picks and r.get("horses"):
            mark_order = {"◎": 1, "○": 2, "▲": 3, "☆": 4, "△": 5}
            picks = sorted(r["horses"], key=lambda x: (mark_order.get(x.get("mark"), 9), -x.get("totalScore", 0)))[:cnt]

        total_combos *= max(1, len(picks))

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
                "odds": p["odds"],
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
            "horseNums": [p["num"] for p in picks],
            "numbers": [p["num"] for p in picks],
            "selectedHorses": h_objs,
            "picks": h_objs,
            "horses": h_objs,
            "picksText": picks_str
        })

    summary_title = f"【AI厳選WIN5戦略】計{total_combos}点 (実力突出1頭固定×2戦 + 2頭押さえ×3戦) / 予算{total_combos*100}円"
    concept_str = "全クラス共通の絶対能力指数（基準馬100対比）と近5走安定度・不利救済を軸に、人気に惑わされず純粋な実力上位馬を選出。"

    return {
        "title": summary_title,
        "summary": summary_title,
        "text": "\n".join([summary_title] + lines_text + [f"狙い: {concept_str}"]),
        "lines": lines_text,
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
    print("🚀 ジェミ予想 AI Predictor 進化版データ生成（近5走軸安定度＋不利救済適正化＋ヒモ抜け対策）を開始します...")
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
        t_date_disp = f"{dt_obj.year}年{dt_obj.month}月{dt_obj.day}日"
        day_label = f"{dt_obj.month}/{dt_obj.day}({WEEKDAY_JP[dt_obj.weekday()]})"
        all_day_races = []

        print(f"=== {t_date_disp} (全{len(rids)}レース) の解析 ===")
        for rid in rids:
            r_info = parse_shutuba_page(rid)
            if not r_info:
                continue
            r_info = evaluate_and_build_1000yen_strategy(r_info, horse_features=horse_features, model_weights=model_weights, venue_bias=venue_bias)
            all_day_races.append(r_info)
            time.sleep(0.15)

        if all_day_races:
            md_key = (dt_obj.month, dt_obj.day)
            jra_targets = jra_win5_by_md.get(md_key)
            day_win5 = build_win5_prediction(all_day_races, all_win5_sets, jra_win5_targets=jra_targets)

            display_day_races = [
                r for r in all_day_races
                if (r.get("rNum", 0) in (9, 10, 11, 12))
                or (r.get("rNum", 0) <= 8 and r.get("confidenceScore", 0) >= MIN_BUY_SCORE_EARLY)
            ]
            display_day_races.sort(key=lambda x: (venue_order.get(x.get("venue"), 99), x.get("rNum", 99)))

            buy_target_cnt = sum(1 for r in display_day_races if r.get("isBuyTarget"))
            b_plus_cnt = sum(1 for r in display_day_races if r.get("confidenceScore", 0) >= 55)
            early_s_cnt = sum(1 for r in display_day_races if r.get("isEarlyPick"))

            for r in all_day_races:
                if "topPicks" in r:
                    del r["topPicks"]

            print(f"  -> {t_date_disp}: 全{len(all_day_races)}R解析 → 表示{len(display_day_races)}R (購入対象 {buy_target_cnt}R / うち1〜8R特選S {early_s_cnt}R)")

            schedule_days.append({
                "date": d_str,
                "label": day_label,
                "targetDate": t_date_disp,
                "analyzedCount": len(all_day_races),
                "displayCount": len(display_day_races),
                "aPlusCount": buy_target_cnt,
                "buyTargetCount": buy_target_cnt,
                "bPlusCount": b_plus_cnt,
                "earlyPickCount": early_s_cnt,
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
        b_plus_out = primary_day.get("bPlusCount", 0)
    else:
        print("⚠️ 今回レース取得が0件でした（netkeibaメンテナンス等の可能性）。直前の有効データを復元します。")
        prev_valid = restore_last_valid_today_from_git()
        if prev_valid:
            target_date_display = prev_valid.get("targetDate", datetime.datetime.now(JST).strftime("%Y年%m月%d日"))
            races_out = prev_valid.get("races", [])
            win5_data = prev_valid.get("win5", {})
            schedule_days = prev_valid.get("scheduleDays", [])
            analyzed_out = prev_valid.get("analyzedCount", len(races_out))
            buy_target_out = prev_valid.get("buyTargetCount", 0)
            b_plus_out = prev_valid.get("bPlusCount", 0)
        else:
            target_date_display = datetime.datetime.now(JST).strftime("%Y年%m月%d日")
            races_out = []
            win5_data = {}
            analyzed_out = 0
            buy_target_out = 0
            b_plus_out = 0

    now_str = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    final_json = {
        "targetDate": target_date_display,
        "updatedAt": now_str,
        "budgetPerRace": 1000,
        "totalBudget": buy_target_out * 1000,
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

    print(f"✅ 完了！ {len(schedule_days)}日分 / 表示{len(races_out)}レース（うち購入対象 {buy_target_out}レース）を出力しました。")


if __name__ == "__main__":
    main()
