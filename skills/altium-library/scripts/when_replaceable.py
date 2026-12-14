"""Probe an existing Windows library file for replace access before a one-shot publish."""
import argparse
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("target", help="本批发布中需替换的已有文件")
    parser.add_argument("--wait-seconds", type=int, default=0)
    parser.add_argument("--run", nargs=argparse.REMAINDER, metavar="COMMAND",
                        help="目标可替换时执行一次既有命令；不指定时只检查")
    args = parser.parse_args()
    if os.name != "nt" or args.wait_seconds < 0 or args.run == []:
        parser.error("需要 Windows、非负等待秒数，以及 --run 后的完整命令（如使用）。")

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    deadline = time.monotonic() + args.wait_seconds
    announced = False
    while True:
        # DELETE access tests rename/replace compatibility. OPEN_EXISTING with no
        # delete-on-close flag leaves the file and the current owner's handle intact.
        handle = create(args.target, 0x10000, 0x7, None, 3, 0, None)
        if handle != ctypes.c_void_p(-1).value:
            if not close(handle):
                raise ctypes.WinError(ctypes.get_last_error())
            break
        error = ctypes.get_last_error()
        if error not in (32, 33):
            print(f"{args.target}: {ctypes.WinError(error)}", file=sys.stderr)
            return 2
        if not announced:
            print(f"目标被占用：{args.target}", file=sys.stderr, flush=True)
            announced = True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print("等待到期，发布命令未启动。解除占用后再运行。", file=sys.stderr)
            return 75
        time.sleep(min(0.5, remaining))

    if args.run is None:
        print(f"当前可申请替换访问：{args.target}")
        return 0
    try:
        return subprocess.run(args.run, check=False).returncode
    except OSError as error:
        print(f"启动发布命令失败：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
