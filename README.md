# devops_agent Agent

This is a devops_agent agent that can be used to test KAgent BYO agent with ADK.

```bash
kagent init adk python devops_agent --model-name au.anthropic.claude-sonnet-4-6 --model-provider Anthropic
```

## Model Configuration

This agent is configured to use the **anthropic** provider with model **au.anthropic.claude-sonnet-4-6**.

## Usage

1. Build the agent image and push it to the local registry using the KAgent CLI

```bash
kagent build devops_agent --push
kagent build
docker build --no-cache -t localhost:5001/devops_agent:latest . && docker push localhost:5001/devops_agent:latest
```

2. Run agent locally
```bash
kagent run
```

3. Deploy the agent

```bash
kagent deploy . --env-file .env --dry-run
kagent deploy . --env-file .env
```
