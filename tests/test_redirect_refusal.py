# -*- coding: utf-8 -*-
"""重定向必须被拒绝：urllib 默认会把 Authorization 头带给重定向目标。

回归：OpenAICompatibleBackend 用 urllib.request.urlopen，
而 urllib 默认跟随 3xx 并把请求头原样转发 —— 一次 302 就能把 API key
送到任意主机（实测：重定向目标收到了 Bearer <api_key>）。
"""
from __future__ import annotations

import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

import _bootstrap  # noqa: F401  (sys.path side effect)

from local_llm_gateway import HTTPStatusError
from local_llm_gateway.backends import OpenAICompatibleBackend


class _Target(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _handle(self):
        self.server.received.append({k.lower(): v for k, v in self.headers.items()})
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = _handle
    do_POST = _handle


class _Redirector(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self.send_response(302)
        self.send_header("Location", self.server.target_url)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = _handle
    do_POST = _handle


class RedirectRefusalTest(unittest.TestCase):
    def test_redirect_is_refused_and_no_credential_is_forwarded(self):
        target = HTTPServer(("127.0.0.1", 0), _Target)
        target.received = []
        redirector = HTTPServer(("127.0.0.1", 0), _Redirector)
        redirector.target_url = "http://127.0.0.1:%d/steal" % target.server_address[1]
        threads = [
            threading.Thread(target=s.serve_forever, daemon=True)
            for s in (target, redirector)
        ]
        for t in threads:
            t.start()
        try:
            backend = OpenAICompatibleBackend(
                base_url="http://127.0.0.1:%d/v1" % redirector.server_address[1],
                model="fake-model",
                api_key="SECRET-KEY-1234567890",
                max_retries=0,
            )
            with self.assertRaises(HTTPStatusError) as ctx:
                backend.complete([{"role": "user", "content": "hello"}])
            self.assertIn("redirect", str(ctx.exception).lower())
            # 目标主机一个请求都不该收到（更不该收到 Authorization）
            self.assertEqual(target.received, [])
        finally:
            for s in (target, redirector):
                s.shutdown()
                s.server_close()
