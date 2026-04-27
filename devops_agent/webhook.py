"""
Webhook adapter for the devops_agent.

Receives alert payloads from multiple sources and forwards them to the local
devops_agent as A2A tasks for automated investigation.

Supported sources:
  POST /webhook/glitchtip     — GlitchTip (Sentry-compatible) error alerts
  POST /webhook/cloudwatch    — AWS CloudWatch Alarms via SNS HTTP subscription
  POST /webhook/alertmanager  — Prometheus AlertManager webhooks
  POST /webhook/pagerduty     — PagerDuty incident webhooks (v2 and v3)
  POST /debug/{client_name}   — Manual investigation trigger

Run via docker-compose or directly:
    uvicorn devops_agent.webhook:app --host 0.0.0.0 --port 8001
"""

import asyncio
import json
import logging
import os
import uuid

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from devops_agent.projects import (
    client_context_block,
    get_client_by_glitchtip_project,
    get_client_by_k8s_namespace,
    get_client_by_keyword,
    get_client_by_name,
    CLIENT_REGISTRY,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="GlitchTip Webhook Adapter")

# devops_agent A2A endpoint (docker-compose service name resolves inside docker network)
AGENT_URL = os.getenv("AGENT_URL", "http://devops_agent:8080")
_AGENT_READY = False


async def _wait_for_agent(client: httpx.AsyncClient, retries: int = 10, delay: float = 2.0) -> bool:
    """Return True if the agent health endpoint responds OK."""
    for attempt in range(1, retries + 1):
        try:
            resp = await client.get(f"{AGENT_URL}/health", timeout=5.0)
            if resp.status_code == 200:
                logger.info("Agent is ready at %s", AGENT_URL)
                return True
            logger.warning("Agent health check attempt %d/%d: HTTP %s", attempt, retries, resp.status_code)
        except httpx.RequestError as e:
            logger.warning("Agent health check attempt %d/%d: %s", attempt, retries, e)
        await asyncio.sleep(delay)
    return False


async def _submit_to_agent(task_text: str) -> dict:
    """
    Submit a task to the devops_agent via A2A JSON-RPC 2.0 message/send.

    Returns the response dict ``{"message_id": ..., "context_id": ...}``
    or raises HTTPException on failure.
    """
    message_id = str(uuid.uuid4())
    context_id = str(uuid.uuid4())

    a2a_payload = {
        "jsonrpc": "2.0",
        "id": message_id,
        "method": "message/send",
        "params": {
            "message": {
                "role": "user",
                "parts": [{"kind": "text", "text": task_text}],
                "messageId": message_id,
                "contextId": context_id,
            }
        },
    }

    logger.info("Submitting A2A task (message_id=%s, context_id=%s)", message_id, context_id)

    async with httpx.AsyncClient() as http:
        ready = await _wait_for_agent(http)
        if not ready:
            logger.error("Agent at %s did not become ready in time", AGENT_URL)
            raise HTTPException(status_code=503, detail=f"Agent at {AGENT_URL} is not reachable")

        try:
            resp = await http.post(
                f"{AGENT_URL}/",
                json=a2a_payload,
                headers={"Content-Type": "application/json"},
                timeout=60.0,
            )
            logger.info("Agent response: HTTP %s — %s", resp.status_code, resp.text[:500])
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            logger.error("Agent returned error: HTTP %s — %s", e.response.status_code, e.response.text)
            raise HTTPException(status_code=502, detail=f"Agent returned {e.response.status_code}: {e.response.text[:200]}")
        except httpx.RequestError as e:
            logger.error("Could not reach agent at %s: %s", AGENT_URL, e)
            raise HTTPException(status_code=503, detail=f"Agent unreachable at {AGENT_URL}: {e}")

    return {"message_id": message_id, "context_id": context_id}


async def health():
    return {"status": "ok"}


@app.post("/webhook/glitchtip")
async def handle_glitchtip(request: Request):
    """Receive a GlitchTip webhook and submit it to the devops_agent as an A2A task."""
    payload = await request.json()

    logger.info("Received GlitchTip webhook payload:\n%s", json.dumps(payload, indent=2))

    # GlitchTip sends a Slack-compatible payload with attachments + sections
    attachment = (payload.get("attachments") or [{}])[0]
    section = (payload.get("sections") or [{}])[0]

    error_title = attachment.get("title", "Unknown error")
    issue_url = attachment.get("title_link", "")

    # Fields are a list of {title, value} pairs inside the attachment
    fields = {f["title"]: f["value"] for f in attachment.get("fields", []) if "title" in f}
    project = fields.get("Project", "")
    environment = fields.get("Environment", "production")
    release = fields.get("Release", "")

    # sections[0].activitySubtitle contains the markdown issue link
    activity_subtitle = section.get("activitySubtitle", "")

    # Enrich with client context from project registry
    client = get_client_by_glitchtip_project(project)
    client_section = ("\n" + client_context_block(client)) if client else ""
    if client:
        logger.info("Mapped GlitchTip project '%s' to client '%s'", project, client.name)
    else:
        logger.warning("No client mapping found for GlitchTip project '%s'", project)

    task_text = f"""## GlitchTip Error Alert

**Project:** {project}
**Environment:** {environment}
**Level:** error
**Error:** {error_title}
**Release/Commit:** {release}
**Issue URL:** {issue_url}
{f"**Details:** {activity_subtitle}" if activity_subtitle else ""}
{client_section}

Investigate this error:
1. Use kubectl to check pod logs and events for the affected service
2. If a commit hash is provided ({release[:12] if release else "N/A"}), search GitLab for that commit and inspect the diff
3. Identify the root cause and suggest a concrete fix

Do NOT create any issues or MRs yet — report findings only.
"""

    result = await _submit_to_agent(task_text)
    logger.info("Successfully submitted GlitchTip alert: context_id=%s", result["context_id"])
    return JSONResponse(status_code=202, content={"status": "accepted", **result})


@app.get("/clients")
async def list_clients():
    """List all known clients and their GitLab mappings."""
    return [
        {
            "name": c.name,
            "glitchtip_projects": c.glitchtip_projects,
            "gitlab_group": c.gitlab_group,
            "gitlab_repos": c.gitlab_repos,
            "k8s_namespace": c.k8s_namespace,
        }
        for c in CLIENT_REGISTRY
    ]


@app.post("/debug/{client_name}")
async def start_debug_session(client_name: str, request: Request):
    """
    Manually start a debugging session for a client.

    POST /debug/provident
    Body (optional JSON):
    {
        "issue": "describe the incident or paste an error message",
        "environment": "production"   // optional, default: production
    }
    """
    client = get_client_by_name(client_name)
    if not client:
        known = [c.name for c in CLIENT_REGISTRY]
        raise HTTPException(status_code=404, detail=f"Unknown client '{client_name}'. Known: {known}")

    body = {}
    try:
        body = await request.json()
    except Exception:
        pass

    issue = body.get("issue", "Investigate recent errors and current health of this client's services.")
    environment = body.get("environment", "production")

    task_text = f"""## Manual Incident Investigation: {client.name}

**Environment:** {environment}
**Requested by:** operator

{client_context_block(client)}

**Task:**
{issue}

Investigation steps:
1. Check Kubernetes pod health and recent logs in namespace `{client.k8s_namespace}`
2. Check recent GitLab pipeline failures in group `{client.gitlab_group}`
3. Look for recent commits or MRs that could be related
4. Summarise findings: what is unhealthy, likely cause, suggested fix

Do NOT create any issues or MRs yet — report findings only.
"""

    logger.info("Starting manual debug session for client '%s'", client.name)
    result = await _submit_to_agent(task_text)
    return JSONResponse(
        status_code=202,
        content={"status": "started", "client": client.name, **result},
    )


# ── CloudWatch / SNS ──────────────────────────────────────────────────────────

@app.post("/webhook/cloudwatch")
async def handle_cloudwatch(request: Request):
    """
    Receive an AWS CloudWatch Alarm notification delivered via SNS HTTP subscription.

    SNS sends either a SubscriptionConfirmation (which we auto-confirm) or a
    Notification wrapping the CloudWatch alarm state-change JSON.

    Configure SNS → HTTP endpoint:
      URL: https://<ngrok-domain>/webhook/cloudwatch
      Protocol: HTTPS
    """
    body = await request.body()
    try:
        envelope = json.loads(body)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON: {e}")

    msg_type = request.headers.get("x-amz-sns-message-type", envelope.get("Type", ""))

    # Auto-confirm SNS subscription
    if msg_type == "SubscriptionConfirmation":
        confirm_url = envelope.get("SubscribeURL")
        if confirm_url:
            async with httpx.AsyncClient() as http:
                await http.get(confirm_url)
            logger.info("Confirmed SNS subscription: %s", confirm_url)
        return JSONResponse(content={"status": "confirmed"})

    if msg_type != "Notification":
        logger.warning("Ignoring SNS message type: %s", msg_type)
        return JSONResponse(content={"status": "ignored"})

    # Unwrap the CloudWatch alarm JSON from the SNS message
    try:
        alarm = json.loads(envelope.get("Message", "{}"))
    except json.JSONDecodeError:
        alarm = {}

    alarm_name = alarm.get("AlarmName", envelope.get("Subject", "Unknown alarm"))
    alarm_desc = alarm.get("AlarmDescription", "")
    new_state = alarm.get("NewStateValue", "ALARM")
    old_state = alarm.get("OldStateValue", "")
    reason = alarm.get("NewStateReason", "")
    region = alarm.get("AWSAccountId", "")
    namespace = alarm.get("Trigger", {}).get("Namespace", "")
    metric_name = alarm.get("Trigger", {}).get("MetricName", "")
    dimensions = alarm.get("Trigger", {}).get("Dimensions", [])
    dimensions_str = ", ".join(f"{d['name']}={d['value']}" for d in dimensions) if dimensions else "N/A"

    # Only act on ALARM state transitions (ignore OK / INSUFFICIENT_DATA recoveries)
    if new_state != "ALARM":
        logger.info("Ignoring CloudWatch alarm '%s' in state '%s'", alarm_name, new_state)
        return JSONResponse(content={"status": "ignored", "reason": f"state={new_state}"})

    # Best-effort client lookup from alarm name / dimensions
    search_text = f"{alarm_name} {dimensions_str} {alarm_desc}"
    client = get_client_by_keyword(search_text)
    client_section = ("\n" + client_context_block(client)) if client else ""
    if client:
        logger.info("Mapped CloudWatch alarm '%s' to client '%s'", alarm_name, client.name)
    else:
        logger.warning("No client mapping for CloudWatch alarm '%s'", alarm_name)

    task_text = f"""## CloudWatch Alarm: {alarm_name}

**State:** {new_state} (was {old_state})
**Metric:** {namespace}/{metric_name}
**Dimensions:** {dimensions_str}
**Region:** {region}
**Alarm description:** {alarm_desc}
**Reason:** {reason}
{client_section}

Investigate this CloudWatch alarm:
1. Use kubectl to check pod health and recent logs for the affected service
2. Check recent GitLab pipeline activity that may have caused this
3. Identify the root cause and suggest a concrete fix

Do NOT create any issues or MRs yet — report findings only.
"""

    result = await _submit_to_agent(task_text)
    logger.info("Submitted CloudWatch alarm '%s': context_id=%s", alarm_name, result["context_id"])
    return JSONResponse(status_code=202, content={"status": "accepted", **result})


# ── Prometheus AlertManager ───────────────────────────────────────────────────

@app.post("/webhook/alertmanager")
async def handle_alertmanager(request: Request):
    """
    Receive a Prometheus AlertManager webhook notification.

    Configure in alertmanager.yml:
      receivers:
        - name: devops-agent
          webhook_configs:
            - url: https://<ngrok-domain>/webhook/alertmanager
              send_resolved: false
    """
    payload = await request.json()
    logger.info("Received AlertManager payload:\n%s", json.dumps(payload, indent=2))

    status = payload.get("status", "firing")
    if status != "firing":
        logger.info("Ignoring AlertManager notification with status '%s'", status)
        return JSONResponse(content={"status": "ignored", "reason": f"status={status}"})

    alerts = payload.get("alerts", [])
    if not alerts:
        return JSONResponse(content={"status": "ignored", "reason": "no alerts"})

    # Process each firing alert individually so the agent gets a focused task per alert
    submitted = []
    for alert in alerts:
        labels = alert.get("labels", {})
        annotations = alert.get("annotations", {})

        alert_name = labels.get("alertname", "Unknown alert")
        severity = labels.get("severity", "unknown")
        namespace = labels.get("namespace", "")
        service = labels.get("service", labels.get("job", ""))
        summary = annotations.get("summary", "")
        description = annotations.get("description", "")
        runbook = annotations.get("runbook_url", annotations.get("runbook", ""))
        starts_at = alert.get("startsAt", "")

        # Look up client by k8s namespace first, then by keyword match
        client = (
            get_client_by_k8s_namespace(namespace) if namespace
            else get_client_by_keyword(f"{alert_name} {service} {namespace}")
        )
        client_section = ("\n" + client_context_block(client)) if client else ""
        if client:
            logger.info("Mapped alert '%s' to client '%s'", alert_name, client.name)

        labels_str = "\n".join(f"  - **{k}:** {v}" for k, v in sorted(labels.items()))

        task_text = f"""## Prometheus Alert: {alert_name}

**Severity:** {severity}
**Namespace:** {namespace or "N/A"}
**Service:** {service or "N/A"}
**Started:** {starts_at}
**Summary:** {summary}
**Description:** {description}
{f"**Runbook:** {runbook}" if runbook else ""}

**Labels:**
{labels_str}
{client_section}

Investigate this alert:
1. Use kubectl to check pod health, events and recent logs in namespace `{namespace or "the relevant namespace"}`
2. Check recent GitLab pipeline activity for the affected service
3. Identify the root cause and suggest a concrete fix
{f"4. Check the runbook for additional context: {runbook}" if runbook else ""}

Do NOT create any issues or MRs yet — report findings only.
"""

        result = await _submit_to_agent(task_text)
        logger.info("Submitted alert '%s': context_id=%s", alert_name, result["context_id"])
        submitted.append({"alert": alert_name, **result})

    return JSONResponse(status_code=202, content={"status": "accepted", "submitted": submitted})


# ── PagerDuty ─────────────────────────────────────────────────────────────────

@app.post("/webhook/pagerduty")
async def handle_pagerduty(request: Request):
    """
    Receive a PagerDuty webhook (v2 or v3 event format).

    Configure in PagerDuty:
      Service → Integrations → Generic Webhooks (v3)
      URL: https://<ngrok-domain>/webhook/pagerduty
      Events: incident.triggered, incident.acknowledged (optional)

    For v2 webhooks the payload is ``{"messages": [...]}``
    For v3 webhooks the payload is ``{"event": {...}}``
    """
    payload = await request.json()
    logger.info("Received PagerDuty payload:\n%s", json.dumps(payload, indent=2))

    # Normalise v2 and v3 into a list of (event_type, incident_dict) tuples
    events: list[tuple[str, dict]] = []

    if "event" in payload:
        # v3 single-event wrapper
        ev = payload["event"]
        events.append((ev.get("event_type", ""), ev.get("data", {})))
    elif "messages" in payload:
        # v2 messages array
        for msg in payload["messages"]:
            events.append((msg.get("event", ""), msg.get("incident", {})))
    else:
        return JSONResponse(content={"status": "ignored", "reason": "unrecognised payload format"})

    submitted = []
    for event_type, incident in events:
        # Only act on newly triggered incidents
        if not event_type.endswith(("triggered", "trigger")):
            logger.info("Ignoring PagerDuty event type '%s'", event_type)
            continue

        incident_id = incident.get("id", incident.get("incident_number", "N/A"))
        title = incident.get("title", incident.get("summary", "Unknown incident"))
        urgency = incident.get("urgency", "high")
        html_url = incident.get("html_url", "")
        status = incident.get("status", "triggered")

        # Service info
        service = incident.get("service", {})
        service_name = service.get("name", "") if isinstance(service, dict) else str(service)
        service_summary = service.get("summary", service_name) if isinstance(service, dict) else service_name

        # Body / details (v3 puts description here)
        body = incident.get("body", {})
        details = body.get("details", "") if isinstance(body, dict) else str(body)

        # Try to find a client from service name or title
        client = get_client_by_keyword(f"{service_name} {title} {details}")
        client_section = ("\n" + client_context_block(client)) if client else ""
        if client:
            logger.info("Mapped PagerDuty incident '%s' to client '%s'", incident_id, client.name)

        task_text = f"""## PagerDuty Incident: {title}

**Incident ID:** {incident_id}
**Status:** {status}
**Urgency:** {urgency}
**Service:** {service_summary}
**URL:** {html_url}
{f"**Details:** {details}" if details else ""}
{client_section}

Investigate this incident:
1. Use kubectl to check pod health, events and recent logs for the affected service
2. Check recent GitLab pipeline activity and commits that may have caused this
3. Identify the root cause and suggest a concrete fix with specific code references

Do NOT create any issues or MRs yet — report findings only.
"""

        result = await _submit_to_agent(task_text)
        logger.info("Submitted PagerDuty incident '%s': context_id=%s", incident_id, result["context_id"])
        submitted.append({"incident_id": str(incident_id), **result})

    if not submitted:
        return JSONResponse(content={"status": "ignored", "reason": "no triggered incidents"})

    return JSONResponse(status_code=202, content={"status": "accepted", "submitted": submitted})

