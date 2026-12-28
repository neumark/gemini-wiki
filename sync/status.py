"""Show pending wiki updates and conflicts without printing note bodies or writing."""

import sys

if __package__:
    from .git_to_keep import main
else:
    from git_to_keep import main


if __name__ == "__main__":
    raise SystemExit(main(["--status", *sys.argv[1:]]))
