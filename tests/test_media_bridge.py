"""Media bridge access-control regressions; run python3 -B tests/test_media_bridge.py."""
import http.client
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.parse

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('media_bridge', Path(__file__).parents[1] / 'media-bridge.py')
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class MediaAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.root = Path(cls.directory.name) / 'shared'
        cls.root.mkdir()
        cls.document = cls.root / 'example.txt'
        cls.document.write_text('shared fixture')
        cls.private = Path(cls.directory.name) / 'private.txt'
        cls.private.write_text('private fixture')
        cls.original_roots = bridge.ROOTS
        cls.original_token = bridge.MEDIA_TOKEN
        bridge.ROOTS = [str(cls.root.resolve())]
        bridge.MEDIA_TOKEN = 'fixture-token-012345678901234567890123456789'
        cls.server = bridge.http.server.ThreadingHTTPServer(('127.0.0.1', 0), bridge.Handler)
        cls.worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.join()
        bridge.ROOTS = cls.original_roots
        bridge.MEDIA_TOKEN = cls.original_token
        cls.directory.cleanup()

    def request(self, method, path, headers=None, body=None):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def media_path(self, path, token=None):
        query = {'path': str(path)}
        if token is not None:
            query['token'] = token
        return '/media?' + urllib.parse.urlencode(query)

    def authorized(self, origin=None):
        headers = {'Authorization': 'Bearer ' + bridge.MEDIA_TOKEN}
        if origin is not None:
            headers['Origin'] = origin
        return headers

    def test_anonymous_file_and_api_requests_rejected(self):
        self.assertEqual(self.request('GET', self.media_path(self.document))[0], 401)
        for route in ('/save', '/fetch', '/list', '/git'):
            with self.subTest(route=route):
                self.assertEqual(self.request('POST', route, body=b'{}')[0], 401)

    def test_valid_bearer_reads_shared_file_without_wildcard_cors(self):
        status, headers, body = self.request('GET', self.media_path(self.document), self.authorized(bridge.EXTENSION_ORIGIN))
        self.assertEqual((status, body), (200, b'shared fixture'))
        self.assertEqual(headers['Access-Control-Allow-Origin'], bridge.EXTENSION_ORIGIN)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')

    def test_query_token_only_works_for_media_get(self):
        status, headers, body = self.request('GET', self.media_path(self.document, bridge.MEDIA_TOKEN))
        self.assertEqual((status, body), (200, b'shared fixture'))
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assertEqual(self.request('GET', self.media_path(self.document, 'wrong'))[0], 401)
        self.assertEqual(self.request('POST', '/list?token=' + bridge.MEDIA_TOKEN, body=b'{}')[0], 401)

    def test_untrusted_web_origin_rejected_even_with_secret(self):
        status, headers, _ = self.request('GET', self.media_path(self.document, bridge.MEDIA_TOKEN), {'Origin': 'https://attacker.example'})
        self.assertEqual(status, 403)
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        status, headers, _ = self.request('POST', '/list', self.authorized('null'), b'{}')
        self.assertEqual(status, 403)

    def test_private_file_and_symlink_escape_rejected(self):
        self.assertEqual(self.request('GET', self.media_path(self.private), self.authorized())[0], 403)
        link = self.root / 'link.txt'
        try:
            link.symlink_to(self.private)
        except OSError:
            self.skipTest('symlinks unavailable')
        self.assertEqual(self.request('GET', self.media_path(link), self.authorized())[0], 403)
        status, _, body = self.request('POST', '/list', self.authorized(), json.dumps({'path': str(self.root)}))
        names = [entry['name'] for entry in json.loads(body)['entries']]
        self.assertNotIn('link.txt', names)

    def test_authorized_list_keeps_root_boundary(self):
        headers = self.authorized()
        headers['Content-Type'] = 'application/json'
        status, _, body = self.request('POST', '/list', headers, json.dumps({'path': str(self.root)}))
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['ok'])
        status, _, body = self.request('POST', '/list', headers, json.dumps({'path': self.directory.name}))
        self.assertFalse(json.loads(body)['ok'])

    def test_preflight_only_accepts_extension(self):
        headers = {'Origin': bridge.EXTENSION_ORIGIN, 'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'authorization,content-type'}
        self.assertEqual(self.request('OPTIONS', '/list', headers)[0], 204)
        headers['Origin'] = 'https://attacker.example'
        self.assertEqual(self.request('OPTIONS', '/list', headers)[0], 403)

    def test_missing_server_secret_fails_closed(self):
        original = bridge.MEDIA_TOKEN
        try:
            bridge.MEDIA_TOKEN = ''
            self.assertEqual(self.request('GET', self.media_path(self.document))[0], 503)
        finally:
            bridge.MEDIA_TOKEN = original


if __name__ == '__main__':
    unittest.main()
