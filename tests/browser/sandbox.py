"""Disposable Windows process tree and offline launch of the actual packaged entry point."""
import ctypes as C
from ctypes import wintypes as W
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import stat
import subprocess
import sys
import time
import zipfile


class Job:
    """Assign before resuming: even a failing launcher cannot leave a child outside the job."""

    def __enter__(self):
        class Basic(C.Structure):
            _fields_ = [('times', C.c_int64 * 2), ('flags', W.DWORD), ('memory', C.c_size_t * 2),
                        ('count', W.DWORD), ('affinity', C.c_size_t), ('priority', W.DWORD), ('schedule', W.DWORD)]

        class Limits(C.Structure):
            _fields_ = [('basic', Basic), ('io', C.c_uint64 * 6), ('memory', C.c_size_t * 4)]

        self.k = C.WinDLL('kernel32', use_last_error=True)
        for name, args, result in (
            ('CreateJobObjectW', [W.LPVOID, W.LPCWSTR], W.HANDLE),
            ('SetInformationJobObject', [W.HANDLE, C.c_int, W.LPVOID, W.DWORD], W.BOOL),
            ('AssignProcessToJobObject', [W.HANDLE, W.HANDLE], W.BOOL),
            ('TerminateJobObject', [W.HANDLE, W.UINT], W.BOOL), ('CloseHandle', [W.HANDLE], W.BOOL),
        ):
            f = getattr(self.k, name)
            f.argtypes, f.restype = args, result
        self.resume = C.WinDLL('ntdll').NtResumeProcess
        self.resume.argtypes, self.resume.restype = [W.HANDLE], W.LONG
        limits = Limits()
        limits.basic.flags = 0x2000  # Kill on last handle close, including interruption.
        self.handle = self.k.CreateJobObjectW(None, None)
        self.children = []
        if not self.handle:
            raise C.WinError(C.get_last_error())
        if not self.k.SetInformationJobObject(self.handle, 9, C.byref(limits), C.sizeof(limits)):
            error = C.WinError(C.get_last_error())
            self.k.CloseHandle(self.handle)
            raise error
        return self

    def start(self, args, cwd, env, output=None):
        p = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             stdout=output or subprocess.DEVNULL, stderr=subprocess.STDOUT,
                             creationflags=subprocess.CREATE_NO_WINDOW | 4)
        try:
            if not self.k.AssignProcessToJobObject(self.handle, int(p._handle)):
                raise C.WinError(C.get_last_error())
            if self.resume(int(p._handle)) < 0:
                raise OSError('Could not resume the isolated process')
        except BaseException:
            p.kill()
            p.wait()
            raise
        self.children.append(p)
        return p

    def __exit__(self, *_):
        self.k.TerminateJobObject(self.handle, 1)
        self.k.CloseHandle(self.handle)
        for p in self.children:
            p.wait(timeout=20)


def wait_for(probe, label, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = probe()
        if value:
            return value
        time.sleep(0.12)
    raise TimeoutError(label)


def unpack(source, dest):
    with zipfile.ZipFile(source) as z:
        seen = set()
        for entry in z.infolist():
            name = entry.filename
            path = PurePosixPath(name)
            if (path.is_absolute() or not path.parts or '\\' in name or ':' in name
                    or any(x in ('..', '.') or x.endswith((' ', '.')) for x in path.parts)
                    or stat.S_ISLNK(entry.external_attr >> 16) or name.casefold() in seen):
                raise ValueError('Unsafe or duplicate release entry')
            seen.add(name.casefold())
        z.extractall(dest)
    if not (dest / 'Start PoE2 Gear.cmd').is_file():
        raise ValueError('Not a PoE2 Gear Windows release ZIP')


def isolated(home, proxy_port):
    fields = dict(USERPROFILE=home, HOME=home, APPDATA=home/'AppData/Roaming', LOCALAPPDATA=home/'AppData/Local',
                  TEMP=home/'Temp', TMP=home/'Temp', TMPDIR=home/'Temp')
    for path in {*fields.values(), home/'Documents'}:
        path.mkdir(exist_ok=True, parents=True)
    banned = set(fields) | {'HOMEPATH', 'HOMEDRIVE'}
    env = {k: v for k, v in os.environ.items() if k.upper() not in banned and not k.upper().startswith(
        ('PYTHON', 'ONEDRIVE', 'MOZ_', 'CHROME_', 'GECKODRIVER_', 'FIREFOX_')) and not k.upper().endswith('_PROXY')}
    proxy = f'http://127.0.0.1:{proxy_port}'
    return env | {k: str(v) for k, v in fields.items()} | {'HOMEDRIVE': home.drive, 'HOMEPATH': str(home)[2:],
            'NO_PROXY': '127.0.0.1', 'HTTP_PROXY': proxy, 'HTTPS_PROXY': proxy}


class App:
    def __init__(self, job, product, home, env):
        self.job, self.product, self.home, self.env = job, product, home, env
        self.note = Path(env['LOCALAPPDATA']) / 'PoE2 Gear/state/app/app.json'
        self.log = home / 'app-output.txt'
        self.port = None

    def start(self):
        with self.log.open('ab') as log:
            self.process = self.job.start([str(self.product/'runtime/python.exe'), '-B', str(Path(__file__).resolve()),
                                           str(self.product/'app/pob/app.py')], self.home, self.env, log)
        previous = self.port

        def ready():
            if self.process.poll() is not None:
                raise RuntimeError(f'Packaged app exited {self.process.returncode}: {self.log.read_text(errors="replace")[-500:]}')
            try:
                note = json.loads(self.note.read_text())
                if note['port'] != previous and self.ping(note['port']):
                    return note
            except (OSError, ValueError):
                pass
            return None

        note = wait_for(ready, 'packaged app did not start', 45)
        self.port, self.url = note['port'], f"http://127.0.0.1:{note['port']}/?k={note['key']}"

    @staticmethod
    def ping(port):
        c = http.client.HTTPConnection('127.0.0.1', port, timeout=0.5)
        try:
            c.request('GET', '/ping')
            return c.getresponse().read() == b'"poe2-gear"'
        except (OSError, http.client.HTTPException):
            return False
        finally:
            c.close()


def app_entry(file):
    """Do not launch the default browser or resolve a real Windows Documents folder."""
    import runpy

    def offline(event, args):
        if event in ('socket.connect', 'socket.sendto', 'socket.getaddrinfo', 'socket.gethostbyname'):
            address = args[1] if event in ('socket.connect', 'socket.sendto') else args[0]
            host = address[0] if isinstance(address, tuple) else address
            if host is not None and str(host) not in ('127.0.0.1', '::1'):
                raise OSError('Internet is disabled for this release check')

    sys.addaudithook(offline)
    sys.path.insert(0, str(file.parent))
    import live
    live.documents = lambda: Path(os.environ['USERPROFILE']) / 'Documents'
    sys.argv = [str(file), '--no-window']
    runpy.run_path(str(file), run_name='__main__')


if __name__ == '__main__':
    app_entry(Path(sys.argv[1]))
