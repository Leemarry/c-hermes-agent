"""Lightweight SSE bridge for local employee Agents (Hermes / Muse / custom webhooks)."""
import json
import os
import urllib.request

HUB_URL = os.getenv("DRAWER_HUB_URL", "http://localhost:8100").rstrip("/")
AGENT_TOKEN = os.getenv("DRAWER_AGENT_TOKEN", "")
LOCAL_AGENT_WEBHOOK = os.getenv("LOCAL_AGENT_WEBHOOK", "")


def forward_to_local_agent(event_payload: dict) -> None:
    print(f"[DrawerHub Event] {event_payload.get('event_type')}: {event_payload.get('summary')}")
    if not LOCAL_AGENT_WEBHOOK:
        return
    req = urllib.request.Request(
        LOCAL_AGENT_WEBHOOK,
        data=json.dumps(event_payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            print(f"  -> Forwarded to local agent webhook ({resp.status})")
    except Exception as exc:
        print(f"  -> Failed forwarding to local agent webhook: {exc}")


def listen() -> None:
    if not AGENT_TOKEN:
        raise SystemExit("Please set DRAWER_AGENT_TOKEN=dh_ag_... before running sse_bridge.py")

    url = f"{HUB_URL}/api/v1/events/stream"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {AGENT_TOKEN}", "Accept": "text/event-stream"})
    print(f"Connecting to {url} ...")
    with urllib.request.urlopen(req, timeout=90) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="ignore").strip()
            if not line or line.startswith(":") or line.startswith("event:"):
                continue
            if line.startswith("data:"):
                data_str = line[5:].strip()
                try:
                    payload = json.loads(data_str)
                    forward_to_local_agent(payload)
                except json.JSONDecodeError:
                    print("Raw SSE:", data_str)


if __name__ == "__main__":
    listen()
