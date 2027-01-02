import sys

from . import own, practice

if __name__ == "__main__":
    if sys.argv[1:] == ["own"]:
        own.main()
    else:
        practice.main()
