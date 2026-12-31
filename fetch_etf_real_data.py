"""
fetch_etf_real_data.py
零第三方重依赖（仅使用 Python 标准库）的真实 ETF 份额与 A 股指数抓取脚本。
适用于 GitHub Actions 与本地任意 Python 3.9+ 环境。

数据源：
1. 东方财富 push2his K 线（主）/ 腾讯财经 proxy K 线（备）：
   5 大 A 股核心指数（含上证指数）& 7 只 ETF 自 2005 至今/成立以来真实日线（不复权 + 后复权）
2. 天天基金 F10 规模变动(gmbd)：7 只 ETF 成立以来全部真实季报份额(亿份)与净资产(亿元)
3. 上交所官方 ETF 规模接口：6 只沪市 ETF 2024 至今月度 + 近 15 个交易日逐日官方披露份额
4. 腾讯财经实时快照：全部 7 只 ETF（含深市 159915）最新交易日精确份额与总规模
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BJT = timezone(timedelta(hours=8))
START_DATE = "2005-01-01"
OUTPUT_PATH = Path(__file__).resolve().parent / "etf_data.json"

ETF_LIST = [
    # 沪深300（四大金刚全齐）
    {"code": "510300", "name": "沪深300ETF 华泰柏瑞", "market": "sh", "group": "沪深300", "color": "#2563eb"},
    {"code": "510310", "name": "沪深300ETF 易方达", "market": "sh", "group": "沪深300", "color": "#0ea5e9"},
    {"code": "510330", "name": "沪深300ETF 华夏", "market": "sh", "group": "沪深300", "color": "#1d4ed8"},
    {"code": "159919", "name": "沪深300ETF 嘉实", "market": "sz", "group": "沪深300", "color": "#3b82f6"},
    # 上证50 & 上证180
    {"code": "510050", "name": "上证50ETF 华夏", "market": "sh", "group": "上证宽基", "color": "#d97706"},
    {"code": "510180", "name": "上证180ETF 华安", "market": "sh", "group": "上证宽基", "color": "#b45309"},
    # 中证500（3只全齐）
    {"code": "510500", "name": "中证500ETF 南方", "market": "sh", "group": "中证500", "color": "#059669"},
    {"code": "159922", "name": "中证500ETF 嘉实", "market": "sz", "group": "中证500", "color": "#10b981"},
    {"code": "512500", "name": "中证500ETF 华夏", "market": "sh", "group": "中证500", "color": "#047857"},
    # 中证1000（3大主力）
    {"code": "512100", "name": "中证1000ETF 南方", "market": "sh", "group": "中证1000", "color": "#7c3aed"},
    {"code": "560010", "name": "中证1000ETF 广发", "market": "sh", "group": "中证1000", "color": "#8b5cf6"},
    {"code": "159845", "name": "中证1000ETF 华夏", "market": "sz", "group": "中证1000", "color": "#6d28d9"},
    # 创业板（2大主力）
    {"code": "159915", "name": "创业板ETF 易方达", "market": "sz", "group": "创业板", "color": "#dc2626"},
    {"code": "159952", "name": "创业板ETF 广发", "market": "sz", "group": "创业板", "color": "#ef4444"},
    # 科创50（2大主力）
    {"code": "588000", "name": "科创50ETF 华夏", "market": "sh", "group": "科创50", "color": "#0891b2"},
    {"code": "588080", "name": "科创50ETF 易方达", "market": "sh", "group": "科创50", "color": "#06b6d4"},
]

INDEX_LIST = [
    {"symbol": "sh000001", "name": "上证指数", "color": "#475569"},
    {"symbol": "sh000300", "name": "沪深300", "color": "#1e293b"},
    {"symbol": "sh000016", "name": "上证50", "color": "#b45309"},
    {"symbol": "sz399006", "name": "创业板指", "color": "#be123c"},
    {"symbol": "sh000688", "name": "科创50", "color": "#0e7490"},
    {"symbol": "sh000905", "name": "中证500", "color": "#047857"},
]

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def fetch_text(url: str, referer: str = "", timeout: int = 15, retries: int = 3, encoding: str = "utf-8") -> str:
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
            return data.decode(encoding, errors="replace")
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retries:
                time.sleep(0.5 * attempt)
    raise RuntimeError(f"请求失败 ({retries} 次重试后): {url} -> {last_err}")


def fetch_eastmoney_kline(symbol: str, end: str, fqt: int = 0) -> tuple[list[str], list[float]]:
    mkt = "1" if symbol.startswith("sh") else "0"
    code = symbol[2:]
    url = (
        "https://push2his.eastmoney.com/api/qt/stock/kline/get"
        f"?secid={mkt}.{code}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f53"
        f"&klt=101&fqt={fqt}&beg={START_DATE.replace('-', '')}&end={end.replace('-', '')}"
    )
    raw = fetch_text(url, referer="https://quote.eastmoney.com/", timeout=15, retries=2)
    payload = json.loads(raw)
    klines = (payload.get("data") or {}).get("klines") or []
    if not klines:
        raise RuntimeError(f"EastMoney 返回空数据: {symbol} (fqt={fqt})")
    dates: list[str] = []
    closes: list[float] = []
    for line in klines:
        parts = line.split(",")
        if len(parts) >= 2:
            dates.append(parts[0])
            closes.append(round(float(parts[1]), 4))
    return dates, closes


def fetch_tencent_proxy_kline(symbol: str, end: str, adjust: str = "") -> tuple[list[str], list[float]]:
    start_year = int(START_DATE[:4])
    end_year = int(end[:4])
    merged: dict[str, float] = {}
    for y in range(start_year, end_year + 1, 2):
        seg_start = START_DATE if y == start_year else f"{y}-01-01"
        seg_end_year = min(y + 1, end_year)
        seg_end = end if seg_end_year == end_year else f"{seg_end_year}-12-31"
        url = (
            "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
            f"?param={symbol},day,{seg_start},{seg_end},640,{adjust}"
        )
        raw = fetch_text(url, referer="https://gu.qq.com/", timeout=15, retries=2)
        payload = json.loads(raw)
        node = (payload.get("data") or {}).get(symbol) or {}
        rows = node.get("hfqday") if adjust == "hfq" and node.get("hfqday") else node.get("day") or []
        for r in rows:
            d = str(r[0])
            if START_DATE <= d <= end:
                merged[d] = round(float(r[2]), 4)
    dates = sorted(merged.keys())
    return dates, [merged[d] for d in dates]


def fetch_kline(symbol: str, end: str, mode: str = "raw") -> tuple[list[str], list[float]]:
    fqt = 2 if mode == "hfq" else 0
    try:
        dates, closes = fetch_eastmoney_kline(symbol, end, fqt=fqt)
        if dates:
            return dates, closes
    except Exception as exc:  # noqa: BLE001
        print(f"    [INFO] EastMoney ({symbol}/{mode}) 回退至腾讯接口: {exc}", file=sys.stderr)
    return fetch_tencent_proxy_kline(symbol, end, adjust="hfq" if mode == "hfq" else "")


def fetch_gmbd_history(code: str) -> list[dict]:
    url = f"https://fundf10.eastmoney.com/FundArchivesDatas.aspx?type=gmbd&code={code}"
    raw = fetch_text(url, referer=f"https://fundf10.eastmoney.com/gmbd_{code}.html")
    pattern = re.compile(
        r"<tr><td>(\d{4}-\d{2}-\d{2})</td><td[^>]*>([^<]*)</td>"
        r"<td[^>]*>([^<]*)</td><td[^>]*>([^<]*)</td><td[^>]*>([^<]*)</td>"
    )
    items: list[dict] = []
    for m in pattern.finditer(raw):
        d = m.group(1)
        if d < "2004-01-01":
            continue
        share_str = m.group(4).replace(",", "").strip()
        aum_str = m.group(5).replace(",", "").strip()
        try:
            shares_yi = round(float(share_str), 2)
        except ValueError:
            continue
        if shares_yi <= 0:
            continue
        try:
            aum_yi: float | None = round(float(aum_str), 2)
            if aum_yi <= 0:
                aum_yi = None
        except ValueError:
            aum_yi = None
        items.append({"date": d, "shares_yi": shares_yi, "aum_yi": aum_yi, "source": "基金季报"})
    items.sort(key=lambda x: x["date"])
    return items


def fetch_latest_snapshots() -> dict[str, dict]:
    symbols = ",".join(f"{e['market']}{e['code']}" for e in ETF_LIST)
    raw = fetch_text(f"https://qt.gtimg.cn/q={symbols}", referer="https://gu.qq.com/", encoding="gbk")
    out: dict[str, dict] = {}
    for line in raw.splitlines():
        m = re.search(r'v_(\w{2})(\d{6})="([^"]+)"', line)
        if not m:
            continue
        code = m.group(2)
        f = m.group(3).split("~")
        if len(f) < 73:
            continue
        dt_raw = f[30]
        date_fmt = f"{dt_raw[:4]}-{dt_raw[4:6]}-{dt_raw[6:8]}" if len(dt_raw) >= 8 else ""
        try:
            price = round(float(f[3]), 4)
        except ValueError:
            price = 0.0
        try:
            pct = round(float(f[32]), 2)
        except ValueError:
            pct = 0.0
        try:
            aum_yi: float | None = round(float(f[45]), 2) if f[45] else None
        except ValueError:
            aum_yi = None
        try:
            shares_yi = round(float(f[72]) / 1e8, 2) if f[72] else 0.0
        except ValueError:
            shares_yi = 0.0
        out[code] = {
            "date": date_fmt,
            "price": price,
            "pct": pct,
            "shares_yi": shares_yi,
            "aum_yi": aum_yi,
        }
    return out


def fetch_sse_daily_scale(stat_date: str, target_codes: set[str]) -> dict[str, float]:
    url = (
        "https://query.sse.com.cn/commonQuery.do"
        f"?sqlId=COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L&STAT_DATE={stat_date}"
    )
    try:
        raw = fetch_text(url, referer="https://www.sse.com.cn/", timeout=12, retries=2)
        payload = json.loads(raw)
        res: dict[str, float] = {}
        for row in payload.get("result") or []:
            code = str(row.get("SEC_CODE", ""))
            if code in target_codes:
                vol_wan = float(row.get("TOT_VOL") or 0)
                if vol_wan > 0:
                    res[code] = round(vol_wan / 10000.0, 2)
        return res
    except Exception as exc:  # noqa: BLE001
        print(f"    [WARN] 上交所 {stat_date} 份额拉取跳过: {exc}", file=sys.stderr)
        return {}


def main() -> int:
    now_bjt = datetime.now(BJT)
    end_date = now_bjt.strftime("%Y-%m-%d")

    print(f"=== 1/4 抓取 {len(INDEX_LIST)} 大 A股核心指数历史日线 ({START_DATE} -> {end_date}) ===")
    indices_out: dict[str, dict] = {}
    for idx in INDEX_LIST:
        dates, closes = fetch_kline(idx["symbol"], end_date, mode="raw")
        if len(dates) < 1000:
            raise RuntimeError(f"指数 {idx['symbol']} 数据异常，仅 {len(dates)} 条")
        indices_out[idx["symbol"]] = {
            "symbol": idx["symbol"],
            "name": idx["name"],
            "color": idx["color"],
            "dates": dates,
            "close": [round(x, 2) for x in closes],
        }
        print(f"  -> {idx['name']} ({idx['symbol']}): {len(dates)} 日 ({dates[0]} ~ {dates[-1]})")

    trading_dates = indices_out["sh000001"]["dates"]
    latest_trading_date = trading_dates[-1]

    print(f"\n=== 2/4 抓取 {len(ETF_LIST)} 只 ETF 最新交易日实时精确份额快照 ===")
    latest_snaps = fetch_latest_snapshots()
    for etf in ETF_LIST:
        snap = latest_snaps.get(etf["code"], {})
        print(
            f"  -> {etf['code']} {etf['name']}: 日期={snap.get('date')} "
            f"价格={snap.get('price')} 涨跌={snap.get('pct')}% "
            f"份额={snap.get('shares_yi')}亿份 规模={snap.get('aum_yi')}亿元"
        )

    print("\n=== 3/4 抓取上交所官方历史份额采样（2024至今月度 + 近15交易日） ===")
    sse_codes = {e["code"] for e in ETF_LIST if e["market"] == "sh"}
    month_ends: dict[str, str] = {}
    for d in trading_dates:
        if d >= "2024-01-01":
            month_ends[d[:7]] = d
    sample_dates = sorted(set(month_ends.values()) | set(trading_dates[-15:]))
    sse_hist: dict[str, dict[str, float]] = {c: {} for c in sse_codes}
    for i, sd in enumerate(sample_dates, 1):
        day_map = fetch_sse_daily_scale(sd, sse_codes)
        for c, val in day_map.items():
            sse_hist[c][sd] = val
        if i % 10 == 0 or i == len(sample_dates):
            print(f"  -> 进度 {i}/{len(sample_dates)} ({sd} 命中 {len(day_map)} 只)")

    print(f"\n=== 4/4 抓取 {len(ETF_LIST)} 只 ETF 全历史日线 + 天天基金成立以来季报份额并融合 ===")
    etfs_out: dict[str, dict] = {}
    for etf in ETF_LIST:
        code = etf["code"]
        symbol = f"{etf['market']}{code}"
        dates, closes = fetch_kline(symbol, end_date, mode="raw")
        hfq_dates, hfq_closes = fetch_kline(symbol, end_date, mode="hfq")
        if len(dates) < 100:
            raise RuntimeError(f"ETF {code} 行情异常，仅 {len(dates)} 条")
        raw_map = dict(zip(dates, closes))
        hfq_map = dict(zip(hfq_dates, hfq_closes))

        obs_map: dict[str, dict] = {}
        try:
            for item in fetch_gmbd_history(code):
                obs_map[item["date"]] = item
        except Exception as exc:  # noqa: BLE001
            print(f"  [WARN] {code} 季报 gmbd 抓取失败: {exc}", file=sys.stderr)

        if etf["market"] == "sh":
            for sd, sh_yi in sorted(sse_hist.get(code, {}).items()):
                px = raw_map.get(sd)
                obs_map[sd] = {
                    "date": sd,
                    "shares_yi": sh_yi,
                    "aum_yi": round(sh_yi * px, 2) if px else None,
                    "source": "上交所披露",
                }

        snap = latest_snaps.get(code)
        if snap and snap.get("shares_yi", 0) > 0:
            snap_date = snap["date"] or latest_trading_date
            obs_map[snap_date] = {
                "date": snap_date,
                "shares_yi": snap["shares_yi"],
                "aum_yi": snap["aum_yi"] or round(snap["shares_yi"] * snap["price"], 2),
                "source": "上交所/腾讯快照" if etf["market"] == "sh" else "深交所/腾讯快照",
            }

        share_points = [obs_map[k] for k in sorted(obs_map.keys())]
        if not share_points:
            raise RuntimeError(f"ETF {code} 未能获取到任何真实份额数据")

        aligned_shares: list[float | None] = []
        aligned_aum: list[float | None] = []
        ptr = 0
        cur_share: float | None = None
        cur_aum: float | None = None
        for d in dates:
            while ptr < len(share_points) and share_points[ptr]["date"] <= d:
                cur_share = share_points[ptr]["shares_yi"]
                if share_points[ptr]["aum_yi"] is not None:
                    cur_aum = share_points[ptr]["aum_yi"]
                ptr += 1
            aligned_shares.append(cur_share)
            aligned_aum.append(cur_aum)

        last_pt = share_points[-1]
        etfs_out[code] = {
            "code": code,
            "name": etf["name"],
            "market": etf["market"],
            "group": etf["group"],
            "color": etf["color"],
            "dates": dates,
            "close": closes,
            "hfq_close": [hfq_map.get(d, raw_map[d]) for d in dates],
            "latest_price": snap["price"] if snap and snap.get("price", 0) > 0 else closes[-1],
            "latest_pct": snap["pct"] if snap else 0.0,
            "latest_share_yi": last_pt["shares_yi"],
            "latest_aum_yi": last_pt["aum_yi"] or 0.0,
            "latest_share_date": last_pt["date"],
            "share_points_count": len(share_points),
            "share_points": share_points,
            "shares": aligned_shares,
            "aum": aligned_aum,
        }
        print(
            f"  -> {code} {etf['name']}: 行情 {len(dates)} 日 ({dates[0]} ~ {dates[-1]}) | "
            f"份额观测点 {len(share_points)} 个 (最早 {share_points[0]['date']} -> 最新 {last_pt['date']}: {last_pt['shares_yi']} 亿份)"
        )

    output = {
        "updated_at": now_bjt.strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": "Asia/Shanghai (UTC+8)",
        "data_as_of": latest_trading_date,
        "source": "东方财富 / 腾讯财经 / 上交所官方披露 / 天天基金F10季报",
        "indices": indices_out,
        "etfs": etfs_out,
    }
    OUTPUT_PATH.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    size_kb = OUTPUT_PATH.stat().st_size / 1024
    print(f"\n✅ 真实数据抓取完成！写入 {OUTPUT_PATH} ({size_kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
