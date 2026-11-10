#!/usr/bin/env python3
"""Pollan database mockup. Run `pollan.py COMMAND --help` for a command's options; `demo` does everything."""
import argparse
import logging
import socket
import sys
from contextlib import closing
from pathlib import Path

import redis
import uvicorn

from pollan import config, db as pdb, redisctl, sim, stats, store, web
from pollan.errors import PollanError


def make_redis(args):
    r = redis.Redis.from_url(args.redis_url, decode_responses=True)
    try:
        r.ping()
    except redis.exceptions.ConnectionError:
        sys.exit(f"cannot reach Redis at {args.redis_url}; run `pollan.py init` first")
    return r


def open_db(args):
    """The SQLite connection for commands that need one (created with its schema if missing)."""
    return closing(pdb.connect(args.db))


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


def end_left_running(conn, r):
    """Boot recovery: flush and end every session a crash left running."""
    for sid in store.recover(conn, r):
        print(f"session {sid} was left running; flushed Redis and ended it")


def upload_file(conn, file, creator):
    poll_id = store.upload_poll(conn, Path(file).read_text(), creator or store.default_creator(conn))
    title = conn.execute("SELECT title FROM polls WHERE poll_id = ?", (poll_id,)).fetchone()[0]
    n = conn.execute("SELECT COUNT(*) FROM questions WHERE poll_id = ?", (poll_id,)).fetchone()[0]
    print(f"saved poll {title!r} with {n} questions")


# --- commands (each takes the parsed args) -------------------------------------------------

def cmd_init(args):
    print(redisctl.init(args.redis_url))


def cmd_close(args):
    if Path(args.db).exists():
        with closing(pdb.connect(args.db, init=False)) as conn:
            running = store.running_session_ids(conn)
        if running and not args.force:
            raise PollanError(f"session(s) {', '.join(map(str, running))} still running; end them first, or "
                                    "use --force (`pollan.py recover` or the next `serve` will end and flush them)")
    print(redisctl.close(args.redis_url))


def cmd_nuke(args):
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
    print(redisctl.nuke(args.redis_url))
    for f in files:
        f.unlink(missing_ok=True)
    print(f"deleted {db_path}; run init, seed and upload to start again")


def cmd_seed(args):
    with open_db(args) as conn:
        print("seeded users and groups" if pdb.seed(conn) else "already seeded, nothing changed")


def cmd_upload(args):
    with open_db(args) as conn:
        upload_file(conn, args.file, args.creator)


def cmd_recover(args):
    r = make_redis(args)
    with open_db(args) as conn:
        end_left_running(conn, r)
        print("nothing to recover" if not store.running_session_ids(conn) else "")


def cmd_serve(args):
    r = make_redis(args)
    with open_db(args) as conn:
        end_left_running(conn, r)  # boot recovery: a session left running by a crash is flushed and ended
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


def cmd_demo(args):
    cmd_init(args)
    cmd_seed(args)
    with open_db(args) as conn:
        try:
            upload_file(conn, config.SEED_DIR / "sample_poll.md", None)
        except PollanError as e:
            print(f"sample poll not uploaded: {e}")
    cmd_serve(args)


def cmd_start(args):
    r = make_redis(args)
    with open_db(args) as conn:
        sid = store.start_session(conn, r, store.poll_id_by_title(conn, args.title), args.group)
    print(f"session {sid} running for group {args.group!r}; the host controls it at /host of `pollan.py serve`")


def cmd_simulate(args):
    r = make_redis(args)
    with open_db(args) as conn:
        sid = args.session
        if sid is None:
            running = store.running_session_ids(conn)
            if len(running) != 1:
                raise PollanError("give a SESSION_ID: " + (
                    f"running sessions are {running}" if running else "no session is running"))
            sid = running[0]
        try:
            sim.run_simulation(conn, r, sid, args.users)
        except KeyboardInterrupt:
            print("\nstopped; the session itself is still running")


def cmd_sessions(args):
    with open_db(args) as conn:
        rows = stats.list_sessions(conn)
    if not rows:
        print("no sessions yet")
    for s in rows:
        print(f"{s['session_id']:>4}  {s['status']:<7}  {s['group_name']:<8}  {s['start_time'][:16]}  "
              f"{s['present']}/{s['total']} took part  {s['title']}")


def cmd_export(args):
    with open_db(args) as conn:
        if not conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (args.session,)).fetchone():
            raise PollanError(f"no session {args.session}")
        both = not (args.results or args.attendance or args.xlsx)
        for path in stats.export_session(conn, args.session, args.out_dir, results=args.results or both,
                                         attendance=args.attendance or both, xlsx=args.xlsx):
            print(f"saved {path}")


# --- argument parsing ----------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(prog="pollan.py", description=__doc__)
    p.add_argument("--db", default=config.DB_PATH, help="SQLite file (default: %(default)s)")
    p.add_argument("--redis-url", default=config.REDIS_URL)
    sub = p.add_subparsers(dest="command", metavar="COMMAND", required=True)

    def command(name, func, help, **kw):
        sp = sub.add_parser(name, help=help, description=help, **kw)
        sp.set_defaults(func=func)
        return sp

    listen = argparse.ArgumentParser(add_help=False)  # shared by serve and demo
    listen.add_argument("--host", default="0.0.0.0", help="address to listen on (default: all, so phones can reach it)")
    listen.add_argument("--port", type=int, default=8000)

    command("init", cmd_init, "start a local Redis server with the append-only file on")
    cl = command("close", cmd_close, "stop the local Redis server")
    cl.add_argument("--force", action="store_true", help="stop it even if a session is still running")
    nk = command("nuke", cmd_nuke, "delete the SQLite file and all Redis data")
    nk.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    command("seed", cmd_seed, "load the fake users and groups")
    up = command("upload", cmd_upload, "save a poll from a markdown file (named after its first heading)")
    up.add_argument("file")
    up.add_argument("--creator", help="creator email (default: the first host)")
    command("serve", cmd_serve, "run the web app: students at /, the host at /host", parents=[listen])
    command("demo", cmd_demo, "init, seed, upload the sample poll and serve", parents=[listen])
    st = command("start", cmd_start, "start a session from the terminal")
    st.add_argument("title", help="poll title (the md's first heading)")
    st.add_argument("--group", required=True)
    si = command("simulate", cmd_simulate, "play simulated students in a running session")
    si.add_argument("session", type=int, nargs="?", help="default: the only running session")
    si.add_argument("--users", type=int, default=30, help="how many group members take part")
    command("recover", cmd_recover, "end sessions left running by a crash and flush Redis")
    command("sessions", cmd_sessions, "list sessions")
    ex = command("export", cmd_export, "write a session's CSVs (both unless one is chosen) and/or workbook")
    ex.add_argument("session", type=int)
    ex.add_argument("--results", action="store_true", help="only the results CSV")
    ex.add_argument("--attendance", action="store_true", help="only the attendance CSV")
    ex.add_argument("--out-dir", type=Path, default=config.EXPORT_DIR)
    ex.add_argument("--xlsx", action="store_true", help="the Excel workbook, one sheet per question (on its own, or with the other flags)")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        args.func(args)
    except (PollanError, ValueError, OSError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
