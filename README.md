# devops_agent Agent

This is a devops_agent agent that can be used to test KAgent BYO agent with ADK.

## Model Configuration

This agent is configured to use the **anthropic** provider with model **au.anthropic.claude-sonnet-4-6**.

## Setup

Initialize a new agent project:

```bash
kagent init adk python devops_agent --model-name au.anthropic.claude-sonnet-4-6 --model-provider Anthropic
kagent add-mcp
```

Create the GitLab MCP credentials secret:

```bash
kubectl create secret generic gitlab-mcp-credentials -n kagent \
  --from-literal=GITLAB_PERSONAL_ACCESS_TOKEN=glpat-* \
  --from-literal=GITLAB_API_URL=https://git.example.com/api/v4
```

## Usage

1. Build and push the agent image to the local registry

```bash
# Build only (no push)
kagent build

# Build and push via kagent CLI
kagent build devops_agent --push

# Build and push via Docker directly
docker build --no-cache -t localhost:5001/devops_agent:latest . && docker push localhost:5001/devops_agent:latest
```

2. Run agent locally

```bash
# Run without deploying
kagent run

# Run from current directory
kagent run .

# Build and run in one step
docker build -t localhost:5001/devops_agent:latest . && kagent run .
```

3. Deploy the agent

```bash
kagent deploy . --env-file .env --dry-run
kagent deploy . --env-file .env

# Deploy a specific image version
kagent deploy . --env-file .env --image "localhost:5001/devops_agent:0.0.2"
```

## Port Forwarding (local development)

```bash
kubectl port-forward svc/kagent-ui 8001:8080 -n kagent
kubectl port-forward -n kagent svc/gitlab-mcp 3002:3002
kubectl port-forward -n kagent svc/kagent-tools 8084:8084
```

## Utilities

```bash
# Get ngrok public URL
curl -s http://localhost:4040/api/tunnels | jq '.tunnels[0].public_url'
```
