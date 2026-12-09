import streamlit as st
import requests
import os

class SupabaseClient:
    """A minimal REST client for interacting with Supabase."""
    
    def __init__(self, url=None, key=None):
        # 1. Try provided arguments first
        # 2. Try Streamlit secrets second
        # 3. Try Environment variables third
        # 4. Fallback to hardcoded defaults
        
        self.url = url or self._get_secret("SUPABASE_URL") or os.environ.get("SUPABASE_URL") or ""
        self.key = key or self._get_secret("SUPABASE_KEY") or os.environ.get("SUPABASE_KEY") or ""
        
        # Credentials are read from secrets.toml or environment variables
        if not self.url:
            self.url = ""
        if not self.key:
            self.key = ""

    def _get_secret(self, key_name):
        try:
            return st.secrets[key_name]
        except (KeyError, FileNotFoundError):
            return None

    def _get_headers(self):
        """Builds the headers required for Supabase REST API."""
        if not self.url or not self.key:
            return None
            
        return {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation"
        }

    def is_configured(self):
        """Checks if the client has the basic credentials needed to run."""
        return bool(self.url and self.key)

    # ==========================================
    # SECTORS API METHODS
    # ==========================================

    def fetch_sectors(self):
        """Fetches all sectors from the Sectors table."""
        headers = self._get_headers()
        if not headers:
            return []
            
        endpoint = f"{self.url}/rest/v1/Sectors?select=*"
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            st.error(f"Error fetching sectors: {e}")
            return []

    def add_sector(self, sector_name):
        """Adds a new sector to the Sectors table using the 'Sector' column."""
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/Sectors"
        data = {"Sector": sector_name}
        
        try:
            response = requests.post(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code == 401 or response.status_code == 403:
                st.error("Error: Row-Level Security (RLS) policy in Supabase blocked this insert. Please enable insert access for 'anon' users in your Supabase 'Sectors' table settings.")
            else:
                st.error(f"Error adding sector: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error adding sector: {e}")
            return False

    def delete_sector(self, sector_name):
        """Deletes a sector from the Sectors table by matching the 'Sector' column."""
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/Sectors?Sector=eq.{sector_name}"
        
        try:
            response = requests.delete(endpoint, headers=headers)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code == 401 or response.status_code == 403:
                st.error("Error: Row-Level Security (RLS) policy in Supabase blocked this deletion. Please enable delete access for 'anon' users in your Supabase 'Sectors' table settings.")
            else:
                st.error(f"Error deleting sector: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error deleting sector: {e}")
            return False

    def update_sector_name(self, old_name, new_name):
        """
        Renames a sector by:
        1. Creating a new sector record
        2. Updating StockManagement and SectorAllocation records
        3. Deleting the old sector record
        """
        headers = self._get_headers()
        if not headers:
            return False, "Not configured"

        # 1. Create new sector
        if not self.add_sector(new_name):
            return False, f"Failed to create new sector '{new_name}'"

        from urllib.parse import quote
        safe_old = quote(str(old_name).strip(), safe="")

        # 2. Update StockManagement
        stock_endpoint = f"{self.url}/rest/v1/StockManagement?Sector=eq.{safe_old}"
        try:
            requests.patch(stock_endpoint, headers=headers, json={"Sector": new_name})
        except Exception as e:
            st.error(f"Error migrating stocks: {e}")
            # Partial failure, but keep going for allocations

        # 3. Update SectorAllocation
        alloc_endpoint = f"{self.url}/rest/v1/SectorAllocation?Sector=eq.{safe_old}"
        try:
            requests.patch(alloc_endpoint, headers=headers, json={"Sector": new_name})
        except Exception as e:
            st.error(f"Error migrating allocations: {e}")

        # 4. Delete old sector
        if not self.delete_sector(old_name):
            return True, f"Sector renamed to {new_name}, but failed to delete old record '{old_name}'."

        return True, f"Successfully renamed sector from '{old_name}' to '{new_name}'."

    # ==========================================
    # SECTOR ALLOCATION API METHODS
    # ==========================================

    def fetch_allocations(self, portfolio=None):
        """Fetches all sector allocations from the SectorAllocation table."""
        headers = self._get_headers()
        if not headers:
            return []
            
        endpoint = f"{self.url}/rest/v1/SectorAllocation?select=*"
        if portfolio:
            endpoint += f"&Portfolio=eq.{portfolio}"
            
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            st.error(f"Error fetching allocations: {e}")
            return []

    def delete_allocations_by_sector(self, sector_name):
        """Deletes all SectorAllocation entries matching the given sector name."""
        headers = self._get_headers()
        if not headers:
            return False

        from urllib.parse import quote
        safe_sector = quote(str(sector_name).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/SectorAllocation?Sector=eq.{safe_sector}"

        try:
            response = requests.delete(endpoint, headers=headers)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked deletion from SectorAllocation.")
            else:
                st.error(f"Error deleting sector allocations: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error deleting sector allocations: {e}")
            return False

    def upsert_allocations(self, allocations_list, portfolio):
        """
        Since the SectorAllocation table doesn't have a unique constraint on Sector,
        a standard Upsert/Merge will fail or duplicate. 
        We resolve this by first deleting existing allocations for the passed sectors and portfolio, 
        then inserting the new ones.
        """
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/SectorAllocation"
        
        try:
            # 1. Delete existing records for these sectors inside this portfolio
            for alloc in allocations_list:
                sector_name = alloc.get("Sector", "")
                if sector_name:
                    # properly URL encode sector name for safely building the delete URL
                    from urllib.parse import quote
                    safe_sector = quote(str(sector_name).strip(), safe="")
                    safe_port = quote(str(portfolio).strip(), safe="")
                    
                    delete_url = f"{endpoint}?Sector=eq.{safe_sector}&Portfolio=eq.{safe_port}"
                    requests.delete(delete_url, headers=headers)
                    
            # 2. Insert the fresh records (excluding any Id column since those will be newly generated)
            clean_payload = []
            for alloc in allocations_list:
                clean_payload.append({
                    "Sector": alloc["Sector"],
                    "Allocation": alloc["Allocation"],
                    "Portfolio": portfolio
                })
                
            response = requests.post(endpoint, headers=headers, json=clean_payload)
            response.raise_for_status()
            
            return True
            
        except requests.exceptions.HTTPError as e:
            if response.status_code == 401 or response.status_code == 403:
                st.error("Error: Row-Level Security (RLS) policy in Supabase blocked this action.")
            else:
                st.error(f"Error saving allocations: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error saving allocations: {e}")
            return False


    # ==========================================
    # STOCK MANAGEMENT API METHODS
    # ==========================================

    def fetch_stocks(self):
        """Fetches all stocks from the StockManagement table."""
        headers = self._get_headers()
        if not headers:
            return []
            
        endpoint = f"{self.url}/rest/v1/StockManagement?select=*"
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            st.error(f"Error fetching stocks: {e}")
            return []

    def add_stock(self, symbol, name, is_equity, sector, is_listed=True, market_cap="NA", ltp=None, country=None):
        """Adds a new stock to the StockManagement table."""
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/StockManagement"
        data = {
            "Symbol": symbol,
            "Name": name,
            "Equity": is_equity,
            "Sector": sector,
            "Listed": is_listed,
            "MarketCap": market_cap,
            "LTP": ltp,
            "Country": country
        }
        
        try:
            response = requests.post(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code == 401 or response.status_code == 403:
                st.error("Error: Row-Level Security (RLS) policy in Supabase blocked this insert. Please enable insert access for 'anon' users in your Supabase 'StockManagement' table settings.")
            else:
                st.error(f"Error adding stock: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error adding stock: {e}")
            return False

    def delete_stock(self, symbol):
        """Deletes a stock from the StockManagement table and its associated records."""
        headers = self._get_headers()
        if not headers:
            return False
            
        from urllib.parse import quote
        safe_sym = quote(str(symbol).strip(), safe="")

        # 1. Delete associated Transactions to prevent foreign key errors
        tx_endpoint = f"{self.url}/rest/v1/Transactions?Symbol=eq.{safe_sym}"
        try:
            requests.delete(tx_endpoint, headers=headers)
        except Exception as e:
            st.warning(f"Note: Could not delete associated transactions for {symbol}: {e}")

        # 2. Delete associated Stock Allocation
        alloc_endpoint = f"{self.url}/rest/v1/StockAllocation?Symbol=eq.{safe_sym}"
        try:
            requests.delete(alloc_endpoint, headers=headers)
        except Exception as e:
            st.warning(f"Note: Could not delete associated stock allocations for {symbol}: {e}")
            
        endpoint = f"{self.url}/rest/v1/StockManagement?Symbol=eq.{safe_sym}"
        
        try:
            response = requests.delete(endpoint, headers=headers)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code == 401 or response.status_code == 403:
                st.error("Error: Row-Level Security (RLS) policy in Supabase blocked this deletion.")
            else:
                st.error(f"Error deleting stock: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error deleting stock: {e}")
            return False

    def update_stock(self, symbol, name, is_equity, sector, is_listed, market_cap, ltp=None, country=None):
        """Updates an existing stock record in StockManagement by Symbol (primary key)."""
        headers = self._get_headers()
        if not headers:
            return False

        from urllib.parse import quote
        safe_sym = quote(str(symbol).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/StockManagement?Symbol=eq.{safe_sym}"

        data = {
            "Name": name,
            "Equity": is_equity,
            "Sector": sector,
            "Listed": is_listed,
            "MarketCap": market_cap,
            "LTP": ltp,
            "Country": country
        }

        try:
            response = requests.patch(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code == 401 or response.status_code == 403:
                st.error("Error: RLS policy blocked this update on StockManagement.")
            else:
                st.error(f"Error updating stock: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error updating stock: {e}")
            return False

    def set_stock_active_status(self, symbol, is_active=False):
        """Updates the ACTIVE boolean status for a stock in StockManagement and resets allocations if inactive."""
        headers = self._get_headers()
        if not headers:
            return False

        from urllib.parse import quote
        safe_sym = quote(str(symbol).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/StockManagement?Symbol=eq.{safe_sym}"

        data = {"ACTIVE": is_active}

        try:
            response = requests.patch(endpoint, headers=headers, json=data)
            response.raise_for_status()

            if not is_active:
                # Reset StockAllocation records for this symbol to 0
                alloc_endpoint = f"{self.url}/rest/v1/StockAllocation?Symbol=eq.{safe_sym}"
                try:
                    requests.patch(alloc_endpoint, headers=headers, json={"Allocation": 0})
                except Exception as ae:
                    st.warning(f"Note: Could not reset allocations for {symbol}: {ae}")

            return True
        except Exception as e:
            st.error(f"Error updating active status for {symbol}: {e}")
            return False

    def update_stock_symbol(self, old_symbol, new_symbol, name, is_equity, sector, is_listed, market_cap, ltp=None, country=None):
        """
        Updates a stock symbol by creating a new record and migrating dependent records
        (Transactions, StockAllocations) to the new symbol, then deleting the old one.
        Returns (success_bool, message).
        """
        headers = self._get_headers()
        if not headers:
             return False, "Not Configured"
             
        # 1. First, try to insert the new Symbol into StockManagement
        insert_success = self.add_stock(new_symbol, name, is_equity, sector, is_listed, market_cap, ltp, country)
        if not insert_success:
             return False, f"Failed to create new symbol '{new_symbol}'. It may already exist."
             
        from urllib.parse import quote
        safe_old_sym = quote(str(old_symbol).strip(), safe="")
        safe_new_sym = str(new_symbol).strip()
        
        # 2. Update all referencing tables (Transactions)
        tx_endpoint = f"{self.url}/rest/v1/Transactions?Symbol=eq.{safe_old_sym}"
        try:
             requests.patch(tx_endpoint, headers=headers, json={"Symbol": safe_new_sym})
        except Exception as e:
             # Attempt rollback
             self.delete_stock(new_symbol)
             return False, f"Error migrating transactions: {e}"
             
        # 3. Update all referencing tables (StockAllocation)
        alloc_endpoint = f"{self.url}/rest/v1/StockAllocation?Symbol=eq.{safe_old_sym}"
        try:
             requests.patch(alloc_endpoint, headers=headers, json={"Symbol": safe_new_sym})
        except Exception as e:
             # Ideally we would rollback TX too, but REST API lacks multi-table transactions.
             return False, f"Error migrating allocations: {e}"
             
        # 4. Finally, delete the old symbol
        delete_success = self.delete_stock(old_symbol)
        if not delete_success:
             return True, f"Symbol migrated to {new_symbol}, but failed to delete old symbol {old_symbol}. Please delete it manually."
             
        return True, f"Successfully changed symbol from {old_symbol} to {new_symbol}."


    # ==========================================
    # ASSET ALLOCATION API METHODS
    # ==========================================

    def fetch_stock_allocations(self, portfolio=None):
        """Fetches all stock allocations from the StockAllocation table."""
        headers = self._get_headers()
        if not headers:
            return []
            
        endpoint = f"{self.url}/rest/v1/StockAllocation?select=*"
        if portfolio:
            endpoint += f"&Portfolio=eq.{portfolio}"
            
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            st.error(f"Error fetching stock allocations: {e}")
            return []

    def upsert_stock_allocations(self, updates_list, portfolio):
        """
        Updates the 'Allocation' column for multiple rows in the StockAllocation table.
        Replaces the old row-by-row patch logic for StockManagement.
        """
        from urllib.parse import quote

        headers = self._get_headers()

        if not headers:
            return False

        endpoint = f"{self.url}/rest/v1/StockAllocation"

        try:
            # 1. Delete existing records for these symbols inside this portfolio
            for item in updates_list:
                sym = item.get("Symbol")
                if sym:
                    safe_sym = quote(str(sym).strip(), safe="")
                    safe_port = quote(str(portfolio).strip(), safe="")
                    delete_url = f"{endpoint}?Symbol=eq.{safe_sym}&Portfolio=eq.{safe_port}"
                    requests.delete(delete_url, headers=headers)

            # 2. Insert new records
            clean_payload = []
            for item in updates_list:
                sym = item.get("Symbol")
                alloc = item.get("Allocation")
                if sym:
                    clean_payload.append({
                        "Symbol": sym,
                        "Allocation": float(alloc),
                        "Portfolio": portfolio
                    })
                    
            if clean_payload:
                response = requests.post(endpoint, headers=headers, json=clean_payload)
                response.raise_for_status()

            return True

        except requests.exceptions.HTTPError as e:
            # Need to carefully handle the response referencing due to multiple requests above
            st.error("Error: Action was blocked by RLS or encountered an HTTP issue saving to StockAllocation.")
            return False
        except Exception as e:
            st.error(f"Error saving stock allocations: {e}")
            return False


    # ==========================================
    # TRANSACTIONS API METHODS
    # ==========================================

    def fetch_all_transactions(self, portfolio=None):
        """Fetches all transactions (both open and closed)."""
        headers = self._get_headers()
        if not headers:
            return []
            
        endpoint = f"{self.url}/rest/v1/Transactions?select=*"
        if portfolio:
            from urllib.parse import quote
            safe_port = quote(str(portfolio).strip(), safe="")
            endpoint += f"&Portfolio=eq.{safe_port}"
            
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            st.error(f"Error fetching all transactions: {e}")
            return []

    def fetch_open_transactions(self, portfolio=None):
        """Fetches all open transactions where SellAvg is null."""
        headers = self._get_headers()
        if not headers:
            return []
            
        endpoint = f"{self.url}/rest/v1/Transactions?SellAvg=is.null&select=*"
        if portfolio:
            from urllib.parse import quote
            safe_port = quote(str(portfolio).strip(), safe="")
            endpoint += f"&Portfolio=eq.{safe_port}"
            
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            st.error(f"Error fetching open transactions: {e}")
            return []

    def fetch_transactions_by_symbol(self, symbol, portfolio=None):
        """Fetches all transactions for a specific symbol."""
        headers = self._get_headers()
        if not headers:
            return []
            
        from urllib.parse import quote
        safe_sym = quote(str(symbol).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/Transactions?Symbol=eq.{safe_sym}"
        
        if portfolio:
            safe_port = quote(str(portfolio).strip(), safe="")
            endpoint += f"&Portfolio=eq.{safe_port}"
            
        endpoint += "&order=BuyDate.asc"
        
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            st.error(f"Error fetching transactions for {symbol}: {e}")
            return []

    def fetch_currency_pairs(self):
        """Fetches all currency pairs from the CurrencyPair table."""
        headers = self._get_headers()
        if not headers:
            return []
            
        endpoint = f"{self.url}/rest/v1/CurrencyPair?select=*"
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            st.error(f"Error fetching currency pairs: {e}")
            return []

    def add_currency_pair(self, country, base_currency, pair_currency=None, symbol=None):
        """Adds a new currency pair to the CurrencyPair table."""
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/CurrencyPair"
        data = {
            "Country": country,
            "BaseCurrency": base_currency,
            "PairCurrency": pair_currency,
            "Symbol": symbol
        }
        
        try:
            response = requests.post(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked this insert in CurrencyPair.")
            else:
                st.error(f"Error adding currency pair: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error adding currency pair: {e}")
            return False

    def update_currency_pair(self, country, base_currency, pair_currency=None, symbol=None):
        """Updates an existing currency pair by its Country (Primary Key)."""
        headers = self._get_headers()
        if not headers:
            return False
            
        from urllib.parse import quote
        safe_country = quote(str(country).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/CurrencyPair?Country=eq.{safe_country}"
        
        data = {
            "BaseCurrency": base_currency,
            "PairCurrency": pair_currency,
            "Symbol": symbol
        }
        
        try:
            response = requests.patch(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked this update in CurrencyPair.")
            else:
                st.error(f"Error updating currency pair: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error updating currency pair: {e}")
            return False

    def delete_currency_pair(self, country):
        """Deletes a currency pair by its Country."""
        headers = self._get_headers()
        if not headers:
            return False
            
        from urllib.parse import quote
        safe_country = quote(str(country).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/CurrencyPair?Country=eq.{safe_country}"
        
        try:
            response = requests.delete(endpoint, headers=headers)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked this deletion in CurrencyPair.")
            else:
                st.error(f"Error deleting currency pair: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error deleting currency pair: {e}")
            return False

    def add_buy_transaction(self, symbol, quantity, price, date, portfolio=None, buy_avg_local=None, buy_avg_usd=None, platform=None):
        """Adds a new recorded BUY transaction to the Transactions table."""
        headers = self._get_headers()
        if not headers:
            return False

        clean_platform = str(platform).strip() if platform else ""
        if not clean_platform:
            st.error("Platform is required for a Buy transaction.")
            return False
            
        endpoint = f"{self.url}/rest/v1/Transactions"
        
        buy_value = (buy_avg_local * quantity) if buy_avg_local is not None else None
        buy_value_usd = (buy_avg_usd * quantity) if buy_avg_usd is not None else None
        
        data = {
            "Symbol": symbol,
            "Qty": quantity,
            "BuyAvg": price,
            "BuyDate": date,
            "BuyAvgToLocal": buy_avg_local,
            "BuyAvgUSD": buy_avg_usd,
            "BuyValue": buy_value,
            "BuyValueUSD": buy_value_usd,
            "Platform": clean_platform,
            # SellDate and SellAvg remain null automatically
        }
        
        if portfolio:
            data["Portfolio"] = portfolio
        
        try:
            response = requests.post(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code == 401 or response.status_code == 403:
                st.error("Error: RLS policy blocked this insert in Transactions.")
            else:
                st.error(f"Error adding buy transaction: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error adding buy transaction: {e}")
            return False

    def process_sell_transaction(self, symbol, sell_qty, sell_avg, sell_date, portfolio=None, sell_avg_local=None, sell_avg_usd=None, platform=None):
        """Processes a SELL by matching it against open BUYS (FIFO) on the selected platform.
        If another portfolio holds older open lots on the same platform, cross-portfolio FIFO
        is performed and open lots from the selling portfolio are swapped back to maintain
        each portfolio's net quantity balance."""
        headers = self._get_headers()
        if not headers:
            return False

        clean_platform = str(platform).strip() if platform else ""
        if not clean_platform:
            st.error("Platform is required for a Sell transaction.")
            return False
            
        from urllib.parse import quote
        safe_sym = quote(str(symbol).strip(), safe="")
        safe_platform = quote(clean_platform, safe="")
        
        target_portfolio = str(portfolio).strip() if portfolio else None

        # Fetch OPEN transactions for this symbol & platform (SellDate is null) ordered by BuyDate, id (FIFO)
        endpoint = (
            f"{self.url}/rest/v1/Transactions"
            f"?Symbol=eq.{safe_sym}&Platform=eq.{safe_platform}&SellDate=is.null"
            f"&order=BuyDate.asc,id.asc"
        )
        
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            open_rows = response.json()
            
            if not open_rows:
                st.error(f"No open Buy transactions found for {symbol} on platform '{clean_platform}' to sell against!")
                return False
                
            remaining_to_sell = float(sell_qty)
            
            # Count total available across platform and within target_portfolio before mutating
            total_available = sum(float(r.get("Qty", 0)) for r in open_rows)
            if remaining_to_sell > total_available + 1e-9:
                st.error(
                    f"Insufficient open quantity on '{clean_platform}'. "
                    f"You are trying to sell {remaining_to_sell:g}, but only {total_available:g} is open."
                )
                return False

            if target_portfolio:
                target_available = sum(
                    float(r.get("Qty", 0)) for r in open_rows
                    if str(r.get("Portfolio", "")).strip().lower() == target_portfolio.lower()
                )
                if remaining_to_sell > target_available + 1e-9:
                    st.error(
                        f"Insufficient open quantity in portfolio '{target_portfolio}' on '{clean_platform}'. "
                        f"You are trying to sell {remaining_to_sell:g}, but '{target_portfolio}' only holds {target_available:g}."
                    )
                    return False
                
            base_endpoint = f"{self.url}/rest/v1/Transactions"
            
            # Track stock taken from other portfolios to perform portfolio swapping
            pending_transfers = {} # source_portfolio -> quantity owed back
            remaining_open_rows = [] # list of remaining open row dicts after sell pass
            
            # 3. Iterate and apply FIFO for the SELL portion
            for row in open_rows:
                row_id = row.get("id")
                row_qty = float(row.get("Qty", 0))
                source_port = row.get("Portfolio")
                
                if remaining_to_sell <= 1e-9:
                    # Untouched open row
                    remaining_open_rows.append(dict(row))
                    continue
                    
                if remaining_to_sell >= row_qty - 1e-9:
                    # Fully consume this row
                    patch_url = f"{base_endpoint}?id=eq.{row_id}"
                    
                    sell_value = (sell_avg_local * row_qty) if sell_avg_local is not None else None
                    sell_value_usd = (sell_avg_usd * row_qty) if sell_avg_usd is not None else None
                    
                    patch_data = {
                        "SellDate": sell_date,
                        "SellAvg": sell_avg,
                        "SellAvgLocal": sell_avg_local,
                        "SellAvgUSD": sell_avg_usd,
                        "SellValue": sell_value,
                        "SellValueUSD": sell_value_usd
                    }
                    if target_portfolio:
                        patch_data["Portfolio"] = target_portfolio
                        
                    p_res = requests.patch(patch_url, headers=headers, json=patch_data)
                    p_res.raise_for_status()
                    
                    if source_port and target_portfolio and str(source_port).strip().lower() != str(target_portfolio).strip().lower():
                        pending_transfers[source_port] = pending_transfers.get(source_port, 0.0) + row_qty
                        
                    remaining_to_sell -= row_qty
                else:
                    # Partial consume (Split the row)
                    consumed_qty = remaining_to_sell
                    new_open_qty = row_qty - consumed_qty
                    
                    # A. Patch original row to reduce Qty (keeping it OPEN under source_port)
                    patch_url = f"{base_endpoint}?id=eq.{row_id}"
                    buy_avg_local = row.get("BuyAvgToLocal")
                    buy_avg_usd = row.get("BuyAvgUSD")
                    
                    new_buy_val = (buy_avg_local * new_open_qty) if buy_avg_local is not None else None
                    new_buy_val_usd = (buy_avg_usd * new_open_qty) if buy_avg_usd is not None else None
                    
                    patch_data_a = {
                        "Qty": new_open_qty,
                        "BuyValue": new_buy_val,
                        "BuyValueUSD": new_buy_val_usd
                    }
                    p_res = requests.patch(patch_url, headers=headers, json=patch_data_a)
                    p_res.raise_for_status()
                    
                    # Add remaining open slice to local open rows list
                    open_slice = dict(row)
                    open_slice["Qty"] = new_open_qty
                    open_slice["BuyValue"] = new_buy_val
                    open_slice["BuyValueUSD"] = new_buy_val_usd
                    remaining_open_rows.append(open_slice)
                    
                    # B. Post a new row for the SOLD portion (under target_portfolio)
                    buy_val_sold = (buy_avg_local * consumed_qty) if buy_avg_local is not None else None
                    buy_val_usd_sold = (buy_avg_usd * consumed_qty) if buy_avg_usd is not None else None
                    
                    sell_val_sold = (sell_avg_local * consumed_qty) if sell_avg_local is not None else None
                    sell_val_usd_sold = (sell_avg_usd * consumed_qty) if sell_avg_usd is not None else None
                    
                    post_data = {
                        "Symbol": symbol,
                        "BuyDate": row.get("BuyDate"),
                        "BuyAvg": row.get("BuyAvg"),
                        "BuyAvgToLocal": row.get("BuyAvgToLocal"),
                        "BuyAvgUSD": row.get("BuyAvgUSD"),
                        "BuyValue": buy_val_sold,
                        "BuyValueUSD": buy_val_usd_sold,
                        "SellDate": sell_date,
                        "SellAvg": sell_avg,
                        "SellAvgLocal": sell_avg_local,
                        "SellAvgUSD": sell_avg_usd,
                        "SellValue": sell_val_sold,
                        "SellValueUSD": sell_val_usd_sold,
                        "Qty": consumed_qty,
                        "Platform": row.get("Platform") or clean_platform,
                    }
                    if target_portfolio:
                        post_data["Portfolio"] = target_portfolio
                        
                    n_res = requests.post(base_endpoint, headers=headers, json=post_data)
                    n_res.raise_for_status()
                    
                    if source_port and target_portfolio and str(source_port).strip().lower() != str(target_portfolio).strip().lower():
                        pending_transfers[source_port] = pending_transfers.get(source_port, 0.0) + consumed_qty
                        
                    remaining_to_sell = 0
            
            # 4. Perform Portfolio Swap on remaining OPEN rows for pending_transfers
            if pending_transfers and target_portfolio:
                for cred_port, owed_qty in list(pending_transfers.items()):
                    if owed_qty <= 0:
                        continue
                        
                    next_open_rows = []
                    for orow in remaining_open_rows:
                        if owed_qty <= 1e-9:
                            next_open_rows.append(orow)
                            continue
                            
                        orow_port = str(orow.get("Portfolio", "")).strip()
                        if orow_port.lower() == target_portfolio.lower():
                            orow_id = orow.get("id")
                            orow_qty = float(orow.get("Qty", 0))
                            transfer_qty = min(owed_qty, orow_qty)
                            
                            buy_avg_local = orow.get("BuyAvgToLocal")
                            buy_avg_usd = orow.get("BuyAvgUSD")
                            
                            if transfer_qty >= orow_qty - 1e-9:
                                # Entire row transferred to cred_port
                                patch_url = f"{base_endpoint}?id=eq.{orow_id}"
                                patch_data = {"Portfolio": cred_port}
                                p_res = requests.patch(patch_url, headers=headers, json=patch_data)
                                p_res.raise_for_status()
                                
                                orow_copy = dict(orow)
                                orow_copy["Portfolio"] = cred_port
                                next_open_rows.append(orow_copy)
                                owed_qty -= transfer_qty
                            else:
                                # Partial transfer: split open row
                                rem_open_qty = orow_qty - transfer_qty
                                
                                # A. Patch original row with reduced Qty (remains in target_portfolio)
                                patch_url = f"{base_endpoint}?id=eq.{orow_id}"
                                rem_buy_val = (buy_avg_local * rem_open_qty) if buy_avg_local is not None else None
                                rem_buy_val_usd = (buy_avg_usd * rem_open_qty) if buy_avg_usd is not None else None
                                
                                patch_data_a = {
                                    "Qty": rem_open_qty,
                                    "BuyValue": rem_buy_val,
                                    "BuyValueUSD": rem_buy_val_usd
                                }
                                p_res = requests.patch(patch_url, headers=headers, json=patch_data_a)
                                p_res.raise_for_status()
                                
                                rem_orow = dict(orow)
                                rem_orow["Qty"] = rem_open_qty
                                rem_orow["BuyValue"] = rem_buy_val
                                rem_orow["BuyValueUSD"] = rem_buy_val_usd
                                next_open_rows.append(rem_orow)
                                
                                # B. Post new open row for transferred portion under cred_port
                                t_buy_val = (buy_avg_local * transfer_qty) if buy_avg_local is not None else None
                                t_buy_val_usd = (buy_avg_usd * transfer_qty) if buy_avg_usd is not None else None
                                
                                post_data = {
                                    "Symbol": symbol,
                                    "BuyDate": orow.get("BuyDate"),
                                    "BuyAvg": orow.get("BuyAvg"),
                                    "BuyAvgToLocal": buy_avg_local,
                                    "BuyAvgUSD": buy_avg_usd,
                                    "BuyValue": t_buy_val,
                                    "BuyValueUSD": t_buy_val_usd,
                                    "Qty": transfer_qty,
                                    "Portfolio": cred_port,
                                    "Platform": orow.get("Platform") or clean_platform,
                                }
                                n_res = requests.post(base_endpoint, headers=headers, json=post_data)
                                n_res.raise_for_status()
                                
                                t_orow = dict(orow)
                                t_orow["Qty"] = transfer_qty
                                t_orow["Portfolio"] = cred_port
                                next_open_rows.append(t_orow)
                                
                                owed_qty -= transfer_qty
                        else:
                            next_open_rows.append(orow)
                            
                    remaining_open_rows = next_open_rows
                    pending_transfers[cred_port] = owed_qty
                    
            return True
            
        except requests.exceptions.HTTPError as e:
            if hasattr(e, 'response') and e.response is not None:
                st.error(f"Error processing sell transaction: HTTP {e.response.status_code} - {e.response.text}")
            else:
                 st.error(f"Error processing sell transaction: {e}")
            return False
        except Exception as e:
            st.error(f"Error processing sell transaction: {e}")
            return False

    def delete_transaction(self, tx_id):
        """Deletes a transaction entirely."""
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/Transactions?id=eq.{tx_id}"
        try:
            response = requests.delete(endpoint, headers=headers)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked the deletion.")
            else:
                st.error(f"Error deleting transaction: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error deleting transaction: {e}")
            return False

    def delete_transactions(self, tx_ids):
        """Deletes multiple transactions by their IDs."""
        if not tx_ids:
            return True
        headers = self._get_headers()
        if not headers:
            return False

        id_str = ",".join(str(tid) for tid in tx_ids)
        endpoint = f"{self.url}/rest/v1/Transactions?id=in.({id_str})"
        try:
            response = requests.delete(endpoint, headers=headers)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked the deletion.")
            else:
                st.error(f"Error deleting transactions: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error deleting transactions: {e}")
            return False

    def revert_sell_transaction(self, tx_id):
        """Removes the SellDate and SellAvg from a transaction, making it open again."""
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/Transactions?id=eq.{tx_id}"
        data = {
            "SellDate": None,
            "SellAvg": None
        }
        try:
            response = requests.patch(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked the update.")
            else:
                st.error(f"Error reverting sell transaction: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error reverting sell transaction: {e}")
            return False

    def update_transaction(self, tx_id, qty, buy_avg, buy_date, sell_date=None, sell_avg=None):
        """Updates an existing transaction."""
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/Transactions?id=eq.{tx_id}"
        data = {
            "Qty": qty,
            "BuyAvg": buy_avg,
            "BuyDate": buy_date,
            "SellDate": sell_date,
            "SellAvg": sell_avg
        }
        try:
            response = requests.patch(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked the update.")
            else:
                st.error(f"Error updating transaction: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error updating transaction: {e}")
            return False

    def update_transactions_portfolio(self, tx_ids, new_portfolio):
        """Updates the Portfolio column for multiple transactions by their IDs."""
        if not tx_ids:
            return True
        headers = self._get_headers()
        if not headers:
            return False

        id_str = ",".join(str(tid) for tid in tx_ids)
        endpoint = f"{self.url}/rest/v1/Transactions?id=in.({id_str})"
        data = {"Portfolio": new_portfolio}
        try:
            response = requests.patch(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked updating transaction portfolio.")
            else:
                st.error(f"Error updating transactions portfolio: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error updating transactions portfolio: {e}")
            return False

    def update_transactions_platform(self, tx_ids, new_platform):
        """Updates the Platform column for multiple transactions by their IDs."""
        if not tx_ids:
            return True
        headers = self._get_headers()
        if not headers:
            return False

        clean_platform = str(new_platform).strip() if new_platform else ""
        if not clean_platform:
            st.error("Platform is required.")
            return False

        data = {"Platform": clean_platform}
        batch_size = 100
        try:
            for idx in range(0, len(tx_ids), batch_size):
                batch_ids = tx_ids[idx:idx + batch_size]
                id_str = ",".join(str(tid) for tid in batch_ids)
                endpoint = f"{self.url}/rest/v1/Transactions?id=in.({id_str})"
                response = requests.patch(endpoint, headers=headers, json=data)
                response.raise_for_status()
            return True
        except requests.exceptions.HTTPError:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked updating transaction platform.")
            else:
                st.error(f"Error updating transactions platform: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error updating transactions platform: {e}")
            return False


    # ==========================================
    # INVESTMENT PLAN API METHODS
    # ==========================================

    def fetch_investment_plan(self):
        """Fetches all investment plans. Returns a list of records."""
        headers = self._get_headers()
        if not headers:
            return []
            
        endpoint = f"{self.url}/rest/v1/Investment%20Plan?select=*&order=Portfolio.asc"
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            res = response.json()
            if isinstance(res, list):
                res = sorted(res, key=lambda x: str(x.get("Portfolio", "")).lower())
            return res
        except Exception as e:
            st.error(f"Error fetching investment plans: {e}")
            return []

    def upsert_investment_plan(self, portfolio, current_invested, monthly_sip, num_months, description, platform=None, target=None, related_portfolio=None, target_percentage=None):
        """Upserts an investment plan. Primary key is Portfolio."""
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/Investment%20Plan"
        headers["Prefer"] = "return=minimal, resolution=merge-duplicates"
        
        data = {
            "Portfolio": portfolio,
            "Current Invested Amount": current_invested,
            "Monthly SIP": monthly_sip,
            "Number of Months": num_months,
            "Description": description,
            "Platform": platform,
            "Target": target,
            "RelatedPortfolio": related_portfolio,
            "TargetPercentage": target_percentage
        }
        
        try:
            response = requests.post(endpoint, headers=headers, json=data)
            response.raise_for_status()

            # If target is specified, cascade update any portfolios depending on this portfolio
            if target is not None:
                self.update_dependent_portfolio_targets(portfolio, target)

            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code == 401 or response.status_code == 403:
                st.error("Error: RLS policy blocked this action on Investment Plan.")
            else:
                st.error(f"Error saving investment plan: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error saving investment plan: {e}")
            return False

    def update_dependent_portfolio_targets(self, parent_portfolio, parent_target):
        """Updates Target of all portfolios that have RelatedPortfolio == parent_portfolio."""
        headers = self._get_headers()
        if not headers or parent_target is None:
            return
        from urllib.parse import quote
        safe_parent = quote(str(parent_portfolio).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/Investment%20Plan?RelatedPortfolio=eq.{safe_parent}&select=Portfolio,TargetPercentage"
        try:
            resp = requests.get(endpoint, headers=headers)
            resp.raise_for_status()
            dependents = resp.json()
            if isinstance(dependents, list) and dependents:
                for dep in dependents:
                    dep_name = dep.get("Portfolio")
                    pct = dep.get("TargetPercentage")
                    if dep_name and pct is not None:
                        calc_target = round(float(parent_target) * (float(pct) / 100.0), 2)
                        safe_dep = quote(str(dep_name).strip(), safe="")
                        patch_endpoint = f"{self.url}/rest/v1/Investment%20Plan?Portfolio=eq.{safe_dep}"
                        requests.patch(patch_endpoint, headers=headers, json={"Target": calc_target})
        except Exception:
            pass

    def update_portfolio_name(self, old_name, new_name, current_invested, monthly_sip, num_months, description, platform=None, target=None, related_portfolio=None, target_percentage=None):
        """
        Renames a portfolio by:
        1. Creating a new investment plan record
        2. Updating SectorAllocation, StockAllocation, Transactions, and dependent Investment Plans
        3. Deleting the old investment plan record
        Returns (success_bool, message).
        """
        headers = self._get_headers()
        if not headers:
            return False, "Not configured"

        # 1. Create a new investment plan record
        insert_success = self.upsert_investment_plan(
            portfolio=new_name,
            current_invested=current_invested,
            monthly_sip=monthly_sip,
            num_months=num_months,
            description=description,
            platform=platform,
            target=target,
            related_portfolio=related_portfolio,
            target_percentage=target_percentage
        )
        if not insert_success:
            return False, f"Failed to create new investment plan '{new_name}'"

        from urllib.parse import quote
        safe_old = quote(str(old_name).strip(), safe="")

        # 2. Update SectorAllocation
        sector_endpoint = f"{self.url}/rest/v1/SectorAllocation?Portfolio=eq.{safe_old}"
        try:
            requests.patch(sector_endpoint, headers=headers, json={"Portfolio": new_name})
        except Exception as e:
            st.error(f"Error migrating SectorAllocation: {e}")

        # 3. Update StockAllocation
        stock_endpoint = f"{self.url}/rest/v1/StockAllocation?Portfolio=eq.{safe_old}"
        try:
            requests.patch(stock_endpoint, headers=headers, json={"Portfolio": new_name})
        except Exception as e:
            st.error(f"Error migrating StockAllocation: {e}")

        # 4. Update Transactions
        tx_endpoint = f"{self.url}/rest/v1/Transactions?Portfolio=eq.{safe_old}"
        try:
            requests.patch(tx_endpoint, headers=headers, json={"Portfolio": new_name})
        except Exception as e:
            st.error(f"Error migrating Transactions: {e}")

        # 5. Update RelatedPortfolio for portfolios that depend on the old portfolio name
        rel_endpoint = f"{self.url}/rest/v1/Investment%20Plan?RelatedPortfolio=eq.{safe_old}"
        try:
            requests.patch(rel_endpoint, headers=headers, json={"RelatedPortfolio": new_name})
        except Exception as e:
            st.error(f"Error migrating RelatedPortfolio: {e}")

        # 6. Delete the old investment plan
        delete_success = self.delete_investment_plan(old_name, force=True)
        if not delete_success:
            return True, f"Portfolio renamed to {new_name}, but failed to delete old record '{old_name}'."

        return True, f"Successfully renamed portfolio from '{old_name}' to '{new_name}'."

    def delete_investment_plan(self, portfolio, force=True):
        """Deletes an investment plan and its associated transactions and allocations."""
        headers = self._get_headers()
        if not headers:
            return False
            
        from urllib.parse import quote
        safe_port = quote(str(portfolio).strip(), safe="")
        
        # Check current invested amount only if force=False
        plan_endpoint = f"{self.url}/rest/v1/Investment%20Plan?Portfolio=eq.{safe_port}"
        if not force:
            try:
                get_res = requests.get(plan_endpoint, headers=headers)
                get_res.raise_for_status()
                plans = get_res.json()
                if plans:
                    current_inv = float(plans[0].get("Current Invested Amount", 0) or 0)
                    if current_inv > 0:
                        st.error(f"Cannot delete portfolio '{portfolio}' because Current Invested Amount is {current_inv} (> 0).")
                        return False
            except Exception as e:
                st.warning(f"Could not verify invested amount before deletion: {e}")

        # Clear RelatedPortfolio where any other portfolio depended on this portfolio
        rel_endpoint = f"{self.url}/rest/v1/Investment%20Plan?RelatedPortfolio=eq.{safe_port}"
        try:
            requests.patch(rel_endpoint, headers=headers, json={"RelatedPortfolio": None, "TargetPercentage": None})
        except Exception:
            pass

        # 1. Delete associated Transactions
        tx_endpoint = f"{self.url}/rest/v1/Transactions?Portfolio=eq.{safe_port}"
        try:
            t_res = requests.delete(tx_endpoint, headers=headers)
            t_res.raise_for_status()
        except Exception as e:
            st.error(f"Error deleting transactions for {portfolio}: {e}")
            return False

        # 2. Delete associated SectorAllocation
        sector_endpoint = f"{self.url}/rest/v1/SectorAllocation?Portfolio=eq.{safe_port}"
        try:
            s_res = requests.delete(sector_endpoint, headers=headers)
            s_res.raise_for_status()
        except Exception as e:
            st.error(f"Error deleting sector allocations for {portfolio}: {e}")

        # 3. Delete associated StockAllocation
        stock_endpoint = f"{self.url}/rest/v1/StockAllocation?Portfolio=eq.{safe_port}"
        try:
            st_res = requests.delete(stock_endpoint, headers=headers)
            st_res.raise_for_status()
        except Exception as e:
            st.error(f"Error deleting stock allocations for {portfolio}: {e}")

        # 4. Delete Investment Plan record
        try:
            response = requests.delete(plan_endpoint, headers=headers)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            if response.status_code in (401, 403):
                st.error("Error: RLS policy blocked this deletion.")
            else:
                st.error(f"Error deleting investment plan: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error deleting investment plan: {e}")
            return False

    # ==========================================
    # FY DETAILS API METHODS
    # ==========================================

    def fetch_fy_details(self):
        """Fetches all performance metrics from the FY_Details table."""
        headers = self._get_headers()
        if not headers:
            return []
            
        # Request table "FY_Details"
        endpoint = f"{self.url}/rest/v1/FY_Details?select=*"
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            # Sort by FY ascending
            data = response.json()
            return sorted(data, key=lambda x: str(x.get('FY', '')))
        except Exception as e:
            st.error(f"Error fetching FY Details: {e}")
            return []

    def add_fy_detail(self, fy, cash_start=None, stock_start=None, mf_start=None, target=None, cash_end=None, stock_end=None, mf_end=None):
        """Adds a new record to the FY_Details table."""
        headers = self._get_headers()
        if not headers:
            return False
            
        endpoint = f"{self.url}/rest/v1/FY_Details"
        data = {
            "FY": fy,
            "CashStart": cash_start,
            "StockStart": stock_start,
            "MFStart": mf_start,
            "Target": target,
            "CashEnd": cash_end,
            "StockEnd": stock_end,
            "MFEnd": mf_end
        }
        
        try:
            response = requests.post(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            st.error(f"Error adding FY Detail: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error adding FY Detail: {e}")
            return False

    def update_fy_detail(self, fy, cash_start=None, stock_start=None, mf_start=None, target=None, cash_end=None, stock_end=None, mf_end=None):
        """Updates an existing record in the FY_Details table."""
        headers = self._get_headers()
        if not headers:
            return False
            
        from urllib.parse import quote
        safe_fy = quote(str(fy).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/FY_Details?FY=eq.{safe_fy}"
        
        data = {
            "CashStart": cash_start,
            "StockStart": stock_start,
            "MFStart": mf_start,
            "Target": target,
            "CashEnd": cash_end,
            "StockEnd": stock_end,
            "MFEnd": mf_end
        }
        
        try:
            response = requests.patch(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            st.error(f"Error updating FY Detail: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error updating FY Detail: {e}")
            return False

    def delete_fy_detail(self, fy):
        """Deletes a record from the FY_Details table."""
        headers = self._get_headers()
        if not headers:
            return False
            
        from urllib.parse import quote
        safe_fy = quote(str(fy).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/FY_Details?FY=eq.{safe_fy}"
        
        try:
            response = requests.delete(endpoint, headers=headers)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError as e:
            st.error(f"Error deleting FY Detail: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error deleting FY Detail: {e}")
            return False

    # ==========================================
    # PLATFORMS API METHODS
    # ==========================================

    def fetch_platforms(self):
        """Fetches all platforms from the Platform table."""
        headers = self._get_headers()
        if not headers:
            return []

        endpoint = f"{self.url}/rest/v1/Platform?select=*"
        try:
            response = requests.get(endpoint, headers=headers)
            response.raise_for_status()
            data = response.json()
            if isinstance(data, list):
                return sorted(data, key=lambda x: str(x.get("Name", "")).lower())
            return []
        except Exception as e:
            st.error(f"Error fetching platforms: {e}")
            return []

    def add_platform(self, platform_name):
        """Adds a new platform to the Platform table."""
        headers = self._get_headers()
        if not headers:
            return False

        endpoint = f"{self.url}/rest/v1/Platform"
        data = {"Name": platform_name}

        try:
            response = requests.post(endpoint, headers=headers, json=data)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError:
            if response.status_code in (401, 403):
                st.error("Error: Row-Level Security (RLS) policy in Supabase blocked this insert on 'Platform'.")
            else:
                st.error(f"Error adding platform: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error adding platform: {e}")
            return False

    def delete_platform(self, platform_name):
        """Deletes a platform from the Platform table by matching the 'Name' column."""
        headers = self._get_headers()
        if not headers:
            return False

        from urllib.parse import quote
        safe_name = quote(str(platform_name).strip(), safe="")
        endpoint = f"{self.url}/rest/v1/Platform?Name=eq.{safe_name}"

        try:
            response = requests.delete(endpoint, headers=headers)
            response.raise_for_status()
            return True
        except requests.exceptions.HTTPError:
            if response.status_code in (401, 403):
                st.error("Error: Row-Level Security (RLS) policy in Supabase blocked this deletion on 'Platform'.")
            else:
                st.error(f"Error deleting platform: HTTP {response.status_code} - {response.text}")
            return False
        except Exception as e:
            st.error(f"Error deleting platform: {e}")
            return False


# Create a singleton instance that can be imported across the app
db = SupabaseClient()
