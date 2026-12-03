# FastAPI WebSocket resume after a redeploy

Guide: [How to deploy FastAPI WebSockets that recover after a restart](https://gregale.dev/articles/fastapi-websocket-reconnect-after-redeploy).

A synthetic job-progress screen that follows a FastAPI WebSocket. PostgreSQL
keeps the event history and the browser remembers the last event it applied.
Disconnect the socket, write two events, and reconnect after a new release
to read only the missing events.

## Run locally

Use Python 3.12 and a disposable PostgreSQL database. Run the migration with
a database owner locally; in production use a separate migration role.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt -r requirements-test.txt
export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/ws_demo
export MIGRATION_DATABASE_URL="$DATABASE_URL"
export DEMO_WRITE_KEY="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
python migrate.py
uvicorn app:app --port 8080
```

With the same environment in another terminal, run
`python probe.py start replay-state.json`. It prints the result and saves
the job ID and last received sequence in the state file. Re-start the server
with `DEMO_VERSION=v2 uvicorn app:app --port 8080`, leaving the database
running. Run `python probe.py finish replay-state.json` to verify replay.
To try the UI, open `http://localhost:8080` and follow the job ID in
`replay-state.json`. The Disconnect button pauses reconnects; press Follow
again to resume.

## Try it on Gregale

Use a new disposable name and an account that supports managed PostgreSQL.
The configured release command expects a migration binding. To create the
first app, deploy a scratch copy with only the `hosting` section in
`gregale.yaml`; don't remove the release command from later versions.

1. Put `DEMO_WRITE_KEY` in a chmod-0600 environment file outside the source
   tree. Deploy the scratch copy with
   `gregale deploy --name YOUR_APP --path PATH_TO_SCRATCH_COPY --source=worktree --require-authn --secrets-file PATH_TO_PRIVATE_ENV`.
2. Preview `gregale add postgres --app YOUR_APP --with-migrations --dry-run`;
   apply it without `--dry-run`. This attaches separate read/write and
   release-only migration credentials. Leave the app private.
3. Run `gregale app YOUR_APP --websocket-enabled`, then deploy the original
   source with both sections of `gregale.yaml` intact. Wait for the release
   to finish and run the probe's start step.
4. Change only `ENV DEMO_VERSION=v1` to `ENV DEMO_VERSION=v2` in the
   Dockerfile and deploy it to the same app. Run the finish step through the
   stable app URL, not a candidate URL. The probe needs `DEMO_BASE_URL`,
   `DEMO_WRITE_KEY` and a credential allowed to invoke this test app as
   `DEMO_INVOKE_TOKEN`. Keep that credential server-side.

See [Gregale networking and WebSockets](https://gregale.dev/docs/networking#public-websockets)
and [managed PostgreSQL](https://gregale.dev/docs/postgres).

## What this guarantees (and what it doesn't)

The producer supplies a stable event UUID per write. The server locks the job
row before assigning its next sequence, so there is no gap where a higher
sequence can commit before a lower one. Duplicate writes return the original
sequence; a different payload under the same ID is rejected. The client
applies increasing sequences and reconnects with the last one applied.
This is application-level replay, not an exactly-once WebSocket transport.

This demo has a single durable stream per job, browser memory for the
cursor, and no public write interface. A production app should enforce
per-user job access before the handshake, apply rate and retention limits,
and offer a fresh snapshot when the requested cursor is older than retained
history. Use a wakeup signal or managed realtime for larger fan-out instead
of polling Postgres for every connection. Do not use the demo for customer
data or expose its write key to a browser.
