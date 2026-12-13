"""
Runs a command on a Windows desktop of its own, so any window it opens is never seen on the user's screen.

The tests of the real window use it: the app starts on a new desktop (CreateDesktopW, then CreateProcessW with
STARTUPINFO.lpDesktop), inside a job object that ends every child process with it. The command's stdout, stderr
and exit code are passed through. The new desktop is never switched to, so nothing shows, takes focus or moves
the mouse.

    python tools/hidden_desktop.py [--timeout seconds] -- command args...

On a timeout every process of the job is ended and the exit code is 124.

As a module: run() works like subprocess.run(); HiddenDesktop starts several processes on one desktop and lets a
test keep them running; desktop_name() tells the current thread's desktop, so a test can refuse to open a window
on the user's desktop.
"""
from __future__ import annotations

import _winapi
import argparse
import ctypes
import itertools
import msvcrt
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from ctypes import wintypes
from typing import BinaryIO, Sequence

TIMEOUT_EXIT_CODE = 124

GENERIC_ALL = 0x10000000
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x00000100
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
UOI_NAME = 2
WAIT_OBJECT_0 = 0
INFINITE = 0xFFFFFFFF

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


kernel32.CreateProcessW.argtypes = [
    wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD,
    ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]
kernel32.CreateProcessW.restype = wintypes.BOOL
kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
kernel32.CreateJobObjectW.restype = wintypes.HANDLE
kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel32.SetInformationJobObject.restype = wintypes.BOOL
kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.TerminateJobObject.restype = wintypes.BOOL
kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
kernel32.ResumeThread.restype = wintypes.DWORD
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetExitCodeProcess.restype = wintypes.BOOL
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.TerminateProcess.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
                                  wintypes.DWORD, ctypes.c_void_p]
user32.CreateDesktopW.restype = wintypes.HANDLE
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.CloseDesktop.restype = wintypes.BOOL
user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
user32.GetThreadDesktop.restype = wintypes.HANDLE
user32.GetProcessWindowStation.argtypes = []
user32.GetProcessWindowStation.restype = wintypes.HANDLE
user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
user32.GetUserObjectInformationW.restype = wintypes.BOOL

_names = itertools.count(1)


def _check(ok: object, what: str) -> None:
    """Raises the Windows error of the last call when it failed."""
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error(), f"{what} failed")


def _object_name(handle: int) -> str:
    """The name of a window station or desktop handle."""
    size = wintypes.DWORD(0)
    user32.GetUserObjectInformationW(handle, UOI_NAME, None, 0, ctypes.byref(size))
    buffer = ctypes.create_unicode_buffer(size.value // 2 + 1)
    _check(user32.GetUserObjectInformationW(handle, UOI_NAME, buffer, size, ctypes.byref(size)),
           "GetUserObjectInformationW")
    return buffer.value


def desktop_name() -> str:
    """The name of the calling thread's desktop: "Default" on the user's screen, another name on a hidden one."""
    return _object_name(user32.GetThreadDesktop(kernel32.GetCurrentThreadId()))


def _inheritable(handle: int) -> int:
    """An inheritable copy of a handle, for the child's stdin, stdout or stderr."""
    process = _winapi.GetCurrentProcess()
    return _winapi.DuplicateHandle(process, handle, process, 0, True, _winapi.DUPLICATE_SAME_ACCESS)


def _environment_block(env: dict[str, str]) -> ctypes.Array:
    """A Unicode environment block: NAME=value pairs ended by NUL, sorted as Windows wants them."""
    text = "".join(f"{key}={value}\0" for key, value in sorted(env.items(), key=lambda kv: kv[0].upper()))
    return ctypes.create_unicode_buffer(text + "\0")


class HiddenProcess:
    """One process (and every child it starts) in a job object on a hidden desktop."""

    def __init__(self, args: Sequence[str], desktop: str, env: dict[str, str] | None, cwd: str | None,
                 stdout: BinaryIO | None, stderr: BinaryIO | None) -> None:
        """Starts the process. stdout/stderr: a binary file to copy the output to, or None to keep it."""
        self.args = list(args)
        self._job = kernel32.CreateJobObjectW(None, None)
        _check(self._job, "CreateJobObjectW")
        limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        _check(kernel32.SetInformationJobObject(self._job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                                                ctypes.byref(limits), ctypes.sizeof(limits)),
               "SetInformationJobObject")

        program = self.args[0]
        search_path = (env or os.environ).get("PATH", "")
        found = shutil.which(program, path=search_path) if not os.path.isabs(program) else None
        application = os.path.abspath(found) if found else None

        self._stdout_chunks: list[bytes] = []
        self._stderr_chunks: list[bytes] = []
        child_handles: list[int] = []
        readers: list[threading.Thread] = []
        with open(os.devnull, "rb") as null:
            child_handles.append(_inheritable(msvcrt.get_osfhandle(null.fileno())))
            for target, chunks in ((stdout, self._stdout_chunks), (stderr, self._stderr_chunks)):
                read_end, write_end = _winapi.CreatePipe(None, 0)
                child_handles.append(_inheritable(write_end))
                _winapi.CloseHandle(write_end)
                pipe = os.fdopen(msvcrt.open_osfhandle(read_end, os.O_RDONLY), "rb", buffering=0)
                readers.append(threading.Thread(target=self._pump, args=(pipe, target, chunks), daemon=True))

            startup = STARTUPINFOW()
            startup.cb = ctypes.sizeof(startup)
            startup.lpDesktop = desktop
            startup.dwFlags = STARTF_USESTDHANDLES
            startup.hStdInput, startup.hStdOutput, startup.hStdError = child_handles
            info = PROCESS_INFORMATION()
            command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(self.args))
            block = _environment_block(env) if env is not None else None
            flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW
            try:
                _check(kernel32.CreateProcessW(application, command_line, None, None, True, flags, block, cwd,
                                               ctypes.byref(startup), ctypes.byref(info)), "CreateProcessW")
            except OSError:
                kernel32.CloseHandle(self._job)
                raise
            finally:
                for handle in child_handles:
                    _winapi.CloseHandle(handle)
        self._process = info.hProcess
        self.pid: int = info.dwProcessId
        try:
            _check(kernel32.AssignProcessToJobObject(self._job, self._process), "AssignProcessToJobObject")
        except OSError:
            kernel32.TerminateProcess(self._process, 1)
            raise
        finally:
            kernel32.ResumeThread(info.hThread)
            kernel32.CloseHandle(info.hThread)
        self._readers = readers
        for reader in readers:
            reader.start()
        self.returncode: int | None = None

    @staticmethod
    def _pump(pipe: BinaryIO, target: BinaryIO | None, chunks: list[bytes]) -> None:
        """Copies one output pipe until every process that holds its write end has ended."""
        with pipe:
            while chunk := pipe.read(65536):
                if target is None:
                    chunks.append(chunk)
                else:
                    target.write(chunk)
                    target.flush()

    def poll(self) -> int | None:
        """The exit code, or None while the process runs."""
        if self.returncode is None and kernel32.WaitForSingleObject(self._process, 0) == WAIT_OBJECT_0:
            self._finish()
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        """Waits for the process; then ends what is left of its job. Raises subprocess.TimeoutExpired."""
        if self.returncode is None:
            millis = INFINITE if timeout is None else max(0, int(timeout * 1000))
            if kernel32.WaitForSingleObject(self._process, millis) != WAIT_OBJECT_0:
                raise subprocess.TimeoutExpired(self.args, timeout)
            self._finish()
        return self.returncode  # type: ignore[return-value]

    def kill(self) -> None:
        """Ends the process and every process of its job at once."""
        if self._job:
            kernel32.TerminateJobObject(self._job, 1)
        self.wait()

    def _finish(self) -> None:
        """Takes the exit code, ends the job's other processes and drains the output."""
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(self._process, ctypes.byref(code))
        self.returncode = code.value if code.value < 2**31 else code.value - 2**32
        kernel32.CloseHandle(self._job)  # KILL_ON_JOB_CLOSE: children left behind end here
        self._job = None
        kernel32.CloseHandle(self._process)
        for reader in self._readers:
            reader.join(10)

    @property
    def stdout(self) -> bytes:
        """The output kept so far (only when no file was given)."""
        return b"".join(self._stdout_chunks)

    @property
    def stderr(self) -> bytes:
        """The error output kept so far (only when no file was given)."""
        return b"".join(self._stderr_chunks)


class HiddenDesktop:
    """A desktop of its own; processes started on it are ended when it closes. Use it in a with block."""

    def __init__(self) -> None:
        """Creates the desktop. It is never switched to, so it never shows."""
        self.name = f"FortniteRecapTest-{os.getpid()}-{next(_names)}-{uuid.uuid4().hex[:8]}"
        self._handle = user32.CreateDesktopW(self.name, None, None, 0, GENERIC_ALL, None)
        _check(self._handle, "CreateDesktopW")
        self._station = _object_name(user32.GetProcessWindowStation())
        self._processes: list[HiddenProcess] = []

    def start(self, args: Sequence[str], *, env: dict[str, str] | None = None, cwd: str | None = None,
              stdout: BinaryIO | None = None, stderr: BinaryIO | None = None) -> HiddenProcess:
        """Starts a command on this desktop. Output goes to the given files, or is kept on the process."""
        process = HiddenProcess(args, f"{self._station}\\{self.name}", env, cwd, stdout, stderr)
        self._processes.append(process)
        return process

    def close(self) -> None:
        """Ends every process still running on this desktop, then closes it."""
        for process in self._processes:
            if process.poll() is None:
                process.kill()
        if self._handle:
            user32.CloseDesktop(self._handle)
            self._handle = None

    def __enter__(self) -> HiddenDesktop:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def run(args: Sequence[str], *, timeout: float | None = None, stdout: BinaryIO | None = None,
        stderr: BinaryIO | None = None) -> subprocess.CompletedProcess:
    """Runs a command on a new hidden desktop and waits, like subprocess.run(capture_output=True).

    On a timeout every process of the job is ended and subprocess.TimeoutExpired is raised (with the output).
    """
    with HiddenDesktop() as desktop:
        process = desktop.start(args, stdout=stdout, stderr=stderr)
        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            raise subprocess.TimeoutExpired(process.args, timeout, process.stdout, process.stderr) from None
        return subprocess.CompletedProcess(process.args, code, process.stdout, process.stderr)


def main() -> int:
    """Command line: python tools/hidden_desktop.py [--timeout seconds] -- command args..."""
    parser = argparse.ArgumentParser(description="Run a command on a hidden desktop of its own.")
    parser.add_argument("--timeout", type=float, default=None, help="seconds before every process is ended")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="the command, after --")
    options = parser.parse_args()
    command = options.command[1:] if options.command[:1] == ["--"] else options.command
    if not command:
        parser.error("no command given")
    started = time.monotonic()
    try:
        result = run(command, timeout=options.timeout, stdout=sys.stdout.buffer, stderr=sys.stderr.buffer)
    except subprocess.TimeoutExpired:
        sys.stderr.write(f"hidden_desktop: timeout after {time.monotonic() - started:.1f} s, processes ended\n")
        return TIMEOUT_EXIT_CODE
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
