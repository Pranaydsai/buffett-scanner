"""
buffett_core.py  -  analysis engine for the one-click Buffett scanner (Indian stocks)

Philosophy: "It's far better to buy a wonderful company at a fair price
             than a fair company at a wonderful price."

Two models:
  * NORMAL companies  -> quality score (ROCE, debt, growth, cash) + owner-earnings DCF
  * BANKS / NBFCs     -> quality score (ROE, ROA, growth) + justified Price-to-Book value

All money shown in Rs Crore. Data comes from Yahoo Finance (via yfinance), so
numbers are only as good as that source: always cross-check with annual reports.
"""
import numpy as np
import pandas as pd

CR = 1e7  # 1 crore

DEFAULTS = dict(
    discount=0.12,        # your required yearly return
    terminal_pe=18,       # conservative PE assumed at year 10
    growth_cap=0.18,      # never assume more than 18% growth
    growth_haircut=0.8,   # use only 80% of past growth (be humble)
    years=10,
    payout=0.6,           # share of profit treated as spendable owner earnings
    mos_buy=0.25,         # buy only with 25% safety cushion
    exit_premium=0.30,    # start thinking of exit 30% above fair value
    bank_coe=0.13,        # cost of equity for banks/NBFCs
    bank_growth=0.07,     # long-run growth for banks
    bank_roe_cap=0.20,    # don't credit ROE above 20% when valuing
)

# --------------------------------------------------------------------------- helpers


def _row(df, *names):
    """First matching statement row as a date-sorted float Series."""
    if df is None or getattr(df, "empty", True):
        return pd.Series(dtype=float)
    for n in names:
        if n in df.index:
            return df.loc[n].astype(float).sort_index().dropna()
    return pd.Series(dtype=float)


def _last(s, default=np.nan):
    return float(s.iloc[-1]) if len(s) else default


def _cagr(s):
    s = s.dropna()
    if len(s) < 2 or s.iloc[0] <= 0 or s.iloc[-1] <= 0:
        return np.nan
    return (s.iloc[-1] / s.iloc[0]) ** (1 / (len(s) - 1)) - 1


def _pts(x, xs, ys):
    return 0.0 if x is None or pd.isna(x) else float(np.interp(x, xs, ys))


def _fmt_cr(x):
    return "n/a" if pd.isna(x) else f"₹{x:,.0f} Cr"


def _pct(x):
    return "n/a" if pd.isna(x) else f"{x * 100:.1f}%"


def normalize_symbol(s):
    s = s.strip().upper()
    if not s:
        return s
    return s if s.endswith((".NS", ".BO")) else s + ".NS"


# --------------------------------------------------------------------------- data


def fetch(symbol):
    """Download everything we need for one company.
    Yahoo's 'info' endpoint is often blocked on cloud servers, so every missing piece
    (price, shares, market cap, name, insider %) has a backup source."""
    import time
    import yfinance as yf  # imported here so the core can be tested offline
    last_err = None
    for attempt in range(3):
        try:
            t = yf.Ticker(symbol)
            info = {}
            try:
                info = dict(t.info or {})
            except Exception:
                pass
            fin, bs, cf = t.financials, t.balance_sheet, t.cashflow
            if fin is None or getattr(fin, "empty", True):
                raise ValueError("Yahoo returned no financial statements")

            price = info.get("currentPrice") or info.get("regularMarketPrice")
            if not price:
                try:
                    fi = t.fast_info
                    price = fi["last_price"]
                    info["fiftyTwoWeekLow"] = info.get("fiftyTwoWeekLow") or fi["year_low"]
                    info["fiftyTwoWeekHigh"] = info.get("fiftyTwoWeekHigh") or fi["year_high"]
                    info["marketCap"] = info.get("marketCap") or fi["market_cap"]
                    info["sharesOutstanding"] = info.get("sharesOutstanding") or fi["shares"]
                except Exception:
                    pass
            if not price:
                h = t.history(period="5d")
                if len(h):
                    price = float(h["Close"].iloc[-1])
            if not price:
                raise ValueError("could not get a share price")
            info["currentPrice"] = float(price)

            if not info.get("sharesOutstanding"):
                sh = _row(bs, "Ordinary Shares Number", "Share Issued")
                if len(sh):
                    info["sharesOutstanding"] = float(sh.iloc[-1])
            if not info.get("marketCap") and info.get("sharesOutstanding"):
                info["marketCap"] = info["currentPrice"] * info["sharesOutstanding"]
            if not info.get("longName"):
                try:
                    m = t.history_metadata
                    info["longName"] = m.get("longName") or m.get("shortName")
                except Exception:
                    pass
            if info.get("heldPercentInsiders") is None:
                try:
                    mh = t.major_holders
                    if mh is not None and "insidersPercentHeld" in mh.index:
                        info["heldPercentInsiders"] = float(mh.loc["insidersPercentHeld"].iloc[0])
                except Exception:
                    pass
            return dict(info=info, fin=fin, bs=bs, cf=cf)
        except Exception as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"{type(last_err).__name__}: {last_err}")


def fetch_prices(symbol, years=6):
    """Daily Open/Close history (split-adjusted, dividends not included) for backtesting."""
    import time
    import yfinance as yf
    last_err = None
    for attempt in range(3):
        try:
            h = yf.Ticker(symbol).history(period=f"{years}y", auto_adjust=False)
            if h is None or len(h) < 50:
                raise ValueError("no price history returned")
            h = h[["Open", "Close"]].copy()
            h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
            return h[~h.index.duplicated()].dropna(subset=["Open", "Close"])
        except Exception as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"{type(last_err).__name__}: {last_err}")


def yf_search(query, limit=8):
    """Look a company up by NAME on Yahoo. Returns [(symbol, name)] for NSE/BSE listings (NSE first)."""
    try:
        import yfinance as yf
        quotes = yf.Search(query, max_results=15).quotes
    except Exception:
        return []
    hits = []
    for q in quotes:
        sym = q.get("symbol", "")
        if sym.endswith((".NS", ".BO")):
            hits.append((sym, q.get("longname") or q.get("shortname") or sym))
    hits.sort(key=lambda x: 0 if x[0].endswith(".NS") else 1)
    seen, out = set(), []
    for sym, nm in hits:
        base = sym.rsplit(".", 1)[0]
        if base in seen:
            continue
        seen.add(base)
        out.append((sym, nm))
    return out[:limit]


# --------------------------------------------------------------------------- valuation


def dcf_fair_value(net_profit, growth, shares, c):
    """Value today of 10 yrs of owner earnings + exit value. Growth fades toward 6%."""
    g0 = float(np.clip(growth * c["growth_haircut"], 0, c["growth_cap"]))
    n, dr = c["years"], c["discount"]
    pat, pv = net_profit, 0.0
    for t in range(1, n + 1):
        g = g0 + (0.06 - g0) * (t - 1) / (n - 1)
        pat *= 1 + g
        pv += c["payout"] * pat / (1 + dr) ** t
    pv += pat * c["terminal_pe"] / (1 + dr) ** n
    return pv / shares


def bank_fair_value(roe, bvps, c):
    roe = min(roe, c["bank_roe_cap"])
    g, k = c["bank_growth"], c["bank_coe"]
    justified_pb = max((roe - g) / (k - g), 0.5)
    return justified_pb * bvps


# --------------------------------------------------------------------------- main analysis


def analyze(symbol, d, cfg=None, overrides=None):
    c = {**DEFAULTS, **(cfg or {})}
    ov = overrides or {}
    sens, implied = {}, None
    info, fin, bs, cf = d.get("info", {}), d.get("fin"), d.get("bs"), d.get("cf")

    price = info.get("currentPrice") or info.get("regularMarketPrice")
    mcap = info.get("marketCap")
    if not price or not mcap:
        return None
    shares = info.get("sharesOutstanding") or mcap / price

    ni = _row(fin, "Net Income", "Net Income Common Stockholders")
    rev = _row(fin, "Total Revenue", "Operating Revenue")
    gp = _row(fin, "Gross Profit")
    ebit = _row(fin, "EBIT", "Operating Income")
    opinc = _row(fin, "Operating Income", "EBIT")
    equity = _row(bs, "Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest")
    assets = _row(bs, "Total Assets")
    liab = _row(bs, "Total Liabilities Net Minority Interest")
    if liab.empty and len(assets) and len(equity):
        liab = (assets - equity).dropna()
    debt = _row(bs, "Total Debt")
    cash = _row(bs, "Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents")
    cur_liab = _row(bs, "Current Liabilities")
    intang = _row(bs, "Goodwill And Other Intangible Assets")
    ocf = _row(cf, "Operating Cash Flow", "Cash Flow From Continuing Operating Activities")
    fcf = _row(cf, "Free Cash Flow")

    if ni.empty or equity.empty or assets.empty:
        return None

    sector = info.get("sector", "") or ""
    industry = info.get("industry", "") or ""
    if sector:
        # only genuine lenders use the bank model (asset managers, exchanges, depositories use the normal model)
        is_fin = sector == "Financial Services" and any(k in industry for k in ("Bank", "Credit", "Mortgage"))
    else:
        # Yahoo gave no sector: call it a lender only if interest income dominates revenue AND it is highly leveraged
        ii = _row(fin, "Interest Income")
        lev_ = (_last(assets) / _last(equity)) if len(assets) and len(equity) and _last(equity) > 0 else 0
        is_fin = bool(len(ii) and len(rev) and _last(rev) > 0 and _last(ii) / _last(rev) >= 0.4 and lev_ >= 6)

    net_worth, tot_assets, tot_liab = _last(equity), _last(assets), _last(liab)
    roe_s = (ni / equity).dropna()
    roe_avg = float(roe_s.mean()) if len(roe_s) else np.nan
    ni_cagr, rev_cagr = _cagr(ni), _cagr(rev)
    profit_years = int((ni > 0).sum())
    insiders = (info.get("heldPercentInsiders") or np.nan)
    pe = info.get("trailingPE")
    if not pe and _last(ni) > 0:
        pe = mcap / _last(ni)
    pb = price / (net_worth / shares) if net_worth > 0 else np.nan

    checks, exit_flags = [], []

    def chk(ok, good, bad, warn=False):
        checks.append(("✅" if ok else ("⚠️" if warn else "❌"), good if ok else bad))

    # ------------------------------------------------------------------ BANK / NBFC
    if is_fin:
        roa_s = (ni / assets).dropna()
        roa_avg = float(roa_s.mean()) if len(roa_s) else np.nan
        lev = tot_assets / net_worth if net_worth > 0 else np.nan
        gnpa = ov.get("gnpa")
        # Lenders: 75 points from Yahoo-visible numbers + 25 points for asset quality (needs the NSE filing)
        q = (
            _pts(roe_avg, [0.08, 0.14, 0.20], [4, 15, 25])
            + _pts(roa_avg, [0.004, 0.01, 0.02], [2, 9, 15])
            + _pts(ni_cagr, [0.05, 0.12, 0.22], [3, 10, 15])
            + (5 if profit_years == len(ni) and len(ni) >= 3 else 2)
            + _pts(lev, [6, 10, 16], [10, 7, 2])
            + _pts(insiders, [0.1, 0.3, 0.55], [1, 2.5, 5])
        )
        # no NPA entered -> rescale the 75 visible points to 100 so lenders still rank fairly (tier is capped at 'Good')
        q = q * 100 / 75 if gnpa is None else q + _pts(gnpa, [1, 2, 3, 4, 6], [25, 20, 12, 6, 0])
        bvps = net_worth / shares
        fair = bank_fair_value(roe_avg, bvps, c)
        sens = {f"If its lasting ROE is {r * 100:.0f}%": bank_fair_value(r, bvps, {**c, "bank_roe_cap": 1.0})
                for r in (0.12, 0.16, 0.20, 0.25)}
        implied = c["bank_growth"] + (price / bvps) * (c["bank_coe"] - c["bank_growth"])
        chk(roe_avg >= 0.14, f"Earns {_pct(roe_avg)} on shareholders' money (good ≥14%)", f"Return on equity only {_pct(roe_avg)} (want ≥14%)")
        chk(roa_avg >= 0.01, f"Earns {_pct(roa_avg)} on its total assets (good ≥1%)", f"Return on assets only {_pct(roa_avg)} (want ≥1%)", warn=True)
        chk(ni_cagr >= 0.12, f"Profit growing {_pct(ni_cagr)} a year", f"Profit growth {_pct(ni_cagr)} is below 12%", warn=True)
        chk(profit_years == len(ni), "Made a profit in every year available", "Had a loss-making year")
        chk(lev <= 12, f"Leverage ₹{lev:.1f} of assets per ₹1 of own money (reasonable)", f"Leverage {lev:.1f}x is high", warn=True)
        if gnpa is None:
            checks.append(("❔", "Gross NPA (bad loans) NOT checked. Enter it from the latest NSE results filing to complete the score"))
        else:
            chk(gnpa <= 3, f"Gross NPA {gnpa:.2f}% (comfortable at ≤3%)", f"Gross NPA {gnpa:.2f}% is above 3%: asset quality is a concern", warn=gnpa <= 5)
        brand_note = "Banks/NBFCs build trust and franchise rather than product brands. Look at ROE/ROA consistency instead."
        brand = None
        if pb == pb and pb > 4 * max(roe_avg, 0.05) / 0.14:
            exit_flags.append(f"Price is {pb:.1f}x book value, rich for its returns")
        model = "Bank/NBFC model (fair value from justified Price-to-Book)"
        extra = dict(roe=roe_avg, roa=roa_avg, leverage=lev, pb=pb)
        debt_v = cash_v = np.nan
    # ------------------------------------------------------------------ NORMAL COMPANY
    else:
        ce = (assets - cur_liab).dropna() if len(cur_liab) else assets
        roce_s = (ebit / ce).dropna()
        roce_avg = float(roce_s.mean()) if len(roce_s) else np.nan
        de_s = (debt / equity).dropna() if len(debt) else pd.Series([0.0])
        de = _last(de_s, 0.0)
        opm_s = (opinc / rev).dropna()
        opm_avg, opm_last = (float(opm_s.mean()), _last(opm_s)) if len(opm_s) else (np.nan, np.nan)
        gm = float((gp / rev).dropna().mean()) if len(gp) and len(rev) else np.nan
        conv = float(ocf.sum() / ni.sum()) if len(ocf) and ni.sum() > 0 else np.nan
        q = (
            _pts(roce_avg, [0.12, 0.20, 0.30], [6, 17, 25])
            + _pts(roe_avg, [0.10, 0.18, 0.25], [2, 7, 10])
            + _pts(de, [0, 0.3, 1.0], [15, 11, 3])
            + _pts(ni_cagr, [0.05, 0.15, 0.25], [4, 13, 20])
            + _pts(opm_avg, [0.08, 0.15, 0.25], [3, 6, 8])
            + (2 if opm_last >= opm_avg - 0.01 else 0)
            + _pts(conv, [0.5, 0.8, 1.1], [0, 6, 10])
            + _pts(insiders, [0.1, 0.35, 0.65], [1, 3, 5])
            + (5 if profit_years == len(ni) and len(ni) >= 3 else 1)
        )
        growth = ni_cagr if not pd.isna(ni_cagr) else (rev_cagr if not pd.isna(rev_cagr) else 0.05)
        fair = dcf_fair_value(_last(ni), growth, shares, c) if _last(ni) > 0 else 0.0
        if _last(ni) > 0:
            sens = {f"If you need {dr * 100:.0f}% a year": dcf_fair_value(_last(ni), growth, shares, {**c, "discount": dr})
                    for dr in (0.10, 0.12, 0.14)}

        chk(roce_avg >= 0.15, f"Earns {_pct(roce_avg)} on capital employed (good ≥15%)", f"Return on capital only {_pct(roce_avg)} (want ≥15%)")
        chk(de <= 0.5, f"Low debt (₹{de:.2f} debt per ₹1 of own money)", f"Debt is {de:.2f}x equity", warn=de <= 1)
        chk(ni_cagr >= 0.10, f"Profit growing {_pct(ni_cagr)} a year", f"Profit growth {_pct(ni_cagr)} is below 10%", warn=ni_cagr >= 0.05)
        chk(profit_years == len(ni), "Made a profit in every year available", "Had a loss-making year")
        chk(conv >= 0.8, f"Cash flow backs the profit (cash/profit {conv:.2f})", f"Weak cash conversion ({conv:.2f}): profit may not be real cash", warn=conv >= 0.6)
        chk(opm_last >= opm_avg - 0.01, f"Margins holding at {_pct(opm_last)}", f"Margins slipping ({_pct(opm_last)} vs {_pct(opm_avg)} average)", warn=True)
        chk(insiders >= 0.35, f"Promoters/insiders own {_pct(insiders)}: skin in the game", f"Insider holding only {_pct(insiders)}", warn=True)

        # brand / moat strength (a PROXY, not a valuation)
        intang_share = (_last(intang, 0.0) / tot_assets) if tot_assets else 0
        brand = (
            _pts(gm, [0.20, 0.40, 0.60], [0.5, 2.5, 4])
            + _pts(roce_avg, [0.15, 0.25, 0.40], [0.5, 2, 3])
            + (2 if (len(opm_s) > 2 and opm_s.max() - opm_s.min() < 0.06) else 0)
            + (1 if intang_share > 0.02 else 0)
        )
        brand = round(min(brand, 10), 1)
        brand_note = ("Brand/moat strength is a PROXY built from gross margin, return on capital, margin stability "
                      "and intangibles. It is not a formal brand valuation (like Interbrand's).")
        # exit warnings
        if len(roce_s) >= 3 and roce_s.iloc[-1] < roce_s.max() - 0.03:
            exit_flags.append("Return on capital has fallen from its peak: moat may be weakening")
        if len(de_s) >= 3 and de_s.iloc[-1] > de_s.iloc[0] + 0.3:
            exit_flags.append("Debt has been rising noticeably")
        if conv == conv and conv < 0.6:
            exit_flags.append("Profits are not turning into cash")
        if len(ni) >= 2 and ni.iloc[-1] < ni.iloc[-2]:
            exit_flags.append("Latest-year profit fell")
        if opm_last < opm_avg - 0.02:
            exit_flags.append("Operating margin is shrinking")
        model = "Normal company model (fair value from 10-year owner-earnings DCF)"
        extra = dict(roce=roce_avg, roe=roe_avg, de=de, opm=opm_last, cash_conv=conv, gross_margin=gm, pb=pb)
        debt_v, cash_v = _last(debt) if len(debt) else np.nan, _last(cash) if len(cash) else np.nan

    q = round(min(q, 100), 1)
    tier = "Wonderful" if q >= 75 else ("Good" if q >= 60 else "Weak")
    if is_fin and tier == "Wonderful" and (ov.get("gnpa") is None or ov["gnpa"] > 3):
        tier = "Good"  # a lender cannot be 'Wonderful' until bad-loan levels are confirmed at <=3%
    buy_below = fair * (1 - c["mos_buy"])
    exit_above = fair * (1 + c["exit_premium"])
    if pe and pe > 45:
        exit_flags.append(f"PE of {pe:.0f} is very high: lots of good news already priced in")
    if price > exit_above:
        exit_flags.insert(0, f"Price is {(price / fair - 1) * 100:.0f}% above fair value")

    # ------------------------------------------------------------------ verdict
    if fair <= 0:
        verdict = "⚫ AVOID: cannot value (no positive profit)"
    elif tier == "Weak":
        verdict = "⚫ AVOID: business quality not good enough"
    elif price <= buy_below:
        verdict = "🟢 BUY ZONE: " + ("wonderful business at a bargain" if tier == "Wonderful" else "good business at a bargain")
    elif price <= fair * 1.10:
        verdict = "🟡 FAIR PRICE: can accumulate slowly" if tier == "Wonderful" else "🟡 FAIR PRICE: good, but not a top-tier business"
    elif price <= exit_above:
        verdict = "🟠 FULLY VALUED: hold, do not add"
    else:
        verdict = "🔴 EXPENSIVE: consider trimming / exit"

    upside = fair / price - 1 if fair else np.nan
    premium = mcap - net_worth

    summary = (
        f"{info.get('longName') or symbol} is rated **{tier}** (quality {q}/100). "
        f"It trades at ₹{price:,.0f} against an estimated fair value of ₹{fair:,.0f}. "
        f"A comfortable buying price is ₹{buy_below:,.0f} or lower; above ₹{exit_above:,.0f} it is rich enough to consider selling. "
        f"The market values the company at {_fmt_cr(mcap / CR)} versus a net worth of {_fmt_cr(net_worth / CR)}, "
        f"so investors are paying {_fmt_cr(premium / CR)} extra for its brand, growth and future earnings."
    )

    hist = pd.DataFrame({"Revenue (₹ Cr)": rev / CR, "Net profit (₹ Cr)": ni / CR}).dropna(how="all")
    hist.index = [i.year if hasattr(i, "year") else i for i in hist.index]

    return dict(
        symbol=symbol, name=info.get("longName") or info.get("shortName") or symbol,
        sector=sector, industry=industry, model=model, is_financial=is_fin,
        price=price, fair=fair, buy_below=buy_below, exit_above=exit_above, upside=upside,
        quality=q, tier=tier, verdict=verdict,
        mcap=mcap / CR, total_assets=tot_assets / CR, total_liabilities=tot_liab / CR,
        net_worth=net_worth / CR, debt=debt_v / CR if debt_v == debt_v else np.nan,
        cash=cash_v / CR if cash_v == cash_v else np.nan, market_premium=premium / CR,
        pe=pe, pb=pb, brand_score=brand, brand_note=brand_note,
        profit_cagr=ni_cagr, revenue_cagr=rev_cagr,
        w52_low=info.get("fiftyTwoWeekLow"), w52_high=info.get("fiftyTwoWeekHigh"),
        dividend_yield=info.get("dividendYield"),
        checks=checks, exit_flags=exit_flags, summary=summary, history=hist, extra=extra,
        years_of_data=len(ni), sens=sens, implied_roe=implied, gnpa=ov.get("gnpa"),
        latest_fy=str(ni.index[-1].date()) if hasattr(ni.index[-1], "date") else str(ni.index[-1]),
        data_age_months=(pd.Timestamp.today() - ni.index[-1]).days / 30.4 if hasattr(ni.index[-1], "date") else np.nan,
    )
