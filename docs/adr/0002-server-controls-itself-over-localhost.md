# The server stops itself over HTTP; no pid file

`end-session` and `end-server` on the command line are thin clients. They call host-only endpoints on the running server (`POST /sessions/current/end`, `POST /server/stop`). Requests to these two endpoints, and only these, skip the login when they come from the loopback address, because only someone on the machine itself can make them. Behind nginx, the loopback address is the real client address as nginx forwards it in `X-Forwarded-For`, and only 127.0.0.1 is trusted to forward; a proxy that does not send the header would make every request look local (spec: *Deployment assumptions*). The same endpoints serve the host's buttons in the web interface. Ctrl+C in the `start` terminal runs the same graceful shutdown.

**Why:** a pid file and signals are POSIX-shaped and behave differently on Windows. Calling the server works the same on every OS, and the logic lives once, in the server. The web interface needs these endpoints anyway.

**Consequence:** Redis has no pid file either. Either it is managed outside Pollan (the default: `start` uses the Redis already running on `redis_port` and leaves it running), or `start --start-redis` runs it as a child and stops it during shutdown. Redis does not run natively on Windows (it needs WSL or similar), so Windows is a convenience, not a target.
