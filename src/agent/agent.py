from typing import List, Dict, Any
from types import SimpleNamespace

from src.registry import AGENT, TOOL
from src.models import model_manager
from src.tools import make_tool_instance
from src.mcp.mcpadapt import MCPAdapt, AsyncToolAdapter
from src.logger import logger

AUTHORIZED_IMPORTS = [
    "pandas",
    "requests",
    "numpy"
]

async def build_agent(config,
                      agent_config,
                      default_tools = None,
                      default_mcp_tools=None,
                      default_managed_agents=None,
                      current_mode: str = "research", # Default to research for safety
                      mode_tool_allowlists: Dict[str, List[str]] = None):
    """
    Build an agent based on the provided configuration.

    Args:
        config (dict): Configuration dictionary containing tool and model settings.
        agent_config (dict): Configuration dictionary containing agent settings.

    Returns:
        Agent instance.
    """
    tools = []
    mcp_tools = []
    managed_agent_tools = []
    mode_tool_allowlists = mode_tool_allowlists or {}

    def agent_get(key, default=None):
        if isinstance(agent_config, dict):
            return agent_config.get(key, default)
        return getattr(agent_config, key, default)

    def config_get(key, default=None):
        if isinstance(config, dict):
            return config.get(key, default)
        return getattr(config, key, default)

    # Build Tools
    if default_tools is None:
        logger.info("| No default tools provided. Skipping tool initialization.")
    else:
        used_tools = agent_get("tools", [])
        
        # Filter tools based on mode_tool_allowlists
        allowed_tools_for_mode = mode_tool_allowlists.get(current_mode, [])
        filtered_tools = []
        for tool_name in used_tools:
            if tool_name not in allowed_tools_for_mode:
                logger.warning(f"Tool '{tool_name}' is NOT allowed in '{current_mode}' mode. Skipping.")
                continue # Skip this tool

            if tool_name not in default_tools:
                logger.warning(f"Tool '{tool_name}' is not registered. Skipping.")
                continue

            config_name = f"{tool_name}_config"  # e.g., "python_interpreter_tool" -> "python_interpreter_tool_config"
            tool_config = config_get(config_name)
            if tool_config is None:
                tool_config = dict(type=tool_name)
            tool = TOOL.build(tool_config)
            filtered_tools.append(tool)
        tools = filtered_tools
        logger.info(f"| Tools initialized: {', '.join([tool.name for tool in tools])}")

    # Build MCP Tools
    if default_mcp_tools is None:
        logger.info("| No MCP tools provided. Skipping MCP tool initialization.")
    else:
        used_mcp_tools = agent_get("mcp_tools", [])
        for tools_name in used_mcp_tools:
            if tools_name not in default_mcp_tools:
                logger.warning(f"MCP tool '{tools_name}' is not available. Skipping.")
            else:
                mcp_tool = default_mcp_tools[tools_name]
                mcp_tools.append(mcp_tool)
        logger.info(f"| MCP Tools initialized: {', '.join([tool.name for tool in mcp_tools])}")

    # Load Managed Agents
    if default_managed_agents is None:
        logger.info("| No managed agents provided. Skipping managed agent initialization.")
    else:
        used_managed_agents = agent_get("managed_agents", [])
        for managed_agent in default_managed_agents:
            if managed_agent.name not in used_managed_agents:
                logger.warning(f"Managed agent '{managed_agent.name}' is not registered. Skipping.")
            else:
                managed_agent_tool = make_tool_instance(managed_agent)
                managed_agent_tools.append(managed_agent_tool)
        logger.info(f"| Managed agents initialized: {', '.join([agent.name for agent in managed_agent_tools])}")

    # Load Model
    model = model_manager.registed_models[agent_get("model_id")]

    config_payload = agent_config
    if isinstance(agent_config, dict):
        config_payload = SimpleNamespace(**agent_config)

    # Build Agent
    combined_tools = tools + mcp_tools + managed_agent_tools
    agent_config = dict(
        type=agent_get("type"),
        config=config_payload,
        model=model,
        tools=combined_tools,
        max_steps=agent_get("max_steps"),
        name=agent_get("name"),
        description=agent_get("description"),
        provide_run_summary=agent_get("provide_run_summary"),
        current_mode=current_mode, # Pass the current mode
        mode_tool_allowlists=mode_tool_allowlists # Pass the allowlists
    )
    agent = AGENT.build(agent_config)

    return agent


async def create_agent(agent_config, global_config, current_mode: str, mode_tool_allowlists: Dict[str, List[str]]):
    mcpadapt_tools = [] # Initialize mcpadapt_tools as empty list by default

    def global_get(key, default=None):
        if isinstance(global_config, dict):
            return global_config.get(key, default)
        return getattr(global_config, key, default)

    def agent_get(key, default=None):
        if isinstance(agent_config, dict):
            return agent_config.get(key, default)
        return getattr(agent_config, key, default)
    
    # Conditionally load MCP tools only if mcp_tools_config is a non-empty dictionary
    mcp_config = global_get('mcp_tools_config', {})
    if mcp_config and mcp_config.get('mcpServers'): # Check if mcpServers key exists and is not empty
        try:
            mcpadapt = MCPAdapt(mcp_config, AsyncToolAdapter())
            mcpadapt_tools = await mcpadapt.tools()
            logger.info(f"| MCP tools loaded: {', '.join([tool.name for tool in mcpadapt_tools])}")
        except Exception as e:
            logger.warning(f"Failed to load MCP tools: {e}. Proceeding without MCP tools.")
            mcpadapt_tools = [] # Ensure it's empty if loading fails
    else:
        logger.info("No valid MCP servers configured. Skipping MCP tool initialization.")
    
    # The use_hierarchical_agent flag is now correctly accessed from the global config
    if global_get("use_hierarchical_agent", False) and agent_get("managed_agents"):

        logger.info(f"| Creating a hierarchical agent: {agent_get('name')}")

        managed_agents = []
        used_managed_agents = agent_get("managed_agents", [])
        for agent_name in used_managed_agents:
            if agent_name not in [a.name for a in managed_agents]: # Avoid re-creating agents
                managed_agent_config_name = f"{agent_name}_config"
                managed_agent_config = global_get(managed_agent_config_name)
                if managed_agent_config is not None:
                    # Recursively create managed agents, passing their specific config and the global config
                    managed_agent = await create_agent(
                        managed_agent_config,
                        global_config,
                        current_mode,
                        mode_tool_allowlists
                    )
                    managed_agents.append(managed_agent)
                else:
                    logger.warning(f"Managed agent config '{managed_agent_config_name}' not found in global config. Skipping.")

        logger.info(f"| Sub-agents for {agent_get('name')} initialized: {', '.join([agent.name for agent in managed_agents])}")

        # Build the main hierarchical agent
        agent = await build_agent(
            global_config,
            agent_config,
            default_tools=TOOL,
            default_mcp_tools=mcpadapt_tools,
            default_managed_agents=managed_agents,
            current_mode=current_mode,
            mode_tool_allowlists=mode_tool_allowlists
        )

        return agent
    
    else:

        logger.info(f"| Creating a single agent: {agent_get('name')}")

        # Build a non-hierarchical agent
        agent = await build_agent(
            global_config,
            agent_config,
            default_tools=TOOL,
            default_mcp_tools=mcpadapt_tools,
            current_mode=current_mode,
            mode_tool_allowlists=mode_tool_allowlists
        )

        return agent
