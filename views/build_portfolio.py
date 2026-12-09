import streamlit as st
import sys
import os
import pandas as pd

# Add the app root directory to Python path to allow imports from Config
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from Config.supabase_client import db

st.title("Build Portfolio")

# Verification check for credentials
if not db.is_configured():
    st.warning("⚠️ Supabase credentials not found!")
    st.info("Please set your credentials directly inside the init method of `Config/supabase_client.py`.")
    st.stop()


# Utility to refresh data globally
def refresh_data():
    st.cache_data.clear()
    st.rerun()


# ---------------------------------------------------------
# 1. Fetch Existing Plans
# ---------------------------------------------------------
from Config.data_cache import get_global_app_data, refresh_all_data

app_data = get_global_app_data()
plans = app_data.get("investment_plan", [])
platforms_data = app_data.get("platforms", [])
platform_options = sorted(
    {str(p.get("Name", "")).strip() for p in platforms_data if p.get("Name") and str(p.get("Name", "")).strip()},
    key=str.lower
)


def _parse_platforms(val):
    """Parse a comma-separated Platform string into a list of stripped platform names."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return []
    return [part.strip() for part in str(val).split(",") if part.strip()]
    
# Convert to DataFrame for easier handling
if plans:
    plans_df = pd.DataFrame(plans)
else:
    plans_df = pd.DataFrame(columns=[
        "Portfolio", "Current Invested Amount", "Monthly SIP", "Number of Months", "Description", "Platform", "Target", "RelatedPortfolio", "TargetPercentage"
    ])

if "RelatedPortfolio" not in plans_df.columns:
    plans_df["RelatedPortfolio"] = None
if "TargetPercentage" not in plans_df.columns:
    plans_df["TargetPercentage"] = None

# Build mapping of existing portfolio plans for easy dependency lookup
plans_map = {}
existing_portfolio_names = []
if not plans_df.empty and "Portfolio" in plans_df.columns:
    for _, p_row in plans_df.iterrows():
        p_name = str(p_row.get("Portfolio", "")).strip()
        if p_name:
            existing_portfolio_names.append(p_name)
            p_target = float(p_row.get("Target") or 0.0) if pd.notna(p_row.get("Target")) else 0.0
            plans_map[p_name] = {
                "Target": p_target,
                "RelatedPortfolio": p_row.get("RelatedPortfolio") if pd.notna(p_row.get("RelatedPortfolio")) else None,
                "TargetPercentage": float(p_row.get("TargetPercentage") or 0.0) if pd.notna(p_row.get("TargetPercentage")) else None,
            }


st.divider()

# ---------------------------------------------------------
# 2. Add New Plan Section
# ---------------------------------------------------------
st.subheader("Add New Investment Plan")

with st.container():
    new_portfolio = st.text_input(
        "Portfolio Name*", 
        key="new_plan_portfolio_name",
        help="Must be a unique name. e.g., 'Retirement', 'Child College Fund'."
    )
    
    new_has_dep = st.checkbox(
        "Portfolio has dependency on another portfolio?",
        value=False,
        key="new_plan_has_dep",
        help="Check this if this portfolio's target depends on an existing portfolio."
    )
    
    new_related_port = None
    new_target_pct = None
    calc_target = 0.0
    
    if new_has_dep:
        if not existing_portfolio_names:
            st.info("ℹ️ No existing portfolios available to depend on. Please create a standalone portfolio first.")
            new_has_dep = False
        else:
            dep_col1, dep_col2 = st.columns(2)
            with dep_col1:
                new_related_port = st.selectbox(
                    "Related Portfolio*",
                    options=existing_portfolio_names,
                    key="new_plan_related_port",
                    help="Select the existing portfolio this portfolio depends on."
                )
            with dep_col2:
                new_target_pct = st.number_input(
                    "Target Percentage (%)*",
                    min_value=0.0,
                    step=0.5,
                    value=float(st.session_state.get("new_plan_target_pct", 10.0)),
                    key="new_plan_target_pct",
                    help="Percentage of the related portfolio's target."
                )
                
            rel_target = plans_map.get(new_related_port, {}).get("Target", 0.0)
            calc_target = round(rel_target * (new_target_pct / 100.0), 2)
            st.session_state["new_plan_target_val"] = calc_target
            
            if rel_target > 0:
                st.caption(f"💡 Target auto-populated: **₹{calc_target:,.2f}** ({new_target_pct:.2f}% of **{new_related_port}**'s target ₹{rel_target:,.2f})")
            else:
                st.warning(f"⚠️ Selected portfolio **{new_related_port}** has a target of ₹0.00. The calculated target is ₹0.00.")

    col1, col2 = st.columns(2)
    with col1:
        new_invested = st.number_input("Current Invested Amount", min_value=0.0, step=0.01, value=0.0, key="new_plan_invested")
        new_sip = st.number_input("Monthly SIP", min_value=0.0, step=0.01, value=0.0, help="Monthly SIP amount for the next n months", key="new_plan_sip")
        
        if new_has_dep and existing_portfolio_names:
            new_target = st.number_input(
                "Target Amount",
                value=float(st.session_state.get("new_plan_target_val", 0.0)),
                disabled=True,
                key="new_plan_target_val",
                help="Auto-calculated from related portfolio target (not editable when dependency is enabled)."
            )
        else:
            new_target = st.number_input(
                "Target Amount",
                min_value=0.0,
                step=0.01,
                value=float(st.session_state.get("new_plan_target_val", 0.0)),
                disabled=False,
                key="new_plan_target_val",
                help="Total amount targeted for this portfolio"
            )
    with col2:
        new_months = st.number_input("Number of Months", min_value=0, step=1, value=0, key="new_plan_months")
        new_desc = st.text_input("Description", placeholder="Optional notes about this portfolio", key="new_plan_desc")
        if "new_plan_platform" in st.session_state:
            st.session_state["new_plan_platform"] = [
                p for p in st.session_state["new_plan_platform"] if p in platform_options
            ]
        new_platform = st.multiselect(
            "Platform",
            options=platform_options,
            placeholder="Optional: select platform(s)",
            key="new_plan_platform"
        )
        
    btn_col1, btn_col2, _ = st.columns([1.2, 1.2, 3.6])
    with btn_col1:
        add_submitted = st.button("Create New Plan", type="primary", use_container_width=True, key="btn_create_new_plan")
    with btn_col2:
        manage_platform_clicked = st.button("Manage Platform", use_container_width=True, key="btn_manage_platform")

    if manage_platform_clicked:
        st.session_state["show_manage_platform_popup"] = True
    
    if add_submitted:
        name_clean = new_portfolio.strip()
        if not name_clean:
            st.error("Portfolio Name is required.")
        elif not plans_df.empty and (name_clean.lower() in plans_df["Portfolio"].str.lower().values):
            st.error(f"A portfolio named '{name_clean}' already exists. Please choose a different name.")
        else:
            final_target = calc_target if (new_has_dep and existing_portfolio_names) else (new_target if new_target > 0 else None)
            final_rel_port = new_related_port if (new_has_dep and existing_portfolio_names) else None
            final_target_pct = new_target_pct if (new_has_dep and existing_portfolio_names) else None
            
            new_platform_str = ", ".join(new_platform) if new_platform else None

            success = db.upsert_investment_plan(
                portfolio=name_clean,
                current_invested=new_invested,
                monthly_sip=new_sip if new_sip > 0 else None,
                num_months=new_months if new_months > 0 else None,
                description=new_desc.strip() if new_desc else None,
                platform=new_platform_str,
                target=final_target,
                related_portfolio=final_rel_port,
                target_percentage=final_target_pct
            )
            if success:
                st.session_state["show_setup_popup"] = True
                st.session_state["setup_portfolio_name"] = name_clean
                st.session_state["setup_step"] = 1
                # Clean up add form keys from session_state
                for k in [
                    "new_plan_portfolio_name", "new_plan_has_dep", "new_plan_related_port",
                    "new_plan_target_pct", "new_plan_target_val", "new_plan_invested",
                    "new_plan_sip", "new_plan_months", "new_plan_desc", "new_plan_platform"
                ]:
                    if k in st.session_state:
                        del st.session_state[k]
                refresh_all_data()
                st.rerun()
            else:
                st.error("Failed to create new investment plan.")

# ---------------------------------------------------------
# Post-Creation Setup Popup Dialog
# ---------------------------------------------------------
@st.dialog("Setup Portfolio Allocations", width="large")
def post_create_setup_dialog(port_name):
    step = st.session_state.get("setup_step", 1)
    
    if step == 1:
        st.markdown(f"### Step 1 of 2: Sector Allocation for **{port_name}**")
        st.caption("Configure target sector allocation percentages for this portfolio.")
        
        sectors_data = db.fetch_sectors()
        allocations_data = db.fetch_allocations(portfolio=port_name)
        
        existing_alloc_map = {}
        if allocations_data:
            for a in allocations_data:
                if a.get("Sector"):
                    existing_alloc_map[a.get("Sector")] = float(a.get("Allocation", 0.0))
                    
        if not sectors_data:
            st.info("No sectors found in Sector Management.")
        else:
            sector_rows = []
            for s in sectors_data:
                sec = s.get("Sector")
                if sec:
                    sector_rows.append({
                        "Sector": sec,
                        "Allocation %": existing_alloc_map.get(sec, 0.0)
                    })
            
            df_sec = pd.DataFrame(sector_rows)
            edited_sec_df = st.data_editor(
                df_sec,
                column_config={
                    "Sector": st.column_config.TextColumn("Sector Name", disabled=True),
                    "Allocation %": st.column_config.NumberColumn("Allocation %", min_value=0.0, max_value=100.0, step=0.5, format="%.2f%%")
                },
                hide_index=True,
                use_container_width=True,
                key=f"sec_editor_{port_name}"
            )
            
            col_b, col_n = st.columns([1, 1])
            with col_b:
                if st.button("Back", key="btn_sec_back", use_container_width=True):
                    st.session_state["show_setup_popup"] = False
                    st.session_state["setup_portfolio_name"] = None
                    st.rerun()
            with col_n:
                if st.button("Next ➡️", type="primary", key="btn_sec_next", use_container_width=True):
                    tot = float(edited_sec_df["Allocation %"].sum())
                    if tot > 100.0:
                        st.error(f"Total sector allocation ({tot:.2f}%) exceeds 100%. Please adjust.")
                    else:
                        payload = []
                        for _, r in edited_sec_df.iterrows():
                            val = float(r["Allocation %"])
                            if val > 0:
                                payload.append({
                                    "Sector": r["Sector"],
                                    "Allocation": val,
                                    "Portfolio": port_name
                                })
                        if payload:
                            db.upsert_allocations(payload, portfolio=port_name)
                        st.session_state["setup_step"] = 2
                        st.session_state["show_setup_popup"] = True
                        st.rerun()

    elif step == 2:
        st.markdown(f"### Step 2 of 2: Portfolio Rebalancing (Stock Allocation) for **{port_name}**")
        st.caption("Configure target asset/stock allocation percentages for this portfolio.")
        
        # Fetch sector allocations for this portfolio to filter assets by allocated sectors
        allocations_data = db.fetch_allocations(portfolio=port_name)
        allocated_sectors = {
            a.get("Sector") for a in allocations_data
            if a.get("Sector") and float(a.get("Allocation", 0.0)) > 0
        }

        stocks_data = db.fetch_stocks()
        if allocated_sectors:
            stocks_data = [s for s in stocks_data if s.get("Sector") in allocated_sectors]
            st.info(f"📋 Showing assets belonging to allocated sectors: **{', '.join(sorted(allocated_sectors))}**")
        else:
            st.info("⚠️ No sectors were allocated in Step 1. Showing all available assets.")

        stock_allocs_data = db.fetch_stock_allocations(portfolio=port_name)
        
        existing_stock_map = {}
        if stock_allocs_data:
            for sa in stock_allocs_data:
                if sa.get("Symbol"):
                    existing_stock_map[sa.get("Symbol")] = float(sa.get("Allocation", 0.0))
                    
        if not stocks_data:
            st.info("No matching stocks/assets found for the allocated sectors.")
        else:
            stock_rows = []
            for stk in stocks_data:
                sym = stk.get("Symbol")
                name = stk.get("Name", "")
                sec = stk.get("Sector", "")
                if sym:
                    stock_rows.append({
                        "Symbol": sym,
                        "Name": name,
                        "Sector": sec,
                        "Allocation %": existing_stock_map.get(sym, 0.0)
                    })
                    
            df_stk = pd.DataFrame(stock_rows)
            edited_stk_df = st.data_editor(
                df_stk,
                column_config={
                    "Symbol": st.column_config.TextColumn("Symbol", disabled=True),
                    "Name": st.column_config.TextColumn("Name", disabled=True),
                    "Sector": st.column_config.TextColumn("Sector", disabled=True),
                    "Allocation %": st.column_config.NumberColumn("Target Allocation %", min_value=0.0, max_value=100.0, step=0.5, format="%.2f%%")
                },
                hide_index=True,
                use_container_width=True,
                key=f"stk_editor_{port_name}"
            )
            
            col_b, col_f = st.columns([1, 1])
            with col_b:
                if st.button("⬅️ Back", key="btn_stk_back", use_container_width=True):
                    st.session_state["setup_step"] = 1
                    st.session_state["show_setup_popup"] = True
                    st.rerun()
            with col_f:
                if st.button("Finish 🎉", type="primary", key="btn_stk_finish", use_container_width=True):
                    stk_payload = []
                    for _, r in edited_stk_df.iterrows():
                        val = float(r["Allocation %"])
                        if val > 0:
                            stk_payload.append({
                                "Symbol": r["Symbol"],
                                "Allocation": val,
                                "Portfolio": port_name
                            })
                    if stk_payload:
                        db.upsert_stock_allocations(stk_payload, portfolio=port_name)
                    st.session_state["show_setup_popup"] = False
                    st.session_state["setup_portfolio_name"] = None
                    st.success(f"Successfully configured allocations for {port_name}!")
                    refresh_data()

# Trigger dialog if setup state is active
if st.session_state.get("show_setup_popup") and st.session_state.get("setup_portfolio_name"):
    p_name = st.session_state.get("setup_portfolio_name")
    st.session_state["show_setup_popup"] = False # Consume trigger so closing window stays closed
    post_create_setup_dialog(p_name)


# ---------------------------------------------------------
# Manage Platform Popup Dialog
# ---------------------------------------------------------
@st.dialog("Manage Platform", width="large")
def manage_platform_dialog():
    st.caption("Add a new platform or select existing platforms to delete.")

    flash_success = st.session_state.pop("platform_dialog_success", None)
    flash_error = st.session_state.pop("platform_dialog_error", None)
    if flash_success:
        st.success(flash_success)
    if flash_error:
        st.error(flash_error)

    # Free text box to add a new platform
    with st.form("add_platform_form", clear_on_submit=True):
        add_col1, add_col2 = st.columns([3, 1])
        with add_col1:
            new_plat_name = st.text_input(
                "Platform Name",
                placeholder="Enter new platform name (e.g., Zerodha, Groww, IBKR)",
                label_visibility="collapsed",
                key="manage_platform_input"
            )
        with add_col2:
            add_plat_submitted = st.form_submit_button("➕ Add Platform", type="primary", use_container_width=True)

    platforms_data = db.fetch_platforms()
    existing_plat_names = [str(p.get("Name", "")).strip() for p in platforms_data if p.get("Name")]

    if add_plat_submitted:
        clean_name = new_plat_name.strip()
        if not clean_name:
            st.warning("Please enter a platform name.")
        elif clean_name.lower() in {n.lower() for n in existing_plat_names}:
            st.warning(f"Platform '{clean_name}' already exists.")
        else:
            if db.add_platform(clean_name):
                st.session_state["platform_dialog_success"] = f"✅ Added platform '{clean_name}'."
                st.session_state["show_manage_platform_popup"] = True
                st.cache_data.clear()
                st.rerun()

    st.divider()
    st.markdown("##### Existing Platforms")

    if not existing_plat_names:
        st.info("No platforms found. Add a platform above to get started.")
    else:
        plat_df = pd.DataFrame([
            {"Select": False, "Name": name}
            for name in existing_plat_names
        ])
        edited_plat_df = st.data_editor(
            plat_df,
            hide_index=True,
            use_container_width=True,
            column_config={
                "Select": st.column_config.CheckboxColumn(
                    "Select",
                    default=False,
                    help="Select platform(s) to delete"
                ),
                "Name": st.column_config.TextColumn("Platform Name", disabled=True),
            },
            disabled=["Name"],
            key="manage_platform_delete_table"
        )

        selected_plats = edited_plat_df[edited_plat_df["Select"] == True]["Name"].tolist()
        if not selected_plats:
            st.caption("Select one or more platforms above to delete.")
        else:
            st.caption(f"**{len(selected_plats)}** platform(s) selected for deletion.")

        if st.button(
            f"🗑️ Delete Selected ({len(selected_plats)})" if selected_plats else "🗑️ Delete Selected",
            type="primary",
            disabled=not selected_plats,
            key="btn_delete_selected_platforms"
        ):
            deleted_count = 0
            failed_names = []
            for p_name in selected_plats:
                if db.delete_platform(p_name):
                    deleted_count += 1
                else:
                    failed_names.append(p_name)

            if deleted_count:
                st.session_state["platform_dialog_success"] = f"🗑️ Deleted {deleted_count} platform(s) successfully."
            if failed_names:
                st.session_state["platform_dialog_error"] = f"Failed to delete: {', '.join(failed_names)}"

            if "manage_platform_delete_table" in st.session_state:
                del st.session_state["manage_platform_delete_table"]
            st.session_state["show_manage_platform_popup"] = True
            st.cache_data.clear()
            st.rerun()


if st.session_state.get("show_manage_platform_popup"):
    st.session_state["show_manage_platform_popup"] = False
    manage_platform_dialog()


# ---------------------------------------------------------
# Helpers & Dialog for Portfolio Deletion
# ---------------------------------------------------------
def get_portfolio_open_transactions(portfolio_name, inv_amt=0.0):
    """Returns list of open transactions belonging to this portfolio."""
    p_name_clean = str(portfolio_name).strip().lower()
    open_txs = [
        tx for tx in (app_data.get("open_transactions") or [])
        if str(tx.get("Portfolio", "")).strip().lower() == p_name_clean
    ]

    matched_ids = {tx.get("id") for tx in open_txs if tx.get("id") is not None}
    for tx in (app_data.get("all_transactions") or []):
        if str(tx.get("Portfolio", "")).strip().lower() == p_name_clean:
            if tx.get("id") not in matched_ids:
                s_avg = tx.get("SellAvg")
                s_date = tx.get("SellDate")
                is_open = (
                    (s_avg is None or s_avg == "" or (isinstance(s_avg, float) and pd.isna(s_avg))) and
                    (s_date is None or s_date == "" or (isinstance(s_date, float) and pd.isna(s_date)))
                )
                if is_open:
                    open_txs.append(tx)
                    if tx.get("id") is not None:
                        matched_ids.add(tx.get("id"))

    if not open_txs and inv_amt > 0:
        try:
            fresh_open = db.fetch_open_transactions(portfolio=portfolio_name)
            for tx in (fresh_open or []):
                if tx.get("id") not in matched_ids:
                    open_txs.append(tx)
                    if tx.get("id") is not None:
                        matched_ids.add(tx.get("id"))
        except Exception:
            pass

    return open_txs


@st.dialog("Delete Portfolio", width="large")
def delete_portfolio_dialog(port_name, open_txs, inv_amt):
    has_open = bool(open_txs or (inv_amt and float(inv_amt) > 0))

    if has_open:
        count_str = f"{len(open_txs)} open transaction(s)" if open_txs else "active invested balance"
        st.error("⚠️ **Open Transactions Detected**")
        st.markdown(
            f"Portfolio **{port_name}** currently has **{count_str}** with a total invested amount of **₹{float(inv_amt):,.2f}**.\n\n"
            f"Deleting this portfolio requires your confirmation to proceed.\n\n"
            f"⚠️ **If you proceed, all associated open transactions will be permanently deleted**, "
            f"along with sector allocations, stock allocations, and the portfolio plan itself.\n\n"
            f"**This action cannot be undone. Are you sure you want to proceed?**"
        )

        if open_txs:
            st.markdown("##### Open Transactions to be Deleted:")
            preview_data = []
            for tx in open_txs:
                qty = float(tx.get("Qty", 0.0) or 0.0)
                buy_avg = float(tx.get("BuyAvg", 0.0) or 0.0)
                buy_val = float(tx.get("BuyValue", 0.0) or (buy_avg * qty))
                preview_data.append({
                    "Symbol": tx.get("Symbol", "-"),
                    "Quantity": qty,
                    "Buy Date": str(tx.get("BuyDate") or "-"),
                    "Buy Price": f"₹{buy_avg:,.2f}",
                    "Invested Value": f"₹{buy_val:,.2f}"
                })
            st.dataframe(pd.DataFrame(preview_data), use_container_width=True, hide_index=True)

        st.markdown("---")

        col_yes, col_no = st.columns(2)
        with col_yes:
            if st.button("🚨 Yes, Delete Portfolio & Open Transactions", type="primary", use_container_width=True, key=f"dlg_proceed_del_{port_name}"):
                with st.spinner(f"Deleting '{port_name}' and all associated transactions..."):
                    ok = db.delete_investment_plan(portfolio=port_name, force=True)
                if ok:
                    st.success(f"✅ Deleted portfolio '{port_name}' and all associated transactions successfully!")
                    refresh_all_data()
                else:
                    st.error(f"Failed to delete portfolio '{port_name}'.")
        with col_no:
            if st.button("Cancel", use_container_width=True, key=f"dlg_cancel_{port_name}"):
                st.rerun()
    else:
        st.warning(
            f"Are you sure you want to delete portfolio **{port_name}**? "
            f"This will delete all associated allocations and records. This action cannot be undone."
        )
        st.markdown("---")
        col_yes, col_no = st.columns(2)
        with col_yes:
            if st.button("🗑️ Yes, Delete Portfolio", type="primary", use_container_width=True, key=f"dlg_simple_del_{port_name}"):
                with st.spinner(f"Deleting '{port_name}'..."):
                    ok = db.delete_investment_plan(portfolio=port_name, force=True)
                if ok:
                    st.success(f"✅ Deleted portfolio '{port_name}' successfully!")
                    refresh_all_data()
                else:
                    st.error(f"Failed to delete portfolio '{port_name}'.")
        with col_no:
            if st.button("Cancel", use_container_width=True, key=f"dlg_cancel_simple_{port_name}"):
                st.rerun()


st.divider()

# ---------------------------------------------------------
# 3. View / Edit / Delete Existing Plans
# ---------------------------------------------------------
st.subheader("Current Investment Plans")

if plans_df.empty:
    st.info("No investment plans found. Create one above to get started.")
else:
    # Iterate over plans
    for index, row in plans_df.iterrows():
        port_id = row.get("Portfolio")
        
        # Calculate expected investment
        inv_amt = float(row.get('Current Invested Amount', 0))
        sip_amt = float(row.get('Monthly SIP') or 0.0)
        months = int(row.get('Number of Months') or 0)
        expected_investment = inv_amt + (sip_amt * months)
        
        target_amt = float(row.get('Target') or 0.0) if pd.notna(row.get('Target')) else 0.0
        target_html = f'<span style="background-color: #8B5CF620; color: #A78BFA; padding: 4px 10px; border-radius: 6px; font-weight: 600;">Target: ₹{target_amt:,.2f}</span>' if target_amt > 0 else ""
        
        rel_port_badge = row.get("RelatedPortfolio")
        pct_badge = row.get("TargetPercentage")
        dep_html = ""
        if pd.notna(rel_port_badge) and str(rel_port_badge).strip():
            pct_str = f" ({float(pct_badge):g}%)" if pd.notna(pct_badge) and pct_badge is not None else ""
            dep_html = f'<span style="background-color: #EC489920; color: #F472B6; padding: 4px 10px; border-radius: 6px; font-weight: 600;">Depends on: {str(rel_port_badge).strip()}{pct_str}</span>'
            
        platform = row.get("Platform")
        platform_html = f'<span style="background-color: #F59E0B20; color: #FBBF24; padding: 4px 10px; border-radius: 6px; font-weight: 600;">Platform: {platform}</span>' if pd.notna(platform) and platform else ""
        
        # UI Expanders for each plan to keep layout clean
        with st.expander(f"{port_id}", expanded=False):
            badges_html = (
                f'<div style="display: flex; gap: 15px; margin-bottom: 15px; color: #9CA3AF; flex-wrap: wrap;">'
                f'<span style="background-color: #3B82F620; color: #60A5FA; padding: 4px 10px; border-radius: 6px; font-weight: 600;">Invested: ₹{inv_amt:,.2f}</span>'
                f'<span style="background-color: #10B98120; color: #34D399; padding: 4px 10px; border-radius: 6px; font-weight: 600;">Expected: ₹{expected_investment:,.2f}</span>'
                f'{target_html}'
                f'{dep_html}'
                f'{platform_html}'
                f'</div>'
            )
            st.markdown(badges_html, unsafe_allow_html=True)
            # Using tabs to separate Edit and Delete actions
            tab_edit, tab_delete = st.tabs(["✏️ Edit Plan", "🗑️ Delete Plan"])
            
            # --- EDIT TAB ---
            with tab_edit:
                with st.container():
                    edit_portfolio_name = st.text_input(
                        "Portfolio Name*",
                        value=port_id,
                        key=f"edit_name_{port_id}",
                        help="Change the name of this portfolio. This will update it in all transactions and allocations."
                    )
                    
                    # Dependency Checkbox
                    existing_rel_port = str(row.get("RelatedPortfolio") or "").strip() if pd.notna(row.get("RelatedPortfolio")) else ""
                    has_dep_init = bool(existing_rel_port)
                    
                    edit_has_dep = st.checkbox(
                        "Portfolio has dependency on another portfolio?",
                        value=has_dep_init,
                        key=f"edit_has_dep_{port_id}",
                        help="Check this if this portfolio's target depends on an existing portfolio."
                    )
                    
                    # Exclude itself and any portfolio that already depends on this portfolio to avoid circular dependencies
                    cycle_ports = {
                        str(p_r.get("Portfolio")).strip()
                        for _, p_r in plans_df.iterrows()
                        if pd.notna(p_r.get("RelatedPortfolio")) and str(p_r.get("RelatedPortfolio")).strip().lower() == str(port_id).lower()
                    }
                    selectable_ports = [
                        p for p in existing_portfolio_names
                        if p.lower() != str(port_id).lower() and p not in cycle_ports
                    ]
                    if existing_rel_port and existing_rel_port in existing_portfolio_names and existing_rel_port not in selectable_ports:
                        selectable_ports.append(existing_rel_port)
                        
                    edit_related_port = None
                    edit_target_pct = None
                    edit_calc_target = 0.0
                    
                    if edit_has_dep:
                        if not selectable_ports:
                            st.info("ℹ️ No eligible portfolios available to depend on.")
                            edit_has_dep = False
                        else:
                            rel_idx = 0
                            if existing_rel_port in selectable_ports:
                                rel_idx = selectable_ports.index(existing_rel_port)
                                
                            dep_ec1, dep_ec2 = st.columns(2)
                            with dep_ec1:
                                edit_related_port = st.selectbox(
                                    "Related Portfolio*",
                                    options=selectable_ports,
                                    index=rel_idx,
                                    key=f"edit_rel_port_{port_id}",
                                    help="Select the portfolio this portfolio depends on."
                                )
                            with dep_ec2:
                                default_pct = float(row.get("TargetPercentage") or 10.0) if pd.notna(row.get("TargetPercentage")) else 10.0
                                edit_target_pct = st.number_input(
                                    "Target Percentage (%)*",
                                    min_value=0.0,
                                    step=0.5,
                                    value=default_pct,
                                    key=f"edit_pct_{port_id}",
                                    help="Percentage of the related portfolio's target."
                                )
                                
                            rel_target_val = plans_map.get(edit_related_port, {}).get("Target", 0.0)
                            edit_calc_target = round(rel_target_val * (edit_target_pct / 100.0), 2)
                            st.session_state[f"edit_target_{port_id}"] = edit_calc_target
                            
                            if rel_target_val > 0:
                                st.caption(f"💡 Target auto-populated: **₹{edit_calc_target:,.2f}** ({edit_target_pct:.2f}% of **{edit_related_port}**'s target ₹{rel_target_val:,.2f})")
                            else:
                                st.warning(f"⚠️ Selected portfolio **{edit_related_port}** has a target of ₹0.00. The calculated target is ₹0.00.")

                    ec1, ec2 = st.columns(2)
                    with ec1:
                        edit_invested = st.number_input(
                            "Current Invested Amount",
                            value=float(row.get("Current Invested Amount", 0)),
                            min_value=0.0,
                            step=0.01,
                            key=f"edit_inv_{port_id}"
                        )
                        edit_sip = st.number_input(
                            "Monthly SIP",
                            value=float(row.get("Monthly SIP") or 0.0),
                            min_value=0.0,
                            step=0.01,
                            key=f"edit_sip_{port_id}",
                            help="Monthly SIP amount for the next n months"
                        )
                        if edit_has_dep and selectable_ports:
                            edit_target = st.number_input(
                                "Target Amount",
                                value=float(st.session_state.get(f"edit_target_{port_id}", edit_calc_target)),
                                min_value=0.0,
                                step=0.01,
                                disabled=True,
                                key=f"edit_target_{port_id}",
                                help="Auto-calculated from related portfolio target (not editable when dependency is enabled)."
                            )
                        else:
                            if f"edit_target_{port_id}" not in st.session_state:
                                st.session_state[f"edit_target_{port_id}"] = float(row.get("Target") or 0.0) if pd.notna(row.get("Target")) else 0.0
                            edit_target = st.number_input(
                                "Target Amount",
                                min_value=0.0,
                                step=0.01,
                                disabled=False,
                                key=f"edit_target_{port_id}",
                                help="Total amount targeted for this portfolio"
                            )
                    with ec2:
                        edit_months = st.number_input(
                            "Number of Months",
                            value=int(row.get("Number of Months") or 0),
                            min_value=0,
                            step=1,
                            key=f"edit_mon_{port_id}"
                        )
                        edit_desc = st.text_input(
                            "Description",
                            value=str(row.get("Description") or "") if pd.notna(row.get("Description")) else "",
                            key=f"edit_desc_{port_id}"
                        )
                        existing_edit_platforms = _parse_platforms(row.get("Platform"))
                        edit_platform_options = sorted(
                            set(platform_options) | set(existing_edit_platforms),
                            key=str.lower
                        )
                        edit_plat_key = f"edit_plat_{port_id}"
                        if edit_plat_key in st.session_state:
                            st.session_state[edit_plat_key] = [
                                p for p in st.session_state[edit_plat_key] if p in edit_platform_options
                            ]
                        edit_platform = st.multiselect(
                            "Platform",
                            options=edit_platform_options,
                            default=existing_edit_platforms,
                            placeholder="Optional: select platform(s)",
                            key=edit_plat_key
                        )
                    
                    edit_submitted = st.button("Update Plan", type="primary", key=f"btn_edit_submit_{port_id}")
                    
                    if edit_submitted:
                        new_name_clean = edit_portfolio_name.strip()
                        if not new_name_clean:
                            st.error("Portfolio Name is required.")
                        elif new_name_clean.lower() != port_id.lower() and not plans_df.empty and (new_name_clean.lower() in plans_df["Portfolio"].str.lower().values):
                            st.error(f"A portfolio named '{new_name_clean}' already exists. Please choose a different name.")
                        else:
                            final_target = edit_calc_target if (edit_has_dep and selectable_ports) else (edit_target if edit_target > 0 else None)
                            final_rel_port = edit_related_port if (edit_has_dep and selectable_ports) else None
                            final_target_pct = edit_target_pct if (edit_has_dep and selectable_ports) else None
                            edit_platform_str = ", ".join(edit_platform) if edit_platform else None
                            
                            if new_name_clean != port_id:
                                success, msg = db.update_portfolio_name(
                                    old_name=port_id,
                                    new_name=new_name_clean,
                                    current_invested=edit_invested,
                                    monthly_sip=edit_sip if edit_sip > 0 else None,
                                    num_months=edit_months if edit_months > 0 else None,
                                    description=edit_desc if edit_desc else None,
                                    platform=edit_platform_str,
                                    target=final_target,
                                    related_portfolio=final_rel_port,
                                    target_percentage=final_target_pct
                                )
                                if success:
                                    st.success(msg)
                                    refresh_all_data()
                                    refresh_data()
                                else:
                                    st.error(msg)
                            else:
                                success = db.upsert_investment_plan(
                                    portfolio=port_id,
                                    current_invested=edit_invested,
                                    monthly_sip=edit_sip if edit_sip > 0 else None,
                                    num_months=edit_months if edit_months > 0 else None,
                                    description=edit_desc if edit_desc else None,
                                    platform=edit_platform_str,
                                    target=final_target,
                                    related_portfolio=final_rel_port,
                                    target_percentage=final_target_pct
                                )
                                if success:
                                    st.success(f"Updated {port_id} successfully!")
                                    refresh_all_data()
                                    refresh_data()
                                else:
                                    st.error(f"Failed to update {port_id}.")
            
            # --- DELETE TAB ---
            with tab_delete:
                inv_amt = float(row.get("Current Invested Amount", 0) or 0.0)
                port_open_txs = get_portfolio_open_transactions(port_id, inv_amt)

                tx_total_val = sum(
                    float(tx.get("BuyValue") or (float(tx.get("BuyAvg", 0.0) or 0.0) * float(tx.get("Qty", 0.0) or 0.0)))
                    for tx in port_open_txs
                )
                effective_inv = tx_total_val if tx_total_val > 0 else inv_amt
                has_open = bool(port_open_txs or effective_inv > 0)

                if has_open:
                    count_text = f"**{len(port_open_txs)} open transaction(s)**" if port_open_txs else "active investments"
                    st.warning(
                        f"⚠️ Portfolio **{port_id}** currently has {count_text} "
                        f"(Invested: ₹{effective_inv:,.2f}).\n\n"
                        f"Deleting this portfolio requires confirmation to proceed. "
                        f"If you proceed, all associated open transactions will be permanently deleted."
                    )
                    if st.button(f"🗑️ Delete {port_id}", type="primary", key=f"del_btn_{port_id}", help="Review open transactions and confirm deletion"):
                        delete_portfolio_dialog(port_id, port_open_txs, effective_inv)
                else:
                    st.warning(
                        f"Are you sure you want to delete the plan **{port_id}**? "
                        f"This will delete all associated transactions, sector allocations, and the dashboard plan. "
                        f"This action cannot be undone."
                    )
                    if st.button(f"Delete {port_id}", type="primary", key=f"del_btn_{port_id}"):
                        delete_portfolio_dialog(port_id, [], 0.0)