import sys

if __name__ == "__main__":
    if "--worker" in sys.argv:
        if sys.stdin is None:
            import ctypes
            import msvcrt
            import os

            handle = ctypes.windll.kernel32.GetStdHandle(-10)
            sys.stdin = open(
                msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "r", encoding="utf-8"
            )
        from forma.engine import main
    else:
        from forma.ui import main
    main()
