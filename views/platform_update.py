import streamlit as st
import pandas as pd
import sys
import os

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from Config.supabase_client import db
from Config.data_cache import get_global_app_data

st.title("Platform Update (Temp)")
st.caption("Select a portfolio, choose assets, pick a platform, and update matching records in the Transactions table.")

if not db.is_configured():
    st.warning("⚠️ Supabase credentials not found!")
    st.stop()

app_data = get_global_app_data()
all_transactions = app_data.get("all_transactions", [])
db_stocks        = app_data.get("stocks", [])
db_plans         = app_data.get("investment_plan", [])
db_platforms     = app_data.get("platforms", [])

stock_name_map = {
    s["Symbol"]: (s.get("Name") or s["Symbol"])
    for s in db_stocks
    if s.get("Symbol")
}

plans_list = db_plans if isinstance(db_plans, list) else ([db_plans] if db_plans else [])
plan_ports = {str(p.get("Portfolio")).strip() for p in plans_list if p.get("Portfolio")}
tx_ports   = {str(tx.get("Portfolio")).strip() for tx in all_transactions if tx.get("Portfolio")}
portfolio_options = sorted(plan_ports | tx_ports, key=str.lower)

platform_options = sorted(
    {str(p.get("Name", "")).strip() for p in db_platforms if p.get("Name") and str(p.get("Name", "")).strip()},
    key=str.lower
)

if not portfolio_options:
    st.info("No portfolios found.")
    st.stop()

if not platform_options:
    st.warning("⚠️ No platforms found in the `Platform` table. Add platforms in 'Build Portfolio -> Manage Platform' first.")
    st.stop()

# Top controls: Portfolio selection & filters
col_port, col_plat, col_btn = st.columns([2, 2, 1.2])

with col_port:
    selected_portfolio = st.selectbox(
        "Portfolio",
        options=portfolio_options,
        key="temp_plat_upd_portfolio"
    )

with col_plat:
    selected_platform = st.selectbox(
        "Platform to Apply",
        options=platform_options,
        index=None,
        placeholder="Select platform...",
        key="temp_plat_upd_platform"
    )

opt_col1, opt_col2, opt_col3 = st.columns([1.2, 1.5, 2.3])
with opt_col1:
    select_all = st.checkbox("Select All Assets", value=False, key=f"temp_plat_upd_sel_all_{selected_portfolio}")
with opt_col2:
    only_empty = st.checkbox("Only update empty Platform rows", value=False, key=f"temp_plat_upd_only_empty_{selected_portfolio}")
with opt_col3:
    only_missing_view = st.checkbox("Show only assets with missing Platform", value=False, key=f"temp_plat_upd_missing_view_{selected_portfolio}")

# Filter transactions for the chosen portfolio
port_txs = [
    tx for tx in all_transactions
    if str(tx.get("Portfolio") or "").strip().lower() == selected_portfolio.strip().lower()
]

if not port_txs:
    st.info(f"No transactions found for portfolio **{selected_portfolio}**.")
    st.stop()

# Group transactions by Symbol for the chosen portfolio
asset_groups = {}
for tx in port_txs:
    sym = str(tx.get("Symbol") or "").strip()
    if not sym:
        continue
    if sym not in asset_groups:
        asset_groups[sym] = {
            "tx_ids": [],
            "empty_tx_ids": [],
            "total_tx": 0,
            "open_qty": 0.0,
            "platforms": set(),
            "has_missing": False,
        }
    grp = asset_groups[sym]
    tx_id = tx.get("id")
    plat_val = str(tx.get("Platform") or "").strip()

    if tx_id is not None:
        grp["tx_ids"].append(tx_id)
        if not plat_val:
            grp["empty_tx_ids"].append(tx_id)

    grp["total_tx"] += 1
    s_date = tx.get("SellDate")
    s_avg  = tx.get("SellAvg")
    is_open = (
        (s_date is None or s_date == "" or (isinstance(s_date, float) and pd.isna(s_date))) and
        (s_avg is None or s_avg == "" or (isinstance(s_avg, float) and pd.isna(s_avg)))
    )
    if is_open:
        grp["open_qty"] += float(tx.get("Qty") or 0.0)

    if plat_val:
        grp["platforms"].add(plat_val)
    else:
        grp["has_missing"] = True

rows = []
for sym in sorted(asset_groups.keys(), key=lambda s: stock_name_map.get(s, s).lower()):
    grp = asset_groups[sym]
    if only_missing_view and not grp["has_missing"]:
        continue
    if grp["platforms"] and grp["has_missing"]:
        plat_disp = ", ".join(sorted(grp["platforms"])) + " (+ Empty)"
    elif grp["platforms"]:
        plat_disp = ", ".join(sorted(grp["platforms"]))
    else:
        plat_disp = "Missing"

    rows.append({
        "Select": select_all,
        "Portfolio": selected_portfolio,
        "Asset Name": stock_name_map.get(sym, sym),
        "Symbol": sym,
        "Transactions": grp["total_tx"],
        "Open Qty": round(grp["open_qty"], 4),
        "Current Platform": plat_disp,
    })

if not rows:
    st.success(f"🎉 All transactions in **{selected_portfolio}** already have a Platform assigned!")
    st.stop()

if "temp_plat_upd_ver" not in st.session_state:
    st.session_state["temp_plat_upd_ver"] = 0

df_assets = pd.DataFrame(rows)
edited_df = st.data_editor(
    df_assets,
    hide_index=True,
    use_container_width=True,
    column_config={
        "Select": st.column_config.CheckboxColumn("Select", default=False),
        "Portfolio": st.column_config.TextColumn("Current Portfolio", disabled=True),
        "Asset Name": st.column_config.TextColumn("Asset Name", disabled=True),
        "Symbol": st.column_config.TextColumn("Symbol", disabled=True),
        "Transactions": st.column_config.NumberColumn("Transactions", format="%d", disabled=True),
        "Open Qty": st.column_config.NumberColumn("Open Qty", format="%.4f", disabled=True),
        "Current Platform": st.column_config.TextColumn("Current Platform", disabled=True),
    },
    disabled=["Portfolio", "Asset Name", "Symbol", "Transactions", "Open Qty", "Current Platform"],
    key=f"temp_plat_upd_editor_{selected_portfolio}_{select_all}_{st.session_state['temp_plat_upd_ver']}"
)

selected_symbols = edited_df[edited_df["Select"] == True]["Symbol"].tolist()

target_tx_ids = []
for sym in selected_symbols:
    grp = asset_groups.get(sym, {})
    target_tx_ids.extend(grp.get("empty_tx_ids" if only_empty else "tx_ids", []))

with col_btn:
    st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
    update_clicked = st.button(
        "🔄 Update",
        type="primary",
        use_container_width=True,
        disabled=not (selected_symbols and selected_platform and target_tx_ids),
        key="temp_plat_upd_btn"
    )

if selected_symbols:
    st.caption(f"**{len(selected_symbols)}** asset(s) selected ({len(target_tx_ids)} transaction(s) to update).")
else:
    st.caption("Select one or more assets in the table above and choose a platform to update.")

if update_clicked:
    with st.spinner(f"Updating {len(target_tx_ids)} transaction(s) to '{selected_platform}'..."):
        ok = db.update_transactions_platform(target_tx_ids, selected_platform)
    if ok:
        st.session_state["temp_plat_upd_ver"] += 1
        st.cache_data.clear()
        st.success(f"✅ Updated {len(target_tx_ids)} transaction(s) across {len(selected_symbols)} asset(s) to '{selected_platform}'.")
        st.rerun()
