"""Lets only one program at a time use the GPU. Other programs wait for their turn."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

POLL_SECONDS = 1
EXIT_TIMEOUT = 75
# Child processes get this variable, so they know that their parent already has the lock.
TOKEN_VARIABLE = "GPU_LOCK_TOKEN"

# The operating system holds the lock. It frees the lock when the program ends,
# even after a crash, so nobody has to clean up.
if os.name == "nt":
    import msvcrt

    def lock_file(file):
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)

    def unlock_file(file):
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def lock_file(file):
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def unlock_file(file):
        fcntl.flock(file, fcntl.LOCK_UN)


def lock_path():
    return Path(os.environ.get("GPU_LOCK_FILE") or Path.home() / ".gpu-lock")


def owner_path():
    # A separate file, because Windows does not let others read a locked one.
    return Path(f"{lock_path()}.json")


def try_lock():
    """Returns the open lock file, or None if another program has the lock."""
    file = open(lock_path(), "a+b")
    # status() takes the lock for a moment to test it, so one failed try proves nothing.
    for _ in range(3):
        try:
            lock_file(file)
            return file
        except (BlockingIOError, PermissionError):
            time.sleep(0.05)
    file.close()
    return None


def read_owner():
    try:
        return json.loads(owner_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def describe_owner(owner):
    if not owner:
        return "an unknown program"
    seconds = int(time.time() - owner["since"])
    minutes = seconds // 60
    duration = f"{minutes} min" if minutes else f"{seconds} s"
    return f"{owner['name']} (process {owner['pid']}, for {duration})"


def status():
    """Returns the owner, or None if the GPU is free."""
    file = try_lock()
    if file is None:
        return read_owner()
    unlock_file(file)
    file.close()
    return None


class GpuLock:
    """Use it as: with GpuLock("render"): ..."""

    def __init__(self, name, timeout=None):
        self.name = name
        self.timeout = timeout
        self.file = None

    def __enter__(self):
        if self.file:
            raise RuntimeError("This GpuLock is already in use, create a second one")
        start = time.monotonic()
        waiting = False
        while True:
            self.file = try_lock()
            if self.file:
                break
            owner = read_owner()
            # The parent has the lock and waits for us. Waiting for it would never end.
            if owner and owner["token"] == os.environ.get(TOKEN_VARIABLE):
                return self
            if self.timeout is not None and time.monotonic() - start >= self.timeout:
                raise TimeoutError(f"GPU is still used by {describe_owner(owner)}")
            if not waiting:
                print(f"GPU is used by {describe_owner(owner)}, waiting", file=sys.stderr)
                waiting = True
            time.sleep(POLL_SECONDS)

        token = uuid.uuid4().hex
        owner = {"name": self.name, "pid": os.getpid(), "since": time.time(), "token": token}
        owner_path().write_text(json.dumps(owner), encoding="utf-8")
        os.environ[TOKEN_VARIABLE] = token
        return self

    def __exit__(self, *error):
        if self.file is None:
            return  # The lock belongs to the parent.
        os.environ.pop(TOKEN_VARIABLE, None)
        # Empty instead of deleted, because Windows cannot delete a file that somebody reads.
        owner_path().write_text("", encoding="utf-8")
        unlock_file(self.file)
        self.file.close()
        self.file = None


def run(command, name, timeout):
    # which() also finds .cmd and .bat files on Windows.
    program = shutil.which(command[0])
    if program is None:
        print(f"Command not found: {command[0]}", file=sys.stderr)
        return 127
    try:
        with GpuLock(name or Path(program).name, timeout):
            process = subprocess.Popen([program, *command[1:]])
            while True:
                try:
                    return process.wait()
                except KeyboardInterrupt:
                    pass  # The command got Ctrl+C too. Keep the lock until it has ended.
    except TimeoutError as error:
        print(error, file=sys.stderr)
        return EXIT_TIMEOUT


def main():
    # A name can contain characters that the console does not know.
    sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status", help="show who uses the GPU")
    run_parser = commands.add_parser("run", help="wait for the GPU, then run a command")
    run_parser.add_argument("--name", help="shown to programs that wait")
    run_parser.add_argument("--timeout", type=float, help="give up after this many seconds")
    run_parser.add_argument("command", nargs=argparse.REMAINDER)
    options = parser.parse_args()

    try:
        if options.action == "status":
            owner = status()
            print("GPU is free" if owner is None else f"GPU is used by {describe_owner(owner)}")
            return 0 if owner is None else 1

        command = options.command[1:] if options.command[:1] == ["--"] else options.command
        if not command:
            run_parser.error("command is missing")
        return run(command, options.name, options.timeout)
    except KeyboardInterrupt:
        return 130
    except OSError as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
