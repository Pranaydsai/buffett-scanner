"""One-click Buffett scanner UI.  Run via run_scanner.bat (Windows) or run_scanner.command (Mac)."""
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import streamlit as st

import buffett_core as bc
import buffett_watchlist as wl

st.set_page_config(page_title="Buffett Scanner India", page_icon="🏛️", layout="wide", initial_sidebar_state="collapsed")

DEFAULT_UNIVERSE = """HINDUNILVR NESTLEIND ITC BRITANNIA DABUR COLPAL MARICO ASIANPAINT PIDILITIND BERGEPAINT
TITAN PAGEIND DMART HAVELLS POLYCAB ASTRAL TCS INFY HCLTECH PERSISTENT KPITTECH TATAELXSI
SUNPHARMA DIVISLAB ABBOTINDIA CIPLA MARUTI BAJAJ-AUTO EICHERMOT HEROMOTOCO
HDFCBANK ICICIBANK KOTAKBANK AXISBANK BAJFINANCE CHOLAFIN MUTHOOTFIN HDFCAMC CDSL SBILIFE
RELIANCE LT ULTRACEMCO BEL"""


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def load(symbol):
    return bc.fetch(symbol)


def run_one(sym, cfg):
    try:
        r = bc.analyze(sym, load(sym), cfg)
        return r if r else {"error": f"{sym}: Yahoo returned too little data (price or statements missing)"}
    except Exception as e:  # keep scanning even if one company fails
        return {"error": f"{sym}: {e}"}


# ------------------------------------------------------------------ sidebar
st.sidebar.title("🏛️ Buffett Scanner")
st.sidebar.caption("Wonderful company at a fair price")
universe = st.sidebar.text_area("Companies to scan (NSE symbols)", DEFAULT_UNIVERSE, height=200)
with st.sidebar.expander("Settings (optional)"):
    req = st.slider("Your required yearly return %", 10, 18, 12)
    mos = st.slider("Safety cushion to buy %", 10, 40, 25)
    exit_p = st.slider("Exit when price is above fair value by %", 10, 60, 30)
cfg = dict(discount=req / 100, mos_buy=mos / 100, exit_premium=exit_p / 100)
go = st.sidebar.button("🔍 SCAN NOW", type="primary", use_container_width=True)

st.title("🏛️ Buffett Scanner · India")
go = st.button("🔍 SCAN NOW", type="primary", use_container_width=True, key="scan_main") or go
st.write("Click **SCAN NOW**. Companies are scored on business quality, then valued. "
         "🟢 = wonderful business at a good price.")

if go:
    syms = [bc.normalize_symbol(s) for s in universe.replace(",", " ").split() if s.strip()]
    results, errors = [], []
    bar = st.progress(0.0, text="Downloading company data…")
    with ThreadPoolExecutor(max_workers=6) as ex:
        for i, r in enumerate(ex.map(lambda s: run_one(s, cfg), syms), 1):
            bar.progress(i / len(syms), text=f"Analysed {i} of {len(syms)}")
            if r and "error" in r:
                errors.append(r["error"])
            elif r:
                results.append(r)
    bar.empty()
    st.session_state["results"] = {r["symbol"]: r for r in results}
    st.session_state["errors"] = errors
    st.session_state["scanned"] = len(syms)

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

tab1, tab2, tab3 = st.tabs(["📋 Scan results", "🔎 Company report", "⭐ Watchlist"])

# ------------------------------------------------------------------ tab 1
with tab1:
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
                "Price ₹": round(r["price"], 1), "Fair value ₹": round(r["fair"], 1),
                "Buy below ₹": round(r["buy_below"], 1), "Exit above ₹": round(r["exit_above"], 1),
                "Upside %": round(r["upside"] * 100, 0) if r["upside"] == r["upside"] else None,
                "Quality /100": r["quality"], "Verdict": r["verdict"],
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
        st.dataframe(df, use_container_width=True, hide_index=True, height=560)
        st.download_button("⬇️ Download results (CSV)", df.to_csv(index=False), "buffett_scan.csv")
        cands = [f"{r['name']} ({k.replace('.NS', '')})" for k, r in res.items() if r["tier"] != "Weak"]
        add_pick = st.multiselect("⭐ Add to watchlist (good businesses only)", cands)
        if st.button("Add selected to watchlist") and add_pick:
            for p in add_pick:
                wl.add(p.split("(")[-1].rstrip(")"))
            st.session_state.pop("wl_status", None)
            st.success(f"Added {len(add_pick)}. Open the ⭐ Watchlist tab.")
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
with tab2:
    pick = st.selectbox("Choose a scanned company", [""] + [f"{r['name']} ({k})" for k, r in res.items()])
    typed = st.text_input("…or type any NSE symbol (e.g. TATAMOTORS)")
    rep = None
    if typed.strip():
        sym = bc.normalize_symbol(typed)
        rep = run_one(sym, cfg)
        if rep and "error" in rep:
            st.error(rep["error"]); rep = None
        elif rep is None:
            st.error("Not enough data for this symbol.")
    elif pick:
        rep = res[pick.split("(")[-1].rstrip(")")]

    if rep:
        st.header(rep["name"])
        st.caption(f"{rep['sector']} · {rep['industry']} · {rep['model']}")
        st.subheader(rep["verdict"])
        st.write(rep["summary"])
        if st.button("⭐ Add to watchlist", key="add_rep"):
            wl.add(rep["symbol"])
            st.session_state.pop("wl_status", None)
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
        st.caption(f"Based on {rep['years_of_data']} years of data from Yahoo Finance. "
                   "Cross-check against annual reports. Research tool, not investment advice.")

# ------------------------------------------------------------------ tab 3
with tab3:
    if wl.storage_mode() == "local" and not st.session_state.get("_local_ok"):
        st.caption("💾 Watchlist is saved on this device. For phone/cloud use, see the mobile setup guide.")
    st.write("Add companies you want to own at the right price. You get a 🔔 banner when one enters its buy zone. "
             "For phone/email alerts even when this page is closed, see the setup note at the bottom.")
    c1, c2, c3 = st.columns([2, 2, 1])
    new_sym = c1.text_input("NSE symbol", key="wl_sym", placeholder="e.g. TITAN")
    new_tgt = c2.number_input("Your own buy price ₹ (optional; 0 = use scanner's buy-below)", min_value=0.0, value=0.0)
    if c3.button("➕ Add", use_container_width=True) and new_sym.strip():
        wl.add(new_sym, new_tgt or None)
        st.session_state.pop("wl_status", None)
        st.rerun()

    items = wl.load_watchlist()
    if not items:
        st.info("Your watchlist is empty.")
    else:
        if st.button("🔄 Check prices now"):
            load.clear()
            st.session_state.pop("wl_status", None)
            st.rerun()
        rows = []
        for x in st.session_state.get("wl_status", []):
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
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        rm = st.selectbox("Remove a company", [""] + [i["symbol"] for i in items])
        if rm and st.button("🗑️ Remove"):
            wl.remove(rm)
            st.session_state.pop("wl_status", None)
            st.rerun()

    with st.expander("📲 Get alerts even when this page is closed"):
        st.markdown("""
1. Double-click **schedule_daily_alert.bat** once. It checks your watchlist every weekday at 4:00 PM, after the market closes.
2. For **Telegram** or **email** alerts, open `alert_config.json`, set `"enabled": true` and fill in the details
   (Telegram: create a bot with @BotFather and use its token plus your chat id. Gmail: use an *app password*, not your normal one).
3. A desktop pop-up appears by default. You are alerted only when a stock *enters* the buy zone.
""")
