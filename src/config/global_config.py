# This module holds the application's configuration loaded from config.yml
# It acts as a singleton, allowing easy access to config values across the project.

# Initialize with default values or None
app_config = None

def set_config(config_dict):
    """
    Sets the global configuration. This function should be called once
    at application startup.
    """
    global app_config
    app_config = config_dict

def get_config():
    """
    Returns the global configuration dictionary.
    """
    if app_config is None:
        raise RuntimeError("Configuration has not been set. Call set_config() first.")
    return app_config
