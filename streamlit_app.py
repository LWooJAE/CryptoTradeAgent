import streamlit as st
import yaml
import asyncio
import threading
import queue
import time
from pathlib import Path
import sys
import os
from datetime import datetime

# --- Initial Setup and Configuration Loading ---

# Add project root to Python path
root = str(Path(__file__).resolve().parents[0])
if root not in sys.path:
    sys.path.append(root)

from src.models import model_manager
from src.config.global_config import set_config, get_config
from src.orchestrator import AgentOrchestrator  # Import the refactored orchestrator
from src.tools.trading_tools import _read_trade_history

# --- Logger for Streamlit UI ---

class QueueLogger:
    """
    A logger-like object that puts log messages into a queue
    to be displayed in the Streamlit UI.
    """
    def __init__(self, log_queue):
        self.log_queue = log_queue

    def _log(self, level, message):
        timestamp = datetime.now().strftime('%H:%M:%S')
        self.log_queue.put(f"[{timestamp}] {level}: {message}")

    def info(self, message):
        self._log("INFO", message)

    def warning(self, message):
        self._log("WARNING", message)

    def error(self, message, exc_info=False):
        # In a real scenario, you might format the exception info
        self._log("ERROR", message)
        
    def debug(self, message):
        # Optionally, you can handle debug messages differently, e.g., hide them
        self._log("DEBUG", message)

# --- Threading and App Logic ---

def run_orchestrator_in_thread(log_q, stop_ev):
    """Function to be run in a separate thread."""
    try:
        config = get_config()
        # Create a logger that puts messages into the queue
        queue_logger = QueueLogger(log_q)
        # Pass the queue logger to the orchestrator
        orchestrator = AgentOrchestrator(config, queue_logger, stop_ev)
        
        # Run the async event loop
        asyncio.run(orchestrator.run())
    except Exception as e:
        # Log fatal error to the queue
        log_q.put(f"FATAL: The background thread crashed: {e}")

def load_and_init_config():
    """Loads configuration and initializes app components."""
    config_path = Path(root) / "config.yml"
    with open(config_path, 'r') as f:
        config_data = yaml.safe_load(f)
        set_config(config_data)
    
    # Initialize models once
    if 'models_initialized' not in st.session_state:
        model_manager.init_models(use_local_proxy=True)
        st.session_state.models_initialized = True
        
    return get_config()

# --- Streamlit UI ---

st.set_page_config(layout="wide")
st.title("🤖 Crypto Day Trader Agent")

# Initialize session state variables
if 'trader_running' not in st.session_state:
    st.session_state.trader_running = False
    st.session_state.log_queue = queue.Queue()
    st.session_state.log_messages = []
    st.session_state.thread = None
    st.session_state.stop_event = None

# Load config at the start
app_config = load_and_init_config()

# --- UI Layout ---
col1, col2 = st.columns([1, 2])

with col1:
    st.header("Actions & Controls")
    
    if st.button("🚀 Start Trader", disabled=st.session_state.trader_running, use_container_width=True):
        st.session_state.trader_running = True
        st.session_state.stop_event = threading.Event()
        st.session_state.log_messages = ["Starting trader..."] # Clear logs on start
        
        thread = threading.Thread(
            target=run_orchestrator_in_thread,
            args=(st.session_state.log_queue, st.session_state.stop_event),
            daemon=True
        )
        st.session_state.thread = thread
        thread.start()
        st.success("Trader started in the background!")
        time.sleep(1) # Give thread time to start
        st.rerun()

    if st.button("🛑 Stop Trader", disabled=not st.session_state.trader_running, use_container_width=True):
        if st.session_state.thread and st.session_state.stop_event:
            st.session_state.stop_event.set()
            st.session_state.thread.join(timeout=10) # Wait for thread to finish
            st.session_state.trader_running = False
            st.warning("Trader stopped.")
            time.sleep(1)
            st.rerun()

with col2:
    st.header("Live Dashboard")
    # In a real app, these would be updated from the running agent
    d_col1, d_col2, d_col3 = st.columns(3)
    d_col1.metric("Portfolio Value", f"${app_config['trading']['simulated_total_portfolio_value']:.2f}")
    d_col2.metric("Total PnL", "$0.00") # Placeholder
    d_col3.metric("Open Positions", "0") # Placeholder

st.header("📊 Trade History")
st.dataframe(_read_trade_history(), use_container_width=True)

st.header("📝 Agent Activity Log")
log_placeholder = st.empty()

# --- Log Display and Refresh Logic ---
# This loop runs on every Streamlit rerun
# If the trader is running, it will check the queue and update the display

if st.session_state.get('trader_running', False):
    while not st.session_state.log_queue.empty():
        st.session_state.log_messages.insert(0, st.session_state.log_queue.get())
    
    log_placeholder.text_area(
        "Logs", 
        value="\n".join(st.session_state.log_messages), 
        height=400,
        key="log_area"
    )
    
    # Auto-refresh loop
    time.sleep(2)
    st.rerun()
else:
    # Display final logs after stopping
    while not st.session_state.log_queue.empty():
        st.session_state.log_messages.insert(0, st.session_state.log_queue.get())
    log_placeholder.text_area(
        "Logs",
        value="\n".join(st.session_state.log_messages),
        height=400,
        key="log_area_final"
    )
