"""Manual release gate: py -3.12 -B tests/browser/check.py RELEASE.zip PATH_TO_POB"""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
import zlib

from sandbox import App, Job, isolated, unpack, wait_for

HERE = Path(__file__).resolve().parent
FIXTURE_XML = (HERE/'fixture.xml').read_bytes()
FIXTURE = base64.urlsafe_b64encode(zlib.compress(FIXTURE_XML)).decode()
PAGES = 'home gear skills tree tracker craft market prices planner farming lookout build help'.split()
PROBE = (HERE/'controls.js').read_text(encoding='utf-8')


class Check:
    def __init__(self, browser):
        self.b = browser
        self.failures = []
        self.shared = set()  # one activation per shared rail/header control; the rail reappears on each route

    def require(self, passed, message):
        if not passed:
            self.failures.append(message)
        return passed

    def active(self, path):
        return self.b.js(f"document.querySelector({json.dumps('#p-'+path)})?.hidden===false")

    def settle(self, name, seconds=100):
        return wait_for(lambda: self.b.js('''(() => {
          const box=document.querySelector('.page:not([hidden])');
          if(!box || !box.querySelector('h1') || !box.innerText.trim()) return false;
          if(typeof fresh!=='undefined' && (!fresh || busy)) return false;
          if([...box.querySelectorAll('.wait')].some(e=>e.getClientRects().length)) return false;
          return box.id.slice(2);
        })()'''), name, seconds)

    def click(self, selector):
        return self.b.js(f'''(() => {{const e=[...document.querySelectorAll({json.dumps(selector)})].find(x=>x.getClientRects().length);
          if(!e||e.disabled||e.getAttribute('aria-disabled')==='true'||e.closest('a[href]')) return false;
          e.click();return true;}})()''')

    def fill(self, selector, value):
        return self.b.js(f'''(() => {{const e=document.querySelector({json.dumps(selector)});if(!e) return false;
          e.value={json.dumps(value)};for(const type of ['input','change']) e.dispatchEvent(new Event(type,{{bubbles:true}}));return true;}})()''')

    def page(self, slug):
        if slug == 'build':
            if not self.click('#fresh button'):
                self.b.js("(location.hash='#build',true)")
        elif not self.click(f'#rail [data-page={slug}]'):
            raise RuntimeError('No navigation control for '+slug)
        if self.settle('page '+slug) != slug:
            raise RuntimeError('Wrong page after selecting '+slug)

    def build(self):
        self.page('build')
        if not self.fill('#build-mycode', FIXTURE) or not self.fill('select#build-league', 'Standard') or not self.click('#build-code'):
            raise RuntimeError('The clean build form is not usable')
        try:
            wait_for(self.has_build, 'Fixture did not appear as a pasted level 42 Standard build', 45)
        except TimeoutError as exc:
            text = self.b.js("document.querySelector('#who')?.innerText+' '+document.querySelector('.page:not([hidden])')?.innerText")
            raise RuntimeError(str(exc)+': '+re.sub(r'\s+', ' ', text or '')[:530]) from None
        self.settle('initial calculation')

    def has_build(self):
        return self.b.js("(/Pasted build/.test(document.querySelector('#who')?.innerText||'') && /Level 42\\b/.test(document.querySelector('#who')?.innerText||'') && /Standard/.test(document.querySelector('#who')?.innerText||''))")

    def gear(self):
        self.page('gear')
        # Parse only the checked-in synthetic fixture, never ZIP or pasted XML here.
        items = ET.fromstring(FIXTURE_XML).find('Items')
        by_id = {item.get('id'): item.text.strip().splitlines() for item in items.findall('Item')}
        expected = {slot.get('name'): by_id[slot.get('itemId')] for slot in items.findall('ItemSet/Slot')
                    if slot.get('name').startswith(('Flask ', 'Charm '))}
        if not expected:
            raise RuntimeError('The test fixture has no flasks or charms')
        for slot, item in expected.items():
            name, modifier = item[1], item[-1]
            button = f'#p-gear .doll button[aria-label*={json.dumps(name)}]'
            if not self.require(self.click(button), f'{slot}: could not open {name}'):
                continue
            self.settle(slot)
            text = self.b.js("document.querySelector('#p-gear .gear>:last-child')?.innerText||''")
            self.require(name in text and modifier in text and 'Try again' not in text,
                         f'{slot}: {name} panel did not show {modifier}: '+text.replace('\n',' ')[:180])

    def phrase(self, expression, pattern, label):
        try:
            return wait_for(lambda: re.search(pattern, self.b.js(expression) or '', re.I), label, 15)
        except TimeoutError:
            self.failures.append(label+' did not show its explanation')
            return None

    def malformed(self):
        self.page('build')
        self.fill('#build-mycode', 'not a Path of Building code')
        self.click('#build-code')
        self.phrase("document.querySelector('#p-build [data-err=code]')?.innerText", r'pasted|code|copy', 'Malformed build')
        self.require(self.has_build(), 'Malformed paste replaced the active build')
        self.fill('#build-mycode', '')
        self.b.js("(go('market','sell'),true)")
        self.settle('market valuation form')
        self.fill('#market-mine', 'made-up invalid item')
        self.click('#market-worth')
        self.phrase("document.querySelector('#p-market-res')?.innerText", r'does not look like an item|copy the item', 'Malformed item')
        self.b.js("(go('market','Boots'),true)")
        self.settle('market search form')
        if self.require(self.click('#market-save'), 'Save search button did not open'):
            self.phrase("document.querySelector('#toast')?.innerText", r'saved', 'Save search')
            self.b.js("([...document.querySelectorAll('#p-market button')].find(b=>b.textContent==='Saved searches').click(),true)")
            self.settle('saved search')
            self.fill('input[aria-label="Price you saw, in Exalted"]', '-5')
            self.click('[id^=market-note-]')
            self.phrase("document.querySelector('#toast')?.innerText", r'price above 0', 'Negative price note')
        self.page('craft')
        self.b.js("([...document.querySelectorAll('#p-craft summary')].find(e=>e.textContent.includes('Currency set aside')).click(),true)")
        wait_for(lambda: self.fill('#w0', '-1'), 'Craft wallet field')
        self.phrase("document.querySelector('#toast')?.innerText", r'whole number', 'Negative currency count')
        self.fill('#w0', '0')

    def walk(self, slug):
        from urllib.parse import urlsplit
        self.page(slug)
        tested = set()
        actions, passive, links = 0, 0, 0
        started = time.monotonic()
        while True:
            candidates = [m for m in self.b.js('releaseCheck.controls()') if m['key'] not in tested]
            if not candidates:
                return actions, passive, links
            if time.monotonic()-started > 145:
                self.failures.append(slug+' did not finish enumerating visible controls')
                return actions, passive, links
            m = min(candidates, key=lambda m:m['priority'])
            tested.add(m['key'])
            shared = (m['root'], m['tag'], m['name']) if m['root'] in ('rail','top') and m['role']!='option' else None
            if shared and shared in self.shared:
                continue
            if m['disabled'] or m['onlyOption']:
                passive += 1
                continue
            if m['href'] and urlsplit(m['href']).hostname != '127.0.0.1':
                link = urlsplit(m['href'])
                self.require(link.scheme=='https' and link.hostname=='www.pathofexile.com' and link.path.startswith('/trade2/'),
                             slug+': unexpected external link: '+link.hostname if link.hostname else slug+': unexpected link')
                links += 1
                continue
            before = self.b.js('releaseCheck.state()')
            req = self.b.requests.copy()
            did = self.b.js('releaseCheck.use('+json.dumps(m['key'])+')')
            if did is None:
                # It was replaced between inventory and action; retry if it appears again.
                tested.remove(m['key'])
                continue
            if did.get('passive'):
                passive += 1
                continue
            if shared:
                self.shared.add(shared)
            actions += 1
            if 'focusTarget' in did:
                self.require(did['focusTarget'], slug+': Skip to content did not focus the heading')
                continue
            state = self.b.js('releaseCheck.state()')
            if before == state and req == self.b.requests and not did.get('field'):
                time.sleep(0.64)  # catch delayed input/search handling before calling an action inert
                state = self.b.js('releaseCheck.state()')
            if before == state and req == self.b.requests and not did.get('field'):
                if m['selected']:
                    passive += 1
                else:
                    self.failures.append(f"{slug}: no effect from {m['name']!r}")
            target = self.b.js("document.querySelector('.page:not([hidden])')?.id.slice(2)")
            if target != slug:
                # Returning to the test route is setup, not a substitute for its live control.
                self.b.js(f'(go({json.dumps(slug)},"",true),true)')
            if target != slug or req != self.b.requests:
                self.settle(slug+' after '+m['name'], seconds=65)

    def persistence(self, app):
        if not self.has_build():  # the control sweep may have picked a different valid league
            self.page('build')
            self.fill('select#build-league', 'Standard')
            self.click('button#build-league')
            wait_for(self.has_build, 'Could not restore the fixture league before persistence checks', 35)
        snapshot = self.b.js('S.snapshot.id')
        def same_build():
            return self.has_build() and self.b.js('S.snapshot.id') == snapshot
        before = self.b.js('performance.timeOrigin')
        self.b.reload()

        def restored():
            try:
                return self.b.js('performance.timeOrigin') != before and same_build()
            except RuntimeError:
                return False

        wait_for(restored, 'Reload did not keep the fixture and league', 65)
        self.settle('reloaded fixture')
        # A headless browser may drop the keepalive request during navigation. Wait for the real
        # close notification to be acknowledged, then leave the page so its heartbeat cannot renew it.
        closed = self.b.js("(async()=>{clearTimeout(clock);leaving=true;await api('away',{closed:true});return true})()")
        self.require(closed, 'The close notification was not acknowledged')
        self.b.go('about:blank')
        try:
            app.process.wait(timeout=35)
        except subprocess.TimeoutExpired:
            raise RuntimeError('App did not stop after the browser left its page') from None
        self.require(app.process.returncode == 0, 'App did not exit cleanly')
        app.start()
        self.b.go(app.url)
        wait_for(same_build, 'App restart did not keep the fixture and league', 65)


def test_browser(name, executable, pkg, home, env, gear_only):
    from browser import Browser
    with Job() as job:
        app = App(job, pkg, home, env)
        app.start()
        b = Browser(job, home/name, env, name, executable)
        try:
            suite = Check(b)
            b.go(app.url)
            suite.settle('startup')
            print(f'  {name}: pasting the fixture', flush=True)
            suite.build()
            print(f'  {name}: checking flask and charm panels', flush=True)
            suite.gear()
            if not gear_only:
                print(f'  {name}: checking invalid-input messages', flush=True)
                suite.malformed()
                suite.b.js(PROBE)
                for slug in PAGES:
                    actions, passive, links = suite.walk(slug)
                    print(f'  {name} {slug}: {actions} actions, {passive} passive, {links} links read', flush=True)
                print(f'  {name}: checking reload and restart', flush=True)
                suite.persistence(app)
            suite.require(not b.errors, 'console: '+'; '.join(b.errors[:5]))
            suite.require(not any(status>=500 for status,_ in b.responses),
                          'server errors: '+str([x for x in b.responses if x[0]>=500]))
            return suite.failures
        finally:
            b.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('zip', type=Path)
    parser.add_argument('engine', type=Path)
    parser.add_argument('--gear-only', action='store_true', help='only import and check flask/charm details')
    parser.add_argument('--browser', choices=('Chrome','Edge','Firefox'), help='narrow a local debugging run')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('These are tests for the Windows release')
    from browser import installed
    started = time.monotonic()
    failed, ran = False, 0
    engine, archive = args.engine.resolve(), args.zip.resolve()
    if not engine.is_dir() or not (engine/'manifest.xml').is_file() or not archive.is_file():
        parser.error('Supply an actual release ZIP and unpacked PoB folder')
    with tempfile.TemporaryDirectory(prefix='pg-') as tmp, socket.socket() as rejected_proxy:
        rejected_proxy.bind(('127.0.0.1', 0))  # Bound, never listens/forwards, and another process cannot claim it.
        root = Path(tmp)
        pkg, home = root/'zip', root/'h'
        unpack(archive, pkg)
        env = isolated(home, rejected_proxy.getsockname()[1])
        data = Path(env['LOCALAPPDATA']) / 'PoE2 Gear'
        shutil.copytree(engine, data/'engine')
        for name, exe in installed():
            if args.browser and name != args.browser:
                continue
            if exe is None:
                print(f'{name}: NOT TESTED (not installed)', flush=True)
                continue
            ran += 1
            at = time.monotonic()
            for item in data.iterdir():
                if item.name != 'engine':
                    shutil.rmtree(item) if item.is_dir() else item.unlink()
            try:
                failures = test_browser(name, exe, pkg, home, env, args.gear_only)
            except Exception as exc:
                failures = [f'{type(exc).__name__}: {exc}']
            elapsed = time.monotonic()-at
            failures = [re.sub(r'([?&]k=)[\w-]+',r'\1[local session]',f) for f in failures]
            print(f'{name}: {"FAIL" if failures else "PASS"} ({elapsed:.1f}s)', flush=True)
            for failure in failures:
                print('  '+failure, flush=True)
            failed |= bool(failures)
    print(f'{ran} browser(s) tested in {time.monotonic()-started:.1f}s', flush=True)
    return int(failed or not ran)


if __name__ == '__main__':
    raise SystemExit(main())
