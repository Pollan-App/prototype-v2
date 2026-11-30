"""The command line (spec: *Command line*). Exit codes: 0 success, 1 failure, 2 bad arguments."""

import argparse
import sys


def _parser():
    parser = argparse.ArgumentParser(prog="python -m src", description="Pollan, a LAN polling server.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    commands.add_parser("start", help="start Redis and the server")
    commands.add_parser("seed", help="load the demo data")

    reset = commands.add_parser("reset", help="delete all data")
    reset.add_argument("--yes", action="store_true", help="do not ask for confirmation")

    create_host = commands.add_parser("create-host", help="create the host account")
    create_host.add_argument("email", metavar="EMAIL")
    create_host.add_argument("--first", required=True)
    create_host.add_argument("--last", required=True)

    simulate = commands.add_parser("simulate", help="answer the running session as demo participants")
    simulate.add_argument("--participants", type=int, default=20, metavar="N")

    commands.add_parser("end-session", help="end the running session")
    commands.add_parser("end-server", help="stop the server")
    return parser


def _not_built(args):
    print(f"{args.command} is not built yet", file=sys.stderr)
    return 1


# command -> function(args) -> exit code
_COMMANDS = dict.fromkeys(
    ("start", "seed", "reset", "create-host", "simulate", "end-session", "end-server"), _not_built)


def main(argv) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:  # argparse exits on bad arguments (2) and after --help (0)
        return e.code
    return _COMMANDS[args.command](args)
