import io
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st
import yfinance as yf

st.set_page_config(page_title="Market board", page_icon="📈", layout="centered")

LIST_URLS = [
    "https://niftyindices.com/IndexConstituent/ind_nifty500list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
]
LOCAL_LIST = Path(__file__).with_name("nifty500.csv")

INDICES = {
    "^BSESN": "Sensex", "^NSEI": "Nifty 50", "^NSEBANK": "Bank Nifty",
    "^DJI": "Dow Jones", "^GSPC": "S&P 500", "^IXIC": "Nasdaq",
    "^FTSE": "FTSE 100", "^N225": "Nikkei 225", "^HSI": "Hang Seng",
}


def nifty500():
    """Return {symbol.NS: company name}, falling back to the saved copy."""
    text = None
    for url in LIST_URLS:
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            r.raise_for_status()
            if "Symbol" in r.text[:500]:
                text = r.text
                try:
                    LOCAL_LIST.write_text(text, encoding="utf-8")
                except OSError:
                    pass
                break
        except requests.RequestException:
            continue
    if text is None:
        if not LOCAL_LIST.exists():
            raise RuntimeError(
                "Couldn't get the Nifty 500 list. Download ind_nifty500list.csv "
                "from niftyindices.com and save it as nifty500.csv next to app.py."
            )
        text = LOCAL_LIST.read_text(encoding="utf-8")
    df = pd.read_csv(io.StringIO(text))
    return {f"{s}.NS": n for s, n in zip(df["Symbol"], df["Company Name"])
            if not str(s).startswith("DUMMY")}


def quotes(names):
    """Latest close and change from the previous close for each symbol."""
    symbols = list(names)
    rows = []
    for i in range(0, len(symbols), 100):
        batch = symbols[i:i + 100]
        data = yf.download(batch, period="10d", interval="1d", group_by="ticker",
                           auto_adjust=False, progress=False, threads=True)
        for s in batch:
            try:
                close = data[s]["Close"].dropna()
                last, prev = float(close.iloc[-1]), float(close.iloc[-2])
            except (KeyError, IndexError):
                continue
            rows.append({"Symbol": s, "Name": names[s], "Price": last,
                         "Change": last - prev, "%": (last / prev - 1) * 100,
                         "Date": close.index[-1].date()})
    return pd.DataFrame(rows)


@st.cache_data(show_spinner="Getting index prices…")
def load_indices():
    return quotes(INDICES)


@st.cache_data(show_spinner="Checking about 500 Indian stocks. This takes a while…")
def load_india():
    names = nifty500()
    df = quotes(names)
    if df.empty:
        raise RuntimeError("No Indian prices came back. Wait a minute, then refresh.")
    latest = df["Date"].max()
    fresh = df[df["Date"] == latest]  # leave out stale prices
    return fresh, len(names) - len(fresh)


@st.cache_data(show_spinner="Getting US movers…")
def load_us(kind):
    result = yf.screen(kind, count=20)
    rows = []
    for q in result.get("quotes", []):
        rows.append({
            "Name": q.get("shortName") or q.get("symbol"),
            "Symbol": q.get("symbol"),
            "Price": q.get("regularMarketPrice"),
            "Change": q.get("regularMarketChange"),
            "%": q.get("regularMarketChangePercent"),
            "Date": datetime.fromtimestamp(
                q.get("regularMarketTime", 0), ZoneInfo("America/New_York")).date(),
        })
    if not rows:
        raise RuntimeError("No US movers came back. Wait a minute, then refresh.")
    return pd.DataFrame(rows)


@st.cache_data(show_spinner="Getting gold and silver…")
def load_metals():
    return quotes({"GC=F": "Gold", "SI=F": "Silver", "INR=X": "USD to INR"})


def table(df, currency=""):
    if df.empty:
        st.info("Nothing to show. Tap Refresh to try again.")
        return
    view = df[["Name", "Price", "%", "Change"]]
    styled = (view.style
              .format({"Price": currency + "{:,.2f}", "Change": "{:+,.2f}", "%": "{:+.2f}%"})
              .map(lambda v: f"color: {'#0a8f4d' if v > 0 else '#d33a2c' if v < 0 else 'gray'}",
                   subset=["%", "Change"]))
    st.dataframe(styled, hide_index=True, use_container_width=True,
                 height=38 + 35 * len(view))


def data_date(df):
    if not df.empty:
        st.caption(f"Prices for trading day {df['Date'].max():%d %b %Y}")


def show_indices():
    df = load_indices()
    table(df)
    data_date(df)
    st.caption(f"{len(INDICES) - len(df)} indices unavailable")


def show_india():
    df, failed = load_india()
    data_date(df)
    up, down = st.tabs(["Top 20 gainers", "Top 20 losers"])
    with up:
        table(df[df["%"] > 0].nlargest(20, "%"), "₹")
    with down:
        table(df[df["%"] < 0].nsmallest(20, "%"), "₹")
    st.caption(f"Nifty 500 stocks. {failed} skipped (no current price).")


def show_us():
    up, down = st.tabs(["Top 20 gainers", "Top 20 losers"])
    for tab, kind in ((up, "day_gainers"), (down, "day_losers")):
        with tab:
            df = load_us(kind)
            data_date(df)
            table(df, "$")


def show_metals():
    df = load_metals()
    by = {r["Symbol"]: r for r in df.to_dict("records")}
    if "INR=X" not in by:
        raise RuntimeError("The exchange rate is unavailable. Tap Refresh.")
    rate = by["INR=X"]["Price"]
    for symbol, label, grams in (("GC=F", "Gold per 10 g", 10), ("SI=F", "Silver per kg", 1000)):
        if symbol in by:
            q = by[symbol]
            st.metric(label, f"₹{q['Price'] * rate / 31.1035 * grams:,.0f}",
                      f"{q['%']:+.2f}% in US dollars")
        else:
            st.warning(f"{label} is unavailable.")
    data_date(df)
    st.caption(f"International spot-based estimate (futures), at ₹{rate:,.2f} per dollar. "
               "Excludes import duty, GST and local premiums.")


st.title("Market board")
if st.button("Refresh", type="primary", use_container_width=True) or "updated" not in st.session_state:
    st.cache_data.clear()
    st.session_state.updated = datetime.now(ZoneInfo("Asia/Kolkata"))
st.caption(f"Last refreshed {st.session_state.updated:%d %b, %I:%M %p} IST")

page = st.radio("Show", ["Indices", "India", "US", "Gold and silver"],
                horizontal=True, label_visibility="collapsed")
try:
    {"Indices": show_indices, "India": show_india,
     "US": show_us, "Gold and silver": show_metals}[page]()
except Exception as e:
    st.error(f"Couldn't load this section. {e}")
