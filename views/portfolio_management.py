import streamlit as st
import pandas as pd
import sys
import os
import math
import yfinance as yf

# Add root path for Config import
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from Config.supabase_client import db


st.title("Portfolio Rebalancing")

# -----------------------------
# Supabase Check
# -----------------------------
if not db.is_configured():
    st.warning("⚠️ Supabase credentials not found!")
    st.stop()




# -----------------------------
# Load Mutual Fund NAV (cached)
# -----------------------------
@st.cache_data(ttl=18000)
def _fetch_nav_data_cached():
    import urllib.request
    import ssl
    req = urllib.request.Request(
        "https://www.amfiindia.com/spages/NAVAll.txt",
        headers={'User-Agent': 'Mozilla/5.0'}
    )
    context = ssl._create_unverified_context()
    with urllib.request.urlopen(req, context=context) as response:
        return pd.read_csv(
            response,
            sep=";",
            header=None,
            names=["scheme_code", "isin1", "isin2", "scheme_name", "nav", "date"],
            on_bad_lines="skip"
        )

def load_nav_data():
    try:
        return _fetch_nav_data_cached()
    except Exception:
        return pd.DataFrame()


from concurrent.futures import ThreadPoolExecutor

# -----------------------------
# Cache NSE / Yahoo Price
# -----------------------------



# -----------------------------
# FX helpers
# -----------------------------
@st.cache_data(ttl=300)
def fetch_fx_rate(pair_symbol):
    """
    Fetch live FX rate for a Yahoo Finance pair symbol e.g. 'USDINR=X'.
    Returns rate as float or 0.0 on failure.
    """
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


@st.cache_data(ttl=300)
def build_fx_cache(cp_tuples):
    """Pre-fetch all FX rates from CurrencyPair table symbols in parallel."""
    rates = {}
    symbols_to_fetch = list({sym for _country, sym in cp_tuples if sym})
    if not symbols_to_fetch:
        return rates

    with ThreadPoolExecutor(max_workers=min(10, len(symbols_to_fetch))) as executor:
        fetched_rates = list(executor.map(fetch_fx_rate, symbols_to_fetch))
        for sym, rate in zip(symbols_to_fetch, fetched_rates):
            rates[sym] = rate
    return rates


def inr_per_unit(country, currency_pairs_map, fx_rates):
    """
    Returns how many INR = 1 unit of the country's base currency.
    INDIA -> 1.0
    Others -> looks up CurrencyPair table Symbol (e.g. GBPINR=X),
              then falls back to built-in map.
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
    _country_to_fx = {
        "USA": "USDINR=X", "US": "USDINR=X",
        "UK": "GBPINR=X",  "GB": "GBPINR=X",
        "EU": "EURINR=X",  "EUROPE": "EURINR=X",
        "HK": "HKDINR=X",  "HONG KONG": "HKDINR=X",
        "JP": "JPYINR=X",  "JAPAN": "JPYINR=X",
        "AU": "AUDINR=X",  "AUSTRALIA": "AUDINR=X",
        "CA": "CADINR=X",  "CANADA": "CADINR=X",
        "CH": "CHFINR=X",  "SWITZERLAND": "CHFINR=X",
    }
    fallback_sym = _country_to_fx.get(country)
    if fallback_sym:
        rate = fetch_fx_rate(fallback_sym)
        if rate and rate > 0:
            return rate

    st.warning(f"⚠️ No FX rate found for country '{country}'. LTP shown in native currency.")
    return 1.0


def to_inr(native_price, country, currency_pairs_map, fx_rates):
    """Convert a native price to INR using the country's FX rate."""
    if native_price is None:
        return 0.0
    try:
        val = float(native_price)
    except (ValueError, TypeError):
        return 0.0
    rate = inr_per_unit(country, currency_pairs_map, fx_rates)
    return val * (rate if rate is not None else 1.0)



# -----------------------------
# Get MF NAV
# -----------------------------



# -----------------------------
# Load Database Data from central cache
# -----------------------------
from Config.data_cache import get_global_app_data, refresh_all_data, get_stock_price, get_stock_info, get_nav, resolve_asset_ltp

app_data = get_global_app_data()
db_sectors           = app_data.get("sectors", [])
db_allocations       = app_data.get("allocations", [])
raw_stocks           = app_data.get("stocks", [])
db_stocks            = sorted(
    [s for s in raw_stocks if s.get("ACTIVE", True) is not False],
    key=lambda x: x.get("Symbol", "")
)
db_stock_allocations = app_data.get("stock_allocations", [])
open_transactions    = app_data.get("open_transactions", [])
db_investment_plan   = app_data.get("investment_plan", [])
db_currency_pairs    = app_data.get("currency_pairs", [])
nav_df               = app_data.get("nav_df", pd.DataFrame())

# Build currency pair lookup: country (uppercase) -> CurrencyPair row
currency_pairs_map = {
    cp["Country"].upper(): cp
    for cp in (db_currency_pairs if isinstance(db_currency_pairs, list) else [])
    if cp.get("Country")
}

# Pre-fetch all FX rates
_cp_tuples = tuple(sorted(
    (c, cp.get("Symbol", "")) for c, cp in currency_pairs_map.items()
))
fx_rates = build_fx_cache(_cp_tuples)

# Build stock country lookup: symbol -> country
stock_country_map = {
    s["Symbol"]: (s.get("Country") or "INDIA").upper()
    for s in db_stocks
    if s.get("Symbol")
}

# Build stock name lookup: symbol -> name
stock_name_map = {
    s["Symbol"]: (s.get("Name") or s["Symbol"])
    for s in (raw_stocks or db_stocks)
    if s.get("Symbol")
}

# -----------------------------
# Aggregate Transactions
# -----------------------------
tx_df = pd.DataFrame(open_transactions)

if not tx_df.empty:
    if "Portfolio" not in tx_df.columns:
        tx_df["Portfolio"] = ""
    tx_agg = (
        tx_df.groupby(["Portfolio", "Symbol"])
        .agg({"Qty": "sum", "BuyValue": "sum"})
        .rename(columns={"BuyValue": "InvestedTotal"})
        .to_dict("index")
    )
else:
    tx_agg = {}


# -----------------------------
# Expected Investment
# -----------------------------
if not db_investment_plan:
    st.info("No investment plans found!")
    st.stop()

plans_list      = db_investment_plan if isinstance(db_investment_plan, list) else [db_investment_plan]
portfolio_names = [p["Portfolio"] for p in plans_list if "Portfolio" in p]

if not portfolio_names:
    st.info("No valid portfolios found.")
    st.stop()


# -----------------------------
# Swap Portfolio Dialog
# -----------------------------
@st.dialog("Swap Portfolio", width="large")
def show_swap_portfolio_dialog(portfolio_names, open_transactions, stock_name_map=stock_name_map):
    st.caption("Transfer open transactions of a specific asset from one portfolio to another.")

    top_col1, top_col2, top_col3, top_col4 = st.columns([1, 1, 1, 1])

    # 1. From Portfolio
    with top_col1:
        from_port = st.selectbox(
            "From Portfolio",
            options=["-- Select Portfolio --"] + portfolio_names,
            key="swap_from_port"
        )

    # Compute dependent options
    if from_port != "-- Select Portfolio --":
        from_txs = [tx for tx in (open_transactions or []) if tx.get("Portfolio") == from_port]
        asset_symbols = sorted(
            list({tx.get("Symbol") for tx in from_txs if tx.get("Symbol")}),
            key=lambda sym: (stock_name_map.get(sym, sym) if stock_name_map else sym).lower()
        )
        to_port_options = [p for p in portfolio_names if p != from_port]
    else:
        from_txs = []
        asset_symbols = []
        to_port_options = []

    # 2. Select Asset
    with top_col2:
        selected_asset = st.selectbox(
            "Select Asset",
            options=["-- Select Asset --"] + asset_symbols,
            format_func=lambda sym: "-- Select Asset --" if sym == "-- Select Asset --" else (stock_name_map.get(sym, sym) if stock_name_map else sym),
            key="swap_asset"
        )

    # 3. To Portfolio
    with top_col3:
        to_port = st.selectbox(
            "To Portfolio",
            options=["-- Select Target Portfolio --"] + to_port_options,
            key="swap_to_port"
        )

    # 4. Submit button
    with top_col4:
        st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
        submit_clicked = st.button("🚀 Submit", type="primary", use_container_width=True, key="btn_submit_swap")

    st.markdown("---")

    # Table section below top controls
    if from_port == "-- Select Portfolio --":
        st.info("👈 Please select a source portfolio ('From Portfolio') above.")
        return

    if not from_txs:
        st.warning(f"No open transactions found in portfolio '{from_port}'.")
        return

    if not asset_symbols:
        st.warning(f"No asset symbols found in open transactions for '{from_port}'.")
        return

    if selected_asset == "-- Select Asset --":
        st.info("👈 Please select an asset above to view open transactions.")
        return

    asset_txs = [tx for tx in from_txs if tx.get("Symbol") == selected_asset]
    asset_display_name = (stock_name_map.get(selected_asset, selected_asset) if stock_name_map else selected_asset)
    if not asset_txs:
        st.warning(f"No open transactions found for '{asset_display_name}' in portfolio '{from_port}'.")
        return

    st.markdown(f"**Open Transactions for `{asset_display_name}` in `{from_port}` ({len(asset_txs)} transaction(s)):**")

    # Build DataFrame for selection table
    tx_rows = []
    for tx in asset_txs:
        sym_code = tx.get("Symbol")
        asset_name = (stock_name_map.get(sym_code, sym_code) if stock_name_map else sym_code)
        tx_rows.append({
            "Select": False,
            "ID": tx.get("id"),
            "Asset Name": asset_name,
            "Symbol": sym_code,
            "Buy Date": tx.get("BuyDate", ""),
            "Qty": float(tx.get("Qty") or 0.0),
            "Buy Avg": float(tx.get("BuyAvg") or 0.0),
            "Buy Value": float(tx.get("BuyValue") or 0.0)
        })
    df_tx = pd.DataFrame(tx_rows)

    edited_df = st.data_editor(
        df_tx,
        key=f"swap_tx_editor_{from_port}_{selected_asset}",
        hide_index=True,
        use_container_width=True,
        column_config={
            "Select": st.column_config.CheckboxColumn("Select", default=False),
            "ID": st.column_config.NumberColumn("ID", disabled=True),
            "Symbol": None,
            "Asset Name": st.column_config.TextColumn("Asset Name", disabled=True),
            "Buy Date": st.column_config.TextColumn("Buy Date", disabled=True),
            "Qty": st.column_config.NumberColumn("Qty", format="%.4f", disabled=True),
            "Buy Avg": st.column_config.NumberColumn("Buy Avg", format="₹%.2f", disabled=True),
            "Buy Value": st.column_config.NumberColumn("Buy Value", format="₹%.2f", disabled=True),
        },
        disabled=["ID", "Symbol", "Asset Name", "Buy Date", "Qty", "Buy Avg", "Buy Value"]
    )

    # Determine transactions to move: specific selection vs Select All default
    selected_rows = edited_df[edited_df["Select"] == True]
    if selected_rows.empty:
        target_tx_ids = edited_df["ID"].tolist()
        st.info("ℹ️ No transactions selected — **treating as Select All** (all open transactions for this asset will be moved).")
    else:
        target_tx_ids = selected_rows["ID"].tolist()
        st.info(f"ℹ️ **{len(target_tx_ids)}** of **{len(edited_df)}** transaction(s) selected to move.")

    # Handle Submit button click
    if submit_clicked:
        if to_port == "-- Select Target Portfolio --":
            st.error("Please select a target portfolio ('To Portfolio').")
            return
        if not target_tx_ids:
            st.error("No transactions available to move.")
            return

        with st.spinner("Updating portfolio for selected transactions..."):
            success = db.update_transactions_portfolio(target_tx_ids, to_port)

        if success:
            st.success(f"🎉 Successfully moved {len(target_tx_ids)} transaction(s) of '{asset_display_name}' from '{from_port}' to '{to_port}'!")
            st.cache_data.clear()
            st.rerun()
        else:
            st.error("Failed to update transactions. Please try again.")



# -----------------------------
# Over-Allocated Dialog
# -----------------------------
@st.dialog("Over-Allocated Assets", width="large")
def show_overallocated_dialog(
    portfolio_names, open_transactions, db_sectors, db_allocations,
    db_stocks, db_stock_allocations, plans_list, nav_df, currency_pairs_map, fx_rates
):
    st.caption("View assets where current invested amount exceeds expected allocation target and calculate quantity to sell/offload.")

    top_col1, _ = st.columns([2, 2])
    with top_col1:
        selected_port = st.selectbox(
            "Filter Portfolio",
            options=["All Portfolios"] + portfolio_names,
            key="overalloc_port_select"
        )

    target_ports = portfolio_names if selected_port == "All Portfolios" else [selected_port]

    tx_df = pd.DataFrame(open_transactions)
    if not tx_df.empty:
        if "Portfolio" not in tx_df.columns:
            tx_df["Portfolio"] = ""
        tx_agg = (
            tx_df.groupby(["Portfolio", "Symbol"])
            .agg({"Qty": "sum", "BuyValue": "sum"})
            .rename(columns={"BuyValue": "InvestedTotal"})
            .to_dict("index")
        )
    else:
        tx_agg = {}

    over_allocated_rows = []

    for port_name in target_ports:
        port_allocations = [a for a in db_allocations if a.get("Portfolio") == port_name]
        sector_alloc_dict = {
            alloc["Sector"]: alloc["Allocation"]
            for alloc in port_allocations
            if alloc.get("Sector")
        }

        # Check stock allocations for this portfolio from session state or db
        alloc_state_key = f"port_stock_allocations_{port_name}"
        if alloc_state_key in st.session_state:
            port_stock_allocations = st.session_state[alloc_state_key]
        else:
            existing_allocs = {
                a["Symbol"]: a["Allocation"]
                for a in db_stock_allocations
                if a.get("Portfolio") == port_name and a.get("Symbol")
            }
            port_stock_allocations = {
                s["Symbol"]: existing_allocs.get(s["Symbol"], 0.0)
                for s in db_stocks
                if s.get("Symbol")
            }

        plan_details = next((p for p in plans_list if p.get("Portfolio") == port_name), {})
        monthly_sip = plan_details.get("Monthly SIP") or 0
        months = plan_details.get("Number of Months") or 0
        total_expected = plan_details.get("Current Invested Amount", 0) + (monthly_sip * months)

        for sector_row in db_sectors:
            sec_name = sector_row.get("Sector")
            target_alloc = sector_alloc_dict.get(sec_name, 0)
            if not target_alloc or target_alloc <= 0:
                continue

            sector_stocks = [s for s in db_stocks if s.get("Sector") == sec_name]

            for p in sector_stocks:
                sym = p.get("Symbol")
                name = p.get("Name")
                country = (p.get("Country") or "INDIA").upper()

                alloc = float(port_stock_allocations.get(sym, 0.0))

                agg = tx_agg.get((port_name, sym), {"Qty": 0, "InvestedTotal": 0})
                qty = float(agg["Qty"])
                invested = float(agg["InvestedTotal"])

                if invested <= 0 and qty <= 0:
                    continue

                if p.get("Equity", True):
                    if p.get("Listed", True):
                        native_price = get_stock_price(sym)
                    else:
                        native_price = float(p.get("LTP") or 0.0)
                else:
                    native_price = get_nav(nav_df, sym, name)

                price_inr = to_inr(native_price, country, currency_pairs_map, fx_rates)

                expected = total_expected * (target_alloc / 100) * (alloc / 100)

                if invested - expected > 0.01:
                    over_amount = invested - expected
                    # Calculate quantity to sell proportional to holding qty and cap strictly at hold qty
                    raw_offload = (over_amount / invested) * qty if invested > 0 else 0
                    if p.get("Equity", True):
                        offload_qty = min(int(qty), math.ceil(raw_offload))
                    else:
                        offload_qty = min(qty, round(raw_offload, 4))

                    offload_qty = max(0, min(qty, offload_qty))

                    over_allocated_rows.append({
                        "Portfolio": port_name,
                        "Asset Name": name or sym,
                        "Symbol": sym,
                        "Hold Qty": qty,
                        "Invested (₹)": invested,
                        "Expected (₹)": expected,
                        "Over Allocated (₹)": over_amount,
                        "LTP (₹)": price_inr,
                        "Qty to Sell": offload_qty,
                    })

    if not over_allocated_rows:
        st.success(f"🎉 No over-allocated assets found for '{selected_port}'.")
        return

    df_over = pd.DataFrame(over_allocated_rows)

    total_over_allocated = df_over["Over Allocated (₹)"].sum()
    st.markdown(f"**Found {len(df_over)} over-allocated asset(s)** (Total Over-Allocated Amount: **₹{total_over_allocated:,.2f}**):")

    col_config = {
        "Portfolio": st.column_config.TextColumn("Portfolio", disabled=True),
        "Asset Name": st.column_config.TextColumn("Asset Name", disabled=True),
        "Symbol": st.column_config.TextColumn("Symbol", disabled=True),
        "Hold Qty": st.column_config.NumberColumn("Hold Qty", format="%.4f", disabled=True),
        "Invested (₹)": st.column_config.NumberColumn("Invested (₹)", format="₹%.2f", disabled=True),
        "Expected (₹)": st.column_config.NumberColumn("Expected (₹)", format="₹%.2f", disabled=True),
        "Over Allocated (₹)": st.column_config.NumberColumn("Over Allocated (₹)", format="₹%.2f", disabled=True),
        "LTP (₹)": st.column_config.NumberColumn("LTP (₹)", format="₹%.2f", disabled=True),
        "Qty to Sell": st.column_config.NumberColumn("Qty to Sell (Offload)", format="%.4f", disabled=True),
    }

    if selected_port != "All Portfolios":
        df_over = df_over.drop(columns=["Portfolio"])
        col_config.pop("Portfolio", None)

    st.dataframe(
        df_over,
        use_container_width=True,
        hide_index=True,
        column_config=col_config
    )

    csv_over = df_over.to_csv(index=False).encode('utf-8')
    st.download_button(
        label="📥 Download Over-Allocated Assets as CSV",
        data=csv_over,
        file_name=f"over_allocated_assets_{selected_port.replace(' ', '_').lower()}.csv",
        mime="text/csv",
        use_container_width=True,
        key="btn_download_overallocated"
    )


# Action Buttons
col_btn1, col_btn2, col_btn3, _ = st.columns([1, 1.2, 1.4, 2.4])
with col_btn1:
    if st.button("🔄 Refresh Data", help="Reload live prices and allocations"):
        refresh_all_data()

with col_btn2:
    if st.button("🔀 Swap Portfolio", help="Move open transactions of an asset between portfolios"):
        show_swap_portfolio_dialog(portfolio_names, open_transactions, stock_name_map)

with col_btn3:
    if st.button("⚖️ Show OverAllocated", help="View over-allocated assets and quantity to sell"):
        show_overallocated_dialog(
            portfolio_names, open_transactions, db_sectors, db_allocations,
            db_stocks, db_stock_allocations, plans_list, nav_df, currency_pairs_map, fx_rates
        )



# -----------------------------
# Tabs Generation
# -----------------------------
tabs = st.tabs(portfolio_names)

with open("debug_editor.txt", "a") as f:
    f.write(f"--- RERUN ---\n")
    for k, v in st.session_state.items():
        if "editor" in k:
            f.write(f"Key: {k}, Value: {v}\n")

for i, port_name in enumerate(portfolio_names):

    with tabs[i]:

        # 1. Filter allocations for this specific portfolio
        port_allocations = [a for a in db_allocations if a.get("Portfolio") == port_name]
        sector_alloc_dict = {
            alloc["Sector"]: alloc["Allocation"]
            for alloc in port_allocations
            if alloc.get("Sector")
        }

        # 1b. Filter stock targets for this specific portfolio
        alloc_state_key = f"port_stock_allocations_{port_name}"
        if alloc_state_key not in st.session_state:
            # Get existing allocations
            existing_allocs = {
                a["Symbol"]: a["Allocation"]
                for a in db_stock_allocations
                if a.get("Portfolio") == port_name and a.get("Symbol")
            }
            # Initialize with all stocks (defaulting to 0.0 if not present)
            st.session_state[alloc_state_key] = {
                s["Symbol"]: existing_allocs.get(s["Symbol"], 0.0)
                for s in db_stocks
                if s.get("Symbol")
            }
        port_stock_allocations = st.session_state[alloc_state_key]

        # Update port_stock_allocations with any edits currently in session state
        for sector_row in db_sectors:
            sec_name = sector_row.get("Sector")
            if not sec_name:
                continue
            editor_key = f"editor_{port_name}_{sec_name}"
            symbols_key = f"symbols_{port_name}_{sec_name}"
            if editor_key in st.session_state and symbols_key in st.session_state:
                edits = st.session_state[editor_key].get("edited_rows", {})
                displayed_symbols = st.session_state[symbols_key]
                for idx_str, changes in edits.items():
                    try:
                        idx = int(idx_str)
                        if 0 <= idx < len(displayed_symbols):
                            sym = displayed_symbols[idx]
                            if sym and "Allocation %" in changes:
                                port_stock_allocations[sym] = float(changes["Allocation %"])
                    except ValueError:
                        pass

        # 2. Calculate Expected Investment for this specific portfolio
        plan_details    = next((p for p in plans_list if p.get("Portfolio") == port_name), {})
        monthly_sip     = plan_details.get("Monthly SIP") or 0
        months          = plan_details.get("Number of Months") or 0

        # Current invested = sum of BuyValue for open transactions in this portfolio
        port_open_tx = [tx for tx in open_transactions if tx.get("Portfolio") == port_name]
        current_invested = sum(
            float(tx.get("BuyValue", 0))
            for tx in port_open_tx
        )

        total_expected = plan_details.get("Current Invested Amount", 0) + (monthly_sip * months)

        # 3. Header
        st.subheader(f"Asset Allocation for {port_name}")

        sip_months_key = f"sip_months_{port_name}"
        if sip_months_key not in st.session_state:
            st.session_state[sip_months_key] = 12

        col1, col2, col3, col4 = st.columns(4)
        with col1:
            st.metric("💰 Current Invested", f"₹{current_invested:,.2f}")

        expected_metric_placeholder = col2.empty()
        inflow_metric_placeholder   = col3.empty()

        with col4:
            sip_total_placeholder = st.empty()
            with st.popover("Change SIP Months"):
                st.session_state[sip_months_key] = st.number_input(
                    "SIP Months", min_value=1,
                    value=st.session_state[sip_months_key],
                    key=f"input_{sip_months_key}"
                )

        col_ctrl1, col_ctrl2, col_ctrl3 = st.columns([1, 1, 1])
        with col_ctrl1:
            show_only_inflow = st.checkbox("Show only Inflow Instruments", key=f"show_inflow_{port_name}")
        with col_ctrl2:
            show_only_zero_qty = st.checkbox("Show Qty = 0", key=f"show_zero_qty_{port_name}")
        with col_ctrl3:
            dl_placeholder = st.empty()

        total_inflow = 0
        total_sip    = 0

        if not db_sectors:
            st.info("No sectors found!")
            continue

        # Calculate sum of expected across all assets in the portfolio
        portfolio_expected_sum = 0.0
        for sector_row in db_sectors:
            sec_name  = sector_row.get("Sector")
            tar_alloc = sector_alloc_dict.get(sec_name, 0)
            if not tar_alloc or tar_alloc <= 0:
                continue
            sec_stocks = [s for s in db_stocks if s.get("Sector") == sec_name]
            for p in sec_stocks:
                sym   = p.get("Symbol")
                alloc = float(port_stock_allocations.get(sym, 0.0))
                portfolio_expected_sum += total_expected * (tar_alloc / 100) * (alloc / 100)

        master_updates = []
        port_rebalance_dfs = []

        for sector_row in db_sectors:

            sector_name  = sector_row.get("Sector")
            target_alloc = sector_alloc_dict.get(sector_name, 0)

            # Skip sectors with no allocation assigned for this portfolio
            if not target_alloc or target_alloc <= 0:
                continue

            sector_expected = total_expected * (target_alloc / 100)
            sector_stocks = [s for s in db_stocks if s.get("Sector") == sector_name]

            rows = []

            for p in sector_stocks:
                sym     = p.get("Symbol")
                name    = p.get("Name")
                country = (p.get("Country") or "INDIA").upper()

                alloc = float(port_stock_allocations.get(sym, 0.0))

                agg      = tx_agg.get((port_name, sym), {"Qty": 0, "InvestedTotal": 0})
                qty      = agg["Qty"]
                invested = agg["InvestedTotal"]

                # Fetch native price, then convert to INR for non-India stocks
                if p.get("Equity", True):
                    if p.get("Listed", True):
                        native_price = get_stock_price(sym)
                    else:
                        native_price = float(p.get("LTP") or 0.0)
                else:
                    native_price = get_nav(nav_df, sym, name)

                # Convert to INR — no-op (×1.0) for Indian stocks
                price_inr = to_inr(native_price, country, currency_pairs_map, fx_rates)

                # Asset target expected = Total × Sector % × Asset %
                expected = total_expected * (target_alloc / 100) * (alloc / 100)
                inflow   = max(0, expected - invested)

                total_inflow += inflow

                buy = math.ceil(inflow / price_inr) if price_inr > 0 else 0

                sip = inflow / st.session_state[sip_months_key] if inflow > 0 else 0
                total_sip += sip

                project_alloc_pct = (expected / portfolio_expected_sum * 100) if portfolio_expected_sum > 0 else 0.0

                rows.append({
                    "Name":         name or sym,
                    "Symbol":       sym,
                    "Country":      country,
                    "LTP (INR)":    price_inr,
                    "Qty":          qty,
                    "Invested":     invested,
                    "Allocation %": alloc,
                    "Project Allocation %": project_alloc_pct,
                    "Expected":     expected,
                    "Inflow":       inflow,
                    "SIP":          sip,
                    "Buy":          buy,
                })

            df = pd.DataFrame(rows)
            display_df = df
            if show_only_inflow:
                display_df = display_df[display_df["Inflow"] > 0]
            if show_only_zero_qty:
                display_df = display_df[display_df["Qty"] == 0]

            # If a filter is active and no stock in this sector matches, hide the entire sector
            if (show_only_inflow or show_only_zero_qty) and display_df.empty:
                if not df.empty:
                    s_exp = df.copy()
                    s_exp.insert(0, "Sector", sector_name)
                    port_rebalance_dfs.append(s_exp)
                    updates = df[["Symbol", "Name", "Allocation %"]].rename(
                        columns={"Allocation %": "Allocation"}
                    )
                    master_updates.extend(updates.to_dict("records"))
                continue

            with st.expander(
                f"📁 {sector_name} (Target Sector Allocation: {target_alloc}%) - Expected ₹{sector_expected:,.2f}",
                expanded=False
            ):
                if not sector_stocks:
                    st.info("No assets in this sector")
                    continue

                if display_df.empty:
                    st.session_state[f"symbols_{port_name}_{sector_name}"] = []
                    sector_sum = df["Allocation %"].sum()
                    if sector_sum > 100:
                        st.warning(f"⚠ Allocation exceeds 100% ({sector_sum:.2f}%)")
                    else:
                        st.caption(f"Sector total: {sector_sum:.2f}% / 100%")

                    if not df.empty:
                        s_exp = df.copy()
                        s_exp.insert(0, "Sector", sector_name)
                        port_rebalance_dfs.append(s_exp)

                    updates = df[["Symbol", "Name", "Allocation %"]].rename(
                        columns={"Allocation %": "Allocation"}
                    )
                    master_updates.extend(updates.to_dict("records"))
                    continue

                # Save the displayed symbols list in session state so we can map edits on the next run
                st.session_state[f"symbols_{port_name}_{sector_name}"] = display_df["Symbol"].tolist()

                edited_df = st.data_editor(
                    display_df,
                    key=f"editor_{port_name}_{sector_name}",
                    hide_index=True,
                    use_container_width=True,
                    column_config={
                        "Symbol":       None,   # Hidden — used internally
                        "Country":      None,   # Hidden — used for FX only
                        "Name":         st.column_config.TextColumn("Asset Name", disabled=True),
                        "Allocation %": st.column_config.NumberColumn(
                            "Allocation %",
                            min_value=0.0,
                            max_value=100.0,
                            step=0.5
                        ),
                        "Project Allocation %": st.column_config.NumberColumn("Project Allocation %", format="%.2f%%"),
                        "LTP (INR)":    st.column_config.NumberColumn("LTP (INR)",   format="₹%.2f"),
                        "Invested":     st.column_config.NumberColumn("Invested",    format="₹%.2f"),
                        "Expected":     st.column_config.NumberColumn("Expected",    format="₹%.2f"),
                        "Inflow":       st.column_config.NumberColumn("Inflow",      format="₹%.2f"),
                        "SIP":          st.column_config.NumberColumn("SIP",         format="₹%.2f"),
                    },
                    disabled=[
                        "Symbol", "Name", "Country", "LTP (INR)",
                        "Qty", "Invested", "Project Allocation %", "Expected", "Inflow", "SIP", "Buy"
                    ]
                )

                df.update(edited_df)

                # Allocation validation
                sector_sum = df["Allocation %"].sum()
                if sector_sum > 100:
                    st.warning(f"⚠ Allocation exceeds 100% ({sector_sum:.2f}%)")
                else:
                    st.caption(f"Sector total: {sector_sum:.2f}% / 100%")

                s_exp = df.copy()
                s_exp.insert(0, "Sector", sector_name)
                port_rebalance_dfs.append(s_exp)

                updates = df[["Symbol", "Name", "Allocation %"]].rename(
                    columns={"Allocation %": "Allocation"}
                )
                master_updates.extend(updates.to_dict("records"))

        displayed_expected_investment = current_invested + total_inflow
        expected_metric_placeholder.metric("🎯 Expected Investment", f"₹{displayed_expected_investment:,.2f}")
        inflow_metric_placeholder.metric("💵 Total Inflow",          f"₹{total_inflow:,.2f}")
        sip_total_placeholder.metric("📊 Total SIP",                f"₹{total_sip:,.2f}")

        # Assemble full portfolio rebalancing DataFrame
        if port_rebalance_dfs:
            full_port_df = pd.concat(port_rebalance_dfs, ignore_index=True)
            full_port_df.insert(0, "Portfolio", port_name)
            full_port_df = full_port_df.rename(columns={"Name": "Asset Name"})

            # Round numeric columns for clean CSV presentation
            for col in ["LTP (INR)", "Invested", "Allocation %", "Project Allocation %", "Expected", "Inflow", "SIP"]:
                if col in full_port_df.columns:
                    full_port_df[col] = full_port_df[col].round(2)
            if "Qty" in full_port_df.columns:
                full_port_df["Qty"] = full_port_df["Qty"].round(4)
        else:
            full_port_df = pd.DataFrame()

        if not full_port_df.empty:
            if show_only_inflow or show_only_zero_qty:
                export_df = full_port_df.copy()
                if show_only_inflow:
                    export_df = export_df[export_df["Inflow"] > 0]
                if show_only_zero_qty:
                    export_df = export_df[export_df["Qty"] == 0]
                export_df = export_df.reset_index(drop=True)

                if show_only_inflow and show_only_zero_qty:
                    btn_label = f"📥 Download Filtered CSV ({len(export_df)} items)"
                    file_name = f"{port_name.replace(' ', '_')}_inflow_zero_qty_rebalancing.csv"
                elif show_only_inflow:
                    btn_label = f"📥 Download Inflow CSV ({len(export_df)} items)"
                    file_name = f"{port_name.replace(' ', '_')}_inflow_rebalancing.csv"
                else:
                    btn_label = f"📥 Download Zero Qty CSV ({len(export_df)} items)"
                    file_name = f"{port_name.replace(' ', '_')}_zero_qty_rebalancing.csv"
            else:
                export_df = full_port_df
                btn_label = f"📥 Download Rebalancing CSV ({len(full_port_df)} items)"
                file_name = f"{port_name.replace(' ', '_')}_rebalancing.csv"

            csv_data = export_df.to_csv(index=False).encode('utf-8')

            dl_placeholder.download_button(
                label=btn_label,
                data=csv_data,
                file_name=file_name,
                mime="text/csv",
                use_container_width=True,
                key=f"dl_top_{port_name}"
            )

        st.divider()
        col_save, col_dl_bot = st.columns([1.5, 1])
        with col_save:
            submitted = st.button(
                f"💾 Save {port_name} Asset Allocations",
                type="primary",
                use_container_width=True,
                key=f"save_btn_{port_name}"
            )

        with col_dl_bot:
            if not full_port_df.empty:
                full_csv_data = full_port_df.to_csv(index=False).encode('utf-8')
                st.download_button(
                    label=f"📥 Download {port_name} CSV",
                    data=full_csv_data,
                    file_name=f"{port_name.replace(' ', '_')}_rebalancing.csv",
                    mime="text/csv",
                    use_container_width=True,
                    key=f"dl_bottom_{port_name}"
                )

        if submitted:
            with st.spinner("Saving allocations..."):
                success = db.upsert_stock_allocations(master_updates, port_name)

            if success:
                st.success("🎉 Allocations saved successfully!")
                # Clear session state edits, allocations state, and symbols list for this portfolio
                if alloc_state_key in st.session_state:
                    del st.session_state[alloc_state_key]
                for sector_row in db_sectors:
                    sec_name = sector_row.get("Sector")
                    if sec_name:
                        editor_key = f"editor_{port_name}_{sec_name}"
                        symbols_key = f"symbols_{port_name}_{sec_name}"
                        if editor_key in st.session_state:
                            del st.session_state[editor_key]
                        if symbols_key in st.session_state:
                            del st.session_state[symbols_key]
                st.cache_data.clear()
                st.rerun()
            else:
                st.error("Error saving allocations")