import io
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st
import yfinance as yf

st.set_page_config(
    page_title="Market board",
    page_icon=":material/candlestick_chart:",
    layout="wide",
)

UP_COLOR = "#22C55E"
DOWN_COLOR = "#EF4444"
FLAT_COLOR = "#8E9299"

LIST_URLS = [
    "https://niftyindices.com/IndexConstituent/ind_nifty500list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
]
LOCAL_LIST = Path(__file__).with_name("nifty500.csv")

INDICES = {
    "^BSESN": "Sensex",
    "^NSEI": "Nifty 50",
    "^NSEBANK": "Bank Nifty",
    "^DJI": "Dow Jones",
    "^GSPC": "S&P 500",
    "^IXIC": "Nasdaq",
    "^FTSE": "FTSE 100",
    "^N225": "Nikkei 225",
    "^HSI": "Hang Seng",
}

MOOD = {"^INDIAVIX": "India VIX"}
OUTSIDE = {
    "INR=X": "USD to INR",
    "BZ=F": "Brent crude (USD)",
    "^TNX": "US 10-year yield (%)",
}
SECTORS = {
    "^CNXIT": "IT",
    "^NSEBANK": "Bank",
    "^CNXAUTO": "Auto",
    "^CNXPHARMA": "Pharma",
    "^CNXFMCG": "FMCG",
    "^CNXMETAL": "Metal",
}
FNO_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
LOCAL_FNO = Path(__file__).with_name("fo_mktlots.csv")

PAGES = [
    "Indices",
    "Mood",
    "India",
    "F&O",
    "US",
    "Gold and silver",
    "Position size",
]

CHART_PERIODS = ["1mo", "3mo", "6mo"]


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
    return {
        f"{s}.NS": n
        for s, n in zip(df["Symbol"], df["Company Name"])
        if not str(s).startswith("DUMMY")
    }


def _extract_ticker_df(data, symbol, single):
    """Return OHLCV dataframe for one symbol from a yf.download result."""
    if data is None or data.empty:
        return pd.DataFrame()
    if single:
        part = data.copy()
        if isinstance(part.columns, pd.MultiIndex):
            part.columns = part.columns.get_level_values(0)
        return part
    try:
        return data[symbol].copy()
    except KeyError:
        return pd.DataFrame()


def quotes(names, include_spark=False, period="10d"):
    """Latest close and change from previous close for each symbol."""
    symbols = list(names)
    rows = []
    for i in range(0, len(symbols), 100):
        batch = symbols[i : i + 100]
        data = yf.download(
            batch,
            period=period,
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=True,
        )
        single = len(batch) == 1
        for s in batch:
            part = _extract_ticker_df(data, s, single)
            if part.empty or "Close" not in part:
                continue
            close = part["Close"].dropna()
            if len(close) < 2:
                continue
            last, prev = float(close.iloc[-1]), float(close.iloc[-2])
            row = {
                "Symbol": s,
                "Name": names[s],
                "Price": last,
                "Change": last - prev,
                "%": (last / prev - 1) * 100,
                "Date": close.index[-1].date(),
            }
            if include_spark:
                row["Trend"] = [round(float(v), 4) for v in close.tail(20).tolist()]
            rows.append(row)
    return pd.DataFrame(rows)


@st.cache_data(ttl="15m", show_spinner="Getting price history…")
def load_ohlc(symbol, period="3mo"):
    """Fetch daily OHLCV history for one symbol."""
    data = yf.download(
        symbol,
        period=period,
        interval="1d",
        auto_adjust=False,
        progress=False,
    )
    df = _extract_ticker_df(data, symbol, single=True)
    if df.empty or not {"Open", "High", "Low", "Close"}.issubset(df.columns):
        return pd.DataFrame()
    df = df.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    df["Date"] = pd.to_datetime(df.index).strftime("%d %b")
    if "Volume" not in df.columns:
        df["Volume"] = 0
    df["Volume"] = df["Volume"].fillna(0)
    up = df["Close"] >= df["Open"]
    df["UpVol"] = df["Volume"].where(up, 0)
    df["DownVol"] = df["Volume"].where(~up, 0)
    cols = ["Date", "Open", "Close", "Low", "High", "UpVol", "DownVol"]
    return df[cols].reset_index(drop=True)


@st.cache_data(ttl="15m", show_spinner="Getting index prices…")
def load_indices():
    return quotes(INDICES, include_spark=True, period="1mo")


@st.cache_data(ttl="15m", show_spinner="Checking about 500 Indian stocks. This takes a while…")
def load_india():
    names = nifty500()
    df = quotes(names)
    if df.empty:
        raise RuntimeError("No Indian prices came back. Wait a minute, then refresh.")
    latest = df["Date"].max()
    fresh = df[df["Date"] == latest].copy()
    return fresh, len(names) - len(fresh)


@st.cache_data(ttl="15m", show_spinner="Getting US movers…")
def load_us(kind):
    result = yf.screen(kind, count=20)
    rows = []
    for q in result.get("quotes", []):
        rows.append(
            {
                "Name": q.get("shortName") or q.get("symbol"),
                "Symbol": q.get("symbol"),
                "Price": q.get("regularMarketPrice"),
                "Change": q.get("regularMarketChange"),
                "%": q.get("regularMarketChangePercent"),
                "Date": datetime.fromtimestamp(
                    q.get("regularMarketTime", 0), ZoneInfo("America/New_York")
                ).date(),
            }
        )
    if not rows:
        raise RuntimeError("No US movers came back. Wait a minute, then refresh.")
    return pd.DataFrame(rows)


@st.cache_data(ttl="15m", show_spinner="Getting gold and silver…")
def load_metals():
    return quotes(
        {"GC=F": "Gold", "SI=F": "Silver", "INR=X": "USD to INR"},
        include_spark=True,
        period="1mo",
    )


@st.cache_data(ttl="15m", show_spinner="Getting market mood…")
def load_mood():
    return quotes({**MOOD, **OUTSIDE, **SECTORS}, include_spark=True, period="1mo")


@st.cache_data(ttl="15m", show_spinner="Getting the F&O stock list…")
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
            raise RuntimeError(
                "Couldn't get the F&O list. Download fo_mktlots.csv "
                "from NSE and save it next to app.py."
            )
        text = LOCAL_FNO.read_text(encoding="utf-8")
    return {
        line.split(",")[1].strip() + ".NS"
        for line in text.splitlines()
        if line.count(",") >= 2
    }


def _delta_color(v):
    if pd.isna(v):
        return f"color: {FLAT_COLOR}"
    if v > 0:
        return f"color: {UP_COLOR}"
    if v < 0:
        return f"color: {DOWN_COLOR}"
    return f"color: {FLAT_COLOR}"


def _fmt_price(value, currency=""):
    if value is None or pd.isna(value):
        return "—"
    return f"{currency}{value:,.2f}"


def _fmt_delta(pct):
    if pct is None or pd.isna(pct):
        return None
    return f"{pct:+.2f}%"


def _chart_alt(title, df):
    if df.empty:
        return f"{title} price history unavailable"
    last = df["Close"].iloc[-1]
    first = df["Close"].iloc[0]
    direction = "up" if last > first else "down" if last < first else "flat"
    pct = ((last / first) - 1) * 100 if first else 0.0
    return f"{title} daily candlestick chart, {direction} {pct:+.2f}% over {len(df)} trading days"


def render_candlestick_card(symbol, title, currency="", key_prefix="candle", height=320):
    """Render a titled card with a period switcher and OHLCV candlestick chart."""
    with st.card(title, icon=":material/candlestick_chart:", caption=symbol) as card:
        period = card.header_extras.segmented_control(
            "Range",
            CHART_PERIODS,
            default="3mo",
            required=True,
            key=f"{key_prefix}_period",
            label_visibility="collapsed",
        )
        df = load_ohlc(symbol, period)
        if df.empty:
            st.info(f"No historical price data returned for {symbol}.")
            return
        last = float(df["Close"].iloc[-1])
        prev = float(df["Close"].iloc[-2]) if len(df) >= 2 else last
        pct = ((last / prev) - 1) * 100 if prev else 0.0
        has_vol = bool((df["UpVol"] + df["DownVol"]).sum() > 0)

        st.caption(
            f"Close {currency}{last:,.2f} ({pct:+.2f}%) · "
            f"Range {df['Date'].iloc[0]} – {df['Date'].iloc[-1]}"
        )

        if has_vol:
            option = {
                "animation": True,
                "tooltip": {"trigger": "axis", "axisPointer": {"type": "cross"}},
                "dataset": {"source": df},
                "grid": [
                    {"left": 56, "right": 16, "top": 14, "height": "60%"},
                    {"left": 56, "right": 16, "top": "77%", "height": "16%"},
                ],
                "xAxis": [
                    {"type": "category", "axisLabel": {"show": False}, "axisTick": {"show": False}},
                    {"type": "category", "gridIndex": 1},
                ],
                "yAxis": [
                    {"scale": True, "splitNumber": 4},
                    {
                        "scale": True,
                        "gridIndex": 1,
                        "splitNumber": 2,
                        "axisLabel": {"show": False},
                        "splitLine": {"show": False},
                    },
                ],
                "dataZoom": [{"type": "inside", "xAxisIndex": [0, 1]}],
                "series": [
                    {
                        "type": "candlestick",
                        "name": title,
                        "encode": {"x": "Date", "y": ["Open", "Close", "Low", "High"]},
                        "itemStyle": {
                            "color": UP_COLOR,
                            "color0": DOWN_COLOR,
                            "borderColor": UP_COLOR,
                            "borderColor0": DOWN_COLOR,
                        },
                    },
                    {
                        "type": "bar",
                        "name": "Up volume",
                        "xAxisIndex": 1,
                        "yAxisIndex": 1,
                        "stack": "vol",
                        "encode": {"x": "Date", "y": "UpVol"},
                        "itemStyle": {"color": "rgba(34, 197, 94, 0.55)", "borderRadius": 0},
                    },
                    {
                        "type": "bar",
                        "name": "Down volume",
                        "xAxisIndex": 1,
                        "yAxisIndex": 1,
                        "stack": "vol",
                        "encode": {"x": "Date", "y": "DownVol"},
                        "itemStyle": {"color": "rgba(239, 68, 68, 0.55)", "borderRadius": 0},
                    },
                ],
            }
        else:
            option = {
                "animation": True,
                "tooltip": {"trigger": "axis", "axisPointer": {"type": "cross"}},
                "dataset": {"source": df},
                "grid": {"left": 56, "right": 16, "top": 14, "bottom": 34},
                "xAxis": {"type": "category"},
                "yAxis": {"scale": True, "splitNumber": 4},
                "dataZoom": [{"type": "inside"}],
                "series": [
                    {
                        "type": "candlestick",
                        "name": title,
                        "encode": {"x": "Date", "y": ["Open", "Close", "Low", "High"]},
                        "itemStyle": {
                            "color": UP_COLOR,
                            "color0": DOWN_COLOR,
                            "borderColor": UP_COLOR,
                            "borderColor0": DOWN_COLOR,
                        },
                    }
                ],
            }

        st.echarts_chart(option, height=height, alt=_chart_alt(title, df))


def render_table(df, currency="", key=None, selectable=False, alt="Market price table", show_spark=False):
    """Display a dark ranked table with formatting via column_config and color via Styler."""
    if df.empty:
        st.info("Nothing to show. Tap Refresh to try again.")
        return None

    display_df = df.reset_index(drop=True).copy()
    cols = ["Name", "Symbol", "Price", "%", "Change"]
    if show_spark and "Trend" in display_df.columns:
        cols.append("Trend")
    view = display_df[cols].copy()

    col_config = {
        "Name": st.column_config.TextColumn("Name", width="medium"),
        "Symbol": st.column_config.TextColumn("Ticker", width="small"),
        "Price": st.column_config.NumberColumn("Price", format=f"{currency}%,.2f"),
        "%": st.column_config.NumberColumn("Change %", format="%+.2f%%"),
        "Change": st.column_config.NumberColumn("Change", format="%+,.2f"),
    }
    if show_spark and "Trend" in view.columns:
        col_config["Trend"] = st.column_config.LineChartColumn("1m trend", width="small")

    styled = view.style.map(_delta_color, subset=["%", "Change"])
    row_height = min(38 + 35 * len(view), 520)

    if selectable:
        event = st.dataframe(
            styled,
            column_config=col_config,
            hide_index=True,
            height=row_height,
            on_select="rerun",
            selection_mode="single-row",
            key=key,
            alt=alt,
        )
        rows = event.selection.rows if event and event.selection else []
        if rows:
            idx = rows[0]
            if 0 <= idx < len(display_df):
                return display_df.iloc[idx]
        return None

    st.dataframe(
        styled,
        column_config=col_config,
        hide_index=True,
        height=row_height,
        key=key,
        alt=alt,
    )
    return None


def data_date(df):
    if not df.empty:
        st.caption(f"Prices for trading day {df['Date'].max():%d %b %Y}")


def render_ranked_with_chart(df, currency, tab_key, alt_label, show_spark=False):
    """Ranking table paired with an interactive candlestick chart for the picked stock."""
    if df.empty:
        st.info("Nothing to show. Tap Refresh to try again.")
        return

    ordered = df.reset_index(drop=True)
    left, right = st.columns([1.05, 1], gap="medium")
    with left:
        with st.card(
            "Rankings",
            icon=":material/format_list_numbered:",
            caption="Select a row or pick a stock to load its chart",
        ):
            picked = render_table(
                ordered,
                currency=currency,
                key=f"{tab_key}_table",
                selectable=True,
                alt=alt_label,
                show_spark=show_spark,
            )
            data_date(ordered)
    if picked is not None:
        active = picked
        with right:
            render_candlestick_card(
                active["Symbol"],
                active["Name"],
                currency=currency,
                key_prefix=f"{tab_key}_chart",
                height=360,
            )
    else:
        labels = [f"{r.Name} ({r.Symbol})" for r in ordered.itertuples()]
        with right:
            chosen = st.selectbox(
                "Pick a stock to chart",
                labels,
                index=0,
                key=f"{tab_key}_pick",
            )
            active = ordered.iloc[labels.index(chosen)]
            render_candlestick_card(
                active["Symbol"],
                active["Name"],
                currency=currency,
                key_prefix=f"{tab_key}_chart",
                height=330,
            )


def show_indices():
    df = load_indices()
    if df.empty:
        st.error("No index prices came back. Tap Refresh to try again.", title="Data unavailable")
        return

    by_symbol = {r["Symbol"]: r for r in df.to_dict("records")}
    featured = ["^NSEI", "^BSESN", "^NSEBANK", "^GSPC"]
    with st.grid(4, min_column_width=180, gap="small"):
        for sym in featured:
            q = by_symbol.get(sym)
            if q:
                st.metric(
                    q["Name"],
                    _fmt_price(q["Price"]),
                    _fmt_delta(q["%"]),
                    chart_data=q.get("Trend"),
                    chart_type="line",
                    border=True,
                    height="stretch",
                )

    left, right = st.columns(2, gap="medium")
    with left:
        render_candlestick_card("^NSEI", "Nifty 50", key_prefix="idx_nifty", height=290)
    with right:
        render_candlestick_card("^BSESN", "Sensex", key_prefix="idx_sensex", height=290)

    ordered = df.reset_index(drop=True)
    table_col, chart_col = st.columns([1.15, 1], gap="medium")
    with table_col:
        with st.card("Global indices", icon=":material/public:", caption="Select a row to inspect its chart"):
            picked = render_table(
                ordered,
                key="indices_table",
                selectable=True,
                alt="Major Indian and global equity indices ranked with price, percent change, and 1-month trend",
                show_spark=True,
            )
            data_date(ordered)
            st.caption(f"{len(INDICES) - len(ordered)} indices unavailable")
    selected = picked if picked is not None else (
        by_symbol.get("^IXIC") or ordered.iloc[0].to_dict()
    )
    with chart_col:
        render_candlestick_card(
            selected["Symbol"],
            selected["Name"],
            key_prefix="idx_selected",
            height=330,
        )


def show_mood():
    df = load_mood()
    india, failed = load_india()

    rising = int((india["%"] > 0).sum())
    falling = int((india["%"] < 0).sum())
    unchanged = int((india["%"] == 0).sum())
    vix_row = df[df["Symbol"] == "^INDIAVIX"] if not df.empty else pd.DataFrame()

    with st.grid(4, min_column_width=170, gap="small"):
        st.metric("Rising", f"{rising:,}", delta="Advancing", delta_color="green", border=True, height="stretch")
        st.metric("Falling", f"{falling:,}", delta="Declining", delta_color="red", border=True, height="stretch")
        st.metric("Unchanged", f"{unchanged:,}", delta="Flat", delta_color="gray", border=True, height="stretch")
        if not vix_row.empty:
            vq = vix_row.iloc[0]
            st.metric(
                "India VIX",
                f"{vq['Price']:,.2f}",
                _fmt_delta(vq["%"]),
                delta_color="inverse",
                border=True,
                height="stretch",
            )
        else:
            st.metric("India VIX", "—", delta="Unavailable", delta_color="gray", border=True, height="stretch")

    st.caption(f"Nifty 500 breadth for {india['Date'].max():%d %b %Y}. {failed} stocks skipped.")

    left, right = st.columns([1.2, 1], gap="medium")
    sectors_df = (
        df[df["Symbol"].isin(SECTORS)].sort_values("%", ascending=True).reset_index(drop=True)
        if not df.empty
        else pd.DataFrame()
    )
    with left:
        with st.card("Sector performance", icon=":material/bar_chart:", caption="Daily percent change"):
            if not sectors_df.empty:
                bar_df = sectors_df[["Name", "%"]].copy()
                bar_df["Pos"] = bar_df["%"].where(bar_df["%"] >= 0, 0)
                bar_df["Neg"] = bar_df["%"].where(bar_df["%"] < 0, 0)
                sector_option = {
                    "tooltip": {"trigger": "axis", "valueFormatter": "%.2f%%"},
                    "dataset": {"source": bar_df},
                    "grid": {"left": 70, "right": 28, "top": 12, "bottom": 28},
                    "xAxis": {"type": "value", "axisLabel": {"formatter": "%.1f%%"}},
                    "yAxis": {"type": "category"},
                    "series": [
                        {
                            "type": "bar",
                            "name": "Up",
                            "stack": "pct",
                            "encode": {"x": "Pos", "y": "Name"},
                            "itemStyle": {"color": UP_COLOR},
                        },
                        {
                            "type": "bar",
                            "name": "Down",
                            "stack": "pct",
                            "encode": {"x": "Neg", "y": "Name"},
                            "itemStyle": {"color": DOWN_COLOR},
                        },
                    ],
                }
                st.echarts_chart(
                    sector_option,
                    height=max(220, 60 + 36 * len(bar_df)),
                    alt="Nifty sector daily percent change comparison",
                )
            else:
                st.info("Sector data is unavailable right now.")

    with right:
        with st.card("Market breadth", icon=":material/donut_large:", caption="Nifty 500 advance vs decline"):
            breadth_df = pd.DataFrame(
                {
                    "Status": ["Rising", "Falling", "Unchanged"],
                    "Stocks": [rising, falling, unchanged],
                }
            )
            donut_option = {
                "tooltip": {"trigger": "item", "formatter": "{b}: {c} ({d}%)"},
                "legend": {"bottom": 0},
                "color": [UP_COLOR, DOWN_COLOR, FLAT_COLOR],
                "series": [
                    {
                        "type": "pie",
                        "radius": ["52%", "76%"],
                        "center": ["50%", "44%"],
                        "label": {"show": False},
                        "data": [
                            {"name": r.Status, "value": int(r.Stocks)}
                            for r in breadth_df.itertuples()
                        ],
                    }
                ],
            }
            st.echarts_chart(
                donut_option,
                height=260,
                alt=f"Nifty 500 breadth: {rising} rising, {falling} falling, {unchanged} unchanged",
            )

    outside_col, sector_tbl_col = st.columns([1, 1.25], gap="medium")
    with outside_col:
        with st.card("Outside pressures", icon=":material/public:", caption="Currency, crude, and yields"):
            part = df[df["Symbol"].isin(OUTSIDE)] if not df.empty else df
            render_table(
                part,
                key="outside_table",
                alt="USD to INR, Brent crude, and US 10-year Treasury yield",
                show_spark=True,
            )
            data_date(part)
    with sector_tbl_col:
        with st.card("Sectors", icon=":material/category:", caption="Sorted by daily percent change"):
            tbl = sectors_df.sort_values("%", ascending=False) if not sectors_df.empty else sectors_df
            render_table(
                tbl,
                key="sectors_table",
                alt="Nifty sector indices ranked by daily percent change",
                show_spark=True,
            )
            data_date(tbl)


def show_stock_screener(df, currency, prefix, display_name, footer_note):
    """Shared layout for India and F&O stock mover views."""
    rising = int((df["%"] > 0).sum())
    falling = int((df["%"] < 0).sum())
    top_up = df.loc[df["%"].idxmax()] if not df.empty else None
    top_dn = df.loc[df["%"].idxmin()] if not df.empty else None

    with st.grid(4, min_column_width=170, gap="small"):
        st.metric("Tracked", f"{len(df):,}", border=True, height="stretch")
        st.metric("Rising", f"{rising:,}", delta="Advancing", delta_color="green", border=True, height="stretch")
        st.metric("Falling", f"{falling:,}", delta="Declining", delta_color="red", border=True, height="stretch")
        if top_up is not None and top_dn is not None:
            st.metric(
                f"Top mover ({top_up['Symbol'].replace('.NS', '')})",
                _fmt_price(top_up["Price"], currency),
                _fmt_delta(top_up["%"]),
                border=True,
                height="stretch",
            )

    up, down = st.tabs(
        [":material/trending_up: Top 20 gainers", ":material/trending_down: Top 20 losers"],
        on_change="rerun",
        key=f"{prefix}_tabs",
    )
    if up.open:
        with up:
            render_ranked_with_chart(
                df[df["%"] > 0].nlargest(20, "%"),
                currency=currency,
                tab_key=f"{prefix}_up",
                alt_label=f"Top 20 {display_name} gainers by daily percent change",
            )
    if down.open:
        with down:
            render_ranked_with_chart(
                df[df["%"] < 0].nsmallest(20, "%"),
                currency=currency,
                tab_key=f"{prefix}_down",
                alt_label=f"Top 20 {display_name} losers by daily percent change",
            )
    st.caption(footer_note)


def show_india():
    df, failed = load_india()
    show_stock_screener(
        df,
        currency="₹",
        prefix="india",
        display_name="India",
        footer_note=f"Nifty 500 stocks. {failed} skipped (no current price).",
    )


def show_fno():
    symbols = fno_symbols()
    india, _ = load_india()
    df = india[india["Symbol"].isin(symbols)]
    show_stock_screener(
        df,
        currency="₹",
        prefix="fno",
        display_name="F&O",
        footer_note="F&O stocks by cash market price. These are not futures or option prices.",
    )


def show_us():
    up, down = st.tabs(
        [":material/trending_up: Top 20 gainers", ":material/trending_down: Top 20 losers"],
        on_change="rerun",
        key="us_tabs",
    )
    if up.open:
        with up:
            df = load_us("day_gainers")
            render_ranked_with_chart(
                df,
                currency="$",
                tab_key="us_up",
                alt_label="Top 20 US stock gainers by daily percent change",
            )
    if down.open:
        with down:
            df = load_us("day_losers")
            render_ranked_with_chart(
                df,
                currency="$",
                tab_key="us_down",
                alt_label="Top 20 US stock losers by daily percent change",
            )


def show_metals():
    df = load_metals()
    by = {r["Symbol"]: r for r in df.to_dict("records")}
    if "INR=X" not in by:
        raise RuntimeError("The exchange rate is unavailable. Tap Refresh.")
    rate = by["INR=X"]["Price"]
    fx_q = by["INR=X"]

    with st.grid(3, min_column_width=200, gap="small"):
        for symbol, label, grams in (("GC=F", "Gold per 10 g", 10), ("SI=F", "Silver per kg", 1000)):
            if symbol in by:
                q = by[symbol]
                st.metric(
                    label,
                    f"₹{q['Price'] * rate / 31.1035 * grams:,.0f}",
                    f"{q['%']:+.2f}% in USD",
                    chart_data=q.get("Trend"),
                    chart_type="line",
                    border=True,
                    height="stretch",
                )
            else:
                st.warning(f"{label} is unavailable.", title="Price unavailable")
        st.metric(
            "USD to INR",
            f"₹{rate:,.2f}",
            _fmt_delta(fx_q["%"]),
            chart_data=fx_q.get("Trend"),
            chart_type="line",
            border=True,
            height="stretch",
        )

    left, right = st.columns(2, gap="medium")
    with left:
        render_candlestick_card("GC=F", "Gold futures (USD/oz)", currency="$", key_prefix="metal_gold", height=320)
    with right:
        render_candlestick_card("SI=F", "Silver futures (USD/oz)", currency="$", key_prefix="metal_silver", height=320)

    data_date(df)
    st.caption(
        f"International spot-based estimate (futures), at ₹{rate:,.2f} per dollar. "
        "Excludes import duty, GST and local premiums."
    )


def show_size():
    left, right = st.columns([1.05, 1], gap="medium")
    with left:
        with st.card("Trade parameters", icon=":material/tune:", caption="Risk inputs in ₹"):
            kind = st.selectbox(
                "Trade",
                ["Buy option", "Buy futures", "Sell futures", "Sell option"],
                key="size_kind",
            )
            c1, c2 = st.columns(2)
            with c1:
                entry = st.number_input(
                    "Entry price (₹ per unit)",
                    min_value=0.0,
                    value=None,
                    step=0.05,
                    key="size_entry",
                )
                max_loss = st.number_input(
                    "Most you can lose on this trade (₹)",
                    min_value=0.0,
                    value=None,
                    step=500.0,
                    key="size_max_loss",
                )
            with c2:
                stop = st.number_input(
                    "Stop-loss price (₹ per unit)",
                    min_value=0.0,
                    value=None,
                    step=0.05,
                    key="size_stop",
                )
                lot = st.number_input(
                    "Lot size (check with your broker)",
                    min_value=1,
                    value=65,
                    step=1,
                    key="size_lot",
                )
            charges = st.number_input(
                "Charges and slippage per lot (₹, your estimate)",
                min_value=0.0,
                value=100.0,
                step=10.0,
                key="size_charges",
            )

    with right:
        with st.card("Position size", icon=":material/calculate:", caption="Based on your stop-loss and max loss"):
            if entry is None or stop is None or not max_loss or not entry:
                st.info("Enter the entry price, stop-loss and maximum loss.")
                return
            buying = kind.startswith("Buy")
            if (buying and stop >= entry) or (not buying and stop <= entry):
                st.error(
                    f"For this trade, the stop-loss must be {'below' if buying else 'above'} the entry price.",
                    title="Invalid stop-loss",
                )
                return

            per_lot = abs(entry - stop) * lot + charges
            lots = int(max_loss // per_lot)

            with st.grid(2, min_column_width=150, gap="small"):
                st.metric("Lots that fit", lots, border=True, height="stretch")
                st.metric("Planned loss per lot", f"₹{per_lot:,.0f}", border=True, height="stretch")

            summary = {
                "Trade type": kind,
                "Stop distance": f"₹{abs(entry - stop):,.2f} per unit",
                "Quantity": f"{lots * lot:,} units ({lots} lots × {lot})",
                "Planned loss for position": f"₹{lots * per_lot:,.0f}",
                "Maximum loss limit": f"₹{max_loss:,.0f}",
            }
            if kind == "Buy option":
                full = lots * (entry * lot + charges)
                summary["Premium plus charges"] = f"₹{full:,.0f}"
            st.table(
                summary,
                border="horizontal",
                alt="Calculated position size and planned risk summary",
            )

            if lots == 0:
                st.warning(
                    "Even one lot is over your maximum loss. Skip this trade.",
                    title="Exceeds max loss",
                )
            elif kind == "Buy option":
                full = lots * (entry * lot + charges)
                if full > max_loss:
                    st.warning(
                        "If the stop doesn't fill, you could lose more than your maximum.",
                        title="Gap risk",
                    )
            else:
                st.warning(
                    "Check the margin with your broker. A price gap can take the loss well past your stop.",
                    title="Margin and gap risk",
                )


# Header bar
if "updated" not in st.session_state:
    st.session_state.updated = datetime.now(ZoneInfo("Asia/Kolkata"))

header_left, header_right = st.columns([4, 1], vertical_alignment="center")
with header_left:
    st.title("Market board", icon=":material/candlestick_chart:", anchor=False)
    st.caption(
        f"Last refreshed {st.session_state.updated:%d %b %Y, %I:%M %p} IST · "
        "Yahoo Finance & NSE data"
    )
with header_right:
    if st.button(
        "Refresh",
        icon=":material/refresh:",
        type="primary",
        width="stretch",
        key="refresh_btn",
    ):
        st.cache_data.clear()
        st.session_state.updated = datetime.now(ZoneInfo("Asia/Kolkata"))
        st.toast("Caches cleared — loading fresh prices.", icon=":material/check_circle:")

# Navigation bar
page = st.segmented_control(
    "View",
    PAGES,
    default="Indices",
    required=True,
    wrap=True,
    key="page",
    bind="query-params",
    label_visibility="collapsed",
)

try:
    {
        "Indices": show_indices,
        "Mood": show_mood,
        "India": show_india,
        "F&O": show_fno,
        "US": show_us,
        "Gold and silver": show_metals,
        "Position size": show_size,
    }[page]()
except Exception as e:
    st.error(f"{e}", title="Couldn't load this section")
