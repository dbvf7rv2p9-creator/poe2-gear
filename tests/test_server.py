"""The app's server: who may ask, what is refused, and that no odd question breaks it."""
import http.client
import json
import shutil
import socket
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest

from common import Case, app, live


class Server(Case):
    @classmethod
    def setUpClass(cls):
        cls.key = app.Handler.token = "K" * 32
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_port
        cls.here = f"127.0.0.1:{cls.port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def patient(self, once):
        """The answer to a request. The app refuses without reading the rest of it, and then Windows sometimes cuts the line before the answer
        is read. So it is asked again. Without any answer the test fails."""
        for _ in range(9):
            try:
                return once()
            except (ConnectionAbortedError, ConnectionResetError):
                pass
        return once()

    def ask(self, *args, **headers):
        return self.patient(lambda: self.ask_once(*args, **headers))

    def raw(self, *args):
        return self.patient(lambda: self.raw_once(*args))

    def ask_once(self, method="POST", path="/rates", body=b'{"token":""}', **headers):
        """(status, headers, body). Without other words it is a right request."""
        send = {"X-App": self.key, "Content-Type": "application/json"} | {k.replace("_", "-"): v for k, v in headers.items()}
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            connection.request(method, path, body, {k: v for k, v in send.items() if v is not None})
            reply = connection.getresponse()
            return reply.status, reply.headers, reply.read()
        finally:
            connection.close()

    def raw_once(self, lines, body=b""):
        """The status of a request that is written by hand."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=30) as connection:
            connection.sendall("\r\n".join([*lines, "", ""]).encode() + body)
            connection.shutdown(socket.SHUT_WR)
            answer = b""
            while part := connection.recv(65536):
                answer += part
        return int(answer.split()[1])

    def test_a_right_request_is_answered(self):
        self.assertEqual(self.ask()[0], 200)
        self.assertEqual(self.ask(Origin="http://" + self.here)[0], 200)

    def test_key(self):
        for key in (None, "", "wrong", self.key[:-1], self.key + "K", "\u00e9"):
            with self.subTest(key=key):
                self.assertEqual(self.ask(X_App=key)[0], 403)
        for path in ("/", "/?k=", "/?k=wrong", "/?x=" + self.key):
            with self.subTest(path=path):
                status, _, body = self.ask("GET", path, None)
                self.assertEqual(status, 403)
                self.assertNotIn(self.key.encode(), body)

    def test_key_twice(self):
        self.assertEqual(self.raw(["POST /rates HTTP/1.1", "Host: " + self.here, "X-App: " + self.key, "X-App: " + self.key, "Content-Length: 2"], b"{}"), 403)

    def test_host(self):
        for host in ("example.com", f"example.com:{self.port}", f"localhost:{self.port}", "127.0.0.1", "127.0.0.1:1", f"127.0.0.1.example.com:{self.port}"):
            with self.subTest(host=host):
                self.assertEqual(self.ask(Host=host)[0], 403)
                self.assertEqual(self.ask("GET", "/?k=" + self.key, None, Host=host)[0], 403)
                self.assertEqual(self.ask("GET", "/ping", None, Host=host)[0], 403)
        self.assertEqual(self.raw(["POST /rates HTTP/1.1", "Host: " + self.here, "Host: example.com", "X-App: " + self.key, "Content-Length: 2"], b"{}"), 403)
        self.assertEqual(self.raw(["POST /rates HTTP/1.0", "X-App: " + self.key, "Content-Length: 2"], b"{}"), 403)

    def test_origin(self):
        for origin in ("https://example.com", "null", "", "http://127.0.0.1", f"https://{self.here}", f"http://localhost:{self.port}"):
            with self.subTest(origin=origin):
                self.assertEqual(self.ask(Origin=origin)[0], 403)
        both = [f"Origin: http://{self.here}", "Origin: https://example.com"]
        self.assertEqual(self.raw(["POST /rates HTTP/1.1", "Host: " + self.here, "X-App: " + self.key, *both, "Content-Length: 2"], b"{}"), 403)

    def test_the_page(self):
        status, headers, body = self.ask("GET", "/?k=" + self.key, None)
        page, rule = body.decode(), headers["Content-Security-Policy"]
        self.assertEqual(status, 200)
        for word in ("%TOKEN%", "%NONCE%", "%LAST%"):
            self.assertNotIn(word, page)
        self.assertIn("default-src 'none'", rule)
        self.assertIn("frame-ancestors 'none'", rule)
        self.assertNotIn("unsafe-eval", rule)
        self.assertNotRegex(rule, r"script-src[^;]*unsafe-inline")
        self.assertEqual((headers["Cache-Control"], headers["X-Content-Type-Options"], headers["Referrer-Policy"]), ("no-store", "nosniff", "no-referrer"))
        self.assertNotEqual(rule, self.ask("GET", "/?k=" + self.key, None)[1]["Content-Security-Policy"])      # a new nonce each time

    def test_no_files(self):
        for path in ("/app.py", "/app.html", "/../config.json", "/%2e%2e/config.json", "//example.com/", "/C:/Windows/win.ini", "/state/app/app.json"):
            with self.subTest(path=path):
                self.assertEqual(self.ask("GET", f"{path}?k={self.key}", None)[0], 403)

    def test_other_methods(self):
        for method in ("PUT", "DELETE", "OPTIONS", "PATCH"):
            with self.subTest(method=method):
                status, headers, _ = self.ask(method)
                self.assertGreaterEqual(status, 400)
                self.assertIsNone(headers["Access-Control-Allow-Origin"])

    def test_sizes(self):
        start = ["POST /rates HTTP/1.1", "Host: " + self.here, "X-App: " + self.key]
        for name, lines, body in (("none", [], b""), ("two", ["Content-Length: 2", "Content-Length: 2"], b"{}"), ("below zero", ["Content-Length: -1"], b"{}"), ("a word", ["Content-Length: two"], b"{}"),
                                  ("too short", ["Content-Length: 50"], b"{}"), ("in parts", ["Transfer-Encoding: chunked"], b"2\r\n{}\r\n0\r\n\r\n"), ("both", ["Content-Length: 2", "Transfer-Encoding: chunked"], b"{}"),
                                  ("a huge number", ["Content-Length: " + "9" * 40], b"")):
            with self.subTest(name):
                self.assertEqual(self.raw(start + lines, body), 400)

    def test_a_long_request_is_refused_before_it_is_read(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
            lines = ["POST /rates HTTP/1.1", "Host: " + self.here, "X-App: " + self.key, "Content-Length: 4000001", "", ""]
            connection.sendall("\r\n".join(lines).encode())
            self.assertIn(b" 400 ", connection.recv(100))          # the answer comes although nothing more was sent

    def test_a_body_that_is_no_question(self):
        for body in (b"", b"hello", b"[]", b"1", b"null", b'"text"', b"[" * 100_000, b"\xff\xfe", b'{"a":'):
            with self.subTest(body[:10]):
                self.assertEqual(self.ask(body=body)[0], 400)

    def test_unknown_calls(self):
        for name in ("", "nothing", "__import__", "answer", "state/../paste", "RATES"):
            with self.subTest(name):
                status, _, body = self.ask(path="/" + name)
                self.assertEqual((status, json.loads(body)), (400, {"error": "Unknown request."}))

    def test_refused_calls_answer_with_one_sentence(self):
        self.assertFalse(app.GONE & app.ACTIONS.keys())
        for name in ("addon-write", "settings", "stash", "stash-confirm", "trade", "verdict", "link", "remove"):
            with self.subTest(name):
                status, _, body = self.ask(path="/" + name)
                self.assertEqual(status, 400)
                self.assertRegex(json.loads(body)["error"], r"^This version of PoE2 Gear [^.]+\.$")

    def test_a_question_about_an_older_build(self):
        status, _, body = self.ask(body=b'{"token":"an-older-one"}')
        self.assertEqual(status, 409)
        self.assertIn("error", json.loads(body))

    PLACES = "slot category version what item_level code name league folder id do sort page search stage text item count price currency date base variant corrupted usual at change".split()

    def check(self, name, data):
        """One question, without a build. It may be refused with a sentence, but it never breaks the call."""
        status, body = app.answer(name, data | {"token": ""})
        json.dumps(body, allow_nan=False)
        self.assertIn(status, (200, 400), body)
        if status != 200:
            self.assertIsInstance(body["error"], str)

    def test_wrong_types_never_break_a_call(self):
        """Every call gets values of a wrong kind, in all places that calls read and in each place alone."""
        self.swap(app.updates.JOB, "start", lambda: self.fail("a download was started"))
        for name in sorted(app.ACTIONS):
            for value in (None, 7, -1, 1e308, True, "", "\0", "../../x", "x" * 5000, [], [[]], {}, {"slot": 7}):
                with self.subTest(call=name, everywhere=str(value)[:20]):
                    self.check(name, dict.fromkeys(self.PLACES, value))
            for place in self.PLACES:
                for value in (7, "\0", [], {"slot": 7}):
                    with self.subTest(call=name, place=place, value=value):
                        self.check(name, {place: value})

    def test_an_error_does_not_show_its_text(self):
        def fail(*_):
            raise RuntimeError("private text")
        self.swap(app, "ACTIONS", app.ACTIONS | {"rates": (fail, "any")})
        status, _, body = self.ask()
        self.assertEqual(status, 500)
        self.assertNotIn(b"private text", body)
        self.assertNotIn("private text", (live.DATA / "app-log.txt").read_text(encoding="utf-8"))


class Start(Case):
    """app.json says where an app already runs. Anyone could have written it. Only the lock says that one runs."""
    def start(self, said, runs=False, status=200, body=b'"poe2-gear"'):
        """([addresses asked], [addresses opened], [where a new server was asked for])"""
        asked, shown, served = self.asked, _, _ = [], [], []

        class Asked:
            def __init__(self, host, port, timeout):
                self.at = f"{host}:{port}"

            def request(self, method, path):
                asked.append(self.at + path)

            def getresponse(self):
                return SimpleNamespace(status=status, read=lambda *_: body)

            def close(self):
                pass

        class Enough(Exception):
            pass

        def serve(address, handler):
            served.append(address)
            raise Enough
        self.swap(app.http.client, "HTTPConnection", Asked)
        self.swap(tempfile, "tempdir", tempfile.tempdir)
        self.swap(app, "show", shown.append)
        self.swap(app, "ThreadingHTTPServer", serve)
        self.swap(app.Handler, "token", "")
        live.write(live.STATE / "app/app.json", said)
        first = app.alone(live.STATE / "app/app.json")[0] if runs else None
        self.swap(app.alone, "__defaults__", (0,))
        try:
            app.main()
        except Enough:
            pass
        finally:
            if first:
                first.close()
        return asked, shown, served

    def test_a_second_start_opens_the_running_app(self):
        key, kept = "A" * 32, live.STATE / "tmp/kept"
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text("in use")
        self.assertEqual(self.start(json.dumps({"port": 5000, "key": key}), runs=True), (["127.0.0.1:5000/ping"], [f"http://127.0.0.1:5000/?k={key}"], []))
        self.assertTrue(kept.is_file())

    def test_a_second_start_never_takes_over(self):
        """The first one is busy, or something else answers in its place, perhaps with a redirect."""
        note, kept = json.dumps({"port": 5000, "key": "A" * 32}), live.STATE / "tmp/kept"
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text("in use")
        for answer in ({"status": 302}, {"status": 500}, {"body": b"other"}):
            with self.subTest(answer=answer), self.assertRaises(app.Trouble):
                self.start(note, runs=True, **answer)
            self.assertTrue(kept.is_file())

    def test_an_old_note_is_not_asked(self):
        """The app that wrote it has ended, so whatever has its port now is a stranger."""
        self.assertEqual(self.start(json.dumps({"port": 5000, "key": "A" * 32})), ([], [], [("127.0.0.1", 0)]))

    def test_the_folder_for_temporary_files(self):
        self.swap(tempfile, "tempdir", tempfile.tempdir)
        work, other = live.STATE / "tmp", live.STATE / "other"
        work.parent.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(work, ignore_errors=True)
        work.write_text("a file in its place")
        app.workplace(work)
        self.assertEqual((work.is_dir(), list(work.iterdir()), tempfile.tempdir), (True, [], str(work)))
        work.rmdir()
        other.mkdir()
        (other / "his.txt").write_text("not ours")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(work), str(other)], check=True, capture_output=True)
        app.workplace(work)
        self.assertFalse(work.is_junction())
        self.assertEqual((other / "his.txt").read_text(), "not ours")

    def test_a_folder_that_cannot_be_written(self):
        self.swap(tempfile, "tempdir", tempfile.tempdir)
        self.swap(app.secrets, "token_hex", lambda *_: "missing/folder")            # any failure to make a folder in it
        with self.assertRaises(app.Trouble):
            app.workplace(live.STATE / "tmp")

    def test_a_wrong_note_is_not_used(self):
        key = "A" * 32
        for note in ({"port": "1@example.com", "key": key}, {"port": "5000", "key": key}, {"port": True, "key": key}, {"port": 0, "key": key}, {"port": -1, "key": key}, {"port": 65536, "key": key}, {"port": 5000.5, "key": key},
                     {"port": 5000}, {"port": 5000, "key": None}, {"port": 5000, "key": 7}, {"port": 5000, "key": "short"}, {"port": 5000, "key": "x&y=<z> # and more text"}, {"port": 5000, "key": key + "\n"}, {"port": 5000, "key": [key]}, [1], None, "text"):
            with self.subTest(note=note):
                with self.assertRaises(app.Trouble):
                    self.start(json.dumps(note), runs=True)
                self.assertEqual(self.asked, [])
        for text in ("", "{", "[" * 100_000):
            with self.subTest(text=text[:5]):
                with self.assertRaises(app.Trouble):
                    self.start(text, runs=True)
                self.assertEqual(self.asked, [])


if __name__ == "__main__":
    unittest.main()
