import os
import json
import streamlit as st
import polars as pl
import plotly.graph_objects as go
import plotly.express as px
from datetime import datetime, date, timedelta
from backtester.api import run_backtest_service

# Page Configuration
st.set_page_config(
    page_title="Vectorized Options Backtester",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom Premium Styling (Dark Theme Enhancements)
st.markdown("""
<style>
    /* Main Background & Fonts */
    .stApp {
        background-color: #0b0f19;
        color: #f3f4f6;
    }
    
    /* Sidebar styling */
    section[data-testid="stSidebar"] {
        background-color: #111827 !important;
        border-right: 1px solid #1f2937;
    }
    
    /* Titles and Headers */
    h1, h2, h3 {
        color: #38bdf8 !important;
        font-family: 'Inter', sans-serif;
        font-weight: 700;
    }
    
    /* Metrics Panel styling */
    div[data-testid="stMetricValue"] {
        color: #0ea5e9;
        font-size: 28px;
        font-weight: 700;
    }
    
    div[data-testid="stMetricLabel"] {
        color: #9ca3af;
        font-size: 14px;
        font-weight: 500;
        text-transform: uppercase;
    }
    
    /* Card borders */
    div.css-1r6g72y, div.stMarkdown, div.stDataFrame {
        border-radius: 8px;
    }
    
    /* Custom tab styles */
    button[data-baseweb="tab"] {
        font-size: 16px;
        font-weight: 600;
        color: #9ca3af;
    }
    button[data-baseweb="tab"]:hover {
        color: #38bdf8;
    }
    button[aria-selected="true"] {
        color: #38bdf8 !important;
        border-bottom-color: #38bdf8 !important;
    }
    
    /* Glassmorphism card utility */
    .glass-card {
        background: rgba(17, 24, 39, 0.7);
        border-radius: 12px;
        padding: 20px;
        border: 1px solid rgba(255, 255, 255, 0.05);
        backdrop-filter: blur(10px);
        margin-bottom: 20px;
    }
</style>
""", unsafe_allow_html=True)

# App Title & Header
st.title("⚡ Vectorized Options Backtester")
st.caption("High-Performance EOD Options Strategy Simulation & Risk Analytics Engine")

with st.expander("💡 Custom Rules Cheat Sheet & Anleitung", expanded=False):
    st.markdown("""
    ### ⚡ Übersicht: Eigene Regeln für Entries, Exits & Rolls
    Sie können benutzerdefinierte logische Ausdrücke schreiben, um den Einstieg, Ausstieg oder das Rollen Ihrer Optionen-Trades detailliert zu steuern. Die Ausdrücke basieren auf Python/Polars-Syntax und unterstützen dynamisch berechnete technische Indikatoren sowie Trade-Metriken.
    
    ---
    
    #### 📊 1. Technische Indikatoren & Indizes (Überall verfügbar)
    Diese Werte und Indikatoren werden täglich berechnet und können in **allen** Regeln (Einstieg, Ausstieg, Rollen) verwendet werden:
    
    | Variable / Funktion | Beschreibung | Beispiel |
    | :--- | :--- | :--- |
    | `price` / `close` / `underlying_last` | Der aktuelle Schlusskurs des Basiswerts (Underlying). | `close > sma(200)` |
    | `vix` | Der aktuelle Wert des CBOE Volatilitätsindexes (VIX). | `vix > 25` |
    | `vix_rank` / `iv_rank` | Volatilitäts-Rang (0.0 bis 1.0) über die letzten 252 Handelstage. | `vix_rank < 0.4` |
    | `sma(N)` | Einfacher gleitender Durchschnitt des Basiswertkurses über `N` Tage. | `close > sma(50)` |
    | `ema(N)` | Exponentieller gleitender Durchschnitt des Basiswertkurses über `N` Tage. | `close < ema(21)` |
    | `atr(N)` | Average True Range (durchschnittliche Handelsspanne) über `N` Tage. | `atr(14) > 15.0` |
    | `sma_vix(N)` | Einfacher gleitender Durchschnitt des VIX über `N` Tage. | `vix > sma_vix(20)` |
    | `ema_vix(N)` | Exponentieller gleitender Durchschnitt des VIX über `N` Tage. | `vix < ema_vix(20)` |
    
    *Hinweis: Für die Indikatoren `sma`, `ema`, `atr`, `sma_vix` und `ema_vix` können Sie eine beliebige ganzzahlige Periode in den Klammern übergeben (z.B. `sma(200)`, `ema(9)`).*
    
    ---
    
    #### 🛡️ 2. Trade-Metriken (Nur für EXIT- und ROLL-Regeln)
    Diese Variablen beziehen sich auf einen bereits aktiven Trade und sind daher **nicht** in Einstiegsregeln (Entry Rules) verfügbar:
    
    | Variable | Beschreibung | Beispiel |
    | :--- | :--- | :--- |
    | `pnl` | Aktueller unrealisierter Gewinn/Verlust des Trades (positiv = Profit, negativ = Verlust). | `pnl > 0.5 * initial_premium` |
    | `initial_premium` | Die eingenommene bzw. gezahlte Nettoprämie beim Einstieg (positiv bei Credit Spreads, negativ bei Debits). | `pnl < -2.0 * initial_premium` |
    | `loss_ratio` | Das Verhältnis des Verlusts zur eingenommenen Prämie (`-pnl / initial_premium`). | `loss_ratio > 1.5` *(entspricht 150% Verlust)* |
    | `loss_pct` | Der Verlust als Prozentwert der Prämie (`loss_ratio * 100.0`). | `loss_pct >= 200.0` *(entspricht 200% Verlust)* |
    | `dte` | Verbleibende Tage bis zum Verfall der Option (Days to Expiration). | `dte <= 2` |
    | `delta` / `short_delta` | Der absolute Delta-Wert des ersten Short-Legs im Trade. | `delta > 0.45` |
    
    ---
    
    #### ⚙️ 3. Syntax, Operatoren & Mathematische Hilfsfunktionen
    - **Vergleichsoperatoren**: `<`, `>`, `<=`, `>=`, `==`, `!=`
    - **Verkettete Vergleiche**: z.B. `10 < dte < 25` (wird automatisch verarbeitet)
    - **Logische Verknüpfungen**: `and` (und), `or` (oder), `not` (nicht/Negierung). *Verwenden Sie Klammern für komplexe Logik.*
    - **Mathematische Funktionen**: `abs(x)` (Absolutwert), `min(x, y)` (Minimum), `max(x, y)` (Maximum)
    - **Dezimalzahlen**: Verwenden Sie immer einen Punkt als Trennzeichen (z.B. `1.5`). Kommas in Zahlen (z.B. `1,5`) werden automatisch korrigiert.
    
    ---
    
    #### 💡 4. Praxisbeispiele zum Kopieren
    
    **Einstiegsregeln (Entry Rules):**
    * *Einstieg nur im Aufwärtstrend bei moderater VIX-Volatilität:*
      ```text
      close > sma(200) and vix_rank < 0.50
      ```
    * *Einstieg, wenn der Kurs nahe dem 21er EMA liegt (Abstand kleiner als 1.5 ATR):*
      ```text
      abs(price - ema(21)) / atr(14) < 1.5
      ```
    
    **Ausstiegsregeln (Exit Rules) & Roll-Regeln:**
    * *Schließe den Trade bei 50% Gewinn oder 200% Verlust:*
      ```text
      pnl > 0.50 * initial_premium or loss_pct >= 200
      ```
    * *Schließe den Trade, wenn weniger als 2 Tage verbleiben ODER die Short-Option im Geld (Delta > 0.50) liegt:*
      ```text
      dte <= 2 or delta >= 0.50
      ```
    * *Ausstieg bei Trendumkehr (Kurs unter 50er SMA) und VIX über 30:*
      ```text
      close < sma(50) and vix > 30
      ```
    """)


# Default Strategy Presets
PRESETS = {
    "Bull Put Spread (Default)": {
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.30, "target_dte": 45, "contracts": 10},
            {"action": "BUY", "option_type": "P", "target_delta": 0.15, "target_dte": 45, "contracts": 10}
        ],
        "exit_rules": {"profit_target_pct": 0.50, "stop_loss_pct": 2.00, "dte_limit": 2}
    },
    "Bear Call Spread": {
        "legs": [
            {"action": "SELL", "option_type": "C", "target_delta": 0.30, "target_dte": 45, "contracts": 10},
            {"action": "BUY", "option_type": "C", "target_delta": 0.15, "target_dte": 45, "contracts": 10}
        ],
        "exit_rules": {"profit_target_pct": 0.50, "stop_loss_pct": 2.00, "dte_limit": 2}
    },
    "Iron Condor": {
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.15, "target_dte": 45, "contracts": 10},
            {"action": "BUY", "option_type": "P", "target_delta": 0.05, "target_dte": 45, "contracts": 10},
            {"action": "SELL", "option_type": "C", "target_delta": 0.15, "target_dte": 45, "contracts": 10},
            {"action": "BUY", "option_type": "C", "target_delta": 0.05, "target_dte": 45, "contracts": 10}
        ],
        "exit_rules": {"profit_target_pct": 0.50, "stop_loss_pct": 2.00, "dte_limit": 2}
    },
    "Naked Short Put": {
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.30, "target_dte": 30, "contracts": 5}
        ],
        "exit_rules": {"profit_target_pct": 0.50, "stop_loss_pct": 3.00, "dte_limit": 1}
    }
}

# --- Saved Strategies Helper Functions ---
SAVED_STRATEGIES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saved_strategies.json")

def load_saved_strategies():
    if os.path.exists(SAVED_STRATEGIES_FILE):
        try:
            with open(SAVED_STRATEGIES_FILE, "r") as f:
                return json.load(f)
        except Exception as e:
            st.error(f"Error loading saved strategies: {e}")
    return {}

def save_strategies(strategies):
    try:
        with open(SAVED_STRATEGIES_FILE, "w") as f:
            json.dump(strategies, f, indent=4)
    except Exception as e:
        st.error(f"Error saving strategies: {e}")

def save_current_strategy(name, current_legs_num):
    custom_strategies = load_saved_strategies()
    
    legs_list = []
    for idx in range(current_legs_num):
        leg_data = {
            "action": st.session_state.get(f"leg_action_{idx}", "SELL"),
            "option_type": st.session_state.get(f"leg_type_{idx}", "P"),
            "target_dte": int(st.session_state.get(f"leg_dte_{idx}", 45)),
            "contracts": int(st.session_state.get(f"leg_contracts_{idx}", 10)),
        }
        mode = st.session_state.get(f"leg_mode_{idx}", "Delta")
        if mode == "Delta":
            leg_data["target_delta"] = float(st.session_state.get(f"leg_delta_{idx}", 0.30))
            leg_data["strike_offset"] = None
        else:
            leg_data["target_delta"] = None
            leg_data["strike_offset"] = float(st.session_state.get(f"leg_offset_{idx}", -10.0))
        legs_list.append(leg_data)
        
    roll_rules_list = []
    use_rolling = st.session_state.get("use_rolling", False)
    if use_rolling:
        roll_trigger = st.session_state.get("roll_trigger", "DTE")
        roll_action = st.session_state.get("roll_action", "RECENTER")
        
        rule_dict = {
            "trigger_event": roll_trigger,
            "roll_action": roll_action
        }
        
        if roll_trigger == "DTE":
            rule_dict["trigger_value"] = float(st.session_state.get("roll_dte_val", 21))
        elif roll_trigger == "PROFIT":
            rule_dict["trigger_value"] = float(st.session_state.get("roll_profit_val", 50) / 100.0)
        elif roll_trigger == "LOSS":
            rule_dict["trigger_value"] = float(st.session_state.get("roll_loss_val", 200) / 100.0)
        elif roll_trigger == "DELTA":
            rule_dict["trigger_value"] = float(st.session_state.get("roll_delta_val", 0.35))
        elif roll_trigger == "CUSTOM":
            rule_dict["trigger_rule"] = st.session_state.get("roll_custom_expr", "")
            
        if st.session_state.get("override_dte_chk", False):
            rule_dict["target_dte"] = int(st.session_state.get("roll_target_dte_val", 45))
            
        if roll_action in ["RECENTER", "ROLL_CREDIT"]:
            if st.session_state.get("override_delta_chk", False):
                rule_dict["target_delta"] = float(st.session_state.get("roll_target_delta_val", 0.30))
                
        if roll_action == "RECENTER":
            rule_dict["keep_expiration"] = bool(st.session_state.get("roll_keep_expiration_chk", False))
                
        if roll_action == "ROLL_CREDIT":
            if st.session_state.get("use_max_delta", False):
                rule_dict["max_roll_delta"] = float(st.session_state.get("roll_max_delta_val", 0.35))
            if st.session_state.get("use_max_target_dte", False):
                rule_dict["max_target_dte"] = int(st.session_state.get("roll_max_target_dte_val", 14))
                
        if st.session_state.get("use_min_roll_prem", False):
            rule_dict["min_roll_premium"] = float(st.session_state.get("roll_min_premium_val", 0.00))
            
        roll_rules_list.append(rule_dict)

    weekday_map = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4}
    strategy_data = {
        "symbol": st.session_state.get("symbol", "SPX"),
        "start_date": st.session_state.get("start_date", date(2023, 1, 1)).strftime("%Y-%m-%d") if isinstance(st.session_state.get("start_date"), (date, datetime)) else str(st.session_state.get("start_date")),
        "end_date": st.session_state.get("end_date", date(2024, 12, 31)).strftime("%Y-%m-%d") if isinstance(st.session_state.get("end_date"), (date, datetime)) else str(st.session_state.get("end_date")),
        "initial_capital": float(st.session_state.get("initial_capital", 100000.0)),
        "slippage": float(st.session_state.get("slippage", 0.05)),
        "sizing_mode": st.session_state.get("sizing_mode", "RISK_PCT"),
        "risk_pct": float(st.session_state.get("risk_pct_val", 1.0) / 100.0),
        "margin_mode": st.session_state.get("margin_mode", "REG_T"),
        "max_margin_usage_pct": float(st.session_state.get("max_margin_usage_val", 100) / 100.0),
        "earn_interest": bool(st.session_state.get("earn_interest", True)),
        "sharpe_frequency": st.session_state.get("sharpe_frequency", "DAILY"),
        "legs": legs_list,
        "entry_filters": {
            "weekdays": [weekday_map[d] for d in st.session_state.get("weekdays", ["Mon", "Wed", "Fri"]) if d in weekday_map],
            "min_underlying_price": float(st.session_state.get("min_price", 0.0)) if st.session_state.get("min_price", 0.0) > 0.0 else None,
            "sma_period": int(st.session_state.get("sma_period", 50)),
            "atr_period": int(st.session_state.get("atr_period", 14)),
            "distance_to_sma_atr_min": float(st.session_state.get("dist_min", -2.0)) if st.session_state.get("use_ind", True) else None,
            "distance_to_sma_atr_max": float(st.session_state.get("dist_max", 0.0)) if st.session_state.get("use_ind", True) else None,
            "custom_entry_rules": [line.strip() for line in st.session_state.get("custom_entry_input", "").split("\n") if line.strip()],
            "min_entry_premium": float(st.session_state.get("min_entry_premium_val", 0.50)) if st.session_state.get("use_min_entry_prem", False) else None
        },
        "exit_rules": {
            "profit_target_pct": float(st.session_state.get("profit_target_val", 50) / 100.0) if st.session_state.get("use_profit", True) else None,
            "stop_loss_pct": float(st.session_state.get("stop_loss_val", 200) / 100.0) if st.session_state.get("use_stop", True) else None,
            "dte_limit": int(st.session_state.get("dte_limit", 2)) if st.session_state.get("use_dte", True) else None,
            "custom_exit_rules": [line.strip() for line in st.session_state.get("custom_exit_input", "").split("\n") if line.strip()]
        },
        "roll_rules": roll_rules_list
    }
    
    custom_strategies[name] = strategy_data
    save_strategies(custom_strategies)
    st.sidebar.success(f"Strategy '{name}' saved successfully!")

def delete_saved_strategy(name):
    custom_strategies = load_saved_strategies()
    if name in custom_strategies:
        del custom_strategies[name]
        save_strategies(custom_strategies)
        st.sidebar.success(f"Strategy '{name}' deleted successfully!")

# Initialize Session State values on startup
if "symbol" not in st.session_state:
    st.session_state["symbol"] = "SPX"
    st.session_state["start_date"] = date(2023, 1, 1)
    st.session_state["end_date"] = date(2024, 12, 31)
    st.session_state["initial_capital"] = 100000.0
    st.session_state["slippage"] = 0.05
    st.session_state["sizing_mode"] = "RISK_PCT"
    st.session_state["risk_pct_val"] = 1.0
    st.session_state["margin_mode"] = "REG_T"
    st.session_state["max_margin_usage_val"] = 100
    st.session_state["earn_interest"] = True
    st.session_state["sharpe_frequency"] = "DAILY"
    st.session_state["weekdays"] = ["Mon", "Wed", "Fri"]
    st.session_state["min_price"] = 0.0
    st.session_state["use_ind"] = True
    st.session_state["sma_period"] = 50
    st.session_state["atr_period"] = 14
    st.session_state["dist_min"] = -2.0
    st.session_state["dist_max"] = 0.0
    st.session_state["custom_entry_input"] = ""
    st.session_state["use_profit"] = True
    st.session_state["profit_target_val"] = 50
    st.session_state["use_stop"] = True
    st.session_state["stop_loss_val"] = 200
    st.session_state["use_dte"] = True
    st.session_state["dte_limit"] = 2
    st.session_state["custom_exit_input"] = ""
    st.session_state["use_min_entry_prem"] = False
    st.session_state["min_entry_premium_val"] = 0.50
    st.session_state["use_min_roll_prem"] = False
    st.session_state["roll_min_premium_val"] = 0.00

# Load Custom Strategies & Combine
custom_strategies = load_saved_strategies()
all_strategies = {}
all_strategies.update(PRESETS)
all_strategies.update(custom_strategies)

# --- Sidebar Controls ---
st.sidebar.header("🛠️ Strategy & Environment")

# Preset Selection
if "selected_preset" not in st.session_state:
    st.session_state["selected_preset"] = list(all_strategies.keys())[0]

options_list = list(all_strategies.keys())
if st.session_state["selected_preset"] not in options_list:
    st.session_state["selected_preset"] = options_list[0]

default_index = options_list.index(st.session_state["selected_preset"])
preset_choice = st.sidebar.selectbox("Load Strategy Preset", options_list, index=default_index)
st.session_state["selected_preset"] = preset_choice
preset_data = all_strategies[preset_choice]

# Naming & Saving Strategy Section
st.sidebar.subheader("💾 Save/Manage Strategy")
new_strategy_name = st.sidebar.text_input("Strategy Name", value="")
col_s1, col_s2 = st.sidebar.columns(2)
with col_s1:
    if st.sidebar.button("💾 Save", use_container_width=True):
        if not new_strategy_name.strip():
            st.sidebar.error("Enter a name.")
        else:
            save_current_strategy(new_strategy_name.strip(), st.session_state.get("num_legs", 1))
            st.session_state["selected_preset"] = new_strategy_name.strip()
            st.rerun()
with col_s2:
    if preset_choice in custom_strategies:
        if st.sidebar.button("❌ Delete", use_container_width=True):
            delete_saved_strategy(preset_choice)
            # Reset preset selection to default
            st.session_state["selected_preset"] = list(all_strategies.keys())[0]
            st.rerun()

# Sync Preset / Strategy into Session State
if "num_legs" not in st.session_state or st.session_state.get("prev_preset") != preset_choice:
    st.session_state["num_legs"] = len(preset_data["legs"])
    st.session_state["prev_preset"] = preset_choice
    for idx, preset_leg in enumerate(preset_data["legs"]):
        st.session_state[f"action_{idx}"] = preset_leg["action"]
        st.session_state[f"leg_action_{idx}"] = preset_leg["action"]
        st.session_state[f"type_{idx}"] = preset_leg["option_type"]
        st.session_state[f"leg_type_{idx}"] = preset_leg["option_type"]
        st.session_state[f"dte_{idx}"] = preset_leg["target_dte"]
        st.session_state[f"leg_dte_{idx}"] = preset_leg["target_dte"]
        st.session_state[f"contracts_{idx}"] = preset_leg["contracts"]
        st.session_state[f"leg_contracts_{idx}"] = preset_leg["contracts"]
        if "strike_offset" in preset_leg and preset_leg["strike_offset"] is not None:
            st.session_state[f"mode_{idx}"] = "Offset"
            st.session_state[f"leg_mode_{idx}"] = "Offset"
            st.session_state[f"offset_{idx}"] = preset_leg["strike_offset"]
            st.session_state[f"leg_offset_{idx}"] = preset_leg["strike_offset"]
            st.session_state[f"delta_{idx}"] = 0.30
            st.session_state[f"leg_delta_{idx}"] = 0.30
        else:
            st.session_state[f"mode_{idx}"] = "Delta"
            st.session_state[f"leg_mode_{idx}"] = "Delta"
            st.session_state[f"delta_{idx}"] = preset_leg.get("target_delta", 0.30)
            st.session_state[f"leg_delta_{idx}"] = preset_leg.get("target_delta", 0.30)
            st.session_state[f"offset_{idx}"] = -10.0
            st.session_state[f"leg_offset_{idx}"] = -10.0

    # General Parameter Sync
    st.session_state["symbol"] = preset_data.get("symbol", "SPX")
    sd = preset_data.get("start_date", date(2023, 1, 1))
    st.session_state["start_date"] = date.fromisoformat(sd) if isinstance(sd, str) else sd
    ed = preset_data.get("end_date", date(2024, 12, 31))
    st.session_state["end_date"] = date.fromisoformat(ed) if isinstance(ed, str) else ed
    st.session_state["initial_capital"] = float(preset_data.get("initial_capital", 100000.0))
    st.session_state["slippage"] = float(preset_data.get("slippage", 0.05))
    st.session_state["sizing_mode"] = preset_data.get("sizing_mode", "RISK_PCT")
    st.session_state["risk_pct_val"] = float(preset_data.get("risk_pct", 0.01) * 100.0)
    st.session_state["margin_mode"] = preset_data.get("margin_mode", "REG_T")
    st.session_state["max_margin_usage_val"] = int(preset_data.get("max_margin_usage_pct", 1.0) * 100)
    st.session_state["earn_interest"] = bool(preset_data.get("earn_interest", True))
    st.session_state["sharpe_frequency"] = preset_data.get("sharpe_frequency", "DAILY")
    
    # Entry filters sync
    ef = preset_data.get("entry_filters", {})
    inv_weekday_map = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri"}
    st.session_state["weekdays"] = [inv_weekday_map[w] for w in ef.get("weekdays", [0, 2, 4]) if w in inv_weekday_map]
    st.session_state["min_price"] = float(ef.get("min_underlying_price") or 0.0)
    st.session_state["sma_period"] = int(ef.get("sma_period", 50))
    st.session_state["atr_period"] = int(ef.get("atr_period", 14))
    
    dist_min_val = ef.get("distance_to_sma_atr_min")
    st.session_state["dist_min"] = float(dist_min_val) if dist_min_val is not None else -2.0
    dist_max_val = ef.get("distance_to_sma_atr_max")
    st.session_state["dist_max"] = float(dist_max_val) if dist_max_val is not None else 0.0
    st.session_state["use_ind"] = (dist_min_val is not None or dist_max_val is not None)
    st.session_state["custom_entry_input"] = "\n".join(ef.get("custom_entry_rules", []))
    
    min_entry_prem = ef.get("min_entry_premium")
    st.session_state["use_min_entry_prem"] = (min_entry_prem is not None)
    st.session_state["min_entry_premium_val"] = float(min_entry_prem) if min_entry_prem is not None else 0.50
    
    # Exit rules sync
    er = preset_data.get("exit_rules", {})
    p_pct = er.get("profit_target_pct")
    st.session_state["use_profit"] = (p_pct is not None)
    st.session_state["profit_target_val"] = int(p_pct * 100) if p_pct is not None else 50
    
    s_pct = er.get("stop_loss_pct")
    st.session_state["use_stop"] = (s_pct is not None)
    st.session_state["stop_loss_val"] = int(s_pct * 100) if s_pct is not None else 200
    
    d_lim = er.get("dte_limit")
    st.session_state["use_dte"] = (d_lim is not None)
    st.session_state["dte_limit"] = int(d_lim) if d_lim is not None else 2
    st.session_state["custom_exit_input"] = "\n".join(er.get("custom_exit_rules", []))

    # Roll rules sync
    roll_rules_list = preset_data.get("roll_rules", [])
    if roll_rules_list:
        st.session_state["use_rolling"] = True
        rule = roll_rules_list[0]
        st.session_state["roll_trigger"] = rule.get("trigger_event", "DTE")
        st.session_state["roll_action"] = rule.get("roll_action", "RECENTER")
        st.session_state["roll_keep_expiration_chk"] = rule.get("keep_expiration", False)
        
        trig = rule.get("trigger_event", "DTE")
        trig_val = rule.get("trigger_value")
        if trig == "DTE":
            st.session_state["roll_dte_val"] = int(trig_val) if trig_val is not None else 21
        elif trig == "PROFIT":
            st.session_state["roll_profit_val"] = int(trig_val * 100) if trig_val is not None else 50
        elif trig == "LOSS":
            st.session_state["roll_loss_val"] = int(trig_val * 100) if trig_val is not None else 200
        elif trig == "DELTA":
            st.session_state["roll_delta_val"] = float(trig_val) if trig_val is not None else 0.35
        elif trig == "CUSTOM":
            st.session_state["roll_custom_expr"] = rule.get("trigger_rule", "")
            
        target_dte_val = rule.get("target_dte")
        st.session_state["override_dte_chk"] = (target_dte_val is not None)
        st.session_state["roll_target_dte_val"] = int(target_dte_val) if target_dte_val is not None else 45
        
        target_delta_val = rule.get("target_delta")
        st.session_state["override_delta_chk"] = (target_delta_val is not None)
        st.session_state["roll_target_delta_val"] = float(target_delta_val) if target_delta_val is not None else 0.30
        
        max_delta_val = rule.get("max_roll_delta")
        st.session_state["use_max_delta"] = (max_delta_val is not None)
        st.session_state["roll_max_delta_val"] = float(max_delta_val) if max_delta_val is not None else 0.35
        
        max_tdte_val = rule.get("max_target_dte")
        st.session_state["use_max_target_dte"] = (max_tdte_val is not None)
        st.session_state["roll_max_target_dte_val"] = int(max_tdte_val) if max_tdte_val is not None else 14
        
        min_roll_prem = rule.get("min_roll_premium")
        st.session_state["use_min_roll_prem"] = (min_roll_prem is not None)
        st.session_state["roll_min_premium_val"] = float(min_roll_prem) if min_roll_prem is not None else 0.00
    else:
        st.session_state["use_rolling"] = False
        st.session_state["roll_trigger"] = "DTE"
        st.session_state["roll_action"] = "RECENTER"
        st.session_state["roll_keep_expiration_chk"] = False
        st.session_state["override_dte_chk"] = False
        st.session_state["override_delta_chk"] = False
        st.session_state["use_max_delta"] = False
        st.session_state["use_max_target_dte"] = False
        st.session_state["use_min_roll_prem"] = False
        st.session_state["roll_min_premium_val"] = 0.00

# Backtest Range & Capital
st.sidebar.subheader("📅 Parameters")
symbol = st.sidebar.selectbox("Underlying Symbol", ["SPX", "QQQ", "SPY"], key="symbol")
start_date = st.sidebar.date_input("Start Date", min_value=date(2010, 1, 1), key="start_date")
end_date = st.sidebar.date_input("End Date", key="end_date")
initial_capital = st.sidebar.number_input("Initial Capital ($)", min_value=1000.0, step=1000.0, key="initial_capital")
slippage = st.sidebar.slider("Slippage per Leg ($)", 0.0, 0.50, step=0.01, key="slippage")

# Position Sizing & Margin
st.sidebar.subheader("⚖️ Sizing & Margin")
sizing_mode = st.sidebar.selectbox("Position Sizing", ["STATIC", "RISK_PCT"], key="sizing_mode")
if sizing_mode == "RISK_PCT":
    risk_pct_ui = st.sidebar.slider("Risk per Trade (% of Equity)", 0.1, 100.0, step=0.1, key="risk_pct_val")
    risk_pct = risk_pct_ui / 100.0
else:
    risk_pct = 0.01

margin_mode = st.sidebar.selectbox("Margin Model", ["REG_T", "CASH_SECURED"], key="margin_mode")
max_margin_usage_ui = st.sidebar.slider("Max Margin Utilization (%)", 10, 200, step=5, key="max_margin_usage_val")
max_margin_usage = max_margin_usage_ui / 100.0

# Interest & Sharpe Settings
st.sidebar.subheader("💰 Interest & Sharpe")
earn_interest = st.sidebar.checkbox("Earn RFR Interest on Cash", key="earn_interest")
sharpe_frequency = st.sidebar.selectbox("Sharpe Ratio Frequency", ["DAILY", "WEEKLY", "MONTHLY"], key="sharpe_frequency")

# Indicators & Signal Rules
st.sidebar.subheader("📊 Entry Filters")
weekdays = st.sidebar.multiselect("Allowed Entry Days", ["Mon", "Tue", "Wed", "Thu", "Fri"], key="weekdays")
weekday_map = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4}
weekday_indices = [weekday_map[d] for d in weekdays if d in weekday_map]

min_price = st.sidebar.number_input("Min Index Price (Optional)", min_value=0.0, key="min_price")
min_price_val = None if min_price == 0.0 else min_price

# SMA / ATR Distance Filter
use_ind = st.sidebar.checkbox("Use Trend/Volatility Indicator (SMA/ATR)", key="use_ind")
if use_ind:
    sma_period = st.sidebar.number_input("SMA Period", min_value=5, max_value=300, step=1, key="sma_period")
    atr_period = st.sidebar.number_input("ATR Period", min_value=5, max_value=100, step=1, key="atr_period")
    st.sidebar.caption("Normalized Distance = (Index Close - SMA) / ATR")
    dist_min = st.sidebar.number_input("Min Normalized Distance (e.g. -2.0)", step=0.1, key="dist_min")
    dist_max = st.sidebar.number_input("Max Normalized Distance (e.g. 0.0)", step=0.1, key="dist_max")
else:
    # Use session state fallback values for indicator parameters
    sma_period = st.session_state.get("sma_period", 50)
    atr_period = st.session_state.get("atr_period", 14)
    dist_min = None
    dist_max = None

# Min Entry Premium
min_entry_prem_chk = st.sidebar.checkbox("Enforce Min Entry Premium", key="use_min_entry_prem")
min_entry_premium = None
if min_entry_prem_chk:
    min_entry_premium = st.sidebar.number_input(
        "Min Entry Premium ($ Points)",
        value=st.session_state.get("min_entry_premium_val", 0.50),
        step=0.05,
        format="%.2f",
        key="min_entry_premium_val"
    )

# Custom Entry Rules
custom_entry_input = st.sidebar.text_area(
    "Custom Entry Rules (one per line)",
    key="custom_entry_input",
    help="e.g.,\nclose > sma(50)\nclose < ema(21)\n(price - ema(21)) / atr(14) > 1.5\n\nSiehe 'Custom Rules Cheat Sheet' oben auf der Hauptseite für Details und Beispiele."
)
custom_entry_rules = [line.strip() for line in custom_entry_input.split("\n") if line.strip()]

# Exit Rules
st.sidebar.subheader("🚪 Exit Rules")

use_profit = st.sidebar.checkbox("Use Profit Target", key="use_profit")
if use_profit:
    profit_target_ui = st.sidebar.slider("Profit Target (% of Premium)", 10, 200, step=5, key="profit_target_val")
    profit_target = profit_target_ui / 100.0
else:
    profit_target = None

use_stop = st.sidebar.checkbox("Use Stop Loss", key="use_stop")
if use_stop:
    stop_loss_ui = st.sidebar.slider("Stop Loss (% of Premium)", 50, 500, step=10, key="stop_loss_val")
    stop_loss = stop_loss_ui / 100.0
else:
    stop_loss = None

use_dte = st.sidebar.checkbox("Use DTE Limit Exit", key="use_dte")
if use_dte:
    dte_limit = st.sidebar.number_input("DTE Limit Exit", min_value=0, max_value=100, step=1, key="dte_limit")
else:
    dte_limit = None

# Custom Exit Rules
custom_exit_input = st.sidebar.text_area(
    "Custom Exit Rules (one per line)",
    key="custom_exit_input",
    help="e.g.,\nclose < ema(21)\npnl < -1.5 * abs(initial_premium)\n\nSiehe 'Custom Rules Cheat Sheet' oben auf der Hauptseite für Details und Beispiele."
)
custom_exit_rules = [line.strip() for line in custom_exit_input.split("\n") if line.strip()]

# Roll Rules
st.sidebar.subheader("🔄 Roll Rules")
use_rolling = st.sidebar.checkbox("Enable Rolling Strategy", key="use_rolling")
roll_rules = []
if use_rolling:
    roll_trigger = st.sidebar.selectbox(
        "Roll Trigger Event",
        ["DTE", "PROFIT", "LOSS", "UNDERLYING_TOUCH", "DELTA", "CUSTOM"],
        key="roll_trigger"
    )
    
    roll_trigger_val = None
    roll_trigger_rule = None
    
    if roll_trigger == "DTE":
        roll_trigger_val = st.sidebar.number_input("Trigger DTE", min_value=1, max_value=365, value=21, step=1, key="roll_dte_val")
    elif roll_trigger == "PROFIT":
        roll_trigger_val = st.sidebar.slider("Trigger Profit Target (% of Premium)", 10, 200, value=50, step=5, key="roll_profit_val") / 100.0
    elif roll_trigger == "LOSS":
        roll_trigger_val = st.sidebar.slider("Trigger Loss Target (% of Premium)", 50, 500, value=200, step=10, key="roll_loss_val") / 100.0
    elif roll_trigger == "DELTA":
        roll_trigger_val = st.sidebar.slider("Trigger Short Option Delta", 0.05, 0.95, value=0.35, step=0.05, key="roll_delta_val")
    elif roll_trigger == "CUSTOM":
        roll_trigger_rule = st.sidebar.text_input(
            "Custom Roll Rule Expression", 
            key="roll_custom_expr", 
            help="e.g., vix > 25\n\nSiehe 'Custom Rules Cheat Sheet' oben auf der Hauptseite für Details und Beispiele."
        )
        
    roll_action = st.sidebar.selectbox(
        "Roll Action",
        ["RECENTER", "ROLL_OUT", "ROLL_CREDIT"],
        key="roll_action"
    )
    
    # Target Overrides
    roll_keep_expiration = False
    if roll_action == "RECENTER":
        roll_keep_expiration = st.sidebar.checkbox("Keep Current Expiration", key="roll_keep_expiration_chk", help="Recenters the strikes at the current expiration date without rolling out in time.")
        
    override_dte = False
    roll_target_dte = None
    if not roll_keep_expiration:
        override_dte = st.sidebar.checkbox("Override Target DTE", key="override_dte_chk")
        if override_dte:
            roll_target_dte = st.sidebar.number_input("Roll Target DTE", min_value=1, max_value=365, value=45, step=5, key="roll_target_dte_val")
        
    roll_target_delta = None
    if roll_action in ["RECENTER", "ROLL_CREDIT"]:
        override_delta = st.sidebar.checkbox("Override Target Delta", key="override_delta_chk")
        if override_delta:
            roll_target_delta = st.sidebar.slider("Roll Target Delta", 0.05, 0.95, value=0.30, step=0.05, key="roll_target_delta_val")
            
    # Max Roll Delta Guardrail (Only visible when roll_action is ROLL_CREDIT)
    roll_max_delta = None
    roll_max_target_dte = None
    if roll_action == "ROLL_CREDIT":
        use_max_delta = st.sidebar.checkbox("Enable Delta Guardrail", key="use_max_delta")
        if use_max_delta:
            roll_max_delta = st.sidebar.slider("Max Short Delta to Roll", 0.05, 0.95, value=0.35, step=0.05, key="roll_max_delta_val")
            
        use_max_target_dte = st.sidebar.checkbox("Enable Max Target DTE Limit", key="use_max_target_dte")
        if use_max_target_dte:
            roll_max_target_dte = st.sidebar.number_input("Max Roll Target DTE", min_value=1, max_value=365, value=14, step=1, key="roll_max_target_dte_val")

    # Min Roll Premium
    roll_min_premium = None
    use_min_roll_prem = st.sidebar.checkbox("Enforce Min Roll Premium", key="use_min_roll_prem")
    if use_min_roll_prem:
        roll_min_premium = st.sidebar.number_input(
            "Min Roll Premium ($ Points)",
            value=st.session_state.get("roll_min_premium_val", 0.00),
            step=0.05,
            format="%.2f",
            key="roll_min_premium_val"
        )

    # Construct the RollRule config object dict
    rule_dict = {
        "trigger_event": roll_trigger,
        "roll_action": roll_action,
        "keep_expiration": roll_keep_expiration
    }
    if roll_min_premium is not None:
        rule_dict["min_roll_premium"] = float(roll_min_premium)
    if roll_trigger_val is not None:
        rule_dict["trigger_value"] = roll_trigger_val
    if roll_trigger_rule is not None:
        rule_dict["trigger_rule"] = roll_trigger_rule
    if roll_target_dte is not None:
        rule_dict["target_dte"] = int(roll_target_dte)
    if roll_target_delta is not None:
        rule_dict["target_delta"] = float(roll_target_delta)
    if roll_max_delta is not None:
        rule_dict["max_roll_delta"] = float(roll_max_delta)
    if roll_max_target_dte is not None:
        rule_dict["max_target_dte"] = int(roll_max_target_dte)
        
    roll_rules.append(rule_dict)

# Option Legs Configuration
st.subheader("📝 Option Legs Configuration")
st.caption("Define the structure of the option strategy (legs configured dynamically).")

# Leg parameters are synchronized when the preset/strategy is loaded in the sidebar.

col_l1, col_l2 = st.columns(2)
with col_l1:
    if st.button("➕ Add Option Leg"):
        st.session_state["num_legs"] += 1
        st.rerun()
with col_l2:
    if st.button("➖ Remove Option Leg") and st.session_state["num_legs"] > 1:
        st.session_state["num_legs"] -= 1
        st.rerun()

legs_config = []
for idx in range(st.session_state["num_legs"]):
    st.markdown(f"**Leg {idx+1}**")
    with st.container():
        # Ensure session state widget keys exist
        if f"leg_action_{idx}" not in st.session_state:
            st.session_state[f"leg_action_{idx}"] = st.session_state.get(f"action_{idx}", "SELL")
        if f"leg_type_{idx}" not in st.session_state:
            st.session_state[f"leg_type_{idx}"] = st.session_state.get(f"type_{idx}", "P")
        if f"leg_dte_{idx}" not in st.session_state:
            st.session_state[f"leg_dte_{idx}"] = st.session_state.get(f"dte_{idx}", 45)
        if f"leg_contracts_{idx}" not in st.session_state:
            st.session_state[f"leg_contracts_{idx}"] = st.session_state.get(f"contracts_{idx}", 10)
        if idx > 0 and f"leg_mode_{idx}" not in st.session_state:
            st.session_state[f"leg_mode_{idx}"] = st.session_state.get(f"mode_{idx}", "Delta")
        if f"leg_delta_{idx}" not in st.session_state:
            st.session_state[f"leg_delta_{idx}"] = st.session_state.get(f"delta_{idx}", 0.30)
        if f"leg_offset_{idx}" not in st.session_state:
            st.session_state[f"leg_offset_{idx}"] = st.session_state.get(f"offset_{idx}", -10.0)

        # Lay out columns based on whether it is the first leg or not
        if idx == 0:
            col_act, col_typ, col_val, col_dte, col_sz = st.columns(5)
            mode = "Delta"
        else:
            col_act, col_typ, col_mode, col_val, col_dte, col_sz = st.columns(6)
            mode = col_mode.selectbox(
                "Strike Mode",
                ["Delta", "Offset"],
                key=f"leg_mode_{idx}"
            )

        action = col_act.selectbox("Action", ["BUY", "SELL"], key=f"leg_action_{idx}")
        opt_type = col_typ.selectbox("Type", ["C", "P"], key=f"leg_type_{idx}")

        target_delta = None
        strike_offset = None
        if mode == "Delta":
            target_delta = col_val.number_input("Delta", min_value=0.01, max_value=0.99, step=0.05, key=f"leg_delta_{idx}")
        else:
            strike_offset = col_val.number_input("Offset (Pts)", step=5.0, key=f"leg_offset_{idx}")

        target_dte = col_dte.number_input("DTE", min_value=1, max_value=365, step=5, key=f"leg_dte_{idx}")
        contracts = col_sz.number_input("Contracts", min_value=1, step=1, key=f"leg_contracts_{idx}")

        legs_config.append({
            "action": action,
            "option_type": opt_type,
            "target_delta": target_delta,
            "strike_offset": strike_offset,
            "target_dte": target_dte,
            "contracts": contracts
        })
    st.markdown("---")

# File Paths
base_dir = os.path.dirname(os.path.abspath(__file__))
index_file = os.path.join(base_dir, "historical_data", symbol, f"{symbol.lower()}_index_history.parquet")
options_dir = os.path.join(base_dir, "historical_data", symbol, "parquet")

# Build Strategy Dictionary
config_dict = {
    "start_date": start_date.strftime("%Y-%m-%d"),
    "end_date": end_date.strftime("%Y-%m-%d"),
    "initial_capital": initial_capital,
    "slippage": slippage,
    "index_file_path": index_file,
    "options_dir": options_dir,
    "legs": legs_config,
    "entry_filters": {
        "weekdays": weekday_indices,
        "min_underlying_price": min_price_val,
        "sma_period": sma_period,
        "atr_period": atr_period,
        "distance_to_sma_atr_min": dist_min,
        "distance_to_sma_atr_max": dist_max,
        "custom_entry_rules": custom_entry_rules,
        "min_entry_premium": min_entry_premium
    },
    "exit_rules": {
        "profit_target_pct": profit_target,
        "stop_loss_pct": stop_loss,
        "dte_limit": dte_limit,
        "custom_exit_rules": custom_exit_rules
    },
    "roll_rules": roll_rules,
    "sizing_mode": sizing_mode,
    "risk_pct": risk_pct,
    "margin_mode": margin_mode,
    "max_margin_usage_pct": max_margin_usage,
    "earn_interest": earn_interest,
    "sharpe_frequency": sharpe_frequency
}

# --- Action Button ---
if st.button("🚀 RUN BACKTEST SIMULATION", type="primary", use_container_width=True):
    # Verify index history file exists
    if not os.path.exists(index_file):
        st.error(f"Index history file not found at {index_file}! Please run the data download script first.")
    else:
        with st.spinner("Executing vectorized option backtest engine..."):
            try:
                # Run engine
                res = run_backtest_service(config_dict)
                st.session_state["backtest_result"] = res
                st.success("Backtest simulation completed successfully!")
            except Exception as e:
                st.exception(e)

# --- Display Results ---
if "backtest_result" in st.session_state:
    res = st.session_state["backtest_result"]
    metrics = res.metrics
    t_metrics = res.trade_metrics
    
    # 1. Performance Overview Cards
    st.markdown("### 🏆 Performance Summary")
    col_p1, col_p2, col_p3, col_p4, col_p5, col_p6 = st.columns(6)
    
    with col_p1:
        ret_val = f"{metrics.total_return_pct:.2f}%"
        st.metric("Total Return", ret_val, delta=f"{metrics.annualized_return_pct:.2f}% Ann.")
    with col_p2:
        st.metric("Final Equity", f"${metrics.final_equity:,.2f}")
    with col_p3:
        st.metric("Sharpe Ratio", f"{metrics.sharpe_ratio:.2f}")
    with col_p4:
        st.metric("Max Drawdown", f"{metrics.max_drawdown_pct:.2f}%")
    with col_p5:
        st.metric("Win Rate", f"{t_metrics.win_rate_pct:.2f}%", delta=f"{t_metrics.wins} W / {t_metrics.losses} L")
    with col_p6:
        # Calculate Peak Margin Usage
        df_daily = pl.DataFrame([r.model_dump() for r in res.daily_records], infer_schema_length=None)
        peak_margin_util = df_daily["margin_utilization_pct"].max() if "margin_utilization_pct" in df_daily.columns else 0.0
        st.metric("Peak Margin Util.", f"{peak_margin_util:.1f}%")

    # 1b. Capital at Risk Metrics Row
    st.markdown("### 🛡️ Risk & Capital at Risk Summary")
    col_r1, col_r2, col_r3, col_r4 = st.columns(4)
    with col_r1:
        st.metric("Return on Capital at Risk", f"{metrics.return_on_capital_at_risk_pct:.2f}%")
    with col_r2:
        st.metric("Sharpe Ratio (Cap. at Risk)", f"{metrics.sharpe_ratio_on_capital_at_risk:.2f}")
    with col_r3:
        st.metric("Max Drawdown (Cap. at Risk)", f"{metrics.max_drawdown_on_capital_at_risk_pct:.2f}%")
    with col_r4:
        peak_margin_usd = df_daily["total_margin"].max() if "total_margin" in df_daily.columns else 0.0
        st.metric("Peak Capital at Risk", f"${peak_margin_usd:,.2f}")

    # 2. Tabs for Charts and Logs
    tab_charts, tab_trades, tab_daily = st.tabs(["📊 Interactive Charts", "📝 Trade Log", "🗓️ Daily EOD Log"])
    
    with tab_charts:
        df_daily_pd = df_daily.to_pandas()
        
        # Chart 1: Equity Curve & Cash Flow
        st.subheader("Equity Curve & Cash")
        compare_underlying = st.checkbox("Compare with Underlying Index", value=True)
        compare_mode = "full"
        if compare_underlying:
            compare_choice = st.radio(
                "Underlying Comparison Mode",
                options=["100% Invested (Full Capital)", "Capital at Risk Invested (Rest in Cash)"],
                horizontal=True
            )
            compare_mode = "car" if "Capital at Risk" in compare_choice else "full"
        
        # Safely convert dates to string list
        if hasattr(df_daily_pd["date"].dt, "strftime"):
            dates_list = df_daily_pd["date"].dt.strftime("%Y-%m-%d").tolist()
        else:
            dates_list = [d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d) for d in df_daily_pd["date"]]
            
        equity_list = df_daily_pd["equity"].tolist()
        cash_list = df_daily_pd["cash"].tolist()
        
        if "underlying_last" in df_daily_pd.columns:
            underlying_series = df_daily_pd["underlying_last"].ffill().bfill().fillna(0.0)
            underlying_list = underlying_series.tolist()
        else:
            underlying_list = [0.0] * len(df_daily_pd)
            
        import json
        dates_json = json.dumps(dates_list)
        equity_json = json.dumps(equity_list)
        cash_json = json.dumps(cash_list)
        underlying_json = json.dumps(underlying_list)
        
        html_code = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <script src="https://cdn.plot.ly/plotly-2.24.1.min.js"></script>
            <style>
                body {{
                    margin: 0;
                    padding: 0;
                    background-color: transparent;
                    overflow: hidden;
                }}
                #chart {{
                    width: 100%;
                    height: 400px;
                }}
            </style>
        </head>
        <body>
            <div id="chart"></div>
            <script>
                const dates = {dates_json};
                const equity = {equity_json};
                const cash = {cash_json};
                const underlying = {underlying_json};
                const compare = {str(compare_underlying).lower()};
                const compareMode = "{compare_mode}";
                const peakMargin = {peak_margin_usd};
                const maxMarginUsage = {max_margin_usage};
                
                // Calculate scaled underlying starting at the same origin as equity
                let scaledUnderlying = [];
                if (compare && underlying.length > 0 && equity.length > 0) {{
                    let baseEquity = equity[0];
                    let baseUnderlying = underlying[0];
                    let weight = maxMarginUsage;
                    for (let i = 0; i < underlying.length; i++) {{
                        if (compareMode === "car") {{
                            scaledUnderlying.push(baseEquity * ((1.0 - weight) + weight * (underlying[i] / baseUnderlying)));
                        }} else {{
                            scaledUnderlying.push((underlying[i] / baseUnderlying) * baseEquity);
                        }}
                    }}
                }}
                
                const traces = [
                    {{
                        x: dates,
                        y: equity,
                        name: "Net Liquidation Value (Equity)",
                        type: "scatter",
                        mode: "lines",
                        line: {{ color: "#0ea5e9", width: 2.5 }}
                    }},
                    {{
                        x: dates,
                        y: cash,
                        name: "Cash Account",
                        type: "scatter",
                        mode: "lines",
                        line: {{ color: "#10b981", width: 1.5, dash: "dash" }}
                    }}
                ];
                
                if (compare && scaledUnderlying.length > 0) {{
                    traces.push({{
                        x: dates,
                        y: scaledUnderlying,
                        name: "Underlying Index",
                        type: "scatter",
                        mode: "lines",
                        line: {{ color: "#f59e0b", width: 2.0 }}
                    }});
                }}
                
                const layout = {{
                    template: "plotly_dark",
                    paper_bgcolor: "rgba(0,0,0,0)",
                    plot_bgcolor: "rgba(0,0,0,0)",
                    legend: {{
                        orientation: "h",
                        yanchor: "bottom",
                        y: 1.02,
                        xanchor: "right",
                        x: 1
                    }},
                    xaxis: {{
                        gridcolor: "#1f2937",
                        type: "date"
                    }},
                    yaxis: {{
                        gridcolor: "#1f2937"
                    }},
                    margin: {{ l: 0, r: 0, t: 30, b: 0 }},
                    height: 400
                }};
                
                const gd = document.getElementById('chart');
                Plotly.newPlot(gd, traces, layout, {{ responsive: true, displayModeBar: true }});
                
                gd.on('plotly_relayout', function(eventData) {{
                    if (!compare) return;
                    
                    let idx = 0;
                    if (eventData && eventData['xaxis.range[0]'] !== undefined) {{
                        let xMin = eventData['xaxis.range[0]'];
                        let xMinTime = new Date(xMin).getTime();
                        for (let i = 0; i < dates.length; i++) {{
                            if (new Date(dates[i]).getTime() >= xMinTime) {{
                                idx = i;
                                break;
                            }}
                        }}
                    }} else if (eventData && eventData['xaxis.autorange'] === true) {{
                        idx = 0;
                    }} else {{
                        return;
                    }}
                    
                    let baseEquity = equity[idx];
                    let baseUnderlying = underlying[idx];
                    if (baseUnderlying && baseUnderlying > 0) {{
                        let newScaled = [];
                        let weight = Math.min(1.0, peakMargin / equity[0]);
                        for (let i = 0; i < underlying.length; i++) {{
                            if (compareMode === "car") {{
                                newScaled.push(baseEquity * ((1.0 - weight) + weight * (underlying[i] / baseUnderlying)));
                            }} else {{
                                newScaled.push((underlying[i] / baseUnderlying) * baseEquity);
                            }}
                        }}
                        Plotly.restyle(gd, 'y', [newScaled], [2]);
                    }}
                }});
                
                window.addEventListener('resize', function() {{
                    Plotly.Plots.resize(gd);
                }});
            </script>
        </body>
        </html>
        """
        import streamlit.components.v1 as components
        components.html(html_code, height=430)
        
        # Chart 2: Drawdown & Margin Utilization
        st.subheader("Drawdown & Margin Utilization")
        col_c1, col_c2 = st.columns(2)
        
        with col_c1:
            # Drawdown Curve
            # Recalculate drawdown series in pandas
            peaks = df_daily_pd["equity"].cummax()
            drawdowns = (df_daily_pd["equity"] - peaks) / peaks * 100.0
            
            fig_dd = go.Figure()
            
            if compare_underlying and "underlying_last" in df_daily_pd.columns:
                if compare_mode == "car":
                    base_underlying = df_daily_pd["underlying_last"].iloc[0] if len(df_daily_pd) > 0 and df_daily_pd["underlying_last"].iloc[0] > 0 else 1.0
                    weight = min(1.0, peak_margin_usd / initial_capital) if initial_capital > 0 else 0.0
                    benchmark_equity = initial_capital * ((1.0 - weight) + weight * (df_daily_pd["underlying_last"] / base_underlying))
                    peaks_underlying = benchmark_equity.cummax()
                    drawdowns_underlying = (benchmark_equity - peaks_underlying) / peaks_underlying * 100.0
                else:
                    peaks_underlying = df_daily_pd["underlying_last"].cummax()
                    drawdowns_underlying = (df_daily_pd["underlying_last"] - peaks_underlying) / peaks_underlying * 100.0
                
                fig_dd.add_trace(go.Scatter(
                    x=df_daily_pd["date"], 
                    y=drawdowns_underlying, 
                    name="Underlying Drawdown %", 
                    line=dict(color="#f59e0b", width=1.5, dash="dot")
                ))
                
            fig_dd.add_trace(go.Scatter(
                x=df_daily_pd["date"], 
                y=drawdowns, 
                fill='tozeroy', 
                fillcolor='rgba(239, 68, 68, 0.15)',
                name="Strategy Drawdown %", 
                line=dict(color="#ef4444", width=1.5)
            ))
                
            fig_dd.update_layout(
                template="plotly_dark",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                xaxis=dict(gridcolor="#1f2937"),
                yaxis=dict(gridcolor="#1f2937", ticksuffix="%"),
                margin=dict(l=0, r=0, t=10, b=0),
                height=300
            )
            st.plotly_chart(fig_dd, use_container_width=True)
            
        with col_c2:
            # Margin utilization
            fig_mg = go.Figure()
            fig_mg.add_trace(go.Scatter(x=df_daily_pd["date"], y=df_daily_pd["margin_utilization_pct"], fill='tozeroy', name="Margin Utilization %", line=dict(color="#f59e0b", width=1.5)))
            fig_mg.update_layout(
                template="plotly_dark",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                xaxis=dict(gridcolor="#1f2937"),
                yaxis=dict(gridcolor="#1f2937", ticksuffix="%"),
                margin=dict(l=0, r=0, t=10, b=0),
                height=300
            )
            st.plotly_chart(fig_mg, use_container_width=True)

    with tab_trades:
        st.subheader("Closed Options Positions Log")
        
        # Check if any trade exceeded the target allocation
        any_exceeded = any(getattr(t, "allocation_exceeded", False) for t in res.trades)
        if any_exceeded:
            st.info("⚠️ **Note**: Some trades exceeded your target risk percentage. This happens when the risk of a single contract of the selected strategy/width is larger than your absolute risk allocation budget. Because option trading requires a minimum of 1 contract, the backtester enters 1 contract and marks it below.")
            
        trades_list = []
        for t in res.trades:
            t_dict = t.model_dump()
            # Flatten legs summary
            t_dict["legs_summary"] = "; ".join([f"{l['action']} {l['option_type']} Strike {l['strike']} {l['expire_date']} @ {l['entry_price']:.2f}" for l in t_dict["legs"]])
            
            # Additional detail fields
            t_dict["contracts"] = t_dict["legs"][0]["contracts"] if t_dict["legs"] else 0
            t_dict["underlying_entry"] = t.legs[0].entry_price if t.legs else 0.0 # dummy, let's keep it simple
            t_dict["risk_exceeded"] = "⚠️ Yes" if t_dict.get("allocation_exceeded") else "OK"
            
            del t_dict["legs"]
            trades_list.append(t_dict)
            
        if trades_list:
            df_trades = pl.DataFrame(trades_list, infer_schema_length=None)
            # Reorder columns for nice display
            cols_order = ["id", "entry_date", "exit_date", "status", "initial_net_premium", "pnl", "contracts", "risk_exceeded", "rolled_from", "rolled_to", "exit_reason", "legs_summary"]
            df_trades = df_trades.select([c for c in cols_order if c in df_trades.columns])
            
            # Format numbers in st.dataframe
            st.dataframe(
                df_trades.to_pandas(),
                column_config={
                    "initial_net_premium": st.column_config.NumberColumn("Net Premium ($)", format="$%.2f"),
                    "pnl": st.column_config.NumberColumn("PnL ($)", format="$%.2f"),
                    "entry_date": st.column_config.DateColumn("Entry Date"),
                    "exit_date": st.column_config.DateColumn("Exit Date"),
                    "risk_exceeded": st.column_config.TextColumn("Risk Limit Exceeded", help="Indicates if the minimum contract size (1 contract) forced a larger risk allocation than the requested Risk %"),
                    "rolled_from": st.column_config.TextColumn("Rolled From"),
                    "rolled_to": st.column_config.TextColumn("Rolled To")
                },
                hide_index=True,
                use_container_width=True
            )
        else:
            st.info("No trades were closed during the backtest period.")

    with tab_daily:
        st.subheader("Daily EOD Account Records")
        # Format columns for display
        df_daily_disp = df_daily.select([
            "date", "cash", "equity", "unrealized_pnl", "realized_pnl", 
            "total_margin", "margin_utilization_pct", "active_trades_count",
            "net_delta", "net_theta"
        ])
        st.dataframe(
            df_daily_disp.to_pandas(),
            column_config={
                "cash": st.column_config.NumberColumn("Cash ($)", format="$%.2f"),
                "equity": st.column_config.NumberColumn("Equity ($)", format="$%.2f"),
                "unrealized_pnl": st.column_config.NumberColumn("Unrealized PnL ($)", format="$%.2f"),
                "realized_pnl": st.column_config.NumberColumn("Realized PnL ($)", format="$%.2f"),
                "total_margin": st.column_config.NumberColumn("Total Margin ($)", format="$%.2f"),
                "margin_utilization_pct": st.column_config.NumberColumn("Margin Util %", format="%.2f%%"),
                "net_delta": st.column_config.NumberColumn("Net Delta"),
                "net_theta": st.column_config.NumberColumn("Net Theta")
            },
            hide_index=True,
            use_container_width=True
        )
