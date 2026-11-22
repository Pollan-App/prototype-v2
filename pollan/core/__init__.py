"""Everything Pollan does, independent of how it is reached: polls, sessions, live answers, storage, results.

The web app (`pollan.api`) and the command line (`pollan.py`) are both thin layers over these modules, and nothing
here imports from either. Modules only import from modules above them in this order:

    errors, config, security, db, keys, qtypes, parser
    polls, flush, sessions, live, flusher
    summary, exports, sim, auth, redisctl
"""
