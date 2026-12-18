import streamlit as st
import pandas as pd
import sys
import os
import plotly.graph_objects as go
import plotly.express as px

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from Config.supabase_client import db
from concurrent.futures import ThreadPoolExecutor

try:
    import yfinance as yf
except ImportError:
    yf = None

from Config.data_cache import (
    get_global_app_data, refresh_all_data, get_stock_price,
    get_stock_info, get_nav, resolve_asset_ltp
)

# -----------------------------------------------
# FX helpers (same logic as Dashboard.py)
# -----------------------------------------------
@st.cache_data(ttl=300)
def fetch_fx_rate(pair_symbol):
    """Fetch live FX rate for a Yahoo Finance pair symbol e.g. 'USDINR=X'."""
    if not pair_symbol:
        return 0.0
    import urllib.request
    import urllib.parse
    import json
    import ssl

    try:
        encoded = urllib.parse.quote(pair_symbol)
        url = f"https://query2.finance.yahoo.com/v8/finance/chart/{encoded}?interval=1d&range=1d"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        context = ssl._create_unverified_context()
        with urllib.request.urlopen(req, context=context, timeout=5) as response:
            data = json.loads(response.read().decode('utf-8'))
            if data.get("chart", {}).get("result"):
                meta = data["chart"]["result"][0]["meta"]
                rate = float(meta.get("regularMarketPrice", 0.0))
                if rate > 0:
                    return rate
    except Exception:
        pass
    return 0.0


FALLBACK_COUNTRY_FX = {
    "USA": "USDINR=X", "US": "USDINR=X",
    "UK": "GBPINR=X",  "GB": "GBPINR=X",
    "EU": "EURINR=X",  "EUROPE": "EURINR=X",
    "HK": "HKDINR=X",  "HONG KONG": "HKDINR=X",
    "JP": "JPYINR=X",  "JAPAN": "JPYINR=X",
    "AU": "AUDINR=X",  "AUSTRALIA": "AUDINR=X",
    "CA": "CADINR=X",  "CANADA": "CADINR=X",
    "CH": "CHFINR=X",  "SWITZERLAND": "CHFINR=X",
}

@st.cache_data(ttl=300)
def build_fx_cache(symbols_tuple):
    """Pre-fetch all FX rates in parallel."""
    rates = {}
    if not symbols_tuple:
        return rates

    with ThreadPoolExecutor(max_workers=min(10, len(symbols_tuple))) as executor:
        fetched_rates = list(executor.map(fetch_fx_rate, symbols_tuple))
        for sym, rate in zip(symbols_tuple, fetched_rates):
            rates[sym] = rate
    return rates


def _inr_per_unit(country, currency_pairs_map, fx_rates):
    """
    How many INR = 1 unit of country's base currency.
    INDIA -> 1.0. Reads directly from fx_rates cache.
    """
    country = (country or "INDIA").upper()
    if country == "INDIA":
        return 1.0

    # 1. CurrencyPair table lookup
    cp  = currency_pairs_map.get(country, {})
    sym = cp.get("Symbol", "")
    if sym:
        rate = fx_rates.get(sym) or fetch_fx_rate(sym)
        if rate and rate > 0:
            return rate

    # 2. Built-in country -> Yahoo FX symbol fallback
    fallback_sym = FALLBACK_COUNTRY_FX.get(country)
    if fallback_sym:
        rate = fx_rates.get(fallback_sym) or fetch_fx_rate(fallback_sym)
        if rate and rate > 0:
            return rate

    st.warning(f"⚠️ No FX rate found for country '{country}'. Live Price shown in native currency.")
    return 1.0


def _usdinr(currency_pairs_map, fx_rates):
    """How many INR = 1 USD."""
    for country, cp in currency_pairs_map.items():
        sym = (cp.get("Symbol") or "").upper()
        if "USDINR" in sym:
            rate = fx_rates.get(cp["Symbol"], 0.0)
            if rate > 0:
                return rate
    return fx_rates.get("USDINR=X") or fetch_fx_rate("USDINR=X") or 84.0


def convert_price(native_price, country, currency_pairs_map, fx_rates, usd_inr_rate=None):
    use_usd = st.session_state.get("view_in_usd", False)
    country = (country or "INDIA").upper()
    try:
        val = float(native_price or 0.0)
    except (ValueError, TypeError):
        val = 0.0
    rate = _inr_per_unit(country, currency_pairs_map, fx_rates)
    inr_price = val * (rate if rate is not None else 1.0)

    if not use_usd:
        return inr_price
    else:
        usd_inr = usd_inr_rate if (usd_inr_rate and usd_inr_rate > 0) else _usdinr(currency_pairs_map, fx_rates)
        if usd_inr <= 0:
            usd_inr = 84.0
        return inr_price / usd_inr

# -----------------------------------------------
# Page setup
# -----------------------------------------------
st.title("Portfolio Overview")

if "view_in_usd" not in st.session_state:
    st.session_state.view_in_usd = False

def toggle_usd():
    st.session_state.view_in_usd = not st.session_state.view_in_usd

if not db.is_configured():
    st.warning("⚠️ Supabase credentials not found!")
    st.info("Please set your credentials directly inside the init method of `Config/supabase_client.py`.")
    st.stop()

# -----------------------------------------------
# Load data from central cache
# -----------------------------------------------
from Config.data_cache import get_global_app_data, refresh_all_data, get_stock_info, get_nav, resolve_asset_ltp

app_data = get_global_app_data()
db_stocks             = app_data.get("stocks", [])
open_transactions     = app_data.get("open_transactions", [])
all_transactions      = app_data.get("all_transactions", [])
db_stock_allocations  = app_data.get("stock_allocations", [])
db_sector_allocations = app_data.get("allocations", [])
db_investment_plan    = app_data.get("investment_plan", [])
db_currency_pairs     = app_data.get("currency_pairs", [])
nav_df                = app_data.get("nav_df", pd.DataFrame())

# Build currency maps
currency_pairs_map = {
    cp["Country"].upper(): cp
    for cp in (db_currency_pairs if isinstance(db_currency_pairs, list) else [])
    if cp.get("Country")
}
_fx_symbols_set = set()
for cp in currency_pairs_map.values():
    if cp.get("Symbol"):
        _fx_symbols_set.add(cp["Symbol"])
_fx_symbols_set.update(FALLBACK_COUNTRY_FX.values())
_fx_symbols_set.add("USDINR=X")

fx_rates = build_fx_cache(tuple(sorted(_fx_symbols_set)))

# Stocks lookup
stocks_map = {s["Symbol"]: s for s in db_stocks}

plans_list      = db_investment_plan if isinstance(db_investment_plan, list) else [db_investment_plan]
portfolio_names = [p["Portfolio"] for p in plans_list if "Portfolio" in p]

# -----------------------------------------------
# Allocation helpers
# -----------------------------------------------
def _get_market_cap(stock_record):
    """Return normalized MarketCap string for a stock/MF record, defaulting to 'NA'."""
    val = (stock_record or {}).get("MarketCap")
    val_str = str(val).strip() if val is not None and not pd.isna(val) else ""
    return val_str if val_str else "NA"


def _build_allocation_pie(grouped_df, label_col, value_col, *, hole=0.4, height=600,
                          textposition="auto", margin=None, colors=None, hovertemplate=None):
    """Build a styled Plotly Pie figure for allocation charts."""
    pie_kwargs = dict(
        labels=grouped_df[label_col].tolist(),
        values=grouped_df[value_col].tolist(),
        marker_colors=colors or px.colors.qualitative.Pastel,
        textinfo="label+percent",
        textposition=textposition,
    )
    if hole:
        pie_kwargs["hole"] = hole
    if hovertemplate:
        pie_kwargs["hovertemplate"] = hovertemplate

    fig = go.Figure(go.Pie(**pie_kwargs))
    fig.update_layout(
        showlegend=False,
        margin=margin or dict(t=20, b=20, l=0, r=0),
        height=height,
        paper_bgcolor='rgba(0,0,0,0)',
        plot_bgcolor='rgba(0,0,0,0)',
        font=dict(color="#E2E8F0")
    )
    return fig


def _build_tx_rows(transactions, use_usd, *, include_portfolio=False, plain_status=False, include_platform=False):
    """Build formatted transaction dictionaries sorted newest-first."""
    tx_rows = []
    for tx in transactions:
        sym = tx.get("Symbol", "")
        name = stocks_map.get(sym, {}).get("Name", sym) if sym else "-"
        country = (stocks_map.get(sym, {}).get("Country") or "INDIA").upper() if sym else "INDIA"
        qty = float(tx.get("Qty", 0.0) or 0.0)

        b_date = tx.get("BuyDate")
        b_date_str = pd.to_datetime(b_date).strftime("%d-%b-%Y") if b_date and not pd.isna(b_date) else "-"
        buy_avg = float(tx.get("BuyAvg", 0.0) or 0.0)
        buy_val = float(tx.get("BuyValue", 0.0) or (buy_avg * qty))

        s_date = tx.get("SellDate")
        s_date_str = pd.to_datetime(s_date).strftime("%d-%b-%Y") if s_date and not pd.isna(s_date) else "-"
        s_avg = float(tx.get("SellAvg", 0.0) or 0.0) if s_date and not pd.isna(s_date) else None
        s_val = float(tx.get("SellValue", 0.0) or ((s_avg or 0.0) * qty)) if s_date and not pd.isna(s_date) else None

        is_open = (
            (s_date is None or s_date == "" or (isinstance(s_date, float) and pd.isna(s_date))) and
            (tx.get("SellAvg") is None or tx.get("SellAvg") == "" or (isinstance(tx.get("SellAvg"), float) and pd.isna(tx.get("SellAvg"))))
        )

        if use_usd:
            disp_buy_price  = convert_price(buy_avg, country, currency_pairs_map, fx_rates)
            disp_buy_val    = float(tx.get("BuyValueUSD") or (disp_buy_price * qty))
            disp_sell_price = convert_price(s_avg, country, currency_pairs_map, fx_rates) if s_avg is not None else 0.0
            disp_sell_val   = float(tx.get("SellValueUSD") or (disp_sell_price * qty)) if s_val is not None else 0.0
        else:
            disp_buy_price  = buy_avg
            disp_buy_val    = buy_val
            disp_sell_price = s_avg if s_avg is not None else 0.0
            disp_sell_val   = s_val if s_val is not None else 0.0

        status_str = ("Open" if is_open else "Sold") if plain_status else ("🟢 Open" if is_open else "🔴 Sold")
        row_dict = {
            "id": tx.get("id"),
            "Buy Date": b_date_str,
            "Symbol": sym,
            "Name": name,
            "Quantity": qty,
            "Buy Price": disp_buy_price,
            "Buy Value": disp_buy_val,
            "Sell Date": s_date_str,
            "Sell Price": disp_sell_price,
            "Sell Value": disp_sell_val,
            "Status": status_str,
            "_sort_date": str(b_date or s_date or ""),
        }
        if include_platform:
            row_dict["Platform"] = tx.get("Platform") or "-"
        if include_portfolio:
            row_dict["Portfolio"] = tx.get("Portfolio", "-")
        tx_rows.append(row_dict)

    tx_rows.sort(key=lambda r: r["_sort_date"], reverse=True)
    return tx_rows


@st.dialog("📥 Download Transactions", width="large")
def show_download_transactions_dialog(port_name, port_all_tx, use_usd, currency_symbol):
    st.caption(f"Portfolio: **{port_name}** — Choose one or more assets to export their transactions as CSV.")

    asset_symbols = sorted(
        {str(tx.get("Symbol", "")).strip() for tx in (port_all_tx or []) if tx.get("Symbol")},
        key=lambda sym: (stocks_map.get(sym, {}).get("Name") or sym).lower()
    )

    if not asset_symbols:
        st.info(f"No transactions found for {port_name}.")
        return

    ctrl_col1, ctrl_col2 = st.columns([1.2, 2])
    with ctrl_col1:
        select_all_assets = st.checkbox(
            "Select All Assets",
            value=False,
            key=f"dl_tx_select_all_{port_name}"
        )
    with ctrl_col2:
        status_filter = st.radio(
            "Transaction Status",
            options=["All", "Open", "Sold"],
            horizontal=True,
            key=f"dl_tx_status_{port_name}"
        )

    selected_syms = st.multiselect(
        "Choose Assets",
        options=asset_symbols,
        default=asset_symbols if select_all_assets else [],
        format_func=lambda sym: f"{stocks_map.get(sym, {}).get('Name', sym)} ({sym})",
        placeholder="Select one or more assets...",
        key=f"dl_tx_assets_{port_name}_{select_all_assets}"
    )

    if not selected_syms:
        st.info("👆 Select at least one asset above to preview and download its transactions.")
        st.download_button(
            label="📥 Download Transactions CSV",
            data=b"",
            file_name=f"{port_name.replace(' ', '_')}_transactions.csv",
            mime="text/csv",
            type="primary",
            disabled=True,
            use_container_width=True,
            key=f"dl_tx_csv_disabled_{port_name}"
        )
        return

    selected_set = set(selected_syms)
    filtered_txs = [tx for tx in port_all_tx if str(tx.get("Symbol", "")).strip() in selected_set]
    tx_rows = _build_tx_rows(
        filtered_txs,
        use_usd,
        include_portfolio=True,
        plain_status=True,
        include_platform=True
    )

    if status_filter != "All":
        tx_rows = [r for r in tx_rows if r["Status"] == status_filter]

    if not tx_rows:
        st.warning(f"No {status_filter.lower()} transactions found for the selected asset(s).")
        return

    export_cols = [
        "Buy Date", "Portfolio", "Platform", "Symbol", "Name",
        "Quantity", "Buy Price", "Buy Value", "Sell Date", "Sell Price", "Sell Value", "Status"
    ]
    df_export = pd.DataFrame(tx_rows)[export_cols]

    st.caption(f"Found **{len(df_export)}** transaction(s) across **{len(selected_syms)}** selected asset(s).")
    st.dataframe(
        df_export,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Quantity":   st.column_config.NumberColumn(format="%.4f"),
            "Buy Price":  st.column_config.NumberColumn(format=f"{currency_symbol} %.2f"),
            "Buy Value":  st.column_config.NumberColumn(format=f"{currency_symbol} %.2f"),
            "Sell Price": st.column_config.NumberColumn(format=f"{currency_symbol} %.2f"),
            "Sell Value": st.column_config.NumberColumn(format=f"{currency_symbol} %.2f"),
        }
    )

    csv_bytes = df_export.to_csv(index=False).encode("utf-8")
    st.download_button(
        label=f"📥 Download Selected Transactions CSV ({len(df_export)} rows)",
        data=csv_bytes,
        file_name=f"{port_name.replace(' ', '_')}_selected_transactions.csv",
        mime="text/csv",
        type="primary",
        use_container_width=True,
        key=f"dl_tx_csv_btn_{port_name}"
    )


# -----------------------------------------------
# Merged Data Dialog
# -----------------------------------------------
@st.dialog("📊 Merged Portfolio Data", width="large")
def show_merged_data_dialog():
    st.caption("View consolidated portfolio data filtered by Broker / Platform and Asset Type.")

    use_usd         = st.session_state.get("view_in_usd", False)
    currency_symbol = "$" if use_usd else "₹"
    money_fmt       = f"{currency_symbol} %.2f"

    def _split_platforms(val):
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return []
        return [part.strip() for part in str(val).split(",") if part.strip()]

    # Extract unique platforms and portfolios
    platforms  = sorted(list({plat for p in plans_list for plat in _split_platforms(p.get("Platform"))}))
    portfolios = sorted(list({str(p.get("Portfolio")).strip() for p in plans_list if p.get("Portfolio")}))

    all_brokers = sorted(list(set(platforms + portfolios)))

    col_b1, col_b2, col_b3 = st.columns([2, 2, 1])
    with col_b1:
        selected_brokers = st.multiselect(
            "Choose Broker / Platform",
            options=all_brokers,
            default=all_brokers,
            key="merged_broker_multiselect"
        )

    with col_b2:
        selected_asset_types = st.multiselect(
            "Choose Asset Types",
            options=["Stock", "Mutual Fund"],
            default=["Stock", "Mutual Fund"],
            key="merged_asset_type_multiselect"
        )

    with col_b3:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        filter_btn = st.button("🔍 Filter", type="primary", use_container_width=True, key="merged_filter_btn")

    if not selected_brokers:
        st.warning("⚠️ Please select at least one Broker / Platform.")
        return

    if not selected_asset_types:
        st.warning("⚠️ Please select at least one asset type (Stock or Mutual Fund).")
        return

    # Filter portfolios based on selected brokers
    if set(selected_brokers) == set(all_brokers):
        target_txs = open_transactions
    else:
        matching_ports = set()
        for broker in selected_brokers:
            ports = {
                p.get("Portfolio") for p in plans_list
                if p.get("Portfolio") == broker or broker in _split_platforms(p.get("Platform"))
            }
            if ports:
                matching_ports.update(ports)
            else:
                matching_ports.add(broker)
        target_txs = [tx for tx in open_transactions if tx.get("Portfolio") in matching_ports]

    if not target_txs:
        st.info("No open transactions found for the selected broker(s) / platform(s).")
        return

    # Aggregate transactions by symbol
    tx_agg = {}
    for tx in target_txs:
        sym = tx.get("Symbol", "")
        if not sym:
            continue
        sell_avg  = tx.get("SellAvg")
        sell_date = tx.get("SellDate")
        is_open   = (
            (sell_avg  is None or sell_avg  == "" or (isinstance(sell_avg,  float) and pd.isna(sell_avg))) and
            (sell_date is None or sell_date == "" or (isinstance(sell_date, float) and pd.isna(sell_date)))
        )
        if not is_open:
            continue

        qty      = float(tx.get("Qty", 0.0))
        buy_val  = float(tx.get("BuyValue", 0) or 0)
        buy_usd  = float(tx.get("BuyValueUSD", 0) or 0)
        buy_avg  = float(tx.get("BuyAvg", 0.0))

        if sym not in tx_agg:
            tx_agg[sym] = {"Qty": 0.0, "InvestedTotal": 0.0, "InvestedTotalUSD": 0.0}

        tx_agg[sym]["Qty"] += qty
        tx_agg[sym]["InvestedTotal"]    += buy_val if buy_val > 0 else buy_avg * qty
        tx_agg[sym]["InvestedTotalUSD"] += buy_usd

    stocks_lookup = {s["Symbol"]: s for s in db_stocks if s.get("Symbol")}
    total_invested_portfolio = sum(v["InvestedTotal"] for v in tx_agg.values())

    rows = []
    for sym, agg in tx_agg.items():
        p          = stocks_lookup.get(sym, {})
        name       = p.get("Name", sym)
        is_equity  = p.get("Equity", True)
        is_listed  = p.get("Listed", True)
        country    = (p.get("Country") or "INDIA").upper()
        asset_type = "Stock" if is_equity else "Mutual Fund"

        if asset_type not in selected_asset_types:
            continue

        qty          = agg["Qty"]
        invested_inr = agg["InvestedTotal"]
        invested_usd = agg["InvestedTotalUSD"]
        invested_amt = invested_usd if use_usd else invested_inr

        if qty <= 0 and invested_amt <= 0:
            continue

        pct_alloc   = (invested_inr / total_invested_portfolio * 100) if total_invested_portfolio > 0 else 0.0

        native_price = 0.0
        pe_ratio     = None

        if is_listed:
            if is_equity:
                fetched_price, fetched_pe = get_stock_info(sym)
                native_price = fetched_price if fetched_price is not None else float(p.get("LTP") or 0.0)
                pe_ratio     = fetched_pe
            else:
                fetched_nav  = get_nav(nav_df, name, sym)
                native_price = float(fetched_nav) if (fetched_nav is not None and float(fetched_nav) > 0) else float(p.get("LTP") or 0.0)
        else:
            native_price = float(p.get("LTP") or 0.0)

        live_price    = convert_price(native_price, country, currency_pairs_map, fx_rates)
        current_value = qty * live_price
        running_pnl   = current_value - invested_amt
        running_pnl_p = (running_pnl / invested_amt * 100) if invested_amt > 0 else 0.0
        avg_buy       = convert_price((invested_inr / qty) if qty > 0 else 0.0, "INDIA", currency_pairs_map, fx_rates)

        rows.append({
            "Sector":          p.get("Sector", "Unknown"),
            "Symbol":          sym,
            "Name":            name,
            "Asset Type":      asset_type,
            "Listing":         "Listed" if is_listed else "Unlisted",
            "Country":         country,
            "Market Cap":      _get_market_cap(p),
            "PE Ratio":        pe_ratio,
            "Qty":             qty,
            "Invested Amount": invested_amt,
            "% of Allocation": pct_alloc,
            "Avg Buy":         avg_buy,
            "Live Price":      live_price,
            "Current Value":   current_value,
            "Running P&L":     running_pnl,
            "Running P&L %":   running_pnl_p,
        })

    if not rows:
        st.info("No matching assets found for the selected broker and asset type filters.")
        return

    merged_df = pd.DataFrame(rows)
    merged_df = merged_df.sort_values(by=["Sector", "Symbol"], ascending=[True, True]).reset_index(drop=True)

    # Display Metrics Summary
    m_inv   = merged_df["Invested Amount"].sum()
    m_val   = merged_df["Current Value"].sum()
    m_pnl   = m_val - m_inv
    m_pnl_p = (m_pnl / m_inv * 100) if m_inv > 0 else 0.0

    pe_df   = merged_df[
        (merged_df["PE Ratio"].notnull()) &
        (~merged_df["Sector"].str.upper().isin(["DEBT", "ETF/INDEX FUND"]))
    ]
    avg_pe  = pe_df["PE Ratio"].mean() if not pe_df.empty else 0.0

    mc1, mc2, mc3, mc4 = st.columns(4)
    mc1.metric("💰 Total Invested", f"{currency_symbol}{m_inv:,.2f}")
    mc2.metric("📈 Current Value", f"{currency_symbol}{m_val:,.2f}")
    mc3.metric("📊 Gain / Loss", f"{currency_symbol}{m_pnl:,.2f}", delta=f"{m_pnl_p:+.2f}%")
    mc4.metric("🎯 Average PE", f"{avg_pe:.2f}")

    st.markdown("---")

    # Pie Chart - Asset Wise / Market Cap Wise Invested Amount Allocation (Full-Width Expanded View)
    if not merged_df.empty and merged_df["Invested Amount"].sum() > 0:
        pie_df = merged_df[merged_df["Invested Amount"] > 0].copy()

        alloc_title_col, alloc_toggle_col = st.columns([3, 1])
        with alloc_toggle_col:
            st.markdown("<div style='margin-top: 6px;'></div>", unsafe_allow_html=True)
            view_by_mcap = st.toggle(
                "By Market Cap",
                value=False,
                key="merged_allocation_mcap_toggle",
                help="Toggle between Asset-wise and Market Cap-wise allocation",
            )

        alloc_group_col = "Market Cap" if view_by_mcap else "Name"
        pie_asset_agg = pie_df.groupby(alloc_group_col, as_index=False)["Invested Amount"].sum()

        with alloc_title_col:
            if view_by_mcap:
                st.subheader("🥧 Market Cap Allocation (Invested Amount)")
            else:
                st.subheader("🥧 Asset Allocation (Invested Amount)")

        fig_pie_assets = _build_allocation_pie(
            pie_asset_agg,
            label_col=alloc_group_col,
            value_col="Invested Amount",
            hole=0.4,
            height=600,
            textposition="auto",
            margin=dict(t=30, b=30, l=20, r=20),
            colors=px.colors.qualitative.Pastel,
            hovertemplate="<b>%{label}</b><br>Invested Amount: " + currency_symbol + "%{value:,.2f}<br>Allocation: %{percent}<extra></extra>",
        )
        st.plotly_chart(fig_pie_assets, use_container_width=True, key="merged_pie_assets_chart")

        with st.expander("📊 View Sector Allocation Chart"):
            sector_agg = pie_df.groupby("Sector")["Invested Amount"].sum().reset_index()
            fig_pie_sector = _build_allocation_pie(
                sector_agg,
                label_col="Sector",
                value_col="Invested Amount",
                hole=0.4,
                height=500,
                textposition="auto",
                margin=dict(t=30, b=30, l=20, r=20),
                colors=px.colors.qualitative.Set3,
                hovertemplate="<b>%{label}</b><br>Invested Amount: " + currency_symbol + "%{value:,.2f}<br>Allocation: %{percent}<extra></extra>",
            )
            st.plotly_chart(fig_pie_sector, use_container_width=True, key="merged_pie_sector_chart")

        st.markdown("---")

    merged_column_config = {
        "Symbol":          None,
        "Country":         None,
        "Market Cap":      None,
        "Asset Type":      st.column_config.TextColumn("Asset Type"),
        "PE Ratio":        st.column_config.NumberColumn("PE \nRatio",              format="%.2f"),
        "Qty":             st.column_config.NumberColumn("Current \nQty",            format="%.4f"),
        "Invested Amount": st.column_config.NumberColumn("Current \nInvested Amount",format=money_fmt),
        "% of Allocation": st.column_config.NumberColumn("% of \nAllocation",        format="%.2f%%"),
        "Avg Buy":         st.column_config.NumberColumn("Avg \nBuy Price",           format=money_fmt),
        "Live Price":      st.column_config.NumberColumn("Live \nPrice",              format=money_fmt),
        "Current Value":   st.column_config.NumberColumn("Current \nValue",           format=money_fmt),
        "Running P&L":     st.column_config.NumberColumn("Running \nP&L",             format="%.2f"),
        "Running P&L %":   st.column_config.NumberColumn("Running \nP&L %",           format="%.2f%%"),
    }

    st.dataframe(
        merged_df,
        use_container_width=True,
        hide_index=True,
        column_config=merged_column_config
    )

@st.dialog("📊 Asset Details", width="large")
def show_asset_details_dialog(selected_symbol, selected_name, selected_country, port_name, currency_pairs_map, fx_rates):
    st.caption(f"Portfolio: **{port_name}** | Asset: **{selected_name} ({selected_symbol})**")
    
    # Resolve native currency symbol & format
    _currency_fmt_map = {
        "INR": "₹", "USD": "$", "GBP": "£", "EUR": "€",
        "HKD": "HK$", "JPY": "¥", "AUD": "A$", "CAD": "C$", "CHF": "Fr",
    }
    _cp           = currency_pairs_map.get((selected_country or "INDIA").upper(), {})
    _base_currency= _cp.get("BaseCurrency", "INR")
    _native_sym   = _currency_fmt_map.get(_base_currency.upper(), _base_currency + " ")
    _native_fmt   = f"{_native_sym} %.2f"

    with st.spinner(f"Loading transaction details for {selected_symbol}..."):
        if port_name == "Overall Portfolio":
            history = db.fetch_transactions_by_symbol(selected_symbol)
        else:
            history = db.fetch_transactions_by_symbol(selected_symbol, portfolio=port_name)

    if not history:
        st.info("No transaction history found for this asset.")
        return

    hist_df = pd.DataFrame(history)
    if "SellDate" not in hist_df.columns:
        hist_df["SellDate"] = None
    if "SellAvg" not in hist_df.columns:
        hist_df["SellAvg"] = None

    # Split popup into 2 parts: Part 1 for Price Trend Chart, Part 2 for Transactions
    part1_col, part2_col = st.columns([1, 1])

    # ---- 1st Part: Price Trend Chart ----
    with part1_col:
        st.subheader("📈 Price Trend Chart")
        chart_df = hist_df[hist_df["SellAvg"].isna() | (hist_df["SellAvg"].isnull()) | (hist_df["SellAvg"] == "")]
        if not chart_df.empty:
            chart_df = chart_df.copy()
            chart_df["BuyDate"] = pd.to_datetime(chart_df["BuyDate"])
            chart_df["Qty"] = pd.to_numeric(chart_df["Qty"], errors="coerce").fillna(0.0)
            chart_df["BuyAvg"] = pd.to_numeric(chart_df["BuyAvg"], errors="coerce").fillna(0.0)
            
            if "BuyValue" not in chart_df.columns:
                chart_df["BuyValue"] = chart_df["Qty"] * chart_df["BuyAvg"]
            else:
                chart_df["BuyValue"] = pd.to_numeric(chart_df["BuyValue"], errors="coerce").fillna(chart_df["Qty"] * chart_df["BuyAvg"])
            
            grouped_chart = chart_df.groupby("BuyDate").agg({
                "Qty": "sum",
                "BuyValue": "sum"
            }).reset_index()
            
            grouped_chart["BuyPrice"] = grouped_chart.apply(
                lambda r: r["BuyValue"] / r["Qty"] if r["Qty"] > 0 else 0.0, axis=1
            )
            grouped_chart = grouped_chart.sort_values("BuyDate")
            
            fig = go.Figure()
            fig.add_trace(go.Scatter(
                x=grouped_chart["BuyDate"],
                y=grouped_chart["BuyPrice"],
                mode="lines+markers",
                line=dict(color="#10B981", width=3),
                marker=dict(size=8, color="#10B981", symbol="circle"),
                hovertemplate=(
                    "<b>Date</b>: %{x|%d-%b-%Y}<br>" +
                    "<b>Buy Price</b>: " + _native_sym + "%{y:,.2f}<br>" +
                    "<b>Quantity</b>: %{customdata[0]:,.4f}<br>" +
                    "<b>Buy Value</b>: " + _native_sym + "%{customdata[1]:,.2f}<extra></extra>"
                ),
                customdata=grouped_chart[["Qty", "BuyValue"]].values
            ))
            fig.update_layout(
                xaxis_title="Buy Date",
                yaxis_title=f"Buy Price ({_base_currency})",
                paper_bgcolor='rgba(0,0,0,0)',
                plot_bgcolor='rgba(0,0,0,0)',
                font=dict(color="#E2E8F0"),
                margin=dict(t=10, b=20, l=10, r=10),
                height=420,
                xaxis=dict(showgrid=True, gridcolor="rgba(255,255,255,0.1)"),
                yaxis=dict(showgrid=True, gridcolor="rgba(255,255,255,0.1)", tickformat=",.2f")
            )
            st.plotly_chart(fig, use_container_width=True, key=f"dlg_trend_chart_{port_name}_{selected_symbol}")
        else:
            st.info("No open buy transactions available for price trend chart.")

    # ---- 2nd Part: Transactions ----
    with part2_col:
        st.subheader("🧾 Order History & Transactions")
        display_hist = hist_df[["BuyDate", "Qty", "BuyAvg", "SellDate", "SellAvg"]].copy()

        for date_col in ["BuyDate", "SellDate"]:
            display_hist[date_col] = pd.to_datetime(
                display_hist[date_col], errors="coerce"
            ).dt.strftime("%d-%b-%Y")

        event_hist = st.dataframe(
            display_hist,
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="multi-row",
            key=f"dlg_history_grid_{port_name}_{selected_symbol}",
            column_config={
                "BuyDate":  "Buy Date",
                "Qty":      st.column_config.NumberColumn("Quantity",    format="%.4f"),
                "BuyAvg":   st.column_config.NumberColumn("Buy Price",   format=_native_fmt),
                "SellDate": "Sell Date",
                "SellAvg":  st.column_config.NumberColumn("Sell Price",  format=_native_fmt),
            }
        )

        selected_hist_rows = event_hist.selection.rows
        if selected_hist_rows:
            if len(selected_hist_rows) == 1:
                selected_hist_index = selected_hist_rows[0]
                tx_id    = hist_df.iloc[selected_hist_index].get("id")
                sell_date= hist_df.iloc[selected_hist_index].get("SellDate")

                if tx_id:
                    st.write("")
                    action_col1, action_col2 = st.columns([1, 1])

                    with action_col1:
                        if pd.isna(sell_date) or sell_date is None:
                            action_label = "🗑️ Delete Buy Transaction"
                            help_text    = "This will permanently delete this buy transaction."
                        else:
                            action_label = "🗑️ Delete Sell Details"
                            help_text    = "This will remove the sell date and sell rate."

                        if st.button(action_label, type="primary", help=help_text, key=f"dlg_del_tx_{tx_id}_{port_name}_{selected_symbol}"):
                            with st.spinner("Processing..."):
                                if pd.isna(sell_date) or sell_date is None:
                                    success = db.delete_transaction(tx_id)
                                else:
                                    success = db.revert_sell_transaction(tx_id)

                                if success:
                                    st.success("Transaction updated successfully!")
                                    refresh_all_data()

                    with action_col2:
                        with st.expander("✏️ Edit Transaction"):
                            row_data = hist_df.iloc[selected_hist_index]
                            with st.form(key=f"dlg_edit_form_{tx_id}_{port_name}_{selected_symbol}"):
                                try:
                                    b_date_val = pd.to_datetime(row_data.get("BuyDate")).date()
                                except Exception:
                                    b_date_val = None

                                s_date_val = None
                                if not pd.isna(row_data.get("SellDate")) and row_data.get("SellDate") is not None:
                                    try:
                                        s_date_val = pd.to_datetime(row_data.get("SellDate")).date()
                                    except Exception:
                                        s_date_val = None

                                new_qty      = st.number_input("Quantity",  value=float(row_data.get("Qty", 0.0)),    format="%.4f")
                                new_buy_avg  = st.number_input(f"Buy Price ({_base_currency})", value=float(row_data.get("BuyAvg", 0.0)), format="%.2f")
                                new_buy_date = st.date_input("Buy Date", value=b_date_val)

                                has_sell     = not pd.isna(row_data.get("SellAvg")) and row_data.get("SellAvg") is not None
                                new_sell_avg = None
                                new_sell_date= None

                                if has_sell:
                                    new_sell_avg  = st.number_input(f"Sell Price ({_base_currency})", value=float(row_data.get("SellAvg", 0.0)), format="%.2f")
                                    new_sell_date = st.date_input("Sell Date", value=s_date_val)

                                submit_edit = st.form_submit_button("Update Transaction")
                                if submit_edit:
                                    sell_d_str = new_sell_date.strftime("%Y-%m-%d") if new_sell_date else None
                                    buy_d_str  = new_buy_date.strftime("%Y-%m-%d")  if new_buy_date else None

                                    success = db.update_transaction(
                                        tx_id=tx_id,
                                        qty=new_qty,
                                        buy_avg=new_buy_avg,
                                        buy_date=buy_d_str,
                                        sell_date=sell_d_str,
                                        sell_avg=new_sell_avg
                                    )
                                    if success:
                                        st.success("Transaction updated successfully!")
                                        refresh_all_data()
            else:
                tx_ids = [hist_df.iloc[idx].get("id") for idx in selected_hist_rows if hist_df.iloc[idx].get("id") is not None]
                if tx_ids:
                    st.write("")
                    st.caption(f"**{len(tx_ids)}** transaction(s) selected.")
                    if st.button(f"🗑️ Delete Selected Transactions ({len(tx_ids)})", type="primary", key=f"dlg_del_multiple_{port_name}_{selected_symbol}"):
                        with st.spinner("Deleting selected transactions..."):
                            success = db.delete_transactions(tx_ids)
                            if success:
                                st.success(f"Selected {len(tx_ids)} transaction(s) deleted successfully!")
                                refresh_all_data()
                            else:
                                st.error("Failed to delete selected transactions.")

# Top Bar Action Buttons
top_col1, top_col2, top_col3 = st.columns([3, 1, 1])
with top_col1:
    st.checkbox("View in USD", value=st.session_state.view_in_usd, on_change=toggle_usd, key="portfolio_usd_cb")
with top_col2:
    if st.button("🔄 Refresh Data", use_container_width=True, help="Reload live market prices and portfolio data"):
        refresh_all_data()
        st.rerun()
with top_col3:
    if st.button("📊 Merged Data", use_container_width=True, help="View consolidated portfolio data filtered by Broker and Asset Type"):
        show_merged_data_dialog()

# -----------------------------------------------
# Portfolio display builder
# -----------------------------------------------
def get_portfolio_display_data(port_stocks, port_open_transactions, nav_df,
                                port_stock_allocations_tuple,
                                currency_pairs_map, fx_rates):
    use_usd = st.session_state.get("view_in_usd", False)
    port_stock_allocations = dict(port_stock_allocations_tuple)

    tx_agg = {}
    for tx in port_open_transactions:
        sym = tx.get("Symbol", "")
        if not sym:
            continue

        # Only include open (unsold) transactions for invested amount
        sell_avg  = tx.get("SellAvg")
        sell_date = tx.get("SellDate")
        is_open   = (
            (sell_avg  is None or sell_avg  == "" or (isinstance(sell_avg,  float) and pd.isna(sell_avg)))  and
            (sell_date is None or sell_date == "" or (isinstance(sell_date, float) and pd.isna(sell_date)))
        )

        qty      = float(tx.get("Qty", 0.0))
        buy_val  = float(tx.get("BuyValue", 0) or 0)    # INR total value for this transaction
        buy_usd  = float(tx.get("BuyValueUSD", 0) or 0) # USD total value for this transaction
        buy_avg  = float(tx.get("BuyAvg", 0.0))

        if sym not in tx_agg:
            tx_agg[sym] = {"Qty": 0.0, "InvestedTotal": 0.0, "InvestedTotalUSD": 0.0}

        tx_agg[sym]["Qty"] += qty
        if is_open:
            # Use BuyValue directly if available, else fall back to qty * BuyAvg
            tx_agg[sym]["InvestedTotal"]    += buy_val if buy_val > 0 else buy_avg * qty
            tx_agg[sym]["InvestedTotalUSD"] += buy_usd

    # Total invested for % of allocation (always INR)
    total_invested_portfolio = sum(v["InvestedTotal"] for v in tx_agg.values())

    display_data = []

    for p in port_stocks:
        sym        = p.get("Symbol", "Unknown")
        name       = p.get("Name", "Unknown")
        is_equity  = p.get("Equity", False)
        is_listed  = p.get("Listed", True)
        country    = (p.get("Country") or "INDIA").upper()

        alloc       = float(port_stock_allocations.get(sym, 0.0))
        agg         = tx_agg.get(sym, {"Qty": 0.0, "InvestedTotal": 0.0, "InvestedTotalUSD": 0.0})
        qty         = agg["Qty"]
        invested_inr = agg["InvestedTotal"]
        invested_usd = agg["InvestedTotalUSD"]
        invested_amt = invested_usd if use_usd else invested_inr

        avg_buy_inr  = (invested_inr / qty) if qty > 0 else 0.0
        pct_alloc    = (invested_inr / total_invested_portfolio * 100) if total_invested_portfolio > 0 else 0.0

        # Live price: fetch native, then convert
        native_price = 0.0
        pe_ratio     = None

        if is_listed:
            if is_equity:
                fetched_price, fetched_pe = get_stock_info(sym)
                native_price = fetched_price if fetched_price is not None else 0.0
                pe_ratio     = fetched_pe
            else:
                fetched_nav = get_nav(nav_df, sym, name)
                native_price = float(fetched_nav) if fetched_nav is not None else 0.0
                if native_price == 0.0:
                    fetched_price, _ = get_stock_info(sym)
                    if fetched_price is not None and fetched_price > 0:
                        native_price = fetched_price
        else:
            native_price = float(p.get("LTP") or 0.0)

        # Convert native price to display currency
        live_price    = convert_price(native_price, country, currency_pairs_map, fx_rates)
        current_value = qty * live_price
        running_pnl   = current_value - invested_amt
        running_pnl_pct = (running_pnl / invested_amt * 100) if invested_amt else 0.0

        # Avg Buy: convert from INR to display currency
        avg_buy = convert_price(avg_buy_inr, "INDIA", currency_pairs_map, fx_rates)

        display_data.append({
            "Sector":          p.get("Sector", "Unknown"),
            "Symbol":          sym,
            "Name":            name,
            "Asset Type":      "Stock" if is_equity else "Mutual Fund",
            "Listing":         "Listed" if is_listed else "Unlisted",
            "Country":         country,
            "Market Cap":      _get_market_cap(p),
            "PE Ratio":        pe_ratio,
            "Qty":             qty,
            "Invested Amount": invested_amt,
            "% of Allocation": pct_alloc,
            "Avg Buy":         avg_buy,
            "Live Price":      live_price,
            "Current Value":   current_value,
            "Running P&L":     running_pnl,
            "Running P&L %":   running_pnl_pct,
        })

    if not display_data:
        return pd.DataFrame(columns=[
            "Sector", "Symbol", "Name", "Asset Type", "Listing", "Country", "Market Cap", "PE Ratio",
            "Qty", "Invested Amount", "% of Allocation", "Avg Buy",
            "Live Price", "Current Value", "Running P&L", "Running P&L %"
        ])

    df = pd.DataFrame(display_data)
    df = df.sort_values(by=["Sector", "Symbol"], ascending=[True, True])
    df = df.reset_index(drop=True)
    return df

# -----------------------------------------------
# Tabs
# -----------------------------------------------
if not db_stocks:
    st.info("No assets found in your portfolio yet. Go to 'Stock Management' to start adding them.")
elif not portfolio_names:
    st.info("No investment plans found. Create a portfolio in the Build Portfolio page first.")
else:
    use_usd         = st.session_state.get("view_in_usd", False)
    currency_symbol = "$" if use_usd else "₹"
    money_fmt       = f"{currency_symbol} %.2f"

    tab_names = ["Overall Portfolio"] + portfolio_names
    tabs = st.tabs(tab_names)

    for i, port_name in enumerate(tab_names):
        with tabs[i]:
            st.divider()

            if port_name == "Overall Portfolio":
                port_stock_allocations  = {}
                port_sector_allocations = {}
                symbol_to_sector = {s.get("Symbol"): s.get("Sector") for s in db_stocks if s.get("Symbol")}
                tx_symbols  = {tx.get("Symbol") for tx in open_transactions}
                seen_syms = set()
                port_stocks = []
                for s in db_stocks:
                    sym = s.get("Symbol")
                    if sym in tx_symbols and sym not in seen_syms:
                        seen_syms.add(sym)
                        port_stocks.append(s)
                port_open_transactions = open_transactions
                port_all_tx = all_transactions
            else:
                port_stock_allocations = {
                    a["Symbol"]: a["Allocation"]
                    for a in db_stock_allocations
                    if a.get("Portfolio") == port_name
                    and a.get("Symbol")
                    and (a.get("Allocation") or 0) > 0
                }
                port_sector_allocations = {
                    a["Sector"]: a["Allocation"]
                    for a in db_sector_allocations
                    if a.get("Portfolio") == port_name
                    and a.get("Sector")
                    and (a.get("Allocation") or 0) > 0
                }
                symbol_to_sector = {s.get("Symbol"): s.get("Sector") for s in db_stocks if s.get("Symbol")}

                tx_symbols    = {tx.get("Symbol") for tx in open_transactions if tx.get("Portfolio") == port_name}
                valid_symbols = tx_symbols

                seen_syms = set()
                port_stocks = []
                for s in db_stocks:
                    sym = s.get("Symbol")
                    if sym in valid_symbols and sym not in seen_syms:
                        seen_syms.add(sym)
                        port_stocks.append(s)
                port_open_transactions = [
                    tx for tx in open_transactions if tx.get("Portfolio") == port_name
                ]
                port_all_tx = [
                    tx for tx in all_transactions
                    if str(tx.get("Portfolio", "")).strip().lower() == port_name.strip().lower()
                ]

            port_alloc_tuple = tuple(port_stock_allocations.items())

            with st.spinner(f"Calculating live valuations for {port_name}..."):
                df = get_portfolio_display_data(
                    port_stocks, port_open_transactions, nav_df,
                    port_alloc_tuple, currency_pairs_map, fx_rates
                )

            if not df.empty:
                df = df[(df["Qty"] > 0) | (df["Invested Amount"] > 0) | (df["Current Value"] > 0)].reset_index(drop=True)

            def render_transactions_view():
                with st.container(border=True):
                    st.subheader(f"🧾 Transactions ({len(port_all_tx)})")
                    if not port_all_tx:
                        st.info(f"No transactions found for {port_name}.")
                        return

                    tx_rows = _build_tx_rows(
                        port_all_tx,
                        use_usd,
                        include_portfolio=(port_name == "Overall Portfolio"),
                        plain_status=False,
                        include_platform=False,
                    )

                    open_c = sum(1 for r in tx_rows if r["Status"] == "🟢 Open")
                    sold_c = len(tx_rows) - open_c
                    tot_bv = sum(r["Buy Value"] for r in tx_rows)

                    tm1, tm2, tm3, tm4 = st.columns(4)
                    tm1.metric("🧾 Total Transactions", len(tx_rows))
                    tm2.metric("🟢 Open Positions", open_c)
                    tm3.metric("🔴 Sold / Closed", sold_c)
                    tm4.metric("💰 Total Buy Value", f"{currency_symbol}{tot_bv:,.2f}")

                    df_tx_display = pd.DataFrame(tx_rows)
                    drop_cols = ["id", "_sort_date"]
                    visible_cols = [c for c in df_tx_display.columns if c not in drop_cols]

                    tx_column_config = {
                        "Quantity":   st.column_config.NumberColumn("Quantity",   format="%.4f"),
                        "Buy Price":  st.column_config.NumberColumn("Buy Price",  format=money_fmt),
                        "Buy Value":  st.column_config.NumberColumn("Buy Value",  format=money_fmt),
                        "Sell Price": st.column_config.NumberColumn("Sell Price", format=money_fmt),
                        "Sell Value": st.column_config.NumberColumn("Sell Value", format=money_fmt),
                        "Status":     st.column_config.TextColumn("Status"),
                    }

                    event_tx = st.dataframe(
                        df_tx_display[visible_cols],
                        use_container_width=True,
                        hide_index=True,
                        on_select="rerun",
                        selection_mode="multi-row",
                        key=f"grid_transactions_{port_name}",
                        column_config=tx_column_config
                    )

                    selected_tx_indices = event_tx.selection.rows if (event_tx and hasattr(event_tx, "selection")) else []
                    if selected_tx_indices:
                        selected_tx_ids = [
                            df_tx_display.iloc[idx]["id"]
                            for idx in selected_tx_indices
                            if idx < len(df_tx_display) and df_tx_display.iloc[idx]["id"] is not None
                        ]
                        if selected_tx_ids:
                            st.write("")
                            col_del, col_info = st.columns([1, 2])
                            with col_del:
                                if st.button(
                                    f"🗑️ Delete Selected Transactions ({len(selected_tx_ids)})",
                                    type="primary",
                                    key=f"btn_del_multi_{port_name}"
                                ):
                                    with st.spinner(f"Deleting {len(selected_tx_ids)} transaction(s)..."):
                                        ok = db.delete_transactions(selected_tx_ids)
                                    if ok:
                                        st.success(f"✅ Successfully deleted {len(selected_tx_ids)} transaction(s)!")
                                        refresh_all_data()
                                    else:
                                        st.error("Failed to delete selected transactions.")
                            with col_info:
                                st.caption(f"**{len(selected_tx_ids)}** transaction(s) selected for deletion.")

            if df.empty:
                if port_all_tx:
                    st.info(f"No open asset positions found for {port_name}.")
                    if st.button(f"📥 Download Transactions", key=f"btn_dl_tx_empty_{port_name}_{i}"):
                        show_download_transactions_dialog(
                            port_name=port_name,
                            port_all_tx=port_all_tx,
                            use_usd=use_usd,
                            currency_symbol=currency_symbol,
                        )
                    render_transactions_view()
                else:
                    st.info(f"No assets or transactions found for {port_name}.")
                continue

            # ---- Pie charts ----
            proj_data = []
            for sym, alloc in port_stock_allocations.items():
                sector    = symbol_to_sector.get(sym)
                sec_alloc = port_sector_allocations.get(sector, 0)
                proj_pct  = (alloc * sec_alloc) / 100
                if proj_pct > 0:
                    stock_rec = stocks_map.get(sym, {})
                    name      = stock_rec.get("Name") or sym
                    proj_data.append({
                        "Name": name,
                        "Market Cap": _get_market_cap(stock_rec),
                        "Projected %": proj_pct,
                    })

            has_current_alloc = not df.empty and df["Invested Amount"].sum() > 0
            view_tab_mcap = False
            if has_current_alloc or proj_data:
                view_tab_mcap = st.toggle(
                    "View Allocation by Market Cap",
                    value=False,
                    key=f"portfolio_mcap_toggle_{port_name}_{i}",
                    help="Toggle between Asset-wise and Market Cap-wise allocation",
                )

            tab_group_col = "Market Cap" if view_tab_mcap else "Name"
            pie_col1, pie_col2 = st.columns(2)

            with pie_col1:
                if has_current_alloc:
                    st.subheader("Current Market Cap Allocation" if view_tab_mcap else "Current Asset Allocation")
                    pie_df = df[df["Invested Amount"] > 0]
                    pie_grouped = pie_df.groupby(tab_group_col, as_index=False)["Invested Amount"].sum()
                    fig_pie = _build_allocation_pie(
                        pie_grouped,
                        label_col=tab_group_col,
                        value_col="Invested Amount",
                        hole=0.4,
                        height=650,
                        textposition="inside",
                        margin=dict(t=20, b=20, l=0, r=0),
                        colors=px.colors.qualitative.Pastel,
                    )
                    st.plotly_chart(fig_pie, use_container_width=True, key=f"portfolio_current_pie_{port_name}_{i}")

            with pie_col2:
                if proj_data:
                    st.subheader("Projected Market Cap Allocation" if view_tab_mcap else "Projected Target Allocation")
                    proj_df = pd.DataFrame(proj_data)
                    proj_grouped = proj_df.groupby(tab_group_col, as_index=False)["Projected %"].sum()
                    fig_proj = _build_allocation_pie(
                        proj_grouped,
                        label_col=tab_group_col,
                        value_col="Projected %",
                        hole=0,
                        height=650,
                        textposition="inside",
                        margin=dict(t=20, b=20, l=0, r=0),
                        colors=px.colors.qualitative.Pastel,
                    )
                    st.plotly_chart(fig_proj, use_container_width=True, key=f"portfolio_proj_pie_{port_name}_{i}")

            st.divider()

            # ---- Download buttons ----
            dl_col1, dl_col2, _ = st.columns([1.2, 1.2, 2.6])
            with dl_col1:
                csv = df.to_csv(index=False).encode('utf-8')
                st.download_button(
                    label=f"📥 Download {port_name} Portfolio as CSV",
                    data=csv,
                    file_name=f"{port_name.replace(' ', '_')}_portfolio.csv",
                    mime="text/csv",
                    use_container_width=True,
                    key=f"dl_portfolio_csv_{port_name}_{i}",
                )
            with dl_col2:
                if st.button(
                    "📥 Download Transactions",
                    use_container_width=True,
                    disabled=not port_all_tx,
                    key=f"btn_dl_tx_{port_name}_{i}",
                    help="Select assets and download their transactions as CSV",
                ):
                    show_download_transactions_dialog(
                        port_name=port_name,
                        port_all_tx=port_all_tx,
                        use_usd=use_usd,
                        currency_symbol=currency_symbol,
                    )

            # ---- Asset View Rendering (Conditional Tabs / Single View) ----
            stocks_df = df[df["Asset Type"] == "Stock"].reset_index(drop=True)
            mf_df     = df[df["Asset Type"] == "Mutual Fund"].reset_index(drop=True)

            s_count   = len(stocks_df)
            m_count   = len(mf_df)
            all_count = len(df)

            common_column_config = {
                "Symbol":          None,
                "Asset Type":      None,
                "Country":         None,
                "Market Cap":      None,
                "PE Ratio":        st.column_config.NumberColumn("PE \nRatio",              format="%.2f"),
                "Qty":             st.column_config.NumberColumn("Current \nQty",            format="%.4f"),
                "Invested Amount": st.column_config.NumberColumn("Current \nInvested Amount",format=money_fmt),
                "% of Allocation": st.column_config.NumberColumn("% of \nAllocation",        format="%.2f%%"),
                "Avg Buy":         st.column_config.NumberColumn("Avg \nBuy Price",           format=money_fmt),
                "Live Price":      st.column_config.NumberColumn("Live \nPrice",              format=money_fmt),
                "Current Value":   st.column_config.NumberColumn("Current \nValue",           format=money_fmt),
                "Running P&L":     st.column_config.NumberColumn("Running \nP&L",             format=money_fmt),
                "Running P&L %":   st.column_config.NumberColumn("Running \nP&L %",           format="%.2f%%"),
            }

            def render_all_view():
                with st.container(border=True):
                    st.subheader(f"🌐 All Assets ({all_count})")
                    if not df.empty:
                        a_inv   = df["Invested Amount"].sum()
                        a_val   = df["Current Value"].sum()
                        a_pnl   = a_val - a_inv
                        a_pnl_p = (a_pnl / a_inv * 100) if a_inv > 0 else 0.0

                        a_pe_df = df[
                            (df["PE Ratio"].notnull()) &
                            (~df["Sector"].str.upper().isin(["DEBT", "ETF/INDEX FUND"]))
                        ]
                        a_avg_pe = a_pe_df["PE Ratio"].mean() if not a_pe_df.empty else 0.0

                        m_col1, m_col2, m_col3, m_col4 = st.columns(4)
                        m_col1.metric("💰 Total Invested", f"{currency_symbol}{a_inv:,.2f}")
                        m_col2.metric("📈 Current Value", f"{currency_symbol}{a_val:,.2f}")
                        m_col3.metric("📊 Gain / Loss", f"{currency_symbol}{a_pnl:,.2f}", delta=f"{a_pnl_p:+.2f}%")
                        m_col4.metric("🎯 Average PE", f"{a_avg_pe:.2f}")

                        all_column_config = dict(common_column_config)
                        all_column_config["Asset Type"] = st.column_config.TextColumn("Asset Type")
                        return st.dataframe(
                            df,
                            use_container_width=True,
                            hide_index=True,
                            on_select="rerun",
                            selection_mode="single-row",
                            key=f"data_grid_all_{port_name}",
                            column_config=all_column_config
                        )
                    else:
                        st.info("No assets found in this portfolio.")
                        return None

            def render_stocks_view():
                with st.container(border=True):
                    st.subheader(f"📈 Stocks ({s_count})")
                    if not stocks_df.empty:
                        s_inv   = stocks_df["Invested Amount"].sum()
                        s_val   = stocks_df["Current Value"].sum()
                        s_pnl   = s_val - s_inv
                        s_pnl_p = (s_pnl / s_inv * 100) if s_inv > 0 else 0.0

                        s_pe_df = stocks_df[
                            (stocks_df["PE Ratio"].notnull()) &
                            (~stocks_df["Sector"].str.upper().isin(["DEBT", "ETF/INDEX FUND"]))
                        ]
                        s_avg_pe = s_pe_df["PE Ratio"].mean() if not s_pe_df.empty else 0.0

                        m_col1, m_col2, m_col3, m_col4 = st.columns(4)
                        m_col1.metric("💰 Total Invested", f"{currency_symbol}{s_inv:,.2f}")
                        m_col2.metric("📈 Current Value", f"{currency_symbol}{s_val:,.2f}")
                        m_col3.metric("📊 Gain / Loss", f"{currency_symbol}{s_pnl:,.2f}", delta=f"{s_pnl_p:+.2f}%")
                        m_col4.metric("🎯 Average PE", f"{s_avg_pe:.2f}")

                        return st.dataframe(
                            stocks_df,
                            use_container_width=True,
                            hide_index=True,
                            on_select="rerun",
                            selection_mode="single-row",
                            key=f"data_grid_stocks_{port_name}",
                            column_config=common_column_config
                        )
                    else:
                        st.info("No stock assets in this portfolio.")
                        return None

            def render_mf_view():
                with st.container(border=True):
                    st.subheader(f"📊 Mutual Funds ({m_count})")
                    if not mf_df.empty:
                        m_inv   = mf_df["Invested Amount"].sum()
                        m_val   = mf_df["Current Value"].sum()
                        m_pnl   = m_val - m_inv
                        m_pnl_p = (m_pnl / m_inv * 100) if m_inv > 0 else 0.0

                        m_col1, m_col2, m_col3 = st.columns(3)
                        m_col1.metric("💰 Total Invested", f"{currency_symbol}{m_inv:,.2f}")
                        m_col2.metric("📈 Current Value", f"{currency_symbol}{m_val:,.2f}")
                        m_col3.metric("📊 Gain / Loss", f"{currency_symbol}{m_pnl:,.2f}", delta=f"{m_pnl_p:+.2f}%")

                        mf_column_config = dict(common_column_config)
                        mf_column_config["PE Ratio"] = None # Hide PE Ratio for Mutual Funds
                        return st.dataframe(
                            mf_df,
                            use_container_width=True,
                            hide_index=True,
                            on_select="rerun",
                            selection_mode="single-row",
                            key=f"data_grid_mf_{port_name}",
                            column_config=mf_column_config
                        )
                    else:
                        st.info("No mutual fund assets in this portfolio.")
                        return None

            event_all    = None
            event_stocks = None
            event_mf     = None

            tab_labels = []
            tab_renderers = []

            if all_count > 0:
                tab_labels.append(f"🌐 All Assets ({all_count})")
                tab_renderers.append(("all", render_all_view))

            if s_count > 0:
                tab_labels.append(f"📈 Stocks ({s_count})")
                tab_renderers.append(("stocks", render_stocks_view))

            if m_count > 0:
                tab_labels.append(f"📊 Mutual Funds ({m_count})")
                tab_renderers.append(("mf", render_mf_view))

            tab_labels.append(f"🧾 Transactions ({len(port_all_tx)})")
            tab_renderers.append(("tx", render_transactions_view))

            sub_tabs = st.tabs(tab_labels)
            for s_idx, (t_type, t_func) in enumerate(tab_renderers):
                with sub_tabs[s_idx]:
                    ev = t_func()
                    if t_type == "all":
                        event_all = ev
                    elif t_type == "stocks":
                        event_stocks = ev
                    elif t_type == "mf":
                        event_mf = ev

            # ---- Asset Details Modal Trigger ----
            # Only trigger popup when the user explicitly clicks a new row in an asset table
            prev_all_rows_key    = f"prev_all_rows_{port_name}"
            prev_stocks_rows_key = f"prev_stocks_rows_{port_name}"
            prev_mf_rows_key     = f"prev_mf_rows_{port_name}"

            all_rows    = event_all.selection.rows if (event_all and hasattr(event_all, "selection")) else []
            stocks_rows = event_stocks.selection.rows if (event_stocks and hasattr(event_stocks, "selection")) else []
            mf_rows     = event_mf.selection.rows if (event_mf and hasattr(event_mf, "selection")) else []

            prev_all_rows    = st.session_state.get(prev_all_rows_key, [])
            prev_stocks_rows = st.session_state.get(prev_stocks_rows_key, [])
            prev_mf_rows     = st.session_state.get(prev_mf_rows_key, [])

            selected_asset_row = None

            if all_rows != prev_all_rows:
                st.session_state[prev_all_rows_key] = all_rows
                if all_rows and all_rows[0] < len(df):
                    selected_asset_row = df.iloc[all_rows[0]]
            elif stocks_rows != prev_stocks_rows:
                st.session_state[prev_stocks_rows_key] = stocks_rows
                if stocks_rows and stocks_rows[0] < len(stocks_df):
                    selected_asset_row = stocks_df.iloc[stocks_rows[0]]
            elif mf_rows != prev_mf_rows:
                st.session_state[prev_mf_rows_key] = mf_rows
                if mf_rows and mf_rows[0] < len(mf_df):
                    selected_asset_row = mf_df.iloc[mf_rows[0]]

            if selected_asset_row is not None:
                selected_symbol  = selected_asset_row["Symbol"]
                selected_name    = selected_asset_row["Name"]
                selected_country = (selected_asset_row.get("Country") or "INDIA").upper()

                show_asset_details_dialog(
                    selected_symbol=selected_symbol,
                    selected_name=selected_name,
                    selected_country=selected_country,
                    port_name=port_name,
                    currency_pairs_map=currency_pairs_map,
                    fx_rates=fx_rates
                )