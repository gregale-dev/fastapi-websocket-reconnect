"""Read-only cursor checks plus synthetic writes on a disposable app."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
from websockets.asyncio.client import connect

base = os.environ.get("DEMO_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
token = os.environ.get("DEMO_INVOKE_TOKEN")
auth = {"Authorization": f"Bearer {token}"} if token else {}
write = {**auth, "X-Demo-Write-Key": os.environ["DEMO_WRITE_KEY"]}
ws_base = ("wss://" if base.startswith("https://") else "ws://") + base.split("://", 1)[1]


async def read(job, after, count):
    url = f"{ws_base}/jobs/{job}/stream?after={after}"
    async with connect(url, additional_headers=auth or None, open_timeout=12) as ws:
        async with asyncio.timeout(12):
            hello = json.loads(await ws.recv())
            assert hello["kind"] == "hello", hello
            events = []
            while len(events) < count:
                msg = json.loads(await ws.recv())
                if msg["kind"] == "event":
                    events.append((msg["sequence"], msg["progress"]))
            return hello["release"], events


def event(client, job, progress, event_id=None):
    endpoint = f"{base}/jobs/{job}/events"
    payload = {"event_id": str(event_id or uuid4()), "progress": progress}
    response = client.post(endpoint, json=payload, headers=write)
    response.raise_for_status()
    return response.json()["sequence"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["start", "finish"])
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    with httpx.Client(timeout=15) as client:
        if args.step == "start":
            job = str(uuid4())
            assert event(client, job, 10) == 1
            assert asyncio.run(read(job, 0, 1)) == ("v1", [(1, 10)])
            # read() has closed the connection. Now create events while offline.
            repeat = uuid4()
            assert event(client, job, 30, repeat) == 2
            assert event(client, job, 30, repeat) == 2
            assert event(client, job, 60) == 3
            args.state.write_text(json.dumps({"job": job, "after": 1}) + "\n")
            print("v1 served sequence 1; sequences 2 and 3 committed offline; repeat write kept sequence 2.")
        else:
            state = json.loads(args.state.read_text())
            job = state["job"]
            checked = asyncio.run(read(job, state["after"], 2))
            assert checked == ("v2", [(2, 30), (3, 60)]), checked
            assert event(client, job, 90) == 4
            checked = asyncio.run(read(job, 3, 1))
            assert checked == ("v2", [(4, 90)]), checked
            print("v2 replayed exactly sequences 2 and 3; reconnect from cursor 3 returned only sequence 4.")


if __name__ == "__main__":
    main()
