import asyncio
import json
import os
import sys
import time
from pathlib import Path
from dotenv import load_dotenv # Used for BINANCE_API_KEY, etc.
import yaml
import threading
import warnings

# Suppress the specific ffmpeg warning from pydub
warnings.filterwarnings("ignore", message="Couldn't find ffmpeg or avconv")

if not os.environ.get("PYTHONIOENCODING"):
    os.environ["PYTHONIOENCODING"] = "utf-8"

load_dotenv() # Load environment variables

# Add project root to Python path
root = str(Path(__file__).resolve().parents[0])
if root not in sys.path:
    sys.path.append(root)

from src.config.global_config import set_config, get_config
from src.logger import logger
from src.models import model_manager
from src.orchestrator import AgentOrchestrator # Import the refactored orchestrator
from configs.config_trading import mode_tool_allowlists # Import mode-specific tool allowlists


def load_and_init_config():
    """Loads configuration from config.yml and initializes app components."""
    config_path = Path(root) / "config.yml"
    with open(config_path, 'r') as f:
        config_data = yaml.safe_load(f)
        set_config(config_data)
    
    # Add mode_tool_allowlists to the global config
    app_config = get_config()
    app_config['mode_tool_allowlists'] = mode_tool_allowlists
    set_config(app_config)

    # Initialize logger using config
    log_path = app_config['app']['log_path']
    log_dir = os.path.dirname(log_path)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
    logger.init_logger(log_path=log_path)
    logger.info(f"Logger initialized at: {log_path}")
    
    # Initialize models
    model_manager.init_models(use_local_proxy=True)
    logger.info("Registered models: %s", ", ".join(model_manager.registed_models.keys()))
    
    return app_config


async def main(stop_event: threading.Event):


    app_config = load_and_init_config()


    # Read MODE from .env
    mode = os.getenv("MODE", "research").lower() # Default to 'research' if not set
    logger.info(f"Operating in MODE: {mode.upper()}")

    # Environment checks (placeholder for now, to be expanded)
    if mode == "live":
        api_key = os.getenv("BINANCE_API_KEY")
        api_secret = os.getenv("BINANCE_API_SECRET")
        if not api_key or not api_secret:
            logger.error("BINANCE_API_KEY and BINANCE_API_SECRET must be set in .env for LIVE mode.")
            sys.exit(1)
        logger.info("Live mode environment checks passed (API keys present).")

    orchestrator = AgentOrchestrator(app_config, logger, stop_event, current_mode=mode)
    logger.info("Agent Orchestrator initialized for Headless mode.")



    # Run the orchestrator's main loop


    await orchestrator.run()





if __name__ == '__main__':


    stop_event = threading.Event() # Create stop_event here


    try:


        asyncio.run(main(stop_event)) # Pass stop_event to main


    except KeyboardInterrupt:


        logger.info("KeyboardInterrupt received. Signaling orchestrator to stop.")


        stop_event.set() # Set the shared stop_event


        # Give some time for the orchestrator to finish its current cycle


        app_config = get_config() # Need to load config to get monitoring_interval_seconds


        time.sleep(app_config['trading']['monitoring_interval_seconds'] + 5) 


        logger.info("Program terminated by user.")


    except Exception as e:


        logger.error(f"An unhandled error occurred in main: {e}", exc_info=True)
