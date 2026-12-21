"""
buffett_backtest.py - replay the scanner's rules on past data and list every trade.

How it avoids looking into the future ("point-in-time"):
  * For each fiscal year FY, the scanner only sees statements up to that year-end, and only
    AFTER the results would have been public (year-end + `lag_days`, default 90 days).
  * Those figures give a fair value, a BUY-BELOW level and an EXIT level, which stay fixed
    until the next year's results become public.
  * Signals are read from the day's CLOSE; trades happen at the NEXT trading day's OPEN.

Rules (same as the live scanner):
  ENTRY : close <= buy-below (fair value less the safety cushion), and business quality is not 'Weak'
  EXIT  : close >= exit level (fair value + premium)  |  quality turns 'Weak' at new results
          | optional stop-loss | optional maximum holding time
  OPEN  : a position still held at the end is marked at the latest close and labelled 'Open'.

Known limits (be honest with yourself about these):
  * Yahoo only gives ~4 years of annual statements, so the test window is short (about 1.5 to 3 years).
  * Survivorship bias: you test today's companies, not ones that were delisted.
  * Dividends are ignored (returns are understated a little); costs are a flat % per side.
  * Share count is today's, applied to split-adjusted prices; promoter holding is today's.
"""
import numpy as np
import pandas as pd

import buffett_core as bc

TIERS_OK = {"Good": ("Good", "Wonderful"), "Wonderful": ("Wonderful",)}


def _upto(df, cutoff):
    if df is None or getattr(df, "empty", True):
        return df
    return df[[c for c in df.columns if pd.Timestamp(c) <= cutoff]]


def build_regimes(sym, d, cfg=None, lag_days=90, min_years=2, ref_price=None):
    """One entry per fiscal year: when its numbers became public and the levels they imply."""
    fin = d.get("fin")
    if fin is None or getattr(fin, "empty", True):
        return []
    info = dict(d.get("info") or {})
    price = ref_price or info.get("currentPrice")
    shares = info.get("sharesOutstanding") or (
        info.get("marketCap") / info["currentPrice"] if info.get("marketCap") and info.get("currentPrice") else None)
    if not price or not shares:
        return []
    ni = bc._row(fin, "Net Income", "Net Income Common Stockholders")
    out = []
    for i, fy in enumerate(sorted(pd.Timestamp(x) for x in ni.index)):
        if i + 1 < min_years:
            continue
        pit = dict(
            info={**info, "currentPrice": price, "sharesOutstanding": shares, "marketCap": price * shares},
            fin=_upto(fin, fy), bs=_upto(d.get("bs"), fy), cf=_upto(d.get("cf"), fy))
        try:
            r = bc.analyze(sym, pit, cfg)
        except Exception:
            r = None
        if not r:
            continue
        out.append(dict(effective=fy + pd.Timedelta(days=lag_days), fy_end=fy, fair=r["fair"],
                        buy_below=r["buy_below"], exit_above=r["exit_above"], tier=r["tier"], quality=r["quality"]))
    return sorted(out, key=lambda x: x["effective"])


def _bench_ret(bench, d0, d1):
    if bench is None or len(bench) == 0:
        return np.nan
    b = bench["Close"]
    v0, v1 = b.asof(d0), b.asof(d1)
    return (v1 / v0 - 1) if v0 and v1 and v0 == v0 and v1 == v1 else np.nan


def _trade(sym, name, pos, exit_date, exit_px, reason, status, bench, cost):
    rg, ep = pos["rg"], pos["entry_px"]
    net = exit_px * (1 - cost) / (ep * (1 + cost)) - 1
    b = _bench_ret(bench, pos["entry_date"], exit_date)
    return {
        "Company": name, "Symbol": sym.replace(".NS", "").replace(".BO", ""),
        "Entry date": pos["entry_date"].date(), "Entry price ₹": round(float(ep), 2),
        "Fair value at entry ₹": round(float(rg["fair"]), 1),
        "Buy-below level ₹": round(float(rg["buy_below"]), 1),
        "Exit level at entry ₹": round(float(rg["exit_above"]), 1),
        "Quality at entry": rg["quality"], "Tier": rg["tier"],
        "Exit date": pd.Timestamp(exit_date).date(), "Exit price ₹": round(float(exit_px), 2),
        "Exit reason": reason, "Days held": int((pd.Timestamp(exit_date) - pos["entry_date"]).days),
        "Return % (after costs)": round(net * 100, 1),
        "Index return % (same dates)": round(b * 100, 1) if b == b else np.nan,
        "Excess %": round((net - b) * 100, 1) if b == b else np.nan,
        "Worst dip while held %": round((pos["lo"] / ep - 1) * 100, 1),
        "Best run-up %": round((pos["hi"] / ep - 1) * 100, 1),
        "Status": status,
    }


def simulate_symbol(sym, name, px, regimes, bench, p):
    """px: daily DataFrame with Open and Close (date index). Returns a list of trade dicts."""
    trades = []
    if px is None or len(px) < 30 or not regimes:
        return trades
    eff = np.array([np.datetime64(r["effective"]) for r in regimes])
    dates, opens, closes = px.index, px["Open"].values, px["Close"].values
    ok_tiers = TIERS_OK[p.get("min_tier", "Good")]
    cost, stop, max_years = p.get("cost", 0.0025), p.get("stop", 0.0), p.get("max_years", 0.0)
    pos = None
    for i in range(len(dates) - 1):
        dt, cl = dates[i], closes[i]
        k = int(np.searchsorted(eff, np.datetime64(dt), side="right")) - 1
        if k < 0:
            continue
        rg = regimes[k]
        if pos is None:
            if rg["tier"] in ok_tiers and rg["fair"] > 0 and cl <= rg["buy_below"]:
                ep = opens[i + 1]
                if ep <= rg["fair"]:          # skip if tomorrow's open gaps above fair value
                    pos = dict(entry_date=dates[i + 1], entry_px=ep, rg=rg, lo=ep, hi=ep)
            continue
        pos["lo"], pos["hi"] = min(pos["lo"], cl), max(pos["hi"], cl)
        reason = None
        if cl >= rg["exit_above"]:
            reason = "Target: price reached the exit level"
        elif rg["tier"] == "Weak":
            reason = "Quality fell to 'Weak' at new results"
        elif stop and cl <= pos["entry_px"] * (1 - stop):
            reason = "Stop-loss hit"
        elif max_years and (dt - pos["entry_date"]).days >= max_years * 365:
            reason = "Maximum holding time reached"
        if reason:
            trades.append(_trade(sym, name, pos, dates[i + 1], opens[i + 1], reason, "Closed", bench, cost))
            pos = None
    if pos is not None:
        trades.append(_trade(sym, name, pos, dates[-1], closes[-1],
                             "Still holding (marked at latest price)", "Open", bench, cost))
    return trades


def summarize(t):
    if t is None or t.empty:
        return {}
    r = t["Return % (after costs)"]
    closed = t[t["Status"] == "Closed"]
    wins, losses = r[r > 0], r[r <= 0]
    return dict(
        trades=len(t), closed=len(closed), open=len(t) - len(closed),
        win_rate=float((closed["Return % (after costs)"] > 0).mean() * 100) if len(closed) else np.nan,
        avg_return=float(r.mean()), median_return=float(r.median()),
        best=float(r.max()), worst=float(r.min()), avg_days=float(t["Days held"].mean()),
        avg_index=float(t["Index return % (same dates)"].mean()), avg_excess=float(t["Excess %"].mean()),
        beat_index=float((t["Excess %"] > 0).mean() * 100),
        profit_factor=float(wins.sum() / abs(losses.sum())) if len(losses) and losses.sum() != 0 else np.nan,
        pnl_per_lakh=float((r / 100 * 100000).sum()),
        worst_dip=float(t["Worst dip while held %"].min()),
    )


def equity_curve(t):
    """Cumulative rupee profit if you put Rs 1 lakh into every trade, by exit date."""
    if t is None or t.empty:
        return pd.DataFrame()
    x = t.sort_values("Exit date")
    out = pd.DataFrame({"Exit date": pd.to_datetime(x["Exit date"]),
                        "Cumulative profit ₹ (₹1 lakh per trade)": (x["Return % (after costs)"] / 100 * 100000).cumsum()})
    return out.set_index("Exit date")


def levels_frame(px, regimes, start, end, pad_days=60):
    """Price with the buy / fair / exit levels over a window, for charting one trade."""
    w = px.loc[pd.Timestamp(start) - pd.Timedelta(days=pad_days): pd.Timestamp(end) + pd.Timedelta(days=pad_days), ["Close"]].copy()
    eff = np.array([np.datetime64(r["effective"]) for r in regimes])
    idx = np.searchsorted(eff, w.index.values.astype("datetime64[ns]"), side="right") - 1
    for key, label in (("buy_below", "Buy-below level"), ("fair", "Fair value"), ("exit_above", "Exit level")):
        w[label] = [regimes[k][key] if k >= 0 else np.nan for k in idx]
    return w
