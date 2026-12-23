"""One-click Buffett scanner UI.  Run via run_scanner.bat (Windows) or run_scanner.command (Mac)."""
import html
import json
import os
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import streamlit as st

import buffett_backtest as bt
import buffett_core as bc
import buffett_options as bo
import buffett_universe as uni
import buffett_watchlist as wl

st.set_page_config(page_title="Buffett Scanner India", page_icon="🏛️", layout="wide", initial_sidebar_state="collapsed")

st.markdown("""<style>
.block-container{max-width:1080px;padding-top:1.4rem;padding-bottom:5rem}
footer{visibility:hidden}
.app-title{font-size:1.65rem;font-weight:750;letter-spacing:-.01em;line-height:1.2}
.app-title span{opacity:.55;font-weight:600}
.app-sub{opacity:.65;margin:0 0 .9rem 0;font-size:.95rem}
.hero-name{font-size:1.65rem;font-weight:750;line-height:1.2;margin:.1rem 0 .1rem 0}
div[data-testid="stMetric"]{background:rgba(128,128,128,.07);border:1px solid rgba(128,128,128,.18);border-radius:14px;padding:12px 16px}
div[data-testid="stMetricLabel"] p{font-size:.8rem;opacity:.75}
.st-key-nav div[role="radiogroup"]{gap:.4rem;flex-wrap:wrap}
.st-key-nav label{background:rgba(128,128,128,.10);border-radius:999px;padding:.35rem .95rem;cursor:pointer;margin:0}
.st-key-nav label > div:first-child,.st-key-nav label > span:first-child{display:none}
.st-key-nav label:has(input:checked){background:#1f2937}
.st-key-nav label:has(input:checked) p{color:#fff}
[class*="st-key-open_"] button,[class*="st-key-quick_"] button{justify-content:flex-start;text-align:left;border-radius:12px;padding:.7rem 1rem}
[class*="st-key-open_"] button p,[class*="st-key-quick_"] button p{text-align:left}
button[kind="primary"]{border-radius:12px;font-weight:650}
div[data-testid="stExpander"]{border-radius:12px}
</style>""", unsafe_allow_html=True)

VERDICT_COLOR = {"🟢": "#16a34a", "🟡": "#ca8a04", "🟠": "#ea580c", "🔴": "#dc2626", "⚫": "#6b7280"}


def badge(verdict):
    col = VERDICT_COLOR.get(verdict[:1], "#6b7280")
    return (f'<span style="display:inline-block;padding:4px 14px;border-radius:999px;font-weight:650;font-size:14px;'
            f'color:{col};background:{col}1f;border:1px solid {col}66">{html.escape(verdict)}</span>')


def price_bar(r):
    """A coloured bar: where today's price sits between buy zone, fair, fully valued and expensive."""
    p, b, f, e = r["price"], r["buy_below"], r["fair"], r["exit_above"]
    if not f or f <= 0:
        return ""
    lo, hi = min(p, b) * 0.8, max(p, e) * 1.15
    pos = lambda x: max(0.0, min(100.0, (x - lo) / (hi - lo) * 100))
    cuts, cols = [0, pos(b), pos(f * 1.10), pos(e), 100], ["#16a34a", "#eab308", "#f97316", "#dc2626"]
    segs = "".join(f'<div style="position:absolute;left:{cuts[i]:.1f}%;width:{max(cuts[i + 1] - cuts[i], 0):.1f}%;'
                   f'height:100%;background:{cols[i]}"></div>' for i in range(4))
    ticks = "".join(f'<div style="position:absolute;top:8px;left:{pos(x):.1f}%;transform:translateX(-50%);font-size:11px;'
                    f'opacity:.8;white-space:nowrap;text-align:center">{lab}<br>₹{x:,.0f}</div>'
                    for x, lab in ((b, "Buy below"), (f, "Fair value"), (e, "Exit level")))
    marker = (f'<div style="position:absolute;left:{pos(p):.1f}%;top:-36px;transform:translateX(-50%);text-align:center;'
              f'font-size:12px;font-weight:700;white-space:nowrap">Now ₹{p:,.0f}'
              f'<div style="width:2px;height:22px;background:currentColor;margin:2px auto 0 auto"></div></div>')
    return (f'<div style="position:relative;margin:44px 8px 58px 8px"><div style="position:relative;height:12px;'
            f'border-radius:6px;overflow:hidden">{segs}</div>{marker}<div style="position:relative;height:0">{ticks}</div></div>')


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


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def load_fo():
    return bo.download_bhavcopy()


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

st.markdown('<div class="app-title">🏛️ Buffett Scanner <span>India</span></div>'
            '<div class="app-sub">Wonderful companies at fair prices</div>', unsafe_allow_html=True)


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
st.caption("Each batch takes about 1–3 minutes. Tap the button again to keep scanning until every company is done.")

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

@st.cache_data(ttl=24 * 3600, show_spinner=False)
def nse_names():
    """symbol -> company name from NSE's official index lists (Nifty 500 + Microcap 250)."""
    rows = {}
    for nm in ("Nifty 500", "Nifty Microcap 250"):
        try:
            df_, _ = uni.download(nm)
        except Exception:
            continue
        for _, r_ in df_.iterrows():
            rows[bc.normalize_symbol(r_["Symbol"])] = str(r_.get("Company Name") or r_["Symbol"])
    if not rows:
        raise RuntimeError("NSE list unavailable")   # raising means the empty result is not cached
    return rows


def finder_map(res_):
    """symbol -> search label, built from NSE lists + scanned companies + the built-in list."""
    try:
        names = dict(nse_names())
    except Exception:
        names = {}
    for sym_, r_ in res_.items():
        names.setdefault(sym_, r_["name"])
    for x_ in DEFAULT_UNIVERSE.split():
        names.setdefault(bc.normalize_symbol(x_), x_)
    return {s_: f"{n_}  ({s_.replace('.NS', '').replace('.BO', '')})" for s_, n_ in names.items()}


NAV = ["📋 Scan results", "🔎 Company report", "⭐ Watchlist", "📈 Backtest", "🎯 Options"]


def open_report(sym):
    """Jump to the Company report page for one stock."""
    st.session_state["report_sym"] = sym
    st.session_state["nav"] = NAV[1]
    st.session_state["finder_ver"] = st.session_state.get("finder_ver", 0) + 1   # refresh the search box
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


def _search_typed():
    t = st.session_state.get("typed_sym", "").strip()
    hits = bc.yf_search(t) if t else []
    st.session_state["_yf_hits"] = hits
    st.session_state["_yf_msg"] = "" if hits else "No NSE or BSE company found for that. Check the spelling or try the symbol."


def _open_typed():
    t = st.session_state.get("typed_sym", "").strip().replace(" ", "")
    if t:
        st.session_state["report_sym"] = bc.normalize_symbol(t)
        st.session_state["finder_ver"] = st.session_state.get("finder_ver", 0) + 1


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
        counts = df["Verdict"].str[0].value_counts()
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Scanned", len(df))
        c2.metric("🟢 Buy zone", int(counts.get("🟢", 0)))
        c3.metric("🟡 Fair price", int(counts.get("🟡", 0)))
        c4.metric("🔴 Expensive", int(counts.get("🔴", 0)))
        f1, f2 = st.columns([3, 2])
        search = f1.text_input("Search", key="list_search", placeholder="🔍 Search company or symbol",
                               label_visibility="collapsed")
        view = f2.radio("Show", ["🟢🟡 Best picks", "Everything"], horizontal=True, key="list_view",
                        label_visibility="collapsed")
        shown = df[df["Verdict"].str[0].isin(["🟢", "🟡"])] if view.startswith("🟢") else df
        if search.strip():
            q_ = search.strip().lower()
            shown = shown[shown["Company"].str.lower().str.contains(q_, regex=False)
                          | shown["Symbol"].str.lower().str.contains(q_, regex=False)]
        if shown.empty:
            st.info("Nothing here yet. Try **Everything**, clear the search, or scan the next batch.")
        else:
            PAGE = 20
            pages = max(1, -(-len(shown) // PAGE))
            if st.session_state.get("list_page", 1) > pages:
                st.session_state["list_page"] = 1
            page = st.number_input(f"Page (1 to {pages})", 1, pages, 1, key="list_page") if pages > 1 else 1
            chunk = shown.iloc[(page - 1) * PAGE: page * PAGE]
            st.caption(f"{len(shown)} companies · tap one to open its report")
            for _, r_ in chunk.iterrows():
                st.button(f"{r_['Verdict'][0]}  {r_['Company']}  ·  ₹{r_['Price ₹']:,.0f}  →  fair ₹{r_['Fair value ₹']:,.0f}"
                          f"  ·  quality {r_['Quality /100']:.0f}",
                          key=f"open_{r_['_sym']}", on_click=open_report, args=(r_["_sym"],), use_container_width=True)
        with st.expander("🧰 More tools: full table, download, add to watchlist"):
            st.session_state["_shown_syms"] = list(shown["_sym"])
            st.dataframe(shown, use_container_width=True, hide_index=True, height=420, key="scan_table",
                         on_select=_scan_row_clicked, selection_mode="single-row", column_config={"_sym": None})
            st.download_button("⬇️ Download all results (CSV)", df.drop(columns="_sym").to_csv(index=False), "buffett_scan.csv")
            cands = [f"{r['name']} ({k.replace('.NS', '')})" for k, r in res.items() if r["tier"] != "Weak"]
            add_pick = st.multiselect("⭐ Add to watchlist (good businesses only)", cands)
            if st.button("Add selected to watchlist") and add_pick:
                if all([wl_do(wl.add, p.split("(")[-1].rstrip(")")) for p in add_pick]):
                    st.success(f"Added {len(add_pick)}. Open the ⭐ Watchlist page.")
            if st.session_state.get("errors"):
                st.caption(f"{len(st.session_state['errors'])} companies could not be loaded:")
                st.write("\n".join(st.session_state["errors"][:40]))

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
    fmap = finder_map(res)
    sym_by_label = {v: k for k, v in fmap.items()}
    options = sorted(fmap.values())
    cur_sym = st.session_state.get("report_sym")
    cur_label = fmap.get(cur_sym)
    st.button("⬅️ Back to results", on_click=lambda: st.session_state.update(nav=NAV[0]))
    choice = st.selectbox("Find a company", options, index=options.index(cur_label) if cur_label in options else None,
                          placeholder="🔍 Type a company name or symbol…", label_visibility="collapsed",
                          key=f"finder_{st.session_state.get('finder_ver', 0)}")
    if choice and sym_by_label.get(choice) != cur_sym:
        cur_sym = sym_by_label[choice]
        st.session_state["report_sym"] = cur_sym
    with st.expander("Can't find it? Search by name or type the NSE symbol",
                     expanded=bool(st.session_state.get("_yf_hits") or st.session_state.get("_yf_msg"))):
        st.text_input("Company name or NSE symbol", key="typed_sym", placeholder="e.g. Muthoot Finance, or TATAMOTORS")
        x1, x2 = st.columns(2)
        x1.button("🔎 Search by name", on_click=_search_typed, use_container_width=True)
        x2.button("Open as NSE symbol", on_click=_open_typed, use_container_width=True)
        if st.session_state.get("_yf_msg"):
            st.caption(st.session_state["_yf_msg"])
        for sym_h, nm_h in st.session_state.get("_yf_hits", []):
            st.button(f"{nm_h}  ({sym_h.replace('.NS', '').replace('.BO', '')})", key=f"quick_hit_{sym_h}",
                      on_click=open_report, args=(sym_h,), use_container_width=True)

    rep = None
    if cur_sym:
        with st.spinner("Loading company data…"):
            rep = res.get(cur_sym) or run_one(cur_sym, cfg)
        if rep and "error" in rep:
            st.error("Could not load this company. Check the symbol, or try again in a minute "
                     "(Yahoo Finance sometimes limits requests).")
            st.caption(rep["error"])
            rep = None
        elif rep is None:
            st.error("Not enough data for this company.")
    else:
        st.info("Search for any company above, or tap one of these:")
        order_ = {"🟢": 0, "🟡": 1, "🟠": 2, "🔴": 3, "⚫": 4}
        top_ = sorted(res.values(), key=lambda r: (order_.get(r["verdict"][0], 9), -r["quality"]))[:6]
        for r in top_:
            st.button(f"{r['verdict'][0]}  {r['name']}  ·  ₹{r['price']:,.0f}  →  fair ₹{r['fair']:,.0f}",
                      key=f"quick_{r['symbol']}", on_click=open_report, args=(r["symbol"],), use_container_width=True)

    if rep and rep.get("is_financial"):
        g = 0.0
        with st.expander("🏦 This is a lender. Add its Gross NPA % for a fuller rating"):
            g = st.number_input("Gross NPA % (bad loans) from the latest NSE results filing. 0 = not entered",
                                min_value=0.0, max_value=30.0, value=0.0, step=0.1, key=f"gnpa_{rep['symbol']}",
                                help="Lenders can only be rated 'Wonderful' after you confirm bad loans are 3% or lower.")
        if g > 0:
            rep = bc.analyze(rep["symbol"], load(rep["symbol"]), cfg, {"gnpa": g}) or rep

    if rep:
        st.markdown(f'<div class="hero-name">{html.escape(rep["name"])}</div>', unsafe_allow_html=True)
        st.caption(f"{rep['sector'] or '-'} · {rep['industry'] or '-'}")
        st.markdown(badge(rep["verdict"]), unsafe_allow_html=True)
        st.write(rep["summary"])
        _bar = price_bar(rep)
        if _bar:
            st.markdown(_bar, unsafe_allow_html=True)
        a_, b_, c_, d_ = st.columns(4)
        a_.metric("Price now", f"₹{rep['price']:,.0f}")
        b_.metric("Fair value", f"₹{rep['fair']:,.0f}",
                  None if rep["upside"] != rep["upside"] else f"{rep['upside'] * 100:+.0f}% vs price")
        c_.metric("🟢 Buy below", f"₹{rep['buy_below']:,.0f}")
        d_.metric("🔴 Exit above", f"₹{rep['exit_above']:,.0f}")
        if rep["data_age_months"] == rep["data_age_months"] and rep["data_age_months"] > 8:
            st.warning(f"⏳ Yearly figures are for the year ended {rep['latest_fy']} ({rep['data_age_months']:.0f} months ago). "
                       "Newer quarterly results are not included. Check the 🔎 Verify tab.")
        if st.button("⭐ Add to watchlist", key="add_rep"):
            if wl_do(wl.add, rep["symbol"]):
                st.success("Added. You'll see a 🔔 banner whenever it enters the buy zone.")

        t_val, t_q, t_bs, t_exit, t_ver = st.tabs(["💰 Valuation", "✅ Quality", "🏦 Balance sheet", "🚪 Exit watch", "🔎 Verify"])

        with t_val:
            st.caption("Bar colours: 🟢 buy zone · 🟡 fair price · 🟠 fully valued · 🔴 expensive")
            if rep["w52_low"] and rep["w52_high"]:
                st.write(f"**52-week range:** ₹{rep['w52_low']:,.0f} to ₹{rep['w52_high']:,.0f}")
            if rep["sens"]:
                st.markdown("**How sure is the fair value?** It moves a lot with the assumption, so look at the range.")
                st.dataframe(pd.DataFrame({
                    "If…": list(rep["sens"].keys()),
                    "Fair value ₹": [round(v) for v in rep["sens"].values()],
                    "vs today's price": [f"{(v / rep['price'] - 1) * 100:+.0f}%" for v in rep["sens"].values()],
                }), hide_index=True, use_container_width=True)
            if rep["implied_roe"]:
                st.info(f"At ₹{rep['price']:,.0f} the market already prices in a lasting return on equity of about "
                        f"**{rep['implied_roe'] * 100:.0f}%**. Can this lender keep earning that?")

        with t_q:
            q1, q2 = st.columns(2)
            q1.metric("Quality score", f"{rep['quality']}/100", rep["tier"])
            q2.metric("Brand / moat strength", "n/a" if rep["brand_score"] is None else f"{rep['brand_score']}/10")
            st.caption(rep["brand_note"])
            for icon, text in rep["checks"]:
                st.write(f"{icon} {text}")
            if not rep["history"].empty:
                st.markdown("**Revenue and profit (₹ Cr)**")
                st.bar_chart(rep["history"])

        with t_bs:
            st.caption("All figures in ₹ Crore. Net worth = assets minus liabilities.")
            r1 = st.columns(3)
            r1[0].metric("Total assets (owns)", f"{rep['total_assets']:,.0f}")
            r1[1].metric("Total liabilities (owes)", f"{rep['total_liabilities']:,.0f}")
            r1[2].metric("Net worth (owner's money)", f"{rep['net_worth']:,.0f}")
            r2 = st.columns(3)
            r2[0].metric("Debt", "n/a" if rep["debt"] != rep["debt"] else f"{rep['debt']:,.0f}")
            r2[1].metric("Cash", "n/a" if rep["cash"] != rep["cash"] else f"{rep['cash']:,.0f}")
            r2[2].metric("Market value", f"{rep['mcap']:,.0f}")
            st.info(f"Investors pay **₹{rep['market_premium']:,.0f} Cr** above net worth for this company's brand, growth and future profits.")

        with t_exit:
            if rep["exit_flags"]:
                for f_ in rep["exit_flags"]:
                    st.write(f"⚠️ {f_}")
            else:
                st.success("No warning signs right now. A great business can be held for years.")
            if rep["is_financial"]:
                st.markdown("""**For banks and lenders, also check on NSE:**
- **Gross / Net NPA and Stage 2–3 loans**: bad loans can jump in one quarter and yearly data lags.
- **Capital adequacy (CRAR / Tier-1)**: the cushion before it must raise money.
- **Cost of funds and borrowing mix**, and **collateral or regulation risk** (for example gold prices or new RBI rules).
- **Loan growth quality**: very fast growth can hide future losses.""")

        with t_ver:
            sym_nse = rep["symbol"].replace(".NS", "").replace(".BO", "")
            st.markdown(f"""
- [NSE live quote and price history](https://www.nseindia.com/get-quote/equity?symbol={sym_nse})
- [NSE: financial results filings](https://www.nseindia.com/companies-listing/corporate-filings-financial-results?symbol={sym_nse})
- [NSE: corporate announcements](https://www.nseindia.com/companies-listing/corporate-filings-announcements?symbol={sym_nse})
- [BSE corporate announcements](https://www.bseindia.com/corporates/ann.html)
- [SEBI enforcement orders](https://www.sebi.gov.in/enforcement/orders.html) (check the company and its promoters)
- [Screener.in](https://www.screener.in/company/{sym_nse}/consolidated/) (built from exchange filings)
""")
            st.caption(f"📊 Numbers come from Yahoo Finance, a third-party source, not directly from NSE or SEBI "
                       f"({rep['years_of_data']} years of annual data, latest year ended {rep['latest_fy']}). "
                       "The company list is NSE's. Confirm on the official links before acting. Research tool, not investment advice.")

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


# ------------------------------------------------------------------ options
STRAT = {"bull_put": "Bull put spread (credit)", "bull_call": "Bull call spread (debit)",
         "buffett_put": "Buffett put (cash-secured)"}


def _inr(x):
    return "n/a" if x != x else f"₹{x:,.0f}"


def _contract(i, l):
    return f"{i['symbol']} {i['expiry']:%d-%b-%Y} {l['strike']:,.0f} {l['kind']}"


def _idea_label(n, i):
    legs = "/".join(f"{l['strike']:,.0f}" for l in i["legs"])
    kind = "credit" if i["net_kind"] == "credit" else "debit"
    fits = "✅" if i["lots"] >= 1 else "⚠️"
    tl = i.get("timeline")
    if tl and tl["eta_median"] is not None:
        eta = f"target ≈ {tl['eta_median']:%d %b} ({tl['p_target'] * 100:.0f}%)"
    else:
        eta = "target unlikely in time"
    return (f"#{n}  {i['name']} · {STRAT[i['strategy']].split(' (')[0]} {legs} · {i['expiry']:%d %b} · "
            f"{kind} ₹{i['net']:.1f} · risk {_inr(i['risk_lot'])}/lot {fits} · {eta} · score {i['score']:.0f}")


def _open_idea(idea_id):
    st.session_state["opt_sel"] = idea_id
    st.session_state["_scroll_top"] = True


def render_idea(i, p):
    lot, S = i["lot"], i["S"]
    st.button("⬅️ Back to trade ideas", on_click=lambda: st.session_state.update(opt_sel=None))
    st.markdown(f'<div class="hero-name">{html.escape(i["name"])}</div>', unsafe_allow_html=True)
    st.caption(f"{STRAT[i['strategy']]} · expires {i['expiry']:%d %b %Y} ({i['dte']} days) · lot size {lot:,.0f} · "
               f"stock ₹{S:,.1f} on {i['trade_date']:%d %b %Y}")
    st.markdown(badge(i["verdict"]) + f"&nbsp;&nbsp;<small>Buffett scanner: quality {i['quality']}/100 · "
                f"fair value ₹{i['fair']:,.0f} · buy below ₹{i['buy_below']:,.0f}</small>", unsafe_allow_html=True)

    # --- the legs
    st.dataframe(pd.DataFrame([{
        "Action": l["action"], "Contract": _contract(i, l), "NSE close ₹": l["price"], "IV %": round(l["iv"] * 100, 1),
        "Delta": round(l["delta"], 2), "Open interest (lots)": int(l["oi"]), "Volume (lots)": int(l["vol"]),
    } for l in i["legs"]]), hide_index=True, use_container_width=True)

    sgn_profit = {"bull_put": i["entry_price"] - i["target_price"], "buffett_put": i["entry_price"] - i["target_price"],
                  "bull_call": i["target_price"] - i["entry_price"]}[i["strategy"]]
    sgn_loss = {"bull_put": i["sl_price"] - i["entry_price"], "buffett_put": i["sl_price"] - i["entry_price"],
                "bull_call": i["entry_price"] - i["sl_price"]}[i["strategy"]]
    t_plan, t_time, t_greeks, t_pay, t_check = st.tabs(["📋 Trade plan", "⏱️ Timeline", "📊 Greeks", "📈 Payoff", "✅ Checklist and sources"])

    with t_plan:
        verb = "receive" if i["net_kind"] == "credit" else "pay"
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(f"You {verb} per lot", _inr(i["net"] * lot), f"₹{i['net']:.2f} per share")
        c2.metric("Best case (max profit)", _inr(i["max_profit"] * lot))
        c3.metric("Worst case (max loss)", _inr(i["max_loss"] * lot) if i["strategy"] != "buffett_put" else "Stock to ₹0")
        c4.metric("Break-even at expiry", f"₹{i['breakeven']:,.1f}")
        r1, r2, r3 = st.columns(3)
        r1.metric("Win chance (market-implied)", f"{i['pop'] * 100:.0f}%",
                  help="Risk-neutral probability of finishing above break-even. It is derived from option prices, not a forecast.")
        r2.metric("Reward : risk" + (" (max)" if i["strategy"] != "buffett_put" else ""),
                  "n/a" if i["rr"] != i["rr"] else f"{i['rr']:.2f} : 1")
        r3.metric("Score", f"{i['score']:.0f}/100")

        st.markdown("#### 🎯 Entry, stop-loss and target")
        is_credit = i["net_kind"] == "credit"
        lim = i["net"] * (0.9 if is_credit else 1.1)
        st.markdown(f"""
**Entry.** Place **one spread order** with both legs together (a basket), at a limit price. Reference price from NSE's close: **₹{i['net']:.2f}** {'credit' if is_credit else 'debit'}.
{'Do not accept less than ₹%.2f credit.' % lim if is_credit else 'Do not pay more than ₹%.2f debit.' % lim} Enter only if the stock is still within ±1.5% of ₹{S:,.0f} and the live bid-ask gap on each leg is small.

**Target.** {'Buy the spread back when it falls to **₹%.2f** (you keep about half the credit).' % i['target_price'] if is_credit else 'Sell the spread when it reaches **₹%.2f** (about 60%% of the maximum profit).' % i['target_price']}
Profit at target ≈ **{_inr(sgn_profit * lot)} per lot**. This usually happens when the stock is around **₹{i['target_S']:,.0f}** (rough estimate, about 10 days from now).

**Stop-loss.** {'Buy the spread back if it rises to **₹%.2f** (double the credit).' % i['sl_price'] if is_credit else 'Sell the spread if it falls to **₹%.2f** (half the debit is gone).' % i['sl_price']}
Loss at stop ≈ **{_inr(sgn_loss * lot)} per lot**. That usually means the stock is around **₹{i['sl_S']:,.0f}** (rough estimate).

**Time exit.** Close the position by **{i['time_exit']:%a %d %b %Y}** even if neither level is hit. Stock options are physically settled: an in-the-money contract held into expiry can force you to take or give delivery of shares.

**Scanner exit.** Also close if the Buffett scanner turns this company 🔴 or its quality falls to Weak.
""")
        st.markdown("#### 💼 How many lots?")
        budget = p["capital"] * p["risk_pct"] / 100.0
        if i["lots"] >= 1:
            st.success(f"Your risk budget is {_inr(budget)} ({p['risk_pct']}% of {_inr(p['capital'])}). "
                       f"One lot risks {_inr(i['risk_lot'])}, so up to **{i['lots']} lot(s)**.")
        else:
            need = i["risk_lot"] / (p["risk_pct"] / 100.0)
            st.warning(f"One lot risks {_inr(i['risk_lot'])}, more than your risk budget of {_inr(budget)}. "
                       f"You would need about {_inr(need)} of capital at a {p['risk_pct']}% risk limit, or a narrower spread.")
        st.caption(i["margin_note"])
        st.caption(f"Estimated round-trip costs: about {_inr(i['costs'])} per lot "
                   f"({i['cost_ratio'] * 100:.0f}% of the maximum profit). Includes 0.15% STT on option sales, brokerage and exchange charges.")

    with t_time:
        tl = i.get("timeline") or bo.simulate_timeline(i)
        if not tl:
            st.info("Too few trading days before the time exit to estimate a timeline.")
        else:
            a1, a2, a3 = st.columns(3)
            a1.metric("🎯 Chance the target is hit", f"{tl['p_target'] * 100:.0f}%")
            a2.metric("🛑 Chance the stop-loss hits first", f"{tl['p_sl'] * 100:.0f}%")
            a3.metric("⌛ Neither: you exit on time", f"{tl['p_none'] * 100:.0f}%")
            if tl["eta_median"] is not None:
                st.success(f"**Expected target date: around {tl['eta_median']:%a %d %b %Y}.** When it does get hit, it is most often "
                           f"between **{tl['eta_q25']:%d %b}** and **{tl['eta_q75']:%d %b}**.")
            else:
                st.warning("In this model the target is rarely reached before your time exit. Treat this as a trade that mostly "
                           "ends at the time exit or the stop.")
            D = len(tl["days"])
            picks = sorted({min(D - 1, k) for k in (2, 4, 9, 14, 19)} | {D - 1})
            st.dataframe(pd.DataFrame([{
                "By": f"{tl['days'][k]:%a %d %b}", "Trading days from now": k + 1,
                "Target hit by then": f"{tl['p_target_cum'][k] * 100:.0f}%",
                "Stop-loss hit by then": f"{tl['p_sl_cum'][k] * 100:.0f}%"} for k in picks]),
                hide_index=True, use_container_width=True)
            st.line_chart(pd.DataFrame({"Target hit so far": tl["p_target_cum"] * 100, "Stop-loss hit so far": tl["p_sl_cum"] * 100},
                                       index=pd.Index(tl["days"], name="Date")))
            st.markdown(f"**If the stock goes nowhere:** the spread would be worth about **₹{tl['flat_value']:.2f}** on "
                        f"{i['time_exit']:%d %b}, which is **{tl['flat_pct_of_max']:+.0f}%** of the maximum profit "
                        f"({'time decay helps you' if tl['flat_pct_of_max'] > 0 else 'time decay hurts you'}).")
            st.caption(f"How this is estimated: {tl['n']:,} random price paths with {tl['sigma'] * 100:.0f}% volatility (average of the "
                       "market's implied volatility and the stock's recent real volatility). The spread is re-priced each trading day, "
                       "so time decay is included. Weekends are skipped, holidays are not. It is a model estimate, not a forecast: "
                       "results, news and gaps can change everything.")

    with t_greeks:
        g = i["greeks"]
        a, b, c, d = st.columns(4)
        a.metric("Delta (₹ per ₹1 move)", f"{g['delta'] * lot:+,.0f}")
        b.metric("Gamma (delta change per ₹1)", f"{g['gamma'] * lot:+.2f}")
        c.metric("Theta (₹ per day)", f"{g['theta'] * lot:+,.0f}")
        d.metric("Vega (₹ per 1% IV)", f"{g['vega'] * lot:+,.0f}")
        ivtxt = ("n/a" if i["iv_hv"] != i["iv_hv"] else
                 f"Implied volatility {i['iv'] * 100:.0f}% vs the stock's recent real volatility {i['hv'] * 100:.0f}% "
                 f"({'options look expensive, which favours selling' if i['iv_hv'] > 1.1 else 'options look cheap, which favours buying' if i['iv_hv'] < 0.9 else 'fairly priced'}).")
        st.markdown(f"""
- **Delta:** if the stock rises ₹10, this position gains about **{_inr(g['delta'] * lot * 10)}** (loses that much if it falls ₹10).
- **Gamma:** delta itself changes by about **{g['gamma'] * lot:+.2f}** for each ₹1 move, so profits and losses speed up as the stock moves.
- **Theta:** with no price move, each passing day changes your value by about **{_inr(g['theta'] * lot)}**. {'Time is on your side.' if g['theta'] > 0 else 'Time is working against you.'}
- **Vega:** if implied volatility rises 1 point, your value changes by about **{_inr(g['vega'] * lot)}**. {'You gain when volatility falls.' if g['vega'] < 0 else 'You gain when volatility rises.'}
- {ivtxt}
""")

    with t_pay:
        st.line_chart(bo.payoff_curve(i))
        st.caption("Profit or loss per lot before costs, for each possible stock price. The estimate line uses Black-Scholes with today's volatility.")

    with t_check:
        st.markdown("""
**Before you place the order**
- Open the live option chain on your broker or NSE. The numbers here are NSE's **end-of-day** prices, with no bid or ask. Skip the trade if any leg's bid-ask gap is wide (more than about 3 to 5% of its price).
- Check NSE announcements for a **results or board-meeting date** before expiry. Results can gap the price and collapse volatility.
- Check your broker's **margin calculator** and confirm the **lot size** (NSE revises stock lot sizes from time to time).
- Never add to a losing spread. Take the stop-loss.
""")
        if st.button("🔴 Try NSE live bid/ask for these legs", key="live_try"):
            try:
                live = bo.fetch_nse_live(i["symbol"], i["expiry"])
                rows_ = []
                for l in i["legs"]:
                    x = live.get((l["strike"], l["kind"]), {})
                    bid, ask = x.get("bid"), x.get("ask")
                    mid = (bid + ask) / 2 if bid and ask else None
                    rows_.append({"Contract": _contract(i, l), "Bid": bid, "Ask": ask, "Last": x.get("ltp"),
                                  "Gap % of mid": round((ask - bid) / mid * 100, 1) if mid else None})
                st.dataframe(pd.DataFrame(rows_), hide_index=True, use_container_width=True)
            except Exception as e:
                st.warning(str(e))
        st.markdown(f"""
**Official sources**
- [NSE option chain for {i['symbol']}](https://www.nseindia.com/option-chain)
- [NSE stock-option contract specifications](https://www.nseindia.com/products-services/equity-derivatives-individual-securities) (monthly expiry on the last Tuesday, lot sizes, strikes)
- [NSE: securities transaction tax rates](https://www.nseindia.com/static/products-services/equity-derivatives-securities-transaction-tax)
- [NSE: F&O reports and bhavcopy](https://www.nseindia.com/all-reports-derivatives)
- [SEBI study on individual F&O traders (FY25–FY26)](https://www.sebi.gov.in/sebi_data/attachdocs/aug-2026/1787233601328.pdf)
""")


if nav == NAV[4]:
    st.subheader("🎯 Options scanner")
    _s_ = st.session_state.get("opt_ideas")
    if _s_ and st.session_state.get("opt_sel") is not None:      # a trade is open: show only its plan
        render_idea(_s_["ideas"][st.session_state["opt_sel"]], _s_["params"])
        st.stop()
    st.warning("⚠️ **Options are the riskiest place to look for extra return.** SEBI's FY26 study found **87.7% of individual "
               "F&O traders lost money**, and options caused 92% of the losses. This tab only suggests **defined-risk spreads** "
               "(plus an optional cash-secured put) on companies your Buffett scan likes, with a fixed stop-loss and position size. "
               "That limits damage but cannot guarantee profit. Research tool, not investment advice.")
    with st.expander("📘 Options in plain English: expiry, delta, theta, gamma, vega"):
        st.markdown("""
**The basics**
- A **call** gains when the stock rises, a **put** gains when it falls. The **strike** is the agreed price, the **premium** is what the option costs, and a **lot** is the fixed quantity per contract.
- Premium = **intrinsic value** (how far in-the-money it is) + **time value** (the chance it moves further before expiry). Time value melts to zero at expiry.
- **Expiry:** NSE stock options are **monthly** and expire on the **last Tuesday** of the month (the previous trading day if it is a holiday). They are **physically settled**, so in-the-money contracts at expiry mean delivery of shares. That is why every plan here exits a week early.
- **Implied volatility (IV)** is the market's guess of future movement, built into the price. **Historical volatility (HV)** is what actually happened. IV above HV means options are expensive (better to sell); IV below HV means cheap (better to buy).

**The Greeks** (how the option's price reacts)

| Greek | Plain meaning | How this scanner uses it |
|---|---|---|
| **Delta** | Rupees gained per ₹1 rise in the stock (0 to 1 for calls, 0 to −1 for puts). Also a rough chance of finishing in-the-money. | Sells puts at delta −0.12 to −0.36 (about 64–88% chance of staying out of the money). Buys calls at delta 0.50–0.72. |
| **Gamma** | How fast delta changes. High near expiry and near the strike. | Avoids the last week, where gamma makes prices jump. |
| **Theta** | Rupees lost (or earned if you are the seller) per day from time passing. | Credit spreads earn theta, debit spreads pay it. |
| **Vega** | Rupees gained per 1-point rise in IV. | Sells when IV is high versus HV, buys when it is low. |

**Strategies**
- **Bull put spread (credit):** sell a put, buy a lower put. You are paid upfront and win if the stock stays above the short strike. Loss is capped at the strike gap minus the credit.
- **Bull call spread (debit):** buy a call, sell a higher call. Cheaper than a plain call, with capped profit and a loss limited to what you paid.
- **Buffett put (cash-secured):** sell a put at a price where you would be happy to own the company (at or below the scanner's buy-below price). You may have to buy the shares, so it is **not** defined-risk. It is off by default.
""")

    # ---------------- settings
    with st.expander("⚙️ Settings", expanded=False):
        s1, s2 = st.columns(2)
        capital = s1.number_input("Trading capital ₹", 50000, 100000000, 1000000, 50000)
        risk_pct = s2.slider("Maximum loss per trade, % of capital", 0.25, 3.0, 1.0, 0.25)
        verd = s1.multiselect("Use stocks rated", ["🟢 Buy zone", "🟡 Fair price", "🟠 Fully valued"], default=["🟢 Buy zone", "🟡 Fair price"])
        strat_names = {"Bull put spread (credit)": "bull_put", "Bull call spread (debit)": "bull_call",
                       "Buffett put (cash-secured, not defined-risk)": "buffett_put"}
        picked = s2.multiselect("Strategies", list(strat_names), default=["Bull put spread (credit)", "Bull call spread (debit)"])
        s3, s4 = st.columns(2)
        min_oi = s3.number_input("Minimum open interest per leg (lots)", 10, 100000, 200, 50)
        min_vol = s4.number_input("Minimum volume per leg (lots)", 1, 100000, 30, 10)
        rate = s3.number_input("Risk-free rate % (RBI repo is 6.00% since Dec 2026)", 0.0, 15.0, 6.0, 0.25)
        brok = s4.number_input("Brokerage per order ₹", 0.0, 200.0, 20.0, 5.0)
        fits_only = st.checkbox("Only show trades that fit my risk budget", value=True)

    # ---------------- 1) NSE's official data loads by itself
    fo = st.session_state.get("fo")
    if fo is None and not st.session_state.get("fo_err"):
        try:
            with st.spinner("Loading NSE's official F&O data…"):
                opts_, dt_, url_ = load_fo()
            fo = dict(opts=opts_, date=pd.Timestamp(dt_), src=url_, summary=bo.stock_summary(opts_))
            st.session_state["fo"] = fo
        except Exception as e:
            st.session_state["fo_err"] = str(e)

    def _fo_from_upload():
        up_ = st.session_state.get("fo_upload")
        if up_ is None:
            return
        try:
            o_ = bo.parse_bhavcopy(up_.getvalue())
            st.session_state["fo"] = dict(opts=o_, date=o_["date"].max(), src=f"uploaded file {up_.name}", summary=bo.stock_summary(o_))
            st.session_state.pop("fo_err", None)
            st.session_state.pop("opt_ideas", None)
        except Exception as e:
            st.session_state["fo_err"] = f"Could not read that file: {e}"

    if fo is None:
        st.error(st.session_state.get("fo_err", "NSE data not loaded."))
        st.file_uploader("Upload NSE's F&O bhavcopy (.zip or .csv)", type=["zip", "csv"], key="fo_upload", on_change=_fo_from_upload)
        if st.button("🔄 Try the NSE download again"):
            load_fo.clear()
            st.session_state.pop("fo_err", None)
            st.rerun()
        st.stop()

    summary, opts_all = fo["summary"], fo["opts"]
    age = (bo.ist_today() - pd.Timestamp(fo["date"]).date()).days
    cA, cB = st.columns([4, 1])
    cA.caption(f"📅 NSE data for **{pd.Timestamp(fo['date']):%d %b %Y}** · {len(summary)} F&O stocks · "
               f"{len(opts_all):,} option contracts · source: {fo['src']}")
    if cB.button("🔄 Refresh", use_container_width=True):
        load_fo.clear()
        for k_ in ("fo", "fo_err", "opt_ideas"):
            st.session_state.pop(k_, None)
        st.rerun()
    if age > 4:
        st.warning(f"This file is {age} days old. Refresh before trading.")

    # ---------------- 2) rate the F&O stocks with the Buffett scanner (only the first time; results are remembered)
    fno_syms = [bc.normalize_symbol(x) for x in summary["symbol"]]
    todo = [x for x in fno_syms if x not in res and x not in done]
    if todo:
        batch_ = todo[:40]
        bar = st.progress(0.0, text=f"Rating F&O companies with the Buffett scanner… {len(fno_syms) - len(todo)} of {len(fno_syms)} done")
        with ThreadPoolExecutor(max_workers=4) as ex_:
            for k_, (sym_, r_) in enumerate(zip(batch_, ex_.map(lambda x: run_one(x, cfg), batch_)), 1):
                bar.progress(k_ / len(batch_), text=f"Rating F&O companies… {len(fno_syms) - len(todo) + k_} of {len(fno_syms)} done")
                done.add(sym_)
                if r_ and "error" in r_:
                    st.session_state["errors"].append(r_["error"])
                elif r_:
                    st.session_state["results"][r_["symbol"]] = r_
        st.rerun()

    fno = set(summary["symbol"])
    in_fno = {k: r for k, r in res.items() if k.replace(".NS", "").replace(".BO", "") in fno}
    vset = {v[0] for v in verd}
    eligible = {k: r for k, r in in_fno.items() if r["verdict"][0] in vset and r["tier"] != "Weak"}
    m1, m2, m3 = st.columns(3)
    m1.metric("F&O stocks rated", len(in_fno))
    m2.metric("In your chosen rating bands", len(eligible))
    m3.metric("Strategies on", len(picked))
    if not eligible:
        st.info("No F&O stock is in the rating bands you chose right now. Widen the ratings in Settings (for example add 🟠 Fully valued).")
        st.stop()

    # ---------------- 3) trade ideas are built automatically (and rebuilt when settings change)
    sig = (str(fo["date"]), capital, risk_pct, tuple(sorted(vset)), tuple(picked), min_oi, min_vol, rate, brok, len(eligible))
    state_ = st.session_state.get("opt_ideas")
    if not state_ or state_.get("sig") != sig:
        params = dict(capital=float(capital), risk_pct=float(risk_pct), r=rate / 100.0, min_oi=float(min_oi),
                      min_vol=float(min_vol), strategies=tuple(strat_names[x] for x in picked), brokerage=float(brok))
        with st.spinner("Building today's option trades…"):
            def _hv(k_):
                try:
                    return k_.replace(".NS", "").replace(".BO", ""), bo.hist_vol(load_prices(k_)["Close"])
                except Exception:
                    return k_.replace(".NS", "").replace(".BO", ""), float("nan")
            with ThreadPoolExecutor(max_workers=4) as ex_:
                hv_map = dict(ex_.map(_hv, list(eligible)))
            metas = {k.replace(".NS", "").replace(".BO", ""): dict(
                name=r["name"], verdict=r["verdict"], tier=r["tier"], quality=r["quality"], fair=r["fair"],
                buy_below=r["buy_below"], exit_above=r["exit_above"]) for k, r in eligible.items()}
            ideas_ = bo.build_ideas(opts_all, summary, metas, hv_map, params, fo["date"])
        for n_, it_ in enumerate(ideas_):
            it_["id"] = n_
        state_ = dict(ideas=ideas_, params=params, n_stocks=len(eligible), sig=sig)
        st.session_state["opt_ideas"] = state_
        st.session_state["opt_sel"] = None

    # ---------------- 4) the ready-made list
    ideas_, params_ = state_["ideas"], state_["params"]
    shown_ = [x for x in ideas_ if x["lots"] >= 1] if fits_only else ideas_
    hidden_ = len(ideas_) - len(shown_)
    st.markdown(f"#### Today's trade ideas · {len(shown_)} from {state_['n_stocks']} stocks")
    if not shown_:
        st.info("No trades match right now. Either no liquid strikes passed the filters, or one lot risks more than your risk "
                "budget. Try a higher risk limit or capital, or lower the liquidity minimums in Settings.")
    if hidden_ and fits_only:
        st.caption(f"{hidden_} more ideas are hidden because one lot risks more than your budget of "
                   f"{_inr(params_['capital'] * params_['risk_pct'] / 100)}. Untick the box in Settings to see them.")
    st.caption("✅ fits your risk budget · ⚠️ one lot risks more than your budget · 'target ≈ date (chance)' is the model's expected "
               "target date and the chance of reaching it before the time exit · tap a trade for the full plan")
    for n_, x in enumerate(shown_[:25], 1):
        st.button(_idea_label(n_, x), key=f"quick_opt_{x['id']}", on_click=_open_idea, args=(x["id"],), use_container_width=True)
    if shown_:
        st.download_button("⬇️ Download ideas (CSV)", pd.DataFrame([{
            "Stock": x["name"], "Strategy": STRAT[x["strategy"]], "Expiry": x["expiry"].date(),
            "Legs": " / ".join(f"{l['action']} {l['strike']:g} {l['kind']}" for l in x["legs"]),
            "Net per share": x["net"], "Credit/Debit": x["net_kind"], "Max profit/lot": x["max_profit"] * x["lot"],
            "Max loss/lot": x["max_loss"] * x["lot"], "Win chance": x["pop"], "Score": x["score"],
            "Target spread price": x["target_price"], "Stop spread price": x["sl_price"],
            "Expected target date": (x["timeline"]["eta_median"].date() if x.get("timeline") and x["timeline"]["eta_median"] is not None else None),
            "Chance target hit": (x["timeline"]["p_target"] if x.get("timeline") else None),
            "Time exit": x["time_exit"].date(), "Lots for your risk": x["lots"]} for x in shown_]
        ).to_csv(index=False), "option_ideas.csv")
