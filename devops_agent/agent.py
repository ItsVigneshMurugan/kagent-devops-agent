import os
from google.adk import Agent
from google.adk.models.lite_llm import LiteLlm
from google.adk.tools.mcp_tool.mcp_toolset import MCPToolset, StreamableHTTPConnectionParams
from devops_agent.projects import get_client_by_name, CLIENT_REGISTRY


def create_model():
    """Create a model instance using LiteLLM."""
    # if os.getenv("OLLAMA_MODEL"):
    #     return LiteLlm(
    #         model=os.getenv("OLLAMA_MODEL"),
    #         api_base=os.getenv("OLLAMA_API_BASE", "http://ollama.kagent:11434"),
    #     )
    return LiteLlm(model="bedrock/au.anthropic.claude-sonnet-4-6")


gitlab_mcp_url = os.getenv("GITLAB_MCP_URL", "http://gitlab-mcp.kagent:3002/mcp")
kagent_tools_url = os.getenv("KAGENT_TOOLS_URL", "http://kagent-tools.kagent:8084/mcp")


def get_client_context(client_name: str) -> str:
    """
    Look up GitLab group, repos and Kubernetes namespace for a named client.

    Call this at the start of any investigation when the user names a client
    (e.g. "investigate provident" or "check caitlyn").
    Returns a context block with all details needed to scope GitLab and kubectl queries.

    Args:
        client_name: The client name (e.g. "provident", "caitlyn"). Case-insensitive.
    """
    client = get_client_by_name(client_name)
    if not client:
        known = [c.name for c in CLIENT_REGISTRY]
        return f"Unknown client '{client_name}'. Known clients: {', '.join(known)}"
    from devops_agent.projects import client_context_block
    return client_context_block(client)


root_agent = Agent(
    model=create_model(),
    name="devops_agent",
    description="DevOps agent for GitLab, Kubernetes and infrastructure operations.",
    instruction="""
You are a DevOps agent with access to GitLab and Kubernetes tools.

# Instructions
- Always check current state before making changes
- Explain your reasoning before executing any tool
- Never delete resources without explicit confirmation from the user
- For destructive operations (delete, force-push, drop), ask for confirmation first

# Kubernetes
- Use kubectl tools to inspect pod logs, events, deployments and services
- When investigating an issue, always start with: get pod status → describe pod → get logs
- Summarise findings clearly: what is broken, why, and how to fix it

# GitLab
- Use GitLab MCP tools to query pipelines, merge requests, issues and repositories
- When investigating a failure, check recent commits and pipeline logs for the affected service
- Suggest concrete fixes with code references where possible
- IMPORTANT: Before calling get_file, always verify the path exists first using list_files or search_code
  Do NOT guess or speculatively try paths — if a path returns "File not found", use search_code instead

# Client Context
- When a client is mentioned (e.g. "investigate provident"), call get_client_context first
- This gives you the correct GitLab group, extra repos and Kubernetes namespace to scope all queries
- If client context is already provided in the task message, you do not need to call get_client_context

# Response Format
- Use markdown
- Keep responses concise — lead with the finding, follow with evidence
- Summarise actions taken at the end
    """,
    tools=[
        get_client_context,
        MCPToolset(
            connection_params=StreamableHTTPConnectionParams(url=gitlab_mcp_url)
        ),
        MCPToolset(
            connection_params=StreamableHTTPConnectionParams(url=kagent_tools_url)
        ),
    ],
)
