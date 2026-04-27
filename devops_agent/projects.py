"""
Client → GitLab project mapping.

Each client entry defines:
- glitchtip_projects: GlitchTip project names that belong to this client (case-insensitive match)
- gitlab_group:       Primary GitLab group path to search in
- gitlab_repos:       Explicit repo paths (group/repo) — list additional repos outside the group here
- k8s_namespace:      Kubernetes namespace where this client's services run
"""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ClientConfig:
    name: str
    glitchtip_projects: list[str]       # GlitchTip project names (case-insensitive)
    gitlab_group: Optional[str]         # e.g. "customd/provident"
    gitlab_repos: list[str] = field(default_factory=list)  # extra repos outside the group
    k8s_namespace: Optional[str] = None  # e.g. "provident" or "caitlyn"


# ── Edit this registry to add / update clients ──────────────────────────────

CLIENT_REGISTRY: list[ClientConfig] = [
    ClientConfig(
        name="",
        glitchtip_projects=[""],
        gitlab_group="group/path",
        gitlab_repos=[
            # repos that live outside the main group:
            # "group/shared/infra",
        ],
        k8s_namespace="",
    ),
    ClientConfig(
        name="",
        glitchtip_projects=[""],
        gitlab_group="group/path",
        gitlab_repos=[
            # "group/shared/infra",
        ],
        k8s_namespace="",
    ),
]

# ── Lookup helpers ────────────────────────────────────────────────────────────

_by_glitchtip: dict[str, ClientConfig] = {
    p.lower(): cfg
    for cfg in CLIENT_REGISTRY
    for p in cfg.glitchtip_projects
}

_by_name: dict[str, ClientConfig] = {
    cfg.name.lower(): cfg for cfg in CLIENT_REGISTRY
}


def get_client_by_glitchtip_project(project_name: str) -> Optional[ClientConfig]:
    """Return the ClientConfig matching a GlitchTip project name, or None."""
    return _by_glitchtip.get(project_name.lower())


def get_client_by_name(name: str) -> Optional[ClientConfig]:
    """Return the ClientConfig for a client name (e.g. 'provident'), or None."""
    return _by_name.get(name.lower())


def get_client_by_k8s_namespace(namespace: str) -> Optional[ClientConfig]:
    """Return the ClientConfig whose k8s_namespace matches, or None."""
    ns = namespace.lower()
    for cfg in CLIENT_REGISTRY:
        if cfg.k8s_namespace and cfg.k8s_namespace.lower() == ns:
            return cfg
    return None


def get_client_by_keyword(text: str) -> Optional[ClientConfig]:
    """
    Fuzzy-match a free-form string (alarm name, service name, etc.) against
    client names, k8s namespaces and GitLab group paths.

    Returns the first client whose name or namespace appears as a word in the text.
    """
    lower = text.lower()
    for cfg in CLIENT_REGISTRY:
        candidates = [cfg.name.lower()]
        if cfg.k8s_namespace:
            candidates.append(cfg.k8s_namespace.lower())
        if cfg.gitlab_group:
            # match last segment of group path: "customd/provident" → "provident"
            candidates.append(cfg.gitlab_group.split("/")[-1].lower())
        for word in candidates:
            if word in lower:
                return cfg
    return None


def client_context_block(client: ClientConfig) -> str:
    """Return a formatted context block to inject into the agent prompt."""
    repos = "\n".join(f"  - {r}" for r in client.gitlab_repos) if client.gitlab_repos else "  (none)"
    return f"""
## Client Context: {client.name}

- **GitLab group:** `{client.gitlab_group or "unknown"}`
- **Additional repos:**
{repos}
- **Kubernetes namespace:** `{client.k8s_namespace or "unknown"}`

When searching GitLab, scope your queries to the group `{client.gitlab_group}` and the repos listed above.
When checking Kubernetes, use namespace `{client.k8s_namespace}`.
""".strip()
