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
    "^NSMIDCP": "Nifty Next 50", "NIFTY_MIDCAP_100.NS": "Nifty Midcap 100",
    "^CNXSC": "Nifty Smallcap 100", "^GDAXI": "DAX", "000001.SS": "Shanghai",
    "BTC-USD": "Bitcoin (USD)",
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


def table(df, currency="", decimals=2):
    if df.empty:
        st.info("Nothing to show. Tap Refresh to try again.")
        return
    view = df[["Name", "Price", "%", "Change"]]
    styled = (view.style
              .format({"Price": currency + f"{{:,.{decimals}f}}",
                       "Change": f"{{:+,.{decimals}f}}", "%": "{:+.2f}%"})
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


IMPORT_DUTY = 0.15  # customs duty on gold & silver (effective May 13, 2026)
GST = 0.03


def show_metals():
    df = load_metals()
    by = {r["Symbol"]: r for r in df.to_dict("records")}
    if "INR=X" not in by:
        raise RuntimeError("The exchange rate is unavailable. Tap Refresh.")
    rate = by["INR=X"]["Price"]
    for symbol, label, grams in (("GC=F", "Gold per 10 g (24K)", 10), ("SI=F", "Silver per kg (999)", 1000)):
        if symbol in by:
            q = by[symbol]
            intl = q["Price"] * rate / 31.1035 * grams
            retail = intl * (1 + IMPORT_DUTY) * (1 + GST)
            a, b = st.columns(2)
            a.metric(f"{label} — est. Indian retail", f"₹{retail:,.0f}",
                     f"{q['%']:+.2f}% in US dollars")
            b.metric(f"{label} — international", f"₹{intl:,.0f}",
                     "Excl. duty & GST", delta_color="off")
        else:
            st.warning(f"{label} is unavailable.")
    data_date(df)
    st.caption(f"Estimated from COMEX futures at ₹{rate:,.2f}/USD. "
               f"Indian retail adds {IMPORT_DUTY:.0%} customs duty + {GST:.0%} GST; "
               "actual showroom rates vary slightly by city and exclude making charges.")


MOOD = {"^INDIAVIX": "India VIX"}
OUTSIDE = {"INR=X": "USD to INR", "BZ=F": "Brent crude (USD)", "^TNX": "US 10-year yield (%)"}
SECTORS = {
    "^CNXIT": "IT", "^NSEBANK": "Bank", "^CNXAUTO": "Auto",
    "^CNXPHARMA": "Pharma", "^CNXFMCG": "FMCG", "^CNXMETAL": "Metal",
    "^CNXINFRA": "Infrastructure", "^CNXENERGY": "Energy", "^CNXREALTY": "Realty",
}
FNO_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
LOCAL_FNO = Path(__file__).with_name("fo_mktlots.csv")


@st.cache_data(show_spinner="Getting market mood…")
def load_mood():
    return quotes({**MOOD, **OUTSIDE, **SECTORS})


@st.cache_data(show_spinner="Getting the F&O stock list…")
def fno_symbols():
    try:
        r = requests.get(FNO_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        r.raise_for_status()
        text = r.text
        if "SYMBOL" not in text[:500]:
            raise ValueError("unexpected file")
        try:
            LOCAL_FNO.write_text(text, encoding="utf-8")
        except OSError:
            pass
    except (requests.RequestException, ValueError):
        if not LOCAL_FNO.exists():
            raise RuntimeError("Couldn't get the F&O list. Download fo_mktlots.csv "
                               "from NSE and save it next to app.py.")
        text = LOCAL_FNO.read_text(encoding="utf-8")
    return {line.split(",")[1].strip() + ".NS"
            for line in text.splitlines() if line.count(",") >= 2}


def show_mood():
    df = load_mood()
    india, failed = load_india()
    st.subheader("Rising and falling")
    a, b, c = st.columns(3)
    a.metric("Rising", int((india["%"] > 0).sum()))
    b.metric("Falling", int((india["%"] < 0).sum()))
    c.metric("Unchanged", int((india["%"] == 0).sum()))
    st.caption(f"Nifty 500, {india['Date'].max():%d %b %Y}. {failed} stocks skipped.")
    for title, group in (("Volatility", MOOD), ("Outside pressures", OUTSIDE), ("Sectors", SECTORS)):
        st.subheader(title)
        part = df[df["Symbol"].isin(group)] if not df.empty else df
        if title == "Sectors" and not part.empty:
            part = part.sort_values("%", ascending=False)
        table(part)
        data_date(part)
    sector_strength()


def sector_strength():
    df, idx = load_mood(), load_indices()
    nifty = idx[idx["Symbol"] == "^NSEI"]
    part = df[df["Symbol"].isin(SECTORS)]
    if nifty.empty or part.empty:
        return
    part = part[part["Date"] == nifty["Date"].iloc[0]]
    gap = (part["%"] - nifty["%"].iloc[0]).round(2)
    st.subheader("Sectors compared with Nifty 50 today")
    st.dataframe(pd.DataFrame({"Sector": part["Name"], "Points ahead or behind": gap})
                 .sort_values("Points ahead or behind", ascending=False),
                 hide_index=True, use_container_width=True)


FNO_CUES = {"BZ=F": "Brent crude (USD/bbl)", "CL=F": "WTI crude (USD/bbl)", "INR=X": "USD to INR"}


@st.cache_data(show_spinner="Getting crude oil prices…")
def load_fno_cues():
    return quotes(FNO_CUES)


def show_fno():
    st.subheader("Indian market direction")
    hist = history(("^NSEI", "^NSEBANK"))
    cols = st.columns(3)
    for col, (sym, label) in zip(cols[:2], (("^NSEI", "Nifty 50"), ("^NSEBANK", "Bank Nifty"))):
        if sym in hist:
            view, score = bias(indicators(hist[sym]))
            col.metric(label, view, f"{score} of 6 checks agree", delta_color="off")
        else:
            col.metric(label, "Unavailable", "Try Refresh", delta_color="off")

    symbols = fno_symbols()
    india, _ = load_india()
    df = india[india["Symbol"].isin(symbols)]
    up_count, down_count = int((df["%"] > 0).sum()), int((df["%"] < 0).sum())
    breadth = "Bullish" if up_count > down_count else "Bearish" if down_count > up_count else "Flat"
    cols[2].metric("F&O breadth", breadth, f"{up_count} rising / {down_count} falling", delta_color="off")
    st.caption("Rule-based direction from daily EMAs, RSI, MACD and Supertrend (5/6 required for Bullish/Bearish; otherwise No trade).")

    st.subheader("Crude oil & GIFT Nifty")
    cues = load_fno_cues()
    by = {r["Symbol"]: r for r in cues.to_dict("records")}
    rate = by["INR=X"]["Price"] if "INR=X" in by else None
    o1, o2, o3 = st.columns(3)
    for col, sym, label in ((o1, "BZ=F", "Brent crude"), (o2, "CL=F", "WTI crude")):
        if sym in by:
            q = by[sym]
            extra = f"{q['%']:+.2f}% (≈ ₹{q['Price'] * rate:,.0f}/bbl)" if rate else f"{q['%']:+.2f}%"
            col.metric(label, f"${q['Price']:,.2f}/bbl", extra)
        else:
            col.metric(label, "Unavailable", "Try Refresh", delta_color="off")
    o3.metric("GIFT Nifty", "Not in feed", "Live on NSE IX", delta_color="off")
    st.caption(
        "Live GIFT Nifty futures aren't available from Yahoo Finance (requires an NSE IX feed), "
        "so nothing is estimated here. Check live: "
        "[NSE IX](https://www.nseix.com/) · "
        "[Groww](https://groww.in/indices/global-indices/sgx-nifty) · "
        "[Zerodha](https://zerodha.com/market/giftnifty/) · "
        "[NiftyTrader](https://www.niftytrader.in/gift-nifty-live)"
    )

    data_date(df)
    up, down = st.tabs(["Top 20 gainers", "Top 20 losers"])
    with up:
        table(df[df["%"] > 0].nlargest(20, "%"), "₹")
    with down:
        table(df[df["%"] < 0].nsmallest(20, "%"), "₹")
    st.caption("F&O stocks by cash market price. These are not futures or option prices.")


ANALYSE = {"^NSEI": "Nifty 50", "^NSEBANK": "Bank Nifty", "^BSESN": "Sensex",
           "NIFTY_FIN_SERVICE.NS": "Fin Nifty", "NIFTY_MID_SELECT.NS": "Midcap Nifty"}


def indicators(df):
    d = df.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    c = d["Close"]
    for n in (9, 20, 50, 100, 200):
        d[f"EMA{n}"] = c.ewm(span=n, adjust=False).mean()
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    d["RSI"] = 100 - 100 / (1 + gain / loss)
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    d["MACDH"] = macd - macd.ewm(span=9, adjust=False).mean()
    mid, sd = c.rolling(20).mean(), c.rolling(20).std(ddof=0)
    d["BBU"], d["BBL"] = mid + 2 * sd, mid - 2 * sd
    tr = pd.concat([d["High"] - d["Low"], (d["High"] - c.shift()).abs(),
                    (d["Low"] - c.shift()).abs()], axis=1).max(axis=1)
    d["ATR"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    # Supertrend (ATR 14, multiplier 3)
    half = (d["High"] + d["Low"]) / 2
    up, dn = (half + 3 * d["ATR"]).tolist(), (half - 3 * d["ATR"]).tolist()
    close, trend = c.tolist(), [True] * len(d)
    for i in range(1, len(d)):
        if close[i - 1] <= up[i - 1]:
            up[i] = min(up[i], up[i - 1])
        if close[i - 1] >= dn[i - 1]:
            dn[i] = max(dn[i], dn[i - 1])
        trend[i] = close[i] > (dn[i] if trend[i - 1] else up[i])
    d["ST_UP"] = trend
    return d


def bias(d):
    x = d.iloc[-1]
    bull = [x.Close > x.EMA20, x.EMA20 > x.EMA50, x.Close > x.EMA200,
            x.RSI > 55, x.MACDH > 0, x.ST_UP]
    bear = [x.Close < x.EMA20, x.EMA20 < x.EMA50, x.Close < x.EMA200,
            x.RSI < 45, x.MACDH < 0, not x.ST_UP]
    if sum(bull) >= 5:
        return "Bullish", int(sum(bull))
    if sum(bear) >= 5:
        return "Bearish", int(sum(bear))
    return "No trade", int(max(sum(bull), sum(bear)))


@st.cache_data(show_spinner="Getting price history…")
def history(symbols):
    out = {}
    for i in range(0, len(symbols), 50):
        batch = list(symbols[i:i + 50])
        data = yf.download(batch, period="2y", interval="1d", group_by="ticker",
                           auto_adjust=False, progress=False)
        for sym in batch:
            try:
                d = data[sym].dropna(subset=["Close"])
            except KeyError:
                continue
            if len(d) >= 200:
                out[sym] = d
    return out


def show_analysis():
    stock = st.text_input("NSE stock symbol (leave blank to pick an index)").strip().upper()
    if stock:
        sym = stock if stock.endswith(".NS") else stock + ".NS"
    else:
        sym = st.selectbox("Index", list(ANALYSE), format_func=ANALYSE.get)
    got = history((sym,))
    if sym not in got:
        st.warning("Not enough data for this symbol. No trade.")
        return
    d = indicators(got[sym])
    x, prev = d.iloc[-1], d.iloc[-2]
    view, score = bias(d)
    st.caption(f"Daily candle of {d.index[-1]:%d %b %Y}. Delayed Yahoo data; "
               "today's candle is incomplete during market hours.")
    st.metric("Market direction", view, f"{score} of 6 checks agree", delta_color="off")
    weekly = d["Close"].resample("W-FRI").last().dropna()
    above = weekly.iloc[-1] > weekly.ewm(span=20, adjust=False).mean().iloc[-1]
    st.write(f"Weekly trend: {'above' if above else 'below'} its 20-week EMA")
    st.line_chart(d[["Close", "EMA9", "EMA20", "EMA50", "EMA100", "EMA200"]].tail(120))
    pivot = (prev.High + prev.Low + prev.Close) / 3
    hi, lo = d["High"].tail(60).max(), d["Low"].tail(60).min()
    levels = {
        "Close": x.Close, "RSI 14": x.RSI, "MACD histogram": x.MACDH,
        "Bollinger upper": x.BBU, "Bollinger lower": x.BBL,
        "Support 1 (pivot)": 2 * pivot - prev.High,
        "Resistance 1 (pivot)": 2 * pivot - prev.Low,
        "60-day Fib 38.2%": hi - (hi - lo) * 0.382,
        "60-day Fib 61.8%": hi - (hi - lo) * 0.618,
    }
    st.dataframe(pd.DataFrame({"Measure": levels.keys(),
                               "Value": [f"{v:,.2f}" for v in levels.values()]}),
                 hide_index=True, use_container_width=True)
    if view == "No trade":
        st.info("NO TRADE. The indicators don't agree.")
        return
    side = 1 if view == "Bullish" else -1
    entry = x.High if side == 1 else x.Low
    risk = 1.5 * x.ATR
    st.subheader("Rule-based levels on the underlying")
    st.write(f"Trigger {'above' if side == 1 else 'below'} **{entry:,.2f}**, "
             f"stop **{entry - side * risk:,.2f}**")
    st.write("Targets: " + ", ".join(f"{entry + side * n * risk:,.2f}" for n in (1, 2, 3))
             + " (1, 2 and 3 times the risk)")
    st.caption("Invalid if the stop is hit before the trigger. These are not option "
               "premiums, strikes or advice. Check events, expiry and liquidity.")


def show_scanner():
    names = nifty500()
    symbols = tuple(sorted(fno_symbols() & set(names)))
    rows = []
    for sym, raw in history(symbols).items():
        d = indicators(raw)
        x, past = d.iloc[-1], d.iloc[-21:-1]
        avg = past["Volume"].mean()
        vol = x.Volume / avg if avg else 0
        view, score = bias(d)
        rows.append({"Stock": sym[:-3], "Close": round(float(x.Close), 2), "View": view,
                     "Checks": score, "Volume x": round(float(vol), 2),
                     "Breakout": bool(x.Close > past["High"].max() and vol >= 1.5),
                     "Breakdown": bool(x.Close < past["Low"].min() and vol >= 1.5),
                     "Near 52w high": bool(x.Close >= 0.98 * d["High"].tail(252).max()),
                     "Near 52w low": bool(x.Close <= 1.02 * d["Low"].tail(252).min()),
                     "Date": d.index[-1].date()})
    df = pd.DataFrame(rows)
    if df.empty:
        st.warning("No data came back. Tap Refresh later.")
        return
    df = df[df["Date"] == df["Date"].max()]
    data_date(df)
    lists = {
        "Top 5 bullish": df[df["View"] == "Bullish"].nlargest(5, ["Checks", "Volume x"]),
        "Top 5 bearish": df[df["View"] == "Bearish"].nlargest(5, ["Checks", "Volume x"]),
        "Top 5 high volume": df.nlargest(5, "Volume x"),
        "Breakouts": df[df["Breakout"]], "Breakdowns": df[df["Breakdown"]],
        "Within 2% of 52-week high": df[df["Near 52w high"]],
        "Within 2% of 52-week low": df[df["Near 52w low"]],
    }
    for title, part in lists.items():
        st.subheader(title)
        if part.empty:
            st.write("None today.")
        else:
            st.dataframe(part[["Stock", "Close", "Checks", "Volume x"]],
                         hide_index=True, use_container_width=True)
    st.caption("Not available from this data: OI, PCR, Max Pain, option chain, "
               "FII/DII and GIFT Nifty. Nothing is estimated for them.")


@st.cache_data(show_spinner="Getting company figures…")
def company(sym):
    return yf.Ticker(sym).info


def show_company():
    stock = st.text_input("NSE stock symbol, for example TCS").strip().upper()
    if not stock:
        return
    i = company(stock if stock.endswith(".NS") else stock + ".NS")
    if not i.get("longName"):
        st.warning("No company data found. Check the symbol.")
        return

    def show(key, scale=1, suffix=""):
        v = i.get(key)
        return f"{v * scale:,.2f}{suffix}" if isinstance(v, (int, float)) else "Not available"

    st.subheader(i["longName"])
    st.write(i.get("sector", "Sector not available"))
    rows = {
        "Price (₹)": show("currentPrice"),
        "Market cap (₹ crore)": show("marketCap", 1e-7),
        "P/E": show("trailingPE"), "P/B": show("priceToBook"),
        "EPS (₹)": show("trailingEps"),
        "Return on equity": show("returnOnEquity", 100, "%"),
        "Debt to equity": show("debtToEquity", 0.01),
        "Revenue growth": show("revenueGrowth", 100, "%"),
        "Profit growth": show("earningsGrowth", 100, "%"),
        "Operating cash flow (₹ crore)": show("operatingCashflow", 1e-7),
        "Annual dividend per share (₹)": show("dividendRate"),
        "52-week high (₹)": show("fiftyTwoWeekHigh"),
        "52-week low (₹)": show("fiftyTwoWeekLow"),
    }
    st.dataframe(pd.DataFrame({"Measure": rows.keys(), "Value": rows.values()}),
                 hide_index=True, use_container_width=True)
    st.caption("Yahoo figures can be old or wrong. Check company filings on NSE or BSE "
               "before deciding. Compare ratios with similar companies.")


def show_size():
    st.subheader("Position size")
    kind = st.selectbox("Trade", ["Buy option", "Buy futures", "Sell futures", "Sell option"])
    entry = st.number_input("Entry price (₹ per unit)", min_value=0.0, value=None, step=0.05)
    stop = st.number_input("Stop-loss price (₹ per unit)", min_value=0.0, value=None, step=0.05)
    capital = st.number_input("Your trading capital (₹)", min_value=0.0, value=None, step=10000.0)
    max_loss = capital * 0.01 if capital else None
    if max_loss:
        st.caption(f"Maximum risk at 1% of capital: ₹{max_loss:,.0f}")
    lot = st.number_input("Lot size (check with your broker)", min_value=1, value=65, step=1)
    charges = st.number_input("Charges and slippage per lot (₹, your estimate)",
                              min_value=0.0, value=100.0, step=10.0)
    if entry is None or stop is None or not max_loss or not entry:
        st.info("Enter the entry price, stop-loss and capital.")
        return
    buying = kind.startswith("Buy")
    if (buying and stop >= entry) or (not buying and stop <= entry):
        st.error(f"For this trade, the stop-loss must be {'below' if buying else 'above'} the entry price.")
        return
    per_lot = abs(entry - stop) * lot + charges
    lots = int(max_loss // per_lot)
    st.metric("Lots that fit", lots)
    st.write(f"Planned loss per lot: ₹{per_lot:,.0f}")
    if lots == 0:
        st.warning("Even one lot is over your maximum loss. Skip this trade.")
    else:
        st.write(f"Planned loss for {lots} lots: ₹{lots * per_lot:,.0f}")
        if kind == "Buy option":
            full = lots * (entry * lot + charges)
            st.write(f"Premium plus charges, all of which you could lose: ₹{full:,.0f}")
            if full > max_loss:
                st.warning("If the stop doesn't fill, you could lose more than your maximum.")
        else:
            st.warning("Check the margin with your broker. A price gap can take the loss "
                       "well past your stop.")


CRYPTO = {
    "BTC-USD": "Bitcoin", "ETH-USD": "Ethereum", "SOL-USD": "Solana", "BNB-USD": "BNB",
    "XRP-USD": "XRP", "DOGE-USD": "Dogecoin", "ADA-USD": "Cardano", "AVAX-USD": "Avalanche",
}

FUTURES_GROUPS = {
    "Equity index futures": {
        "ES=F": "S&P 500 E-mini", "NQ=F": "Nasdaq 100 E-mini",
        "YM=F": "Dow Jones Mini", "RTY=F": "Russell 2000 E-mini",
    },
    "Energy & metals futures": {
        "CL=F": "WTI Crude Oil", "BZ=F": "Brent Crude Oil", "NG=F": "Natural Gas",
        "GC=F": "Gold", "SI=F": "Silver", "HG=F": "Copper",
    },
    "US Treasury futures": {
        "ZN=F": "US 10-Year T-Note", "ZB=F": "US 30-Year T-Bond",
    },
}

FOREX_INR = {
    "INR=X": "USD / INR", "EURINR=X": "EUR / INR", "GBPINR=X": "GBP / INR",
    "JPYINR=X": "JPY / INR", "AUDINR=X": "AUD / INR", "CADINR=X": "CAD / INR",
    "SGDINR=X": "SGD / INR", "AEDINR=X": "AED / INR",
}
FOREX_GLOBAL = {
    "EURUSD=X": "EUR / USD", "GBPUSD=X": "GBP / USD", "JPY=X": "USD / JPY",
    "CHF=X": "USD / CHF", "AUDUSD=X": "AUD / USD", "DX-Y.NYB": "US Dollar Index (DXY)",
}

POPULAR_MFS = {
    "122639": "Parag Parikh Flexi Cap (Direct G)",
    "118955": "HDFC Flexi Cap (Direct G)",
    "118989": "HDFC Mid Cap (Direct G)",
    "118968": "HDFC Balanced Advantage (Direct G)",
    "125497": "SBI Small Cap (Direct G)",
    "120716": "UTI Nifty 50 Index (Direct G)",
}


@st.cache_data(show_spinner="Getting crypto prices…")
def load_crypto():
    return quotes({**CRYPTO, "INR=X": "USD to INR"})


@st.cache_data(show_spinner="Getting futures prices…")
def load_futures():
    all_syms = {k: v for g in FUTURES_GROUPS.values() for k, v in g.items()}
    return quotes(all_syms)


@st.cache_data(show_spinner="Getting forex rates…")
def load_forex():
    return quotes({**FOREX_INR, **FOREX_GLOBAL})


@st.cache_data(show_spinner="Getting mutual fund NAV…")
def load_mf_history(scheme_code):
    r = requests.get(f"https://api.mfapi.in/mf/{scheme_code}", timeout=15)
    r.raise_for_status()
    payload = r.json()
    raw = payload.get("data") or []
    if not raw:
        return payload.get("meta", {}), pd.DataFrame()
    df = pd.DataFrame(raw)
    df["Date"] = pd.to_datetime(df["date"], format="%d-%m-%Y", errors="coerce")
    df["NAV"] = pd.to_numeric(df["nav"], errors="coerce")
    df = df.dropna(subset=["Date", "NAV"]).sort_values("Date").reset_index(drop=True)
    return payload.get("meta", {}), df


@st.cache_data(show_spinner="Searching mutual funds…")
def search_mfs(query):
    r = requests.get("https://api.mfapi.in/mf/search", params={"q": query}, timeout=15)
    r.raise_for_status()
    return r.json() or []


def mf_returns(df):
    """Latest NAV, date, and 1D / 1M / 1Y percentage changes."""
    last_nav, last_date = float(df["NAV"].iloc[-1]), df["Date"].iloc[-1]

    def pct_since(days):
        if days == 0:
            if len(df) < 2:
                return None
            prev = float(df["NAV"].iloc[-2])
        else:
            cutoff = last_date - pd.Timedelta(days=days)
            older = df[df["Date"] <= cutoff]
            if older.empty:
                return None
            prev = float(older["NAV"].iloc[-1])
        return (last_nav / prev - 1) * 100 if prev else None

    return last_nav, last_date, pct_since(0), pct_since(30), pct_since(365)


def show_crypto():
    df = load_crypto()
    if df.empty:
        st.info("No crypto prices came back. Tap Refresh to try again.")
        return
    unit = st.radio("Display prices in", ["USD", "INR"], horizontal=True)
    rate_row = df[df["Symbol"] == "INR=X"]
    coins = df[df["Symbol"].isin(CRYPTO)].copy()
    currency = "$"
    if unit == "INR" and not rate_row.empty:
        rate = float(rate_row["Price"].iloc[0])
        coins["Price"] = coins["Price"] * rate
        coins["Change"] = coins["Change"] * rate
        currency = "₹"
        st.caption(f"Converted at ₹{rate:,.2f}/USD.")
    elif unit == "INR":
        st.warning("USD/INR rate unavailable; showing USD prices.")
    table(coins, currency)
    data_date(coins)
    st.caption("Major crypto spot proxies from Yahoo Finance (24/7 market; daily candles).")


def show_futures():
    df = load_futures()
    for title, group in FUTURES_GROUPS.items():
        st.subheader(title)
        part = df[df["Symbol"].isin(group)] if not df.empty else df
        table(part, "$")
    data_date(df)
    st.caption("Global COMEX / CME / NYMEX / CBOT futures in USD from Yahoo Finance. "
               "Indian index and stock futures (Nifty, Bank Nifty, GIFT Nifty) require an NSE/NSE IX feed.")


def show_forex():
    df = load_forex()
    st.subheader("INR pairs")
    inr_df = df[df["Symbol"].isin(FOREX_INR)] if not df.empty else df
    table(inr_df, "₹", decimals=4)
    st.subheader("Major global pairs & DXY")
    glob_df = df[df["Symbol"].isin(FOREX_GLOBAL)] if not df.empty else df
    table(glob_df, "", decimals=4)
    data_date(df)
    st.caption("Indicative spot exchange rates from Yahoo Finance.")


def show_mutual_funds():
    st.subheader("Popular Direct Growth funds")
    rows = []
    for code, label in POPULAR_MFS.items():
        try:
            _, hist = load_mf_history(code)
            if hist.empty:
                continue
            nav, dt, d1, m1, y1 = mf_returns(hist)
            rows.append({
                "Fund": label, "NAV (₹)": nav, "Date": dt.strftime("%d %b %Y"),
                "1D %": d1, "1M %": m1, "1Y %": y1,
            })
        except requests.RequestException:
            continue
    if rows:
        mf_df = pd.DataFrame(rows)
        pct_cols = ["1D %", "1M %", "1Y %"]
        styled = (mf_df.style
                  .format({"NAV (₹)": "₹{:,.2f}", "1D %": "{:+.2f}%",
                           "1M %": "{:+.2f}%", "1Y %": "{:+.2f}%"}, na_rep="—")
                  .map(lambda v: (f"color: {'#0a8f4d' if v > 0 else '#d33a2c' if v < 0 else 'gray'}"
                                  if pd.notna(v) else ""),
                       subset=pct_cols))
        st.dataframe(styled, hide_index=True, use_container_width=True,
                     height=38 + 35 * len(mf_df))
    else:
        st.info("Couldn't reach MFapi.in right now. Tap Refresh to try again.")

    st.subheader("Search any Indian mutual fund")
    query = st.text_input("Fund name, for example Nifty 50 or Parag Parikh").strip()
    if query:
        results = search_mfs(query)[:20]
        if not results:
            st.warning("No matching schemes found.")
        else:
            options = {str(r["schemeCode"]): f"{r['schemeName']} ({r['schemeCode']})" for r in results}
            chosen = st.selectbox("Select scheme", list(options), format_func=options.get)
            meta, hist = load_mf_history(chosen)
            if hist.empty:
                st.warning("No NAV history available for this scheme.")
            else:
                nav, dt, d1, m1, y1 = mf_returns(hist)
                st.write(f"**{meta.get('scheme_name', options[chosen])}** · {meta.get('fund_house', '')}")
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Latest NAV", f"₹{nav:,.4f}", dt.strftime("%d %b %Y"), delta_color="off")
                for col, lbl, val in ((c2, "1 day", d1), (c3, "1 month", m1), (c4, "1 year", y1)):
                    col.metric(lbl, f"{val:+.2f}%" if val is not None else "—")
                year_df = hist[hist["Date"] >= dt - pd.Timedelta(days=365)].set_index("Date")[["NAV"]]
                st.line_chart(year_df)
    st.caption("Official AMFI NAV history via MFapi.in. Mutual fund NAVs update once each business day (typically evening IST). Past returns do not guarantee future returns.")


st.title("Market board")
if st.button("Refresh", type="primary", use_container_width=True) or "updated" not in st.session_state:
    st.cache_data.clear()
    st.session_state.updated = datetime.now(ZoneInfo("Asia/Kolkata"))
st.caption(f"Last refreshed {st.session_state.updated:%d %b, %I:%M %p} IST")

PAGES = {
    "Indices": show_indices,
    "Mood": show_mood,
    "India": show_india,
    "F&O": show_fno,
    "Crypto": show_crypto,
    "Futures": show_futures,
    "Forex": show_forex,
    "Mutual funds": show_mutual_funds,
    "US": show_us,
    "Gold and silver": show_metals,
    "Analysis": show_analysis,
    "Scanner": show_scanner,
    "Company": show_company,
    "Position size": show_size,
}
page = st.radio("Show", list(PAGES), horizontal=True, label_visibility="collapsed")
try:
    PAGES[page]()
except Exception as e:
    st.error(f"Couldn't load this section. {e}")
