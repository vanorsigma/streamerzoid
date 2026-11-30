# Pitch Mic Feeder

Captures the default microphone and streams the detected pitch as newline-delimited numbers over HTTP/2.

```bash
cd pitchmicfeeder
cargo run
curl --http2-prior-knowledge -N http://127.0.0.1:3000/pitch
```

Each line is the detected frequency in Hz. `PITCHMICFEEDER_PORT` overrides the port (default `3000`).

Logs are also published to Captain's WebSocket bus at `ws://localhost:3001/senders`.
