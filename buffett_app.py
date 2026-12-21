"""One-click Buffett scanner UI.  Run via run_scanner.bat (Windows) or run_scanner.command (Mac)."""
import json
import os
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import streamlit as st

import buffett_backtest as bt
import buffett_core as bc
import buffett_universe as uni
import buffett_watchlist as wl

st.set_page_config(page_title="Buffett Scanner India", page_icon="🏛️", layout="wide", initial_sidebar_state="collapsed")

for _k in ("WL_GITHUB_TOKEN", "WL_GITHUB_REPO"):
    if not os.environ.get(_k):
        try:
            os.environ[_k] = str(st.secrets[_k]).strip()
        except Exception:
            pass

DEFAULT_UNIVERSE = """HINDUNILVR NESTLEIND ITC BRITANNIA DABUR COLPAL MARICO ASIANPAINT PIDILITIND BERGEPAINT
TITAN PAGEIND DMART HAVELLS POLYCAB ASTRAL TCS INFY HCLTECH PERSISTENT KPITTECH TATAELXSI
SUNPHARMA DIVISLAB ABBOTINDIA CIPLA MARUTI BAJAJ-AUTO EICHERMOT HEROMOTOCO
HDFCBANK ICICIBANK KOTAKBANK AXISBANK BAJFINANCE CHOLAFIN MUTHOOTFIN HDFCAMC CDSL SBILIFE
RELIANCE LT ULTRACEMCO BEL"""


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def load(symbol):
    return bc.fetch(symbol)


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def load_prices(symbol):
    return bc.fetch_prices(symbol)


def run_one(sym, cfg, overrides=None):
    try:
        r = bc.analyze(sym, load(sym), cfg, overrides)
        return r if r else {"error": f"{sym}: Yahoo returned too little data (price or statements missing)"}
    except Exception as e:  # keep scanning even if one company fails
        return {"error": f"{sym}: {e}"}


# ------------------------------------------------------------------ sidebar
st.sidebar.title("🏛️ Buffett Scanner")
st.sidebar.caption("Wonderful company at a fair price")
with st.sidebar.expander("Settings (optional)", expanded=True):
    req = st.slider("Your required yearly return %", 10, 18, 12)
    mos = st.slider("Safety cushion to buy %", 10, 40, 25)
    exit_p = st.slider("Exit when price is above fair value by %", 10, 60, 30)
cfg = dict(discount=req / 100, mos_buy=mos / 100, exit_premium=exit_p / 100)

st.title("🏛️ Buffett Scanner · India")


# ------------------------------------------------------------------ what to scan
@st.cache_data(ttl=24 * 3600, show_spinner=False)
def official_list(name):
    return uni.download(name)


def resolve_universe(choice, my_list, upload):
    """-> (symbols, {symbol: industry}, note)"""
    try:
        if choice.startswith("Nifty 500 (official"):
            df, url = official_list("Nifty 500")
        elif choice.startswith("Nifty 500 + Microcap"):
            a_, url = official_list("Nifty 500")
            b_, _ = official_list("Nifty Microcap 250")
            df = pd.concat([a_, b_]).drop_duplicates("Symbol")
        elif choice == "Upload an NSE index CSV":
            if upload is None:
                return [], {}, "Upload a CSV to continue."
            df, url = uni.parse_constituents(upload.getvalue()), "your uploaded file"
        else:
            raw = [x for x in my_list.replace(",", " ").split() if x.strip()]
            return [bc.normalize_symbol(x) for x in raw], {}, f"{len(raw)} companies from your own list."
        inds = list(df["Industry"]) if "Industry" in df.columns else [""] * len(df)
        syms_ = [bc.normalize_symbol(x) for x in df["Symbol"]]
        return syms_, dict(zip(syms_, inds)), f"{len(df)} companies from the official NSE list ({url})."
    except Exception as e:
        raw = DEFAULT_UNIVERSE.split()
        return ([bc.normalize_symbol(x) for x in raw], {},
                f"⚠️ Could not load the official NSE list ({e}). Using the built-in {len(raw)} large companies instead. "
                "Tip: choose 'Upload an NSE index CSV' and upload the Nifty 500 list downloaded from nseindia.com.")


with st.expander("📚 What to scan", expanded=not st.session_state.get("results")):
    choice = st.radio("Universe", ["Nifty 500 (official NSE list)", "Nifty 500 + Microcap 250 (~750)",
                                   "My own list", "Upload an NSE index CSV"], index=0)
    my_list = st.text_area("NSE symbols", DEFAULT_UNIVERSE, height=120) if choice == "My own list" else ""
    upload = st.file_uploader("NSE index CSV (columns: Company Name, Industry, Symbol, Series, ISIN Code)",
                              type="csv") if choice == "Upload an NSE index CSV" else None
    batch = st.select_slider("Companies per click (smaller = gentler on Yahoo, fewer failures)",
                             options=[50, 100, 150, 200, 300, 500], value=100)
syms, ind_map, note = resolve_universe(choice, my_list, upload)
st.caption(note)

ukey = f"{choice}|{len(syms)}"
if st.session_state.get("ukey") != ukey:   # universe changed: start fresh
    st.session_state.update(ukey=ukey, results={}, errors=[], done=set(), scanned=0)
done = st.session_state["done"]
pending = [x for x in syms if x not in done]
if not syms:
    label = "🔍 SCAN NOW"
elif not done:
    label = f"🔍 SCAN NOW ({min(batch, len(pending))} of {len(syms)} companies)"
elif pending:
    label = f"▶️ SCAN NEXT {min(batch, len(pending))}   ({len(done)} of {len(syms)} done)"
else:
    label = f"✅ All {len(syms)} companies scanned"
go = st.button(label, type="primary", use_container_width=True, disabled=not pending)
st.write("Companies are scored on business quality, then valued. 🟢 = wonderful business at a good price. "
         "Each batch takes about 1–3 minutes; click again to continue until everything is scanned.")

if go and pending:
    todo = pending[:batch]
    bar = st.progress(0.0, text="Downloading company data…")
    with ThreadPoolExecutor(max_workers=4) as ex:
        for i, (sym_, r) in enumerate(zip(todo, ex.map(lambda x: run_one(x, cfg), todo)), 1):
            bar.progress(i / len(todo), text=f"Analysed {i} of {len(todo)} in this batch")
            done.add(sym_)
            if r and "error" in r:
                st.session_state["errors"].append(r["error"])
            elif r:
                st.session_state["results"][r["symbol"]] = r
    bar.empty()
    st.session_state["scanned"] = len(done)
    st.rerun()

res = st.session_state.get("results", {})
# ------------------------------------------------------------------ watchlist auto-check
wl_items = wl.load_watchlist()
if wl_items and "wl_status" not in st.session_state:
    with st.spinner("Checking your watchlist…"):
        st.session_state["wl_status"] = wl.check(wl_items, cfg, fetcher=load)
wl_hits = [x for x in st.session_state.get("wl_status", []) if x.get("in_zone")]
if wl_hits:
    st.success("🔔 **In your buy zone right now:** " + ", ".join(
        f"{h['name']} (₹{h['price']:,.0f} ≤ ₹{h['trigger']:,.0f})" for h in wl_hits))

NAV = ["📋 Scan results", "🔎 Company report", "⭐ Watchlist", "📈 Backtest"]


def open_report(sym):
    """Jump to the Company report page for one stock."""
    st.session_state["report_sym"] = sym
    st.session_state["nav"] = NAV[1]
    r_ = st.session_state.get("results", {}).get(sym)
    st.session_state["report_pick"] = f"{r_['name']} ({sym})" if r_ else ""
    st.session_state["typed_sym"] = ""
    st.session_state["_scroll_top"] = True


def wl_do(fn, *args):
    """Run a watchlist change and show a clear error instead of crashing."""
    try:
        fn(*args)
        st.session_state.pop("wl_status", None)
        return True
    except Exception as e:
        st.error(f"Could not save the watchlist: {e}. See the storage status on the ⭐ Watchlist page.")
        return False


def _row_clicked(table_key, syms_key):
    try:
        rows = list(st.session_state[table_key]["selection"]["rows"])
    except Exception:
        rows = []
    syms_ = st.session_state.get(syms_key, [])
    if rows and rows[0] < len(syms_):
        open_report(syms_[rows[0]])


def _scan_row_clicked():
    _row_clicked("scan_table", "_shown_syms")


def _wl_row_clicked():
    _row_clicked("wl_table", "_wl_syms")


def _pick_changed():
    v = st.session_state.get("report_pick", "")
    st.session_state["report_sym"] = v.split("(")[-1].rstrip(")") if v else None


def _typed_changed():
    t = st.session_state.get("typed_sym", "").strip()
    if t:
        st.session_state["report_sym"] = bc.normalize_symbol(t)
        st.session_state["report_pick"] = ""


nav = st.radio("Go to", NAV, horizontal=True, key="nav", label_visibility="collapsed")
if st.session_state.pop("_scroll_top", False):   # after opening a report, jump to the top of the page
    _js = """<script>
    const d = window.parent.document;
    ['section.main', '[data-testid="stMain"]', '[data-testid="stAppViewContainer"]'].forEach(function (q) {
        const e = d.querySelector(q); if (e) { e.scrollTo(0, 0); }
    });
    window.parent.scrollTo(0, 0);
    </script>"""
    try:                                   # newer Streamlit
        st.iframe(_js, height=1)
    except Exception:
        try:                               # older Streamlit
            import streamlit.components.v1 as components
            components.html(_js, height=0)
        except Exception:
            pass                           # scrolling is a nicety; never break the app for it

# ------------------------------------------------------------------ tab 1
if nav == NAV[0]:
    if not res and st.session_state.get("scanned"):
        st.error(f"The scan finished but none of the {st.session_state['scanned']} companies could be loaded. "
                 "This usually means Yahoo Finance is blocking or limiting the server. Details below.")
        for e in st.session_state.get("errors", [])[:8]:
            st.code(e)
        st.info("Open **Connection test** at the bottom of this tab and send me what it shows.")
    elif not res:
        st.info("Press the red **SCAN NOW** button to begin.")
    else:
        rows = []
        for r in res.values():
            rows.append({
                "Company": r["name"], "Symbol": r["symbol"].replace(".NS", ""),
                "Industry (NSE)": ind_map.get(r["symbol"]) or r["industry"],
                "Price ₹": round(r["price"], 1), "Fair value ₹": round(r["fair"], 1),
                "Buy below ₹": round(r["buy_below"], 1), "Exit above ₹": round(r["exit_above"], 1),
                "Upside %": round(r["upside"] * 100, 0) if r["upside"] == r["upside"] else None,
                "Quality /100": r["quality"], "Verdict": r["verdict"], "Data to": r["latest_fy"],
                "_sym": r["symbol"],
            })
        df = pd.DataFrame(rows)
        order = {"🟢": 0, "🟡": 1, "🟠": 2, "🔴": 3, "⚫": 4}
        df["_o"] = df["Verdict"].str[0].map(order)
        df = df.sort_values(["_o", "Quality /100"], ascending=[True, False]).drop(columns="_o")
        buys = (df["Verdict"].str[0] == "🟢").sum()
        c1, c2, c3 = st.columns(3)
        c1.metric("Companies scanned", len(df))
        c2.metric("🟢 In buy zone", int(buys))
        c3.metric("🔴 Expensive", int((df["Verdict"].str[0] == "🔴").sum()))
        search = st.text_input("🔍 Search by company name or symbol", key="list_search", placeholder="e.g. muthoot")
        view = st.radio("Show", ["🟢🟡 Best opportunities only", "Everything scanned"], horizontal=True, key="list_view")
        shown = df[df["Verdict"].str[0].isin(["🟢", "🟡"])] if view.startswith("🟢") else df
        if search.strip():
            q_ = search.strip().lower()
            shown = shown[shown["Company"].str.lower().str.contains(q_, regex=False)
                          | shown["Symbol"].str.lower().str.contains(q_, regex=False)]
        if shown.empty:
            st.info("Nothing to show here. Try 'Everything scanned', clear the search box, or scan the next batch.")
        else:
            PAGE = 20
            pages = max(1, -(-len(shown) // PAGE))
            if st.session_state.get("list_page", 1) > pages:
                st.session_state["list_page"] = 1
            page = st.number_input(f"Page (1 to {pages})", 1, pages, 1, key="list_page") if pages > 1 else 1
            chunk = shown.iloc[(page - 1) * PAGE: page * PAGE]
            st.markdown(f"**👇 Tap a company to open its full report** ({len(shown)} listed)")
            for _, r_ in chunk.iterrows():
                st.button(f"{r_['Verdict'][0]}  {r_['Company']}  ·  ₹{r_['Price ₹']:,.0f}  →  fair ₹{r_['Fair value ₹']:,.0f}"
                          f"  ·  quality {r_['Quality /100']:.0f}",
                          key=f"open_{r_['_sym']}", on_click=open_report, args=(r_["_sym"],), use_container_width=True)
            with st.expander("📊 Full sortable table"):
                st.session_state["_shown_syms"] = list(shown["_sym"])
                st.caption("You can also tick the checkbox at the left of a row to open its report.")
                st.dataframe(shown, use_container_width=True, hide_index=True, height=480, key="scan_table",
                             on_select=_scan_row_clicked, selection_mode="single-row", column_config={"_sym": None})
        st.download_button("⬇️ Download all results (CSV)", df.drop(columns="_sym").to_csv(index=False), "buffett_scan.csv")
        cands = [f"{r['name']} ({k.replace('.NS', '')})" for k, r in res.items() if r["tier"] != "Weak"]
        add_pick = st.multiselect("⭐ Add to watchlist (good businesses only)", cands)
        if st.button("Add selected to watchlist") and add_pick:
            if all([wl_do(wl.add, p.split("(")[-1].rstrip(")")) for p in add_pick]):
                st.success(f"Added {len(add_pick)}. Open the ⭐ Watchlist page.")
        if st.session_state.get("errors"):
            with st.expander(f"{len(st.session_state['errors'])} companies could not be loaded"):
                st.write("\n".join(st.session_state["errors"]))

    with st.expander("🩺 Connection test (use if results are empty)"):
        sym_t = st.text_input("Symbol to test", "RELIANCE", key="tsym")
        if st.button("Test Yahoo Finance"):
            import traceback
            import yfinance as yf
            try:
                st.write("yfinance version:", yf.__version__)
                d = bc.fetch(bc.normalize_symbol(sym_t))
                i = d["info"]
                st.write({k: i.get(k) for k in ["longName", "currentPrice", "marketCap", "sharesOutstanding", "sector"]})
                st.write("Financial statement rows:", len(d["fin"]))
                r = bc.analyze(bc.normalize_symbol(sym_t), d)
                st.success("Analysis OK") if r else st.error("Analysis returned no result")
            except Exception:
                st.code(traceback.format_exc())

# ------------------------------------------------------------------ tab 2
if nav == NAV[1]:
    options = [""] + [f"{r['name']} ({k})" for k, r in res.items()]
    if st.session_state.get("report_pick", "") not in options:
        st.session_state["report_pick"] = ""
    st.button("⬅️ Back to scan results", on_click=lambda: st.session_state.update(nav=NAV[0]))
    st.selectbox("Choose a scanned company", options, key="report_pick", on_change=_pick_changed)
    st.text_input("…or type any NSE symbol (e.g. TATAMOTORS)", key="typed_sym", on_change=_typed_changed)
    rep = None
    sym_sel = st.session_state.get("report_sym")
    if sym_sel:
        rep = res.get(sym_sel) or run_one(sym_sel, cfg)
        if rep and "error" in rep:
            st.error(rep["error"])
            rep = None
        elif rep is None:
            st.error("Not enough data for this symbol.")
    else:
        st.info("Open a company from the 🟢 buttons or table on the Scan results page, or pick / type one above.")

    if rep and rep.get("is_financial"):
        g = st.number_input("🏦 Gross NPA % (bad loans) from the latest NSE results filing. 0 = not entered",
                            min_value=0.0, max_value=30.0, value=0.0, step=0.1, key=f"gnpa_{rep['symbol']}",
                            help="Lenders can only be rated 'Wonderful' after you confirm bad loans are 3% or lower.")
        if g > 0:
            rep = bc.analyze(rep["symbol"], load(rep["symbol"]), cfg, {"gnpa": g}) or rep

    if rep:
        st.header(rep["name"])
        st.caption(f"{rep['sector']} · {rep['industry']} · {rep['model']}")
        st.subheader(rep["verdict"])
        st.write(rep["summary"])
        if rep["data_age_months"] == rep["data_age_months"] and rep["data_age_months"] > 8:
            st.warning(f"⏳ The yearly figures here are for the year ended {rep['latest_fy']} "
                       f"({rep['data_age_months']:.0f} months ago). Quarterly results declared since then are NOT included, "
                       "so check the latest quarterly filing on NSE (links at the bottom).")
        if st.button("⭐ Add to watchlist", key="add_rep"):
            if wl_do(wl.add, rep["symbol"]):
                st.success("Added. You'll see a 🔔 banner here whenever it enters the buy zone.")

        st.markdown("### 💰 Price guide")
        a, b, c_, d_, e = st.columns(5)
        a.metric("Price now", f"₹{rep['price']:,.0f}")
        b.metric("Fair value", f"₹{rep['fair']:,.0f}", f"{rep['upside'] * 100:+.0f}% vs price")
        c_.metric("🟢 Buy below", f"₹{rep['buy_below']:,.0f}")
        d_.metric("🔴 Consider exit above", f"₹{rep['exit_above']:,.0f}")
        e.metric("Quality", f"{rep['quality']}/100", rep["tier"])
        if rep["w52_low"] and rep["w52_high"]:
            st.caption(f"52-week range: ₹{rep['w52_low']:,.0f} – ₹{rep['w52_high']:,.0f}")
        if rep["sens"]:
            st.markdown("### 🎚️ How sure is this fair value?")
            st.caption("Fair value is an estimate. It moves a lot with the assumption you make, so look at the range, not one number.")
            st.dataframe(pd.DataFrame({
                "Assumption": list(rep["sens"].keys()),
                "Fair value ₹": [round(v) for v in rep["sens"].values()],
                "vs today's price": [f"{(v / rep['price'] - 1) * 100:+.0f}%" for v in rep["sens"].values()],
            }), hide_index=True, use_container_width=True)
        if rep["implied_roe"]:
            st.info(f"At ₹{rep['price']:,.0f} the market is already pricing in a lasting return on equity of about "
                    f"**{rep['implied_roe'] * 100:.0f}%**. Ask yourself: can this lender keep earning that?")

        st.markdown("### 🏦 What the company owns and owes (₹ Crore)")
        m = st.columns(5)
        m[0].metric("Total assets (owns)", f"{rep['total_assets']:,.0f}")
        m[1].metric("Total liabilities (owes)", f"{rep['total_liabilities']:,.0f}")
        m[2].metric("Net worth (owner's money)", f"{rep['net_worth']:,.0f}")
        m[3].metric("Debt", "n/a" if rep["debt"] != rep["debt"] else f"{rep['debt']:,.0f}")
        m[4].metric("Cash", "n/a" if rep["cash"] != rep["cash"] else f"{rep['cash']:,.0f}")
        st.caption("Net worth = assets − liabilities.")

        st.markdown("### 🏷️ Brand & market premium")
        n = st.columns(3)
        n[0].metric("Market value", f"₹{rep['mcap']:,.0f} Cr")
        n[1].metric("Premium over net worth", f"₹{rep['market_premium']:,.0f} Cr",
                    help="What investors pay on top of the book value for brand, growth and future profits.")
        n[2].metric("Brand / moat strength", "n/a" if rep["brand_score"] is None else f"{rep['brand_score']}/10")
        st.caption(rep["brand_note"])

        st.markdown("### ✅ Is it a wonderful business?")
        for icon, text in rep["checks"]:
            st.write(f"{icon} {text}")

        st.markdown("### 🚪 Exit watch")
        if rep["exit_flags"]:
            for f in rep["exit_flags"]:
                st.write(f"⚠️ {f}")
        else:
            st.success("No warning signs right now. A great business can be held for years.")

        if not rep["history"].empty:
            st.markdown("### 📈 Revenue and profit trend")
            st.bar_chart(rep["history"])
        if rep["is_financial"]:
            with st.expander("🏦 What this model cannot see for banks and lenders (check these on NSE)", expanded=True):
                st.markdown("""
- **Gross / Net NPA and Stage 2–3 loans**: bad loans can jump in one quarter, and the yearly data lags.
- **Capital adequacy (CRAR / Tier-1)**: how much cushion the lender has before it must raise money.
- **Cost of funds and borrowing mix**: a lender that borrows expensively earns less when rates move.
- **Collateral and regulation**: for example gold price swings and new RBI rules for gold-loan lenders.
- **Loan growth quality**: very fast growth can hide future losses.
""")
        st.markdown("### 🔎 Verify with official sources")
        sym_nse = rep["symbol"].replace(".NS", "").replace(".BO", "")
        st.markdown(f"""
- [NSE live quote and price history](https://www.nseindia.com/get-quote/equity?symbol={sym_nse})
- [NSE: this company's financial results filings](https://www.nseindia.com/companies-listing/corporate-filings-financial-results?symbol={sym_nse})
- [NSE: all corporate announcements](https://www.nseindia.com/companies-listing/corporate-filings-announcements?symbol={sym_nse})
- [BSE corporate announcements](https://www.bseindia.com/corporates/ann.html)
- [SEBI enforcement orders (check for action against the company or its promoters)](https://www.sebi.gov.in/enforcement/orders.html)
- [Screener.in (built from exchange filings)](https://www.screener.in/company/{sym_nse}/consolidated/)
""")
        st.caption(f"📊 Data source: Yahoo Finance, a third-party aggregator. It is NOT taken directly from NSE or SEBI. "
                   f"Based on {rep['years_of_data']} years of annual data (latest year ended {rep['latest_fy']}). "
                   "The company list comes from NSE. Confirm numbers on the official links above before acting. "
                   "Research tool, not investment advice.")

# ------------------------------------------------------------------ tab 3
if nav == NAV[2]:
    if "storage" not in st.session_state:
        st.session_state["storage"] = wl.storage_check()
    _mode, _ok, _msg = st.session_state["storage"]
    if _ok:
        st.success("💾 " + _msg)
    else:
        st.error("💾 " + _msg)
        with st.expander("🛠️ Fix it once (about 5 minutes)", expanded=True):
            st.markdown("""
1. On **github.com** click **+ → New repository**. Name it `buffett-data`, choose **Private**, tick **Add a README**, then **Create**.
2. Click your profile picture → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
   Under *Repository access* choose **Only select repositories → buffett-data**. Under *Permissions → Repository permissions* set **Contents** to **Read and write**. Generate and copy the token.
3. Open your app on Streamlit, click **Manage app** (bottom right) → **⋮ → Settings → Secrets**, paste the two lines below with your own values, and **Save**:
```
WL_GITHUB_TOKEN = "paste-your-token-here"
WL_GITHUB_REPO = "your-github-username/buffett-data"
```
4. Wait a minute for the app to restart, open this page and press **Re-check storage**. It should turn green.
""")
    if st.button("🔄 Re-check storage"):
        st.session_state.pop("storage", None)
        st.rerun()
    st.write("Add companies you want to own at the right price. You get a 🔔 banner when one enters its buy zone. "
             "For phone/email alerts even when this page is closed, see the setup note at the bottom.")
    c1, c2, c3 = st.columns([2, 2, 1])
    new_sym = c1.text_input("NSE symbol", key="wl_sym", placeholder="e.g. TITAN")
    new_tgt = c2.number_input("Your own buy price ₹ (optional; 0 = use scanner's buy-below)", min_value=0.0, value=0.0)
    if c3.button("➕ Add", use_container_width=True) and new_sym.strip():
        if wl_do(wl.add, new_sym, new_tgt or None):
            st.rerun()

    items = wl.load_watchlist()
    if not items:
        st.info("Your watchlist is empty.")
    else:
        if st.button("🔄 Check prices now"):
            load.clear()
            st.session_state.pop("wl_status", None)
            st.rerun()
        rows, wl_syms = [], []
        for x in st.session_state.get("wl_status", []):
            wl_syms.append(x["symbol"])
            if "error" in x:
                rows.append({"Company": x["symbol"], "Status": f"⚠️ {x['error']}"})
                continue
            gap = (x["price"] / x["trigger"] - 1) * 100
            rows.append({
                "Company": x["name"], "Price ₹": round(x["price"], 1),
                "Alert price ₹": round(x["trigger"], 1),
                "Own target": "yes" if x["target"] else "scanner",
                "Fair value ₹": round(x["fair"], 1), "Quality": x["quality"],
                "Status": "🟢 IN BUY ZONE" if x["in_zone"] else f"⏳ {gap:.0f}% above alert price",
            })
        st.session_state["_wl_syms"] = wl_syms
        st.caption("👆 Tap the checkbox at the left of a row to open that company's report.")
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True, key="wl_table",
                     on_select=_wl_row_clicked, selection_mode="single-row")
        rm = st.selectbox("Remove a company", [""] + [i["symbol"] for i in items])
        if rm and st.button("🗑️ Remove"):
            if wl_do(wl.remove, rm):
                st.rerun()

    with st.expander("💾 Backup / restore your watchlist"):
        st.download_button("⬇️ Download a backup file", json.dumps(wl.load_watchlist(), indent=2),
                           "watchlist_backup.json", "application/json")
        up = st.file_uploader("Restore from a backup file", type="json", key="wl_restore")
        if up is not None and st.button("♻️ Restore now"):
            try:
                n = wl.restore(json.load(up))
                st.session_state.pop("wl_status", None)
                st.success(f"Restored {n} companies.")
            except Exception as e:
                st.error(f"Could not restore: {e}")

    with st.expander("📲 Get alerts even when this page is closed"):
        st.markdown("""
1. Double-click **schedule_daily_alert.bat** once. It checks your watchlist every weekday at 4:00 PM, after the market closes.
2. For **Telegram** or **email** alerts, open `alert_config.json`, set `"enabled": true` and fill in the details
   (Telegram: create a bot with @BotFather and use its token plus your chat id. Gmail: use an *app password*, not your normal one).
3. A desktop pop-up appears by default. You are alerted only when a stock *enters* the buy zone.
""")


# ------------------------------------------------------------------ backtest
if nav == NAV[3]:
    st.subheader("📈 Backtest: what would these rules have done in the past?")
    st.write("This replays the scanner's buy and sell rules on past prices and lists **every trade**: when it would have "
             "bought, at what price, the level it was waiting for, and when and why it sold. It uses the companies you "
             "have already scanned.")
    scanned_syms = list(res.keys())
    if not scanned_syms:
        st.info("Scan some companies first on the Scan results page, then come back here.")
    else:
        with st.expander("⚙️ Backtest settings", expanded=True):
            c1, c2 = st.columns(2)
            min_tier = c1.selectbox("Buy only companies rated", ["Good or better", "Wonderful only"])
            min_years = c2.selectbox("Years of results needed before buying", [2, 3], index=0,
                                     help="Yahoo gives about 4 years of yearly results. Needing 3 is stricter but the test period gets shorter.")
            lag = c1.slider("Days after year-end that results become public", 45, 150, 90,
                            help="The scanner may only use results that were public at the time. 90 days is cautious.")
            cost = c2.slider("Trading cost per side %", 0.0, 1.0, 0.25, 0.05)
            stop = c1.slider("Stop-loss % (0 = none, the Buffett way)", 0, 50, 0)
            max_y = c2.slider("Sell after this many years (0 = no limit)", 0, 5, 0)
            if len(scanned_syms) > 10:
                n_max = st.slider("Companies to include", 10, len(scanned_syms), min(len(scanned_syms), 100))
            else:
                n_max = len(scanned_syms)
            st.caption(f"Buy when the price falls to fair value less {mos}%. Sell when it reaches fair value plus {exit_p}%. "
                       "(Change these in the left panel.)")
        run_bt = st.button("▶️ RUN BACKTEST", type="primary", use_container_width=True)

        if run_bt:
            use = scanned_syms[:n_max]
            params = dict(min_tier="Wonderful" if min_tier.startswith("Wonder") else "Good",
                          cost=cost / 100, stop=stop / 100, max_years=max_y)
            bench, bench_name = None, "none"
            for b_sym, b_name in (("^CRSLDX", "Nifty 500"), ("^NSEI", "Nifty 50")):
                try:
                    bench, bench_name = load_prices(b_sym), b_name
                    break
                except Exception:
                    continue

            def _one(sym_):
                try:
                    d_ = load(sym_)
                    px_ = load_prices(sym_)
                    regs_ = bt.build_regimes(sym_, d_, cfg, lag, min_years, ref_price=float(px_["Close"].iloc[-1]))
                    trs_ = bt.simulate_symbol(sym_, res[sym_]["name"], px_, regs_, bench, params)
                    for t_ in trs_:
                        t_["_sym"] = sym_
                    return sym_, regs_, trs_, None
                except Exception as e_:
                    return sym_, [], [], f"{sym_}: {e_}"

            all_tr, all_regs, errs = [], {}, []
            bar = st.progress(0.0, text="Loading prices and replaying the rules…")
            with ThreadPoolExecutor(max_workers=4) as ex:
                for i, (sym_, regs_, trs_, err_) in enumerate(ex.map(_one, use), 1):
                    bar.progress(i / len(use), text=f"Replayed {i} of {len(use)} companies")
                    if err_:
                        errs.append(err_)
                    all_regs[sym_] = regs_
                    all_tr += trs_
            bar.empty()
            tdf = pd.DataFrame(all_tr)
            if not tdf.empty:
                tdf = tdf.sort_values("Entry date").reset_index(drop=True)
            st.session_state["bt"] = dict(trades=tdf, regimes=all_regs, errors=errs, bench=bench_name,
                                          n=len(use), params=params)

        bs = st.session_state.get("bt")
        if bs:
            t = bs["trades"]
            if bs["errors"]:
                with st.expander(f"{len(bs['errors'])} companies could not be tested"):
                    st.write("\n".join(bs["errors"][:30]))
            if t.empty:
                st.warning("No trades were triggered. Either no company fell into its buy zone during the test window, or "
                           "there was not enough history. Try 'Good or better', needing 2 years of results, or include more companies.")
            else:
                s_ = bt.summarize(t)
                start_d, end_d = t["Entry date"].min(), max(t["Exit date"].max(), t["Entry date"].max())
                st.markdown(f"#### Results · {bs['n']} companies tested · {start_d} to {end_d}")
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Trades", f"{s_['trades']}", f"{s_['closed']} closed · {s_['open']} open")
                m2.metric("Closed trades that made money", "n/a" if s_["win_rate"] != s_["win_rate"] else f"{s_['win_rate']:.0f}%")
                m3.metric("Average return per trade", f"{s_['avg_return']:+.1f}%", f"median {s_['median_return']:+.1f}%")
                m4.metric(f"{bs['bench']} on same dates", "n/a" if s_["avg_index"] != s_["avg_index"] else f"{s_['avg_index']:+.1f}%",
                          "" if s_["avg_excess"] != s_["avg_excess"] else f"scanner {s_['avg_excess']:+.1f}% better")
                m5, m6, m7, m8 = st.columns(4)
                m5.metric("Beat the index", "n/a" if s_["beat_index"] != s_["beat_index"] else f"{s_['beat_index']:.0f}% of trades")
                m6.metric("Average time held", f"{s_['avg_days']:.0f} days")
                m7.metric("Worst dip while holding", f"{s_['worst_dip']:.0f}%")
                m8.metric("Profit if ₹1 lakh per trade", f"₹{s_['pnl_per_lakh']:,.0f}")
                st.info(
                    f"In plain English: the rules would have made **{s_['trades']} trades**. "
                    f"The average trade returned **{s_['avg_return']:+.1f}%** after costs in about {s_['avg_days']:.0f} days"
                    + ("" if s_["avg_index"] != s_["avg_index"] else f", while the {bs['bench']} returned {s_['avg_index']:+.1f}% over the same dates")
                    + ".")
                if s_["trades"] < 30:
                    st.warning(f"Only {s_['trades']} trades. That is too few to say whether the rules really work. Scan and include more companies.")
                st.caption("⚠️ Read with care: Yahoo gives only about 4 years of yearly results, so this covers a short stretch of "
                           "market history. It tests today's companies only (survivorship bias), ignores dividends, and share counts "
                           "and promoter holding are today's. A good result here is encouraging, not proof.")

                st.markdown("### 🧾 Every trade")
                st.dataframe(t, use_container_width=True, hide_index=True, height=420, column_config={"_sym": None})
                st.download_button("⬇️ Download trade log (CSV)", t.drop(columns="_sym").to_csv(index=False), "backtest_trades.csv")

                eq = bt.equity_curve(t)
                if not eq.empty:
                    st.markdown("### 💰 Running profit (₹1 lakh in every trade)")
                    st.line_chart(eq)

                st.markdown("### 🔍 Look at one trade")
                labels = [f"{r['Company']} · {r['Entry date']} → {r['Exit date']} · {r['Return % (after costs)']:+.1f}%"
                          for _, r in t.iterrows()]
                pick_t = st.selectbox("Choose a trade", labels, key="bt_pick")
                row_t = t.iloc[labels.index(pick_t)]
                st.write(
                    f"**Bought** on {row_t['Entry date']} at **₹{row_t['Entry price ₹']:,.2f}**. The price had fallen to the "
                    f"buy-below level of ₹{row_t['Buy-below level ₹']:,.0f} (fair value ₹{row_t['Fair value at entry ₹']:,.0f}, "
                    f"quality {row_t['Quality at entry']}/100). The exit level was ₹{row_t['Exit level at entry ₹']:,.0f}.  \n"
                    f"**{'Sold' if row_t['Status'] == 'Closed' else 'Still holding'}** on {row_t['Exit date']} at "
                    f"**₹{row_t['Exit price ₹']:,.2f}**. Reason: {row_t['Exit reason']}. "
                    f"Result: **{row_t['Return % (after costs)']:+.1f}%** after costs "
                    f"(worst dip {row_t['Worst dip while held %']:.0f}%, best run-up {row_t['Best run-up %']:.0f}%).")
                try:
                    px_t = load_prices(row_t["_sym"])
                    st.line_chart(bt.levels_frame(px_t, bs["regimes"][row_t["_sym"]], row_t["Entry date"], row_t["Exit date"]))
                except Exception:
                    st.caption("Price chart not available for this trade.")
