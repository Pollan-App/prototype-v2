#!/usr/bin/env python3
"""Pollan database workflow mockup.

    pollan.py init                         start a local Redis server (append-only file on)
    pollan.py close                        stop it
    pollan.py nuke                         delete the SQLite file and all Redis data, to start from zero
    pollan.py seed                         load the fake users and groups
    pollan.py upload FILE.md               save a poll (named after the md's first heading)
    pollan.py serve                        run the web app (students at /, the host at /host)
    pollan.py start "TITLE" --group NAME   start a session from the terminal (the host can also do it in the web app)
    pollan.py simulate [SESSION_ID]        play simulated students in a running session
    pollan.py demo                         init, seed, upload the sample poll and serve, in one go
    pollan.py recover                      end sessions left running by a crash and flush Redis
    pollan.py sessions                     list sessions
    pollan.py export SESSION_ID            write a session's results and attendance CSVs (and --xlsx workbook)
"""
import argparse
import logging
import socket
import sys
import redis
import uvicorn
from pathlib import Path

from pollan import config, db as pdb, store


def make_redis(args):
    r = redis.Redis.from_url(args.redis_url, decode_responses=True)
    try:
        r.ping()
    except redis.exceptions.ConnectionError:
        sys.exit(f"cannot reach Redis at {args.redis_url}; run `pollan.py init` first")
    return r


def lan_address():
    """This machine's address on the local network (no traffic is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "localhost"
    finally:
        s.close()


def cmd_init(args, conn):
    from pollan import redisctl
    print(redisctl.init(args.redis_url))


def cmd_close(args, conn):
    from pollan import redisctl
    running = store.running_session_ids(conn)
    if running and not args.force:
        raise store.PollanError(f"session(s) {', '.join(map(str, running))} still running; end them first, or use "
                                "--force (`pollan.py recover` or the next `serve` will end and flush them)")
    print(redisctl.close(args.redis_url))


def cmd_nuke(args, conn):
    from pollan import redisctl
    redisctl.require_local(args.redis_url)  # refuse a remote server before asking anything
    db_path = Path(args.db)
    files = [db_path, *(db_path.with_name(db_path.name + suffix) for suffix in ("-wal", "-shm"))]
    print(f"this deletes ALL polls, sessions, answers and users in {db_path}, empties the Redis server at "
          f"{args.redis_url} and deletes {config.REDIS_DIR}. Stop `serve` first.")
    if not args.yes:
        try:
            answer = input("type 'nuke' to continue: ").strip()
        except EOFError:  # no terminal to ask on
            answer = ""
        if answer != "nuke":
            print("cancelled (use --yes to skip the question)" if not answer else "cancelled")
            return
    conn.close()
    print(redisctl.nuke(args.redis_url))
    for f in files:
        f.unlink(missing_ok=True)
    print(f"deleted {db_path}; run init, seed and upload to start again")


def cmd_seed(args, conn):
    print("seeded users and groups" if pdb.seed(conn) else "already seeded, nothing changed")


def cmd_upload(args, conn):
    text = Path(args.file).read_text()
    poll_id = store.upload_poll(conn, text, args.creator or store.default_creator(conn))
    row = conn.execute("SELECT title FROM polls WHERE poll_id = ?", (poll_id,)).fetchone()
    n = conn.execute("SELECT COUNT(*) FROM questions WHERE poll_id = ?", (poll_id,)).fetchone()[0]
    print(f"saved poll {row['title']!r} with {n} questions")


def recover(conn, r):
    for sid in store.recover(conn, r):
        print(f"session {sid} was left running; flushed Redis and ended it")


def cmd_recover(args, conn):
    r = make_redis(args)
    recover(conn, r)
    print("nothing to recover" if not store.running_session_ids(conn) else "")


def cmd_serve(args, conn):
    from pollan import web
    r = make_redis(args)
    recover(conn, r)  # boot recovery: a session left running by a crash is flushed and ended
    conn.close()
    ip = lan_address()
    print(f"students: http://{ip}:{args.port}/\nhost:     http://{ip}:{args.port}/host   (host@gmail.com / 67)", flush=True)
    print("press Ctrl+C to stop the server (a running session stays marked running until the next serve or recover)", flush=True)
    try:
        # connected browsers keep websockets open; don't let them hold up shutdown
        uvicorn.run(web.create_app(args.db, r), host=args.host, port=args.port, log_level="warning",
                    timeout_graceful_shutdown=2)
    except KeyboardInterrupt:
        pass
    print("\nserver stopped")


def cmd_demo(args, conn):
    sample = config.ROOT / "test-data" / "PossibleTemplate.md"
    cmd_init(args, conn)
    cmd_seed(args, conn)
    try:
        cmd_upload(argparse.Namespace(file=sample, creator=None), conn)
    except store.PollanError as e:
        print(f"sample poll not uploaded: {e}")
    cmd_serve(args, conn)


def cmd_start(args, conn):
    r = make_redis(args)
    sid = store.start_session(conn, r, args.title, args.group)
    print(f"session {sid} running for group {args.group!r}; the host controls it at /host of `pollan.py serve`")


def cmd_simulate(args, conn):
    from pollan import sim
    r = make_redis(args)
    sid = args.session
    if sid is None:
        running = store.running_session_ids(conn)
        if len(running) != 1:
            raise store.PollanError("give a SESSION_ID: " + (
                f"running sessions are {running}" if running else "no session is running"))
        sid = running[0]
    try:
        sim.run_simulation(conn, r, sid, args.users)
    except KeyboardInterrupt:
        print("\nstopped; the session itself is still running")


def cmd_sessions(args, conn):
    from pollan import stats
    rows = stats.list_sessions(conn)
    if not rows:
        print("no sessions yet")
    for s in rows:
        print(f"{s['session_id']:>4}  {s['status']:<7}  {s['group_name']:<8}  {s['start_time'][:16]}  "
              f"{s['present']}/{s['total']} took part  {s['title']}")


def cmd_export(args, conn):
    from pollan import stats
    if not conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (args.session,)).fetchone():
        raise store.PollanError(f"no session {args.session}")
    both = not (args.results or args.attendance or args.xlsx)
    for path in stats.export_session(conn, args.session, args.out_dir, results=args.results or both,
                                     attendance=args.attendance or both, xlsx=args.xlsx):
        print(f"saved {path}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="pollan.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default=config.DB_PATH, help="SQLite file (default: %(default)s)")
    p.add_argument("--redis-url", default=config.REDIS_URL)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="start a local Redis server with the append-only file on").set_defaults(func=cmd_init)
    cl = sub.add_parser("close", help="stop the local Redis server")
    cl.add_argument("--force", action="store_true", help="stop it even if a session is still running")
    cl.set_defaults(func=cmd_close)
    nk = sub.add_parser("nuke", help="delete the SQLite file and all Redis data")
    nk.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    nk.set_defaults(func=cmd_nuke)
    sub.add_parser("seed").set_defaults(func=cmd_seed)
    up = sub.add_parser("upload")
    up.add_argument("file")
    up.add_argument("--creator", help="creator email (default: the first host)")
    up.set_defaults(func=cmd_upload)
    sv = sub.add_parser("serve", help="run the web app")
    sv.add_argument("--host", default="0.0.0.0", help="address to listen on (default: all, so phones can reach it)")
    sv.add_argument("--port", type=int, default=8000)
    sv.set_defaults(func=cmd_serve)
    dm = sub.add_parser("demo", help="init, seed, upload the sample poll and serve")
    dm.add_argument("--host", default="0.0.0.0", help="address to listen on (default: all, so phones can reach it)")
    dm.add_argument("--port", type=int, default=8000)
    dm.set_defaults(func=cmd_demo)
    st = sub.add_parser("start", help="start a session")
    st.add_argument("title", help="poll title (the md's first heading)")
    st.add_argument("--group", required=True)
    st.set_defaults(func=cmd_start)
    si = sub.add_parser("simulate", help="simulated students for a running session")
    si.add_argument("session", type=int, nargs="?", help="default: the only running session")
    si.add_argument("--users", type=int, default=30, help="how many group members take part")
    si.set_defaults(func=cmd_simulate)
    sub.add_parser("recover", help="end sessions left running by a crash").set_defaults(func=cmd_recover)
    sub.add_parser("sessions", help="list sessions").set_defaults(func=cmd_sessions)
    ex = sub.add_parser("export", help="write CSVs for any session (both unless one is chosen)")
    ex.add_argument("session", type=int)
    ex.add_argument("--results", action="store_true", help="only the results CSV")
    ex.add_argument("--attendance", action="store_true", help="only the attendance CSV")
    ex.add_argument("--out-dir", type=Path, default=config.EXPORT_DIR)
    ex.add_argument("--xlsx", action="store_true", help="the Excel workbook, one sheet per question (on its own, or with the other flags)")
    ex.set_defaults(func=cmd_export)
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    conn = pdb.connect(args.db)
    try:
        args.func(args, conn)
    except (store.PollanError, ValueError, OSError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
