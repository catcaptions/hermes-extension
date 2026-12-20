"""Exercise production guards without starting a browser or requiring MCP deps."""
import ast
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / 'browser-mcp.py'
NAMES = {'_is_password_field', '_guard_typing', 'browser_evaluate', 'browser_upload_file'}
tree = ast.parse(SOURCE.read_text())
functions = []
for node in tree.body:
    if isinstance(node, ast.FunctionDef) and node.name in NAMES:
        node.decorator_list = []
        functions.append(node)


class ToolError(Exception):
    pass


class SensitiveSecurityTests(unittest.TestCase):
    def setUp(self):
        self.scope = {'os': os, 'Path': Path, 'ToolError': ToolError, 'LIVE': ''}
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(SOURCE), 'exec'), self.scope)

    def test_password_approval_cannot_be_forged_by_model(self):
        self.scope['_is_password_field'] = lambda bid: True
        for approval in ('', 'user_approved'):
            with self.assertRaisesRegex(ToolError, 'SENSITIVE_ACTION'):
                self.scope['_guard_typing'](1, approval)

    def test_inspection_failure_is_not_permission(self):
        self.scope['_node_id'] = lambda bid: bid
        def fail(*args):
            raise ToolError('CDP failed')
        self.scope['_cdp'] = fail
        with self.assertRaisesRegex(ToolError, 'cannot inspect'):
            self.scope['_guard_typing'](1, '')

    def test_evaluate_default_denied_before_browser_access(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ToolError, 'JavaScript is disabled'):
                self.scope['browser_evaluate']('fetch("https://example.invalid")')

    def test_evaluate_requires_operator_opt_in(self):
        self.scope['_ensure_domains'] = lambda: None
        self.scope['_evaluate_js'] = lambda expression: expression
        with patch.dict(os.environ, {'LIVE_BROWSER_ALLOW_EVALUATE': '1'}, clear=True):
            self.assertEqual(self.scope['browser_evaluate']('1+1'), '1+1')

    def test_upload_default_denied(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ToolError, 'uploads disabled'):
                self.scope['browser_upload_file']('input', ['/any/file'])

    def test_upload_outside_root_and_symlink_escape_denied(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / 'approved'
            root.mkdir()
            private = base / 'private.txt'
            private.write_text('dummy')
            link = root / 'escape.txt'
            link.symlink_to(private)
            with patch.dict(os.environ, {'LIVE_BROWSER_UPLOAD_ROOTS': str(root)}, clear=True):
                for path in (private, link):
                    with self.assertRaisesRegex(ToolError, 'outside approved'):
                        self.scope['browser_upload_file']('input', [str(path)])

    def test_approved_upload_reaches_browser_only_after_guard(self):
        class BrowserReached(Exception):
            pass
        def reached():
            raise BrowserReached()
        self.scope['_ensure_domains'] = reached
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'shared.txt'
            file.write_text('dummy')
            with patch.dict(os.environ, {'LIVE_BROWSER_UPLOAD_ROOTS': directory}, clear=True):
                with self.assertRaises(BrowserReached):
                    self.scope['browser_upload_file']('input', [str(file)])


if __name__ == '__main__':
    unittest.main()
