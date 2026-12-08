"""
buffett_universe.py - loads the OFFICIAL NSE index constituent lists (Nifty 500, Nifty Microcap 250, etc.).

NSE Indices publishes each index's stock list as a CSV with the columns
    Company Name, Industry, Symbol, Series, ISIN Code
We try several official NSE hosts (they move the files around from time to time), then fall back
to a file you upload yourself (download it from the index page on nseindia.com / niftyindices.com).
"""
import io
import urllib.request

import pandas as pd

HOSTS = [
    "https://nsearchives.nseindia.com/content/indices/",
    "https://archives.nseindia.com/content/indices/",
    "https://www.niftyindices.com/IndexConstituent/",
]

FILES = {
    "Nifty 500": ["ind_nifty500list.csv"],
    "Nifty Microcap 250": ["ind_niftymicrocap250_list.csv"],
    "Nifty Total Market (~750)": ["ind_niftytotalmarket_list.csv"],
    "Nifty Midcap 150": ["ind_niftymidcap150list.csv"],
    "Nifty Smallcap 250": ["ind_niftysmallcap250list.csv"],
}

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept": "text/csv,*/*"}


def parse_constituents(raw_bytes):
    df = pd.read_csv(io.BytesIO(raw_bytes))
    df.columns = [c.strip() for c in df.columns]
    if "Symbol" not in df.columns:
        raise ValueError("CSV has no 'Symbol' column; is this an NSE index constituent file?")
    keep = [c for c in ["Company Name", "Industry", "Symbol", "ISIN Code"] if c in df.columns]
    df = df[keep].dropna(subset=["Symbol"]).drop_duplicates("Symbol")
    df["Symbol"] = df["Symbol"].astype(str).str.strip().str.upper()
    return df.reset_index(drop=True)


def download(index_name):
    """Return (DataFrame, source_url). Raises RuntimeError if every official host fails."""
    errs = []
    for fname in FILES[index_name]:
        for host in HOSTS:
            url = host + fname
            try:
                req = urllib.request.Request(url, headers=UA)
                with urllib.request.urlopen(req, timeout=25) as r:
                    return parse_constituents(r.read()), url
            except Exception as e:
                errs.append(f"{url}: {type(e).__name__}")
    raise RuntimeError("Could not download the official list. Tried: " + "; ".join(errs[:6]))
