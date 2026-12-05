# -*- coding: utf-8 -*-
"""
宽基 ETF 份额观测 —— 数据采集脚本
数据源：
  份额：上交所官方 query.sse.com.cn（经 akshare.fund_etf_scale_sse，支持按日期回溯）
  价格：新浪财经（经 akshare.fund_etf_hist_sina）
输出：data.js（供 index.html 直接引用，本地双击也能打开）
注意：份额变动 ≠ 国家队买卖，本脚本只做公开数据观测，不构成任何投资建议。
"""
import json
import os
import time
from datetime import datetime, timedelta

import akshare as ak
import pandas as pd

# ---------------- 配置 ----------------
# 监测标的（全部为上交所 ETF，份额可获得完整历史）
ETF_LIST = [
    {"code": "510050", "sina": "sh510050", "name": "上证50ETF"},
    {"code": "510300", "sina": "sh510300", "name": "沪深300ETF"},
    {"code": "510500", "sina": "sh510500", "name": "中证500ETF"},
    {"code": "512100", "sina": "sh512100", "name": "中证1000ETF"},
    {"code": "588000", "sina": "sh588000", "name": "科创50ETF"},
    {"code": "510880", "sina": "sh510880", "name": "红利ETF"},
]

# 回溯天数（首次运行会把这段时间的历史补齐，之后每天增量）
BACKFILL_DAYS = 45

# 是否纳入深市 ETF（深交所接口只给最新一天，需靠每日运行累积历史）
USE_SZSE = False
SZSE_LIST = [{"code": "159919", "sina": "sz159919", "name": "沪深300ETF(深)"}]

OUT_FILE = "data.js"
OUT_JSON = "etf_history.json"


def trading_days(days_back: int):
    """生成近 N 个自然日内的候选交易日（仅剔除周末，节假日由空数据自动跳过）"""
    today = datetime.now()
    out = []
    for i in range(days_back, -1, -1):
        d = today - timedelta(days=i)
        if d.weekday() < 5:  # 0-4 = 周一至周五
            out.append(d.strftime("%Y%m%d"))
    return out


def load_existing():
    if not os.path.exists(OUT_JSON):
        return []
    try:
        with open(OUT_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def fetch_shares_sse(dates):
    """按日期逐个抓上交所 ETF 份额，返回 {code: {date: share(份)}}"""
    wanted = {x["code"] for x in ETF_LIST}
    result = {}
    for d in dates:
        try:
            df = ak.fund_etf_scale_sse(date=d)
        except Exception as e:
            print(f"[份额] {d} 失败：{e}")
            continue
        if df is None or df.empty:
            continue
        df = df[df["基金代码"].astype(str).isin(wanted)]
        for _, r in df.iterrows():
            code = str(r["基金代码"]).zfill(6)
            try:
                share = float(r["基金份额"])
            except Exception:
                continue
            if share <= 0:
                continue
            result.setdefault(code, {})[d] = share
        print(f"[份额] {d} 获取 {len(df)} 只")
        time.sleep(0.3)
    return result


def fetch_shares_szse(latest_date):
    """深交所只提供最新一天，按运行日累积"""
    if not USE_SZSE:
        return {}
    wanted = {x["code"] for x in SZSE_LIST}
    out = {}
    try:
        df = ak.fund_etf_scale_szse()
        df = df[df["基金代码"].astype(str).isin(wanted)]
        for _, r in df.iterrows():
            code = str(r["基金代码"]).zfill(6)
            share = pd.to_numeric(r["基金份额"], errors="coerce")
            if pd.notna(share) and share > 0:
                out.setdefault(code, {})[latest_date] = float(share)
    except Exception as e:
        print(f"[份额] 深交所失败：{e}")
    return out


def fetch_close(sina_code, dates):
    """新浪日线收盘价，返回 {date: close}"""
    try:
        df = ak.fund_etf_hist_sina(symbol=sina_code)
    except Exception as e:
        print(f"[价格] {sina_code} 失败：{e}")
        return {}
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y%m%d")
    want = set(dates)
    return {
        r["date"]: float(r["close"])
        for _, r in df[df["date"].isin(want)].iterrows()
        if float(r["close"]) > 0
    }


def main():
    history = load_existing()
    done = {(h["code"], h["date"]) for h in history}

    candidates = trading_days(BACKFILL_DAYS)
    shares_sse = fetch_shares_sse(candidates)

    all_meta = {x["code"]: x for x in ETF_LIST}
    all_meta.update({x["code"]: x for x in SZSE_LIST})

    all_dates = set()
    for m in shares_sse.values():
        all_dates.update(m.keys())
    latest_date = max(all_dates) if all_dates else datetime.now().strftime("%Y%m%d")

    shares_szse = fetch_shares_szse(latest_date)
    shares = {**shares_sse}
    for code, m in shares_szse.items():
        shares.setdefault(code, {}).update(m)

    new_rows = 0
    for code, date_map in shares.items():
        meta = all_meta.get(code)
        if not meta:
            continue
        dates = sorted(date_map.keys())
        closes = fetch_close(meta["sina"], dates)
        for d in dates:
            if (code, d) in done:
                continue
            share = date_map[d]
            close = closes.get(d)
            if close is None:
                continue
            history.append(
                {
                    "code": code,
                    "name": meta["name"],
                    "date": d,
                    "share": round(share / 1e8, 4),  # 份 -> 亿份
                    "close": round(close, 4),
                }
            )
            done.add((code, d))
            new_rows += 1

    history.sort(key=lambda x: (x["date"], x["code"]))
    # 控制体积：每只保留最近 800 条
    keep = {}
    for h in history:
        keep.setdefault(h["code"], []).append(h)
    history = []
    for code, rows in keep.items():
        history.extend(rows[-800:])
    history.sort(key=lambda x: (x["date"], x["code"]))

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=1)

    payload = {
        "updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "data": history,
    }
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        f.write("window.ETF_DATA = ")
        json.dump(payload, f, ensure_ascii=False)
        f.write(";\n")

    print(f"完成：新增 {new_rows} 条，累计 {len(history)} 条，最新日期 {latest_date}")


if __name__ == "__main__":
    main()