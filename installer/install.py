"""Windows one-click installer. No arguments opens the Chinese graphical wizard."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from profiles import CLIENTS, SOURCE, default_root
from setup_service import RECORD, execute, message


def main(argv):
    default = SOURCE if (SOURCE / RECORD).is_file() else default_root()
    if not argv:
        from wizard import show
        return show(default)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--agents", help="comma-separated names: " + ", ".join(CLIENTS))
    parser.add_argument("--root", type=Path, default=default, help="permanent service directory")
    parser.add_argument("--ide", type=Path, help="Studio installation or IDE directory (default: auto)")
    parser.add_argument("--profile-root", type=Path, help="isolated user profile for testing, overrides client paths")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", dest="mode", action="store_const", const="dry-run",
                       help="check conflicts without installing or editing client files")
    modes.add_argument("--check", dest="mode", action="store_const", const="check",
                       help="check an existing installation and run a live stdio probe")
    modes.add_argument("--undo", dest="mode", action="store_const", const="undo",
                       help="revert the latest changed batch of client files only")
    parser.set_defaults(mode="install")
    opts = parser.parse_args(argv)
    if not opts.agents and opts.mode != "undo":
        parser.error("choose --agents or run install.cmd with no arguments")
    names = [name.lower().strip() for name in opts.agents.split(",")] if opts.agents else []
    try:
        result = execute(opts.mode, names, opts.root, opts.ide, opts.profile_root,
                         emit=lambda text: print(text, file=sys.stderr, flush=True))
    except Exception as error:
        print(json.dumps({"ok": False, "error": message(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    for output in (sys.stdout, sys.stderr):
        if output and hasattr(output, "reconfigure"):
            output.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main(sys.argv[1:]))
