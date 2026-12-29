"""MCP protocol, auth and shared queue integration without model weights."""
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
import json
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.config import Settings
from app.jobs import JobStore
from app.mcp_server import create_mcp


class FakeEngine:
    def transcribe(self, path, options, duration, on_progress, is_canceled):
        return {'language': options.language or 'en', 'duration': duration, 'text': 'Test speech',
                'segments': [{'id': 0, 'start': 0.0, 'end': 1.0, 'text': 'Test speech', 'speaker': 'SPEAKER_01'}],
                'speaker_labels': {'SPEAKER_01': 'Speaker 1'}}


def fake_flac(source, dest):
    shutil.copyfile(source, dest)
    return 1.0


class MCPTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.source = base / 'synthetic.wav'
        self.source.write_bytes(b'fake-media')
        self.settings = replace(Settings(), data_dir=base / 'storage', download_root=base / 'model', api_token='test-secret', max_upload_mb=1)
        self.settings.ensure_dirs()
        self.store = JobStore(self.settings, FakeEngine())
        self.mount = create_mcp(self.store, self.settings)
        @asynccontextmanager
        async def lifespan(app):
            async with self.mount.session_manager.run():
                yield
        self.app = Starlette(lifespan=lifespan)
        self.app.mount('/mcp', self.mount.asgi_app)
        self.headers = {'Authorization': 'Bearer test-secret', 'Accept': 'application/json, text/event-stream',
                        'MCP-Protocol-Version': '2025-11-25'}

    def tearDown(self):
        self.store._pool.shutdown(wait=True)
        self.tmp.cleanup()

    def request(self, client, method, params=None, headers=None):
        response = client.post('/mcp/', headers=self.headers if headers is None else headers,
                               json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}})
        return response

    def call(self, client, name, arguments, error=False):
        response = self.request(client, 'tools/call', {'name': name, 'arguments': arguments})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()['result']
        self.assertEqual(result.get('isError', False), error, result)
        if error:
            return result
        structured = result.get('structuredContent')
        if structured:
            return structured.get('result', structured)
        return json.loads(result['content'][0]['text'])

    def test_auth_and_shared_queue(self):
        with TestClient(self.app, base_url='http://127.0.0.1:8200', client=('127.0.0.1', 12345)) as c, patch('app.jobs.audio.to_flac', fake_flac):
            self.assertEqual(self.request(c, 'tools/list', headers={}).status_code, 401)
            self.assertEqual(self.request(c, 'tools/list', headers={'X-Api-Token': 'bad'}).status_code, 401)
            r = self.request(c, 'initialize', {'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name':'test', 'version':'1'}})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()['result']['serverInfo']['name'], 'WhisperWeb')
            self.assertIn('transcribe_file', [x['name'] for x in self.request(c, 'tools/list').json()['result']['tools']])
            self.call(c, 'transcribe_file', {'path': 'not-absolute.wav'}, error=True)
            result = self.call(c, 'transcribe_file', {'path': str(self.source), 'diarize': False, 'language': 'en'})
            job_id = result['id']
            for _ in range(100):
                job = self.store.get(job_id)
                if job.status in ('done','error'): break
                time.sleep(.02)
            self.assertEqual(job.status, 'done')
            self.assertEqual(self.source.read_bytes(), b'fake-media')
            self.assertEqual(self.call(c, 'get_job_status', {'job_id': job_id})['status'], 'done')
            self.assertEqual(self.call(c, 'list_jobs', {})['total'], 1)
            self.assertEqual(self.call(c, 'get_transcript', {'job_id': job_id})['segments'][0]['text'], 'Test speech')
            self.call(c, 'rename_speakers', {'job_id': job_id, 'names': {'SPEAKER_01': 'Presenter'}})
            export = self.call(c, 'export_transcript', {'job_id': job_id, 'format': 'txt'})
            self.assertIn('Presenter: Test speech', Path(export['path']).read_text())
            self.call(c, 'get_transcript', {'job_id': '../secret'}, error=True)
            self.call(c, 'cancel_job', {'job_id': job_id}, error=True)

    def test_remote_and_rebinding_blocked(self):
        with TestClient(self.app, base_url='http://127.0.0.1:8200', client=('192.0.2.1', 12345)) as c:
            self.assertEqual(self.request(c, 'tools/list').status_code, 403)
        # New app/session manager because the lifespan cannot be run twice.
        self.mount = create_mcp(self.store, self.settings)
        @asynccontextmanager
        async def lifespan(app):
            async with self.mount.session_manager.run(): yield
        fresh = Starlette(lifespan=lifespan); fresh.mount('/mcp', self.mount.asgi_app)
        with TestClient(fresh, base_url='http://evil.example:8200', client=('127.0.0.1', 12345)) as c:
            self.assertEqual(self.request(c, 'tools/list').status_code, 421)


if __name__ == '__main__':
    unittest.main()
