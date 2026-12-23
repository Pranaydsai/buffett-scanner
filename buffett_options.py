"""
buffett_options.py - find liquid, defined-risk NSE stock-option trades on companies the Buffett scanner likes.

DATA (official): NSE's end-of-day F&O Bhavcopy (UDiFF format). It lists every option contract with close
price, volume, open interest, underlying price and market lot, so premiums, expiries and lot sizes all come
from NSE itself. It has NO bid/ask and NO implied volatility, so:
    * implied volatility and the Greeks are computed here with Black-Scholes-Merton (stock options on NSE
      are European style), and
    * you must check the live bid-ask on your broker / NSE option chain before placing any order.

STRATEGIES (all prefer defined risk; the scanner never proposes naked option buying or naked selling):
    BULL PUT SPREAD  (credit)  - get paid to wait; best when the stock is at/near its buy zone.
    BULL CALL SPREAD (debit)   - cheap upside; best when implied volatility is low versus history.
    BUFFETT PUT      (cash-secured, optional) - sell a put at a price you'd be happy to own the stock.
                                 NOT defined-risk (you may have to buy the shares), so it is off by default.

HONEST LIMITS: option prices are fair on average (risk-neutral), so there is no free lunch. Any edge has to come
from (1) the Buffett stock selection, (2) choosing the cheaper side of volatility, (3) keeping costs low and
(4) limiting position size. SEBI's FY26 study found 87.7% of individual option traders lost money.
"""
import datetime as dt
import io
import math
import urllib.error
import urllib.request
import zipfile

import numpy as np
import pandas as pd

# =============================================================================== Black-Scholes-Merton


def ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def npdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _d12(S, K, T, r, sig, q):
    v = sig * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sig * sig) * T) / v
    return d1, d1 - v


def bs_price(S, K, T, r, sig, kind, q=0.0):
    if T <= 0 or sig <= 0:
        return max(S - K, 0.0) if kind == "CE" else max(K - S, 0.0)
    d1, d2 = _d12(S, K, T, r, sig, q)
    if kind == "CE":
        return S * math.exp(-q * T) * ncdf(d1) - K * math.exp(-r * T) * ncdf(d2)
    return K * math.exp(-r * T) * ncdf(-d2) - S * math.exp(-q * T) * ncdf(-d1)


def greeks(S, K, T, r, sig, kind, q=0.0):
    """delta, gamma (per Rs 1 move in the stock), theta (Rs per day), vega (Rs per 1 volatility point)."""
    if T <= 0 or sig <= 0:
        d = (1.0 if S > K else 0.0) if kind == "CE" else (-1.0 if S < K else 0.0)
        return dict(delta=d, gamma=0.0, theta=0.0, vega=0.0)
    d1, d2 = _d12(S, K, T, r, sig, q)
    eqt, ert, sq, pdf = math.exp(-q * T), math.exp(-r * T), math.sqrt(T), npdf(d1)
    gamma = eqt * pdf / (S * sig * sq)
    vega = S * eqt * pdf * sq / 100.0
    if kind == "CE":
        delta = eqt * ncdf(d1)
        theta = (-S * eqt * pdf * sig / (2 * sq) - r * K * ert * ncdf(d2) + q * S * eqt * ncdf(d1)) / 365.0
    else:
        delta = eqt * (ncdf(d1) - 1.0)
        theta = (-S * eqt * pdf * sig / (2 * sq) + r * K * ert * ncdf(-d2) - q * S * eqt * ncdf(-d1)) / 365.0
    return dict(delta=delta, gamma=gamma, theta=theta, vega=vega)


def implied_vol(price, S, K, T, r, kind, q=0.0):
    """Volatility that makes Black-Scholes equal the traded price. NaN if it cannot be trusted."""
    if T <= 0 or price is None or price <= 0 or S <= 0 or K <= 0:
        return float("nan")
    fwd = S * math.exp(-q * T) - K * math.exp(-r * T)
    lower = max(fwd if kind == "CE" else -fwd, 0.0)
    if price < lower - 1e-6 or price - lower < 0.05:      # below intrinsic, or almost no time value
        return float("nan")
    lo, hi = 0.01, 3.0
    if bs_price(S, K, T, r, hi, kind, q) < price:
        return float("nan")
    for _ in range(70):
        mid = 0.5 * (lo + hi)
        if bs_price(S, K, T, r, mid, kind, q) > price:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def prob_above(S, level, T, r, sig):
    """Risk-neutral probability the stock finishes above `level` (Black-Scholes N(d2))."""
    if level <= 0:
        return 1.0
    if T <= 0 or sig <= 0 or sig != sig:
        return 1.0 if S > level else 0.0
    return ncdf((math.log(S / level) + (r - 0.5 * sig * sig) * T) / (sig * math.sqrt(T)))


def hist_vol(close, window=30):
    """Annualised volatility from daily closes (last `window` returns)."""
    c = pd.Series(close).dropna().astype(float)
    if len(c) < window + 2:
        return float("nan")
    rets = np.log(c / c.shift(1)).dropna().tail(window)
    return float(rets.std() * math.sqrt(252))


# =============================================================================== NSE F&O bhavcopy (official)

BHAV_URLS = [
    "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d}_F_0000.csv.zip",
    "https://archives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{d}_F_0000.csv.zip",
]
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept": "*/*", "Referer": "https://www.nseindia.com/"}

CANDS = {
    "type": ["FinInstrmTp", "INSTRUMENT"], "symbol": ["TckrSymb", "SYMBOL"], "expiry": ["XpryDt", "EXPIRY_DT"],
    "strike": ["StrkPric", "STRIKE_PR"], "kind": ["OptnTp", "OPTION_TYP"],
    "open": ["OpnPric", "OPEN"], "high": ["HghPric", "HIGH"], "low": ["LwPric", "LOW"],
    "close": ["ClsPric", "CLOSE"], "last": ["LastPric"], "settle": ["SttlmPric", "SETTLE_PR"],
    "underlying": ["UndrlygPric"], "volume": ["TtlTradgVol", "CONTRACTS"], "oi": ["OpnIntrst", "OPEN_INT"],
    "oi_chg": ["ChngInOpnIntrst", "CHG_IN_OI"], "lot": ["NewBrdLotQty"], "date": ["TradDt", "TIMESTAMP"],
}


def _pick(df, names):
    low = {c.lower(): c for c in df.columns}
    for n in names:
        if n.lower() in low:
            return df[low[n.lower()]]
    return None


def ist_today():
    return (dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)).date()


def parse_bhavcopy(raw):
    """NSE F&O bhavcopy (zip or csv, UDiFF or legacy) -> tidy table of STOCK OPTION contracts."""
    if raw[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(raw))
        raw = z.read(z.namelist()[0])
    df = pd.read_csv(io.BytesIO(raw))
    df.columns = [c.strip() for c in df.columns]
    col = {k: _pick(df, v) for k, v in CANDS.items()}
    for must in ("type", "symbol", "expiry", "strike", "kind", "close"):
        if col[must] is None:
            raise ValueError(f"Not an NSE F&O bhavcopy: no column like {CANDS[must]}. Columns found: {list(df.columns)[:12]}")
    out = pd.DataFrame({k: v.values for k, v in col.items() if v is not None})
    out["type"] = out["type"].astype(str).str.strip().str.upper()
    out = out[out["type"].isin(["STO", "OPTSTK"])].copy()
    out["kind"] = out["kind"].astype(str).str.strip().str.upper()
    out = out[out["kind"].isin(["CE", "PE"])]
    out["symbol"] = out["symbol"].astype(str).str.strip().str.upper()
    out["expiry"] = pd.to_datetime(out["expiry"], errors="coerce")
    out["date"] = pd.to_datetime(out["date"], errors="coerce") if "date" in out else pd.NaT
    for c in ("strike", "open", "high", "low", "close", "last", "settle", "underlying", "volume", "oi", "oi_chg", "lot"):
        out[c] = pd.to_numeric(out[c], errors="coerce") if c in out else np.nan
    out = out.dropna(subset=["expiry", "strike", "close"])
    if out.empty:
        raise ValueError("The file has no stock-option rows.")
    out["lot"] = out["lot"].fillna(1.0).replace(0, 1.0)
    # volumes / open interest may be in units or in lots: if (nearly) all are multiples of the lot, they are units
    for c in ("volume", "oi", "oi_chg"):
        v, lot = out[c].fillna(0.0), out["lot"]
        nz = v != 0
        units = bool(nz.any()) and float(((v[nz] % lot[nz]) == 0).mean()) > 0.95 and (lot > 1).any()
        out[c + "_lots"] = v / lot if units else v
    out["date"] = out["date"].fillna(pd.Timestamp(ist_today()))
    return out.reset_index(drop=True)


def download_bhavcopy(max_back=8, today=None):
    """Latest available official F&O bhavcopy -> (table, trade_date, url). Raises RuntimeError if NSE blocks us."""
    today = today or ist_today()
    errs, blocked = [], 0
    for back in range(max_back + 1):
        d = today - dt.timedelta(days=back)
        if d.weekday() >= 5:
            continue
        for tpl in BHAV_URLS:
            url = tpl.format(d=d.strftime("%Y%m%d"))
            try:
                req = urllib.request.Request(url, headers=UA)
                with urllib.request.urlopen(req, timeout=15) as r:
                    return parse_bhavcopy(r.read()), d, url
            except urllib.error.HTTPError as e:
                errs.append(f"{d}: HTTP {e.code}")
                if e.code != 404:                 # 404 just means that day's file is not published (holiday / too early)
                    blocked += 1
            except Exception as e:
                errs.append(f"{d}: {type(e).__name__}")
                blocked += 1
            if blocked >= 3:
                raise RuntimeError("NSE did not let the app download its F&O file (" + ", ".join(errs[:3]) + "). "
                                   "Download it from nseindia.com > Reports > Derivatives > F&O Bhavcopy and upload it below.")
    raise RuntimeError("No F&O bhavcopy found for the last few days (" + ", ".join(errs[:4]) + "). Upload the file below.")


def stock_summary(opts):
    """One row per F&O stock: lot size, underlying, near-month volume and open interest, liquidity score 0-100."""
    trade_date = opts["date"].max()
    live = opts[opts["expiry"] >= trade_date.normalize()]
    rows = []
    for sym, g in live.groupby("symbol"):
        near = g["expiry"].min()
        n = g[g["expiry"] == near]
        und = g["underlying"].dropna()
        rows.append(dict(symbol=sym, lot=float(g["lot"].mode().iloc[0]), underlying=float(und.median()) if len(und) else np.nan,
                         near_expiry=near, vol_lots=float(n["volume_lots"].sum()), oi_lots=float(n["oi_lots"].sum()),
                         strikes_traded=int((n["volume_lots"] > 0).sum())))
    s = pd.DataFrame(rows)
    if s.empty:
        return s
    s["liq_score"] = (0.5 * s["vol_lots"].rank(pct=True) + 0.5 * s["oi_lots"].rank(pct=True)) * 100
    s["contract_value"] = s["lot"] * s["underlying"]
    return s.sort_values("liq_score", ascending=False).reset_index(drop=True)


def pick_expiry(opts, symbol, trade_date, min_dte=10, max_dte=50):
    exps = sorted(opts.loc[opts["symbol"] == symbol, "expiry"].unique())
    for e in exps:
        dte = (pd.Timestamp(e) - pd.Timestamp(trade_date).normalize()).days
        if min_dte <= dte <= max_dte:
            return pd.Timestamp(e)
    return None


def chain_frame(opts, symbol, expiry, S, T, r, q=0.0):
    sub = opts[(opts["symbol"] == symbol) & (opts["expiry"] == expiry)]
    out = {}
    for kind, tag in (("CE", "c"), ("PE", "p")):
        k = sub[sub["kind"] == kind].set_index("strike")
        out[tag] = k
    strikes = sorted(set(out["c"].index) | set(out["p"].index))
    rows = []
    for K in strikes:
        row = {"strike": float(K)}
        for kind, tag in (("CE", "c"), ("PE", "p")):
            k = out[tag]
            if K in k.index:
                x = k.loc[K]
                x = x.iloc[0] if isinstance(x, pd.DataFrame) else x
                px = float(x["close"]) if x["close"] and x["close"] > 0 else float(x.get("settle", np.nan))
                row.update({f"{tag}_px": px, f"{tag}_vol": float(x["volume_lots"]), f"{tag}_oi": float(x["oi_lots"]),
                            f"{tag}_iv": implied_vol(px, S, float(K), T, r, kind, q)})
            else:
                row.update({f"{tag}_px": np.nan, f"{tag}_vol": 0.0, f"{tag}_oi": 0.0, f"{tag}_iv": np.nan})
        rows.append(row)
    return pd.DataFrame(rows)


# =============================================================================== costs, levels, payoff


def est_costs(legs, lot, brokerage_per_order=20.0, stt=0.0015, txn=0.0004):
    """Rough round-trip cost in Rs per lot-trade: brokerage + STT on option sales + exchange charges + GST.
    STT 0.15% of premium on option sales (NSE, from 1 Apr 2026). Exit prices assumed equal to entry (estimate)."""
    prem = sum(l["price"] for l in legs) * lot                      # both legs, one way
    sell_prem = sum(l["price"] for l in legs if l["action"] == "SELL") * lot + \
        sum(l["price"] for l in legs if l["action"] == "BUY") * lot   # short sold at entry, long sold at exit
    brokerage = brokerage_per_order * len(legs) * 2
    txn_chg = txn * prem * 2
    return round(brokerage + stt * sell_prem + txn_chg + 0.18 * (brokerage + txn_chg), 0)


def _leg_value(leg, S, T, r):
    return bs_price(S, leg["strike"], T, r, leg["iv"], leg["kind"])


def position_value(legs, S, T, r):
    """Value per share of the spread (what you'd pay to buy it / receive to sell it)."""
    return sum((1 if l["action"] == "BUY" else -1) * _leg_value(l, S, T, r) for l in legs)


def solve_level(legs, target_value, S0, T, r, increasing):
    """Stock price at which position_value == target_value (bisection). NaN if not reachable within +-45%."""
    lo, hi = S0 * 0.55, S0 * 1.45
    f = lambda s: position_value(legs, s, T, r) - target_value
    flo, fhi = f(lo), f(hi)
    if flo * fhi > 0:
        return float("nan")
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        fm = f(mid)
        if (fm > 0) == increasing:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def payoff_curve(idea, points=81):
    S0, lot = idea["S"], idea["lot"]
    xs = np.linspace(S0 * 0.8, S0 * 1.2, points)
    exp_pl, mid_pl = [], []
    T_mid = max(idea["T"] / 2.0, 1e-4)
    for s in xs:
        a = b = 0.0
        for l in idea["legs"]:
            sign = 1 if l["action"] == "BUY" else -1
            intrinsic = max(s - l["strike"], 0.0) if l["kind"] == "CE" else max(l["strike"] - s, 0.0)
            a += sign * (intrinsic - l["price"])
            b += sign * (bs_price(s, l["strike"], T_mid, idea["r"], l["iv"], l["kind"]) - l["price"])
        exp_pl.append(a * lot)
        mid_pl.append(b * lot)
    return pd.DataFrame({"At expiry (₹ per lot)": exp_pl, "Halfway to expiry (₹ per lot, estimate)": mid_pl},
                        index=pd.Index(np.round(xs, 1), name="Stock price at that time"))


# =============================================================================== timeline (when might the target be hit?)


def _erf(x):
    s_ = np.sign(x)
    x = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * x)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-x * x)
    return s_ * y


def _ndtr(x):
    return 0.5 * (1.0 + _erf(x / np.sqrt(2.0)))


def bs_vec(S, K, T, r, sig, kind):
    sd = sig * np.sqrt(T)
    d1 = (np.log(S / K) + (r + 0.5 * sig * sig) * T) / sd
    d2 = d1 - sd
    if kind == "CE":
        return S * _ndtr(d1) - K * np.exp(-r * T) * _ndtr(d2)
    return K * np.exp(-r * T) * _ndtr(-d2) - S * _ndtr(-d1)


def _spread_price(idea, S, T):
    """Price of the spread: what you would pay to buy a credit spread back, or receive to sell a debit spread."""
    val = 0.0
    for l in idea["legs"]:
        v = bs_vec(S, l["strike"], T, idea["r"], l["iv"], l["kind"])
        val = val + (v if l["action"] == "BUY" else -v)
    return val if idea["strategy"] == "bull_call" else -val


def simulate_timeline(idea, n=3000, seed=11):
    """Monte-Carlo estimate of WHEN the target (or the stop-loss) is touched, up to the planned time exit.
    The stock follows a random walk with volatility = average of implied and recent real volatility; the spread is
    re-priced every trading day with Black-Scholes, so time decay is included. Weekends are skipped (holidays are not).
    This is a model estimate, not a forecast."""
    days = pd.bdate_range(idea["trade_date"] + pd.Timedelta(days=1), idea["time_exit"])
    if len(days) == 0:
        return None
    hv = idea.get("hv")
    sigma = 0.5 * (idea["iv"] + hv) if hv is not None and hv == hv and hv > 0 else idea["iv"]
    elapsed = np.array([(d - idea["trade_date"]).days for d in days], dtype=float)
    steps = np.diff(np.concatenate([[0.0], elapsed])) / 365.0
    rng = np.random.default_rng(seed)
    z = rng.standard_normal((n, len(days)))
    S = idea["S"] * np.exp(np.cumsum((idea["r"] - 0.5 * sigma ** 2) * steps + sigma * np.sqrt(steps) * z, axis=1))
    T_rem = np.maximum(idea["T"] - elapsed / 365.0, 1.0 / 365.0)
    price = _spread_price(idea, S, T_rem[None, :])
    D = len(days)
    if idea["strategy"] == "bull_call":
        hit_t, hit_s = price >= idea["target_price"], price <= idea["sl_price"]
    else:
        hit_t, hit_s = price <= idea["target_price"], price >= idea["sl_price"]
    first_t = np.where(hit_t.any(axis=1), hit_t.argmax(axis=1), D)
    first_s = np.where(hit_s.any(axis=1), hit_s.argmax(axis=1), D)
    win = (first_t < D) & (first_t < first_s)          # target first
    lose = (first_s < D) & (first_s <= first_t)        # stop-loss first (it wins ties, to be cautious)
    cum_t = np.array([(win & (first_t <= j)).mean() for j in range(D)])
    cum_s = np.array([(lose & (first_s <= j)).mean() for j in range(D)])
    when = first_t[win]
    flat = float(_spread_price(idea, np.array([idea["S"]]), np.array([T_rem[-1]]))[0])
    credit = idea["strategy"] != "bull_call"
    flat_pct = ((idea["entry_price"] - flat) if credit else (flat - idea["entry_price"])) / idea["max_profit"] * 100.0
    q = (lambda x: days[int(round(np.percentile(when, x)))]) if len(when) else (lambda x: None)
    return dict(days=list(days), p_target_cum=cum_t, p_sl_cum=cum_s, p_target=float(win.mean()), p_sl=float(lose.mean()),
                p_none=float(1 - win.mean() - lose.mean()), eta_median=q(50), eta_q25=q(25), eta_q75=q(75),
                flat_value=flat, flat_pct_of_max=float(flat_pct), sigma=float(sigma), n=n)


# =============================================================================== idea generation

DEFAULT_PARAMS = dict(
    capital=500000.0, risk_pct=1.0, r=0.06, min_oi=200.0, min_vol=30.0, min_dte=10, max_dte=50,
    min_price=1.0, strategies=("bull_put", "bull_call"), brokerage=20.0, max_cash_pct=20.0,
    per_stock=1, min_score=0.0,
)
VERDICT_FIT = {"🟢": 100.0, "🟡": 70.0, "🟠": 30.0, "🔴": 10.0, "⚫": 0.0}
TIER_FIT = {"Wonderful": 1.0, "Good": 0.85, "Weak": 0.4}


def _leg_liq(oi, vol, p):
    return 100.0 * (0.5 * min(1.0, oi / (4 * p["min_oi"])) + 0.5 * min(1.0, vol / (4 * p["min_vol"])))


def _lin(x, a, b):
    return float(np.clip((x - a) / (b - a) * 100.0, 0, 100)) if b != a else 0.0


def _leg(action, kind, row, tag, S, T, r):
    K = float(row["strike"])
    iv = float(row[f"{tag}_iv"])
    g = greeks(S, K, T, r, iv, kind)
    return dict(action=action, kind=kind, strike=K, price=float(row[f"{tag}_px"]), iv=iv,
                oi=float(row[f"{tag}_oi"]), vol=float(row[f"{tag}_vol"]), **g)


def _finish(idea_legs, strategy, meta, stk, S, T, r, expiry, trade_date, p, hv):
    """Common metrics, entry/SL/target, sizing and score for one candidate."""
    lot = stk["lot"]
    legs = idea_legs
    sign = lambda l: 1 if l["action"] == "BUY" else -1
    net = -sum(sign(l) * l["price"] for l in legs)          # > 0 = credit received, < 0 = debit paid (per share)
    kind_credit = net > 0
    ks = sorted(l["strike"] for l in legs)
    width = (ks[-1] - ks[0]) if len(legs) == 2 else float("nan")
    short_leg = next(l for l in legs if l["action"] == "SELL") if any(l["action"] == "SELL" for l in legs) else None
    long_leg = next(l for l in legs if l["action"] == "BUY") if any(l["action"] == "BUY" for l in legs) else None
    ivs = [l["iv"] for l in legs]
    iv_avg = float(np.mean(ivs))
    dte = (expiry - pd.Timestamp(trade_date).normalize()).days

    # entry, target and stop-loss are expressed as the PRICE OF THE SPREAD (what you would pay to buy it back or
    # receive to sell it), which is how you place the exit orders with a broker
    if strategy == "bull_put":
        credit = net
        max_profit, max_loss = credit, width - credit
        be = short_leg["strike"] - credit
        rr = credit / max_loss if max_loss > 0 else float("nan")
        entry_value = credit
        tgt_val, sl_val = 0.5 * credit, 2.0 * credit          # buy the spread back at half the credit / at double
    elif strategy == "bull_call":
        debit = -net
        max_profit, max_loss = width - debit, debit
        be = long_leg["strike"] + debit
        rr = max_profit / max_loss if max_loss > 0 else float("nan")
        entry_value = debit
        tgt_val, sl_val = debit + 0.6 * (width - debit), 0.5 * debit   # sell at 60% of max profit / at half the debit
    else:                                                      # buffett_put
        prem = net
        max_profit, max_loss = prem, short_leg["strike"] - prem
        be = short_leg["strike"] - prem
        rr = float("nan")
        entry_value = prem
        tgt_val, sl_val = 0.5 * prem, 2.5 * prem

    pop = prob_above(S, be, T, r, short_leg["iv"] if short_leg else iv_avg)
    T_h = max(T - min(10, dte / 3.0) / 365.0, 1e-4)             # stock levels as if reached about 10 days from now
    sgn = 1 if strategy == "bull_call" else -1                  # value of what you HOLD: +spread (debit) or -spread (credit)
    tgt_S = solve_level(legs, sgn * tgt_val, S, T_h, r, increasing=True)
    sl_S = solve_level(legs, sgn * sl_val, S, T_h, r, increasing=True)

    time_exit = pd.Timestamp(expiry) - pd.Timedelta(days=7)
    while time_exit.weekday() >= 5:
        time_exit -= pd.Timedelta(days=1)

    # per-lot rupees
    if strategy == "buffett_put":
        loss_at_sl = (sl_val - entry_value) * lot
        cash_needed = short_leg["strike"] * lot
        by_risk = int(math.floor(p["capital"] * p["risk_pct"] / 100.0 / loss_at_sl)) if loss_at_sl > 0 else 0
        by_cash = int(math.floor(p["capital"] * p["max_cash_pct"] / 100.0 / cash_needed))
        lots = max(0, min(by_risk, by_cash))
        risk_lot = loss_at_sl
        margin_note = f"Keep about ₹{cash_needed:,.0f} per lot ready, because you may have to buy the shares (stock options are physically settled)."
    else:
        risk_lot = max_loss * lot
        lots = int(math.floor(p["capital"] * p["risk_pct"] / 100.0 / risk_lot)) if risk_lot > 0 else 0
        margin_note = ("Debit spread: the premium you pay is your maximum loss." if strategy == "bull_call" else
                       "Credit spread: your broker blocks margin close to the maximum loss. Check their margin calculator.")
    costs = est_costs(legs, lot, p["brokerage"])
    gross_profit_lot = max_profit * lot
    cost_ratio = costs / gross_profit_lot if gross_profit_lot > 0 else 1.0

    net_g = {k: sum(sign(l) * l[k] for l in legs) for k in ("delta", "gamma", "theta", "vega")}

    # ------------------------------------------------------------------ score (0-100)
    stock_liq = stk["liq_score"]
    leg_liq = min(_leg_liq(l["oi"], l["vol"], p) for l in legs)
    liq = 0.5 * stock_liq + 0.5 * leg_liq
    fit = VERDICT_FIT.get(meta["verdict"][:1], 0.0) * TIER_FIT.get(meta["tier"], 0.4)
    if strategy in ("bull_put", "buffett_put") and short_leg["strike"] <= meta["buy_below"] * 1.03:
        fit = min(100.0, fit + 15.0)
    if strategy == "bull_call" and S <= meta["fair"]:
        fit = min(100.0, fit + 10.0)
    ivhv = iv_avg / hv if hv and hv == hv and hv > 0 else float("nan")
    if ivhv == ivhv:
        edge = _lin(ivhv, 0.8, 1.3) if kind_credit else 100.0 - _lin(ivhv, 0.8, 1.3)
    else:
        edge = 50.0
    if strategy == "bull_put":
        rr_s, pop_s = _lin(rr, 0.15, 0.45), _lin(pop, 0.5, 0.85)
    elif strategy == "bull_call":
        rr_s, pop_s = _lin(rr, 0.8, 2.0), _lin(pop, 0.30, 0.60)
    else:
        yld = (entry_value / short_leg["strike"]) * 365.0 / max(dte, 1)
        rr_s, pop_s = _lin(yld, 0.06, 0.25), _lin(pop, 0.55, 0.90)
    penalty = min(20.0, max(0.0, (cost_ratio - 0.10) * 100.0))
    score = 0.30 * liq + 0.25 * fit + 0.20 * rr_s + 0.15 * pop_s + 0.10 * edge - penalty
    score = float(np.clip(score, 0, 100))

    return dict(
        symbol=stk["symbol"], name=meta["name"], strategy=strategy, expiry=pd.Timestamp(expiry), dte=dte, S=S, T=T, r=r,
        lot=lot, legs=legs, net_kind="credit" if kind_credit else "debit", net=abs(net), width=width,
        max_profit=max_profit, max_loss=max_loss, rr=rr, pop=pop, breakeven=be, iv=iv_avg, hv=hv, iv_hv=ivhv,
        entry_price=entry_value, target_price=tgt_val, sl_price=sl_val, target_S=tgt_S, sl_S=sl_S,
        time_exit=time_exit, lots=lots, risk_lot=risk_lot, margin_note=margin_note, costs=costs, cost_ratio=cost_ratio,
        greeks=net_g, score=score, parts=dict(liquidity=liq, value_fit=fit, reward_risk=rr_s, win_chance=pop_s,
                                              iv_edge=edge, cost_penalty=-penalty),
        verdict=meta["verdict"], tier=meta["tier"], quality=meta["quality"], fair=meta["fair"],
        buy_below=meta["buy_below"], exit_above=meta["exit_above"], trade_date=pd.Timestamp(trade_date),
    )


def build_ideas(opts, summary, metas, hv_map, params=None, trade_date=None):
    """metas: {symbol: dict(name, verdict, tier, quality, fair, buy_below, exit_above)}. Returns a list of idea dicts."""
    p = {**DEFAULT_PARAMS, **(params or {})}
    trade_date = pd.Timestamp(trade_date or opts["date"].max()).normalize()
    r = p["r"]
    ideas = []
    sm = summary.set_index("symbol", drop=False)
    for sym, meta in metas.items():
        if sym not in sm.index:
            continue
        stk = sm.loc[sym].to_dict()
        expiry = pick_expiry(opts, sym, trade_date, p["min_dte"], p["max_dte"])
        if expiry is None:
            continue
        S = stk["underlying"]
        if not S or S != S:
            continue
        T = (expiry - trade_date).days / 365.0
        ch = chain_frame(opts, sym, expiry, S, T, r)
        ch = ch[(ch["strike"] > S * 0.7) & (ch["strike"] < S * 1.3)].reset_index(drop=True)
        if len(ch) < 4:
            continue
        hv = hv_map.get(sym, float("nan"))
        liquid = lambda row, tag: (row[f"{tag}_px"] >= p["min_price"] and row[f"{tag}_oi"] >= p["min_oi"]
                                   and row[f"{tag}_vol"] >= p["min_vol"] and row[f"{tag}_iv"] == row[f"{tag}_iv"])
        cand = []
        rows = ch.to_dict("records")
        for i, sp in enumerate(rows):
            # ---- bull put spread: sell a put with delta about -0.15..-0.35, buy a lower put 1-4 strikes away
            if ("bull_put" in p["strategies"] or "buffett_put" in p["strategies"]) and sp["strike"] <= S and liquid(sp, "p"):
                g = greeks(S, sp["strike"], T, r, sp["p_iv"], "PE")
                if -0.36 <= g["delta"] <= -0.12:
                    if "buffett_put" in p["strategies"] and sp["strike"] <= meta["buy_below"] * 1.03:
                        cand.append(_finish([_leg("SELL", "PE", sp, "p", S, T, r)], "buffett_put", meta, stk, S, T, r,
                                            expiry, trade_date, p, hv))
                    if "bull_put" in p["strategies"]:
                        for j in range(max(0, i - 4), i):
                            lp = rows[j]
                            if not liquid(lp, "p"):
                                continue
                            cr = sp["p_px"] - lp["p_px"]
                            wd = sp["strike"] - lp["strike"]
                            if cr <= 0 or cr / wd < 0.15 or cr / wd > 0.60:
                                continue
                            cand.append(_finish([_leg("SELL", "PE", sp, "p", S, T, r), _leg("BUY", "PE", lp, "p", S, T, r)],
                                                "bull_put", meta, stk, S, T, r, expiry, trade_date, p, hv))
            # ---- bull call spread: buy a call with delta about 0.50..0.72, sell a higher call 1-4 strikes away
            if "bull_call" in p["strategies"] and liquid(sp, "c"):
                g = greeks(S, sp["strike"], T, r, sp["c_iv"], "CE")
                if 0.50 <= g["delta"] <= 0.72 and sp["strike"] <= S * 1.03:
                    for j in range(i + 1, min(len(rows), i + 5)):
                        sc = rows[j]
                        if not liquid(sc, "c"):
                            continue
                        db = sp["c_px"] - sc["c_px"]
                        wd = sc["strike"] - sp["strike"]
                        if db <= 0 or db / wd > 0.55 or db / wd < 0.15:
                            continue
                        cand.append(_finish([_leg("BUY", "CE", sp, "c", S, T, r), _leg("SELL", "CE", sc, "c", S, T, r)],
                                            "bull_call", meta, stk, S, T, r, expiry, trade_date, p, hv))
        cand = [c for c in cand if c["score"] >= p["min_score"] and c["lots"] >= 0]
        by_strategy = {}
        for c in sorted(cand, key=lambda x: -x["score"]):
            by_strategy.setdefault(c["strategy"], [])
            if len(by_strategy[c["strategy"]]) < p["per_stock"]:
                by_strategy[c["strategy"]].append(c)
        for lst in by_strategy.values():
            ideas += lst
    ideas = sorted(ideas, key=lambda x: -x["score"])
    for k, it in enumerate(ideas):
        try:
            it["timeline"] = simulate_timeline(it) if k < p.get("timeline_top", 40) else None
        except Exception:
            it["timeline"] = None
    return ideas


# =============================================================================== live NSE bid/ask (best effort)

NSE_HOME = "https://www.nseindia.com"


def fetch_nse_live(symbol, expiry):
    """Try NSE's own option-chain API for live bid/ask. Often blocked for automated access; returns
    {(strike, 'CE'|'PE'): dict(bid, ask, ltp, iv, oi, volume)} or raises."""
    import requests
    s = requests.Session()
    s.headers.update({"User-Agent": UA["User-Agent"], "Accept": "application/json, text/plain, */*",
                      "Accept-Language": "en-US,en;q=0.9", "Referer": NSE_HOME + "/option-chain"})
    s.get(NSE_HOME + "/option-chain", timeout=15)
    exp = pd.Timestamp(expiry).strftime("%d-%b-%Y")
    urls = [f"{NSE_HOME}/api/option-chain-v3?type=Equity&symbol={symbol}&expiry={exp}",
            f"{NSE_HOME}/api/option-chain-equities?symbol={symbol}"]
    last = None
    for u in urls:
        try:
            resp = s.get(u, timeout=20)
            data = resp.json()
            return parse_nse_live(data, expiry)
        except Exception as e:
            last = e
    raise RuntimeError(f"NSE did not return a live option chain ({type(last).__name__}). Check bid/ask on your broker or nseindia.com.")


def parse_nse_live(data, expiry):
    exp_ts = pd.Timestamp(expiry)
    out = {}
    for item in data["records"]["data"]:
        e = pd.to_datetime(item.get("expiryDate") or (item.get("CE") or item.get("PE") or {}).get("expiryDate"),
                           errors="coerce")
        if pd.notna(e) and e.normalize() != exp_ts.normalize():
            continue
        for kind in ("CE", "PE"):
            x = item.get(kind)
            if x:
                out[(float(item["strikePrice"]), kind)] = dict(
                    bid=x.get("bidprice"), ask=x.get("askPrice"), ltp=x.get("lastPrice"), iv=x.get("impliedVolatility"),
                    oi=x.get("openInterest"), volume=x.get("totalTradedVolume"))
    if not out:
        raise ValueError("empty option chain")
    return out
