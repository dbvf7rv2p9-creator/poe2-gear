"""Local Chrome/Edge DevTools and Firefox WebDriver BiDi, with no browser driver or packages."""
import base64
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import struct
from urllib.parse import urlsplit
import urllib.request
import winreg

from sandbox import wait_for


def installed():
    names = {'Chrome': ('chrome.exe', 'Google/Chrome/Application'),
             'Edge': ('msedge.exe', 'Microsoft/Edge/Application'),
             'Firefox': ('firefox.exe', 'Mozilla Firefox')}
    roots = [Path(os.environ[k]) for k in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA') if k in os.environ]
    for name, (exe, versioned) in names.items():
        paths = [p / versioned / exe for p in roots]
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths'+'\\'+exe,
                                        0, winreg.KEY_READ | view) as key:
                        paths.append(Path(os.path.expandvars(winreg.QueryValueEx(key, '')[0].strip('"'))))
                except OSError:
                    pass
        if name == 'Edge':
            paths += [p for root in roots for p in sorted((root/'Microsoft/EdgeCore').glob('*/msedge.exe'), reverse=True)]
        yield name, next((p for p in paths if p.is_absolute() and p.is_file()), None)


class Wire:
    """Minimal local WebSocket JSON client; client frames are masked per the protocol."""
    def __init__(self, url):
        u = urlsplit(url)
        if u.scheme != 'ws' or u.hostname != '127.0.0.1':
            raise ValueError('Browser debug endpoint must be local')
        self.sock = socket.create_connection((u.hostname, u.port), timeout=30)
        self.reader = self.sock.makefile('rb')
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f'GET {u.path or "/"} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\n'
                               f'Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: {key}\r\n\r\n').encode())
            status = self.reader.readline(8192)
            headers = {}
            while line := self.reader.readline(8192).strip():
                name, _, value = line.partition(b':')
                headers[name.lower()] = value.strip()
            expected = base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
            if b' 101 ' not in status or headers.get(b'sec-websocket-accept') != expected:
                raise ConnectionError('Browser refused its local WebSocket')
        except BaseException:
            self.close()
            raise

    def close(self):
        self.reader.close()
        self.sock.close()

    def frame(self, kind, body):
        n = len(body)
        size = bytes([n]) if n < 126 else b'\x7e'+struct.pack('!H', n) if n < 65536 else b'\x7f'+struct.pack('!Q', n)
        mask = os.urandom(4)
        self.sock.sendall(bytes([128 | kind, 128 | size[0]]) + size[1:] + mask +
                          bytes(b ^ mask[i % 4] for i, b in enumerate(body)))

    def message(self):
        data = bytearray()
        while True:
            header = self.reader.read(2)
            if len(header) != 2:
                raise EOFError('Browser debug connection closed')
            first, size = header
            kind = first & 15
            if size & 128:
                raise ConnectionError('Unexpected masked server frame')
            if size >= 126:
                size = int.from_bytes(self.reader.read(2 if size == 126 else 8), 'big')
            if size > 16_000_000 or len(data)+size > 16_000_000:
                raise ConnectionError('Oversized browser message')
            content = self.reader.read(size)
            if kind == 8:
                raise EOFError('Browser closed the debug socket')
            if kind == 9:
                self.frame(10, content)
            elif kind in (0, 1):
                data.extend(content)
                if first & 128:
                    return json.loads(data)


OPEN_GUARD = '''() => {
    window.open = () => { console.error('Unexpected request to open another window'); return null; };
    addEventListener('click', event => {
      const link = event.target.closest?.('a[href]');
      if (link && new URL(link.href).origin !== location.origin) {
        event.preventDefault();
        event.stopImmediatePropagation();
        console.error('Unexpected activation of an external link');
      }
    }, true);
}'''


class Browser:
    def __init__(self, job, home, env, name, executable):
        self.firefox, self.calls, self.context = name == 'Firefox', 0, None
        self.errors, self.requests, self.responses, self.seen = [], Counter(), [], {}
        self.wire = None
        home.mkdir()
        log = home/'browser.txt'
        proxy = env['HTTP_PROXY']
        port = urlsplit(proxy).port
        if self.firefox:
            prefs = {'network.proxy.type': 1, 'network.proxy.http': '127.0.0.1', 'network.proxy.http_port': port,
                     'network.proxy.ssl': '127.0.0.1', 'network.proxy.ssl_port': port,
                     'network.proxy.failover_direct': False, 'network.dns.disablePrefetch': True,
                     'media.peerconnection.enabled': False,
                     'network.proxy.no_proxies_on': 'localhost, 127.0.0.1', 'network.trr.mode': 5,
                     'network.captive-portal-service.enabled': False, 'network.connectivity-service.enabled': False,
                     'app.update.auto': False, 'extensions.update.enabled': False, 'browser.shell.checkDefaultBrowser': False,
                     'browser.chrome.site_icons': False, 'browser.chrome.favicons': False,
                     'browser.newtabpage.enabled': False, 'datareporting.healthreport.uploadEnabled': False,
                     'browser.startup.page': 0, 'browser.startup.homepage': 'about:blank'}
            (home/'user.js').write_text('\n'.join(f'user_pref({json.dumps(k)}, {json.dumps(v)});' for k, v in prefs.items()))
            args = ['-no-remote', '-headless', '-profile', str(home), '--remote-debugging-port', '0']
        else:
            args = ['--headless=new', '--remote-debugging-port=0', '--user-data-dir='+str(home), '--no-first-run',
                    '--disable-extensions', '--disable-sync', '--disable-background-networking', '--disable-component-update',
                    '--proxy-server='+proxy, '--proxy-bypass-list=127.0.0.1;localhost',
                    '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
                    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', '--window-size=1440,900']
        with log.open('wb') as out:
            proc = job.start([str(executable), *args, 'about:blank'], home.parent, env, out)

        def debug_url():
            if proc.poll() is not None:
                raise RuntimeError(f'{name} exited before opening its isolated debug session ({proc.returncode})')
            if self.firefox:
                match = re.search(r'WebDriver BiDi listening on ws://127\.0\.0\.1:(\d+)', log.read_text(errors='replace'))
                return f'ws://127.0.0.1:{match[1]}/session' if match else None
            try:
                port = int((home/'DevToolsActivePort').read_text().splitlines()[0])
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(f'http://127.0.0.1:{port}/json/list', timeout=1) as reply:
                    return next((x['webSocketDebuggerUrl'] for x in json.load(reply) if x['type'] == 'page'), None)
            except (OSError, ValueError, IndexError):
                return None

        try:
            self.wire = Wire(wait_for(debug_url, f'{name} debug endpoint not found', 35))
            if self.firefox:
                self.rpc('session.new', capabilities={'alwaysMatch': {}})
                self.context = self.rpc('browsingContext.getTree')['contexts'][0]['context']
                self.rpc('session.subscribe', events=['log.entryAdded', 'network.beforeRequestSent',
                                                       'network.responseCompleted', 'browsingContext.userPromptOpened'])
                self.rpc('browsingContext.setViewport', context=self.context, viewport={'width':1440, 'height':900})
                self.rpc('script.addPreloadScript', functionDeclaration=OPEN_GUARD)
            else:
                for domain in ('Page','Runtime','Log','Network'):
                    self.rpc(domain+'.enable')
                self.rpc('Emulation.setDeviceMetricsOverride', width=1440, height=900, deviceScaleFactor=1, mobile=False)
                self.rpc('Page.addScriptToEvaluateOnNewDocument', source='('+OPEN_GUARD+')()')
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.wire:
            self.wire.close()
            self.wire = None

    def rpc(self, method, **params):
        self.calls += 1
        self.wire.frame(1, json.dumps({'id':self.calls, 'method':method, 'params':params}).encode())
        while True:
            msg = self.wire.message()
            if msg.get('id') == self.calls:
                if 'error' in msg:
                    raise RuntimeError(f'{method}: {msg.get("message") or msg["error"]}')
                return msg.get('result', {})
            self.event(msg.get('method'), msg.get('params', {}))

    def event(self, name, p):
        if name in ('Network.requestWillBeSent', 'network.beforeRequestSent'):
            req = p['request']
            u = urlsplit(req['url'])
            if u.scheme in ('http','https') and u.hostname != '127.0.0.1':
                self.errors.append(f'App requested an external address ({u.hostname})')
            if u.hostname == '127.0.0.1':
                self.requests[u.path] += 1
                self.seen[p.get('requestId', req.get('request'))] = u.path
        elif name in ('Network.responseReceived', 'network.responseCompleted'):
            status = p['response']['status']
            if status >= 400:
                key = p.get('requestId', p.get('request', {}).get('request'))
                self.responses.append((int(status), self.seen.get(key, 'unknown endpoint')))
        elif name == 'Runtime.exceptionThrown':
            e = p['exceptionDetails']
            self.errors.append(e.get('exception', {}).get('description', e['text']))
        elif name == 'Runtime.consoleAPICalled' and p['type'] in ('error','assert'):
            self.errors.append(' '.join(str(a.get('value', a.get('description',''))) for a in p['args']))
        elif name == 'Log.entryAdded' and p['entry']['level'] == 'error' and p['entry']['source'] != 'network':
            self.errors.append(p['entry']['text'])
        elif name == 'log.entryAdded' and p['level'] == 'error':
            self.errors.append(p.get('text') or 'Firefox console error')
        elif name in ('Page.windowOpen','Page.javascriptDialogOpening','browsingContext.userPromptOpened'):
            self.errors.append('Unexpected window or browser dialog')

    def go(self, url):
        if url != 'about:blank' and (urlsplit(url).scheme, urlsplit(url).hostname) != ('http','127.0.0.1'):
            raise ValueError('Browser navigation must stay local')
        if self.firefox:
            self.rpc('browsingContext.navigate', context=self.context, url=url, wait='interactive')
        else:
            result = self.rpc('Page.navigate', url=url)
            if result.get('errorText'):
                raise RuntimeError('Navigation failed: '+result['errorText'])

    def reload(self):
        if self.firefox:
            self.rpc('browsingContext.reload', context=self.context, wait='interactive')
        else:
            self.rpc('Page.reload', ignoreCache=True)

    def js(self, expression):
        if self.firefox:
            r = self.rpc('script.evaluate', expression=expression, target={'context':self.context}, awaitPromise=True,
                         userActivation=True, serializationOptions={'maxObjectDepth':16})
            if r['type'] == 'exception':
                raise RuntimeError(r['exceptionDetails']['text'])
            return js_value(r['result'])
        r = self.rpc('Runtime.evaluate', expression=expression, returnByValue=True, awaitPromise=True, userGesture=True)
        if 'exceptionDetails' in r:
            e = r['exceptionDetails']
            raise RuntimeError(e.get('exception', {}).get('description', e['text']))
        return r['result'].get('value')


def js_value(r):
    if r['type'] == 'object':
        return {k if isinstance(k, str) else js_value(k):js_value(v) for k,v in r['value']}
    if r['type'] == 'array':
        return [js_value(x) for x in r['value']]
    return r.get('value')
