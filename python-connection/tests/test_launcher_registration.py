import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import launcher_presets
import profiles
import subscriptions


class LauncherRegistrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="连接 项目 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.script = self.root / 'python-connection' / 'ai-connection.py'
        self.directory = self.root / 'launcher'
        self.enterContext(patch.object(profiles, 'ROOT', self.script.parent / 'profiles'))
        self.directory.mkdir()
        self.path = self.directory / 'presets.json'
        self.project = self.directory / 'config.json'
        self.project.write_text('{"version":2,"projects":[{"id":"keep"}]}')
        self.original = self.project.read_bytes()
        self.cloud('one')
        self.cloud('two')

    def cloud(self, ident):
        profiles.save(ident, dict(profiles.default_rules(), name='开发', server_name='localhost',
                      server_ip='127.0.0.1', server_port=443), {'username':'demo','password':'test-secret'})

    def add(self, ident):
        profiles.use(ident)
        return launcher_presets.save_preset(self.directory, self.script, ident)

    def test_idempotence_names_and_launcher_data(self):
        existing = {'proxies':[{'name':'云 · 开发', 'id':'normal','url':'http://localhost:9'}],
                    'models':[{'id':'existing'}], 'last_used_config':{'keep':True}}
        self.path.write_text(json.dumps(existing))
        self.assertEqual(self.add('one'), {'status':'created','name':'云 · 开发 (2)'})
        before = self.path.read_bytes()
        self.assertEqual(self.add('one')['status'], 'existing')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.add('two')['name'], '云 · 开发 (3)')
        data=json.loads(self.path.read_bytes())
        self.assertEqual([x['python_connection']['profile'] for x in data['proxies'][1:]], ['one','two'])
        self.assertEqual(data['proxies'][0], existing['proxies'][0])
        self.assertEqual(data['models'], existing['models'])
        self.assertEqual(data['last_used_config'], existing['last_used_config'])
        self.assertEqual(self.project.read_bytes(), self.original)
        self.assertNotIn(b'test-secret', self.path.read_bytes())
        self.assertEqual(self.path.with_suffix('.json.bak').read_bytes(), before)

    def test_subscription_name_and_stale_registration(self):
        node={'type':'ss','name':'香港 01','server':'127.0.0.1','port':9,'password':'test-secret','cipher':'aes-128-gcm'}
        sub=subscriptions.import_source('个人订阅',text=json.dumps([node]))
        key=subscriptions.catalog()['sources'][sub['id']]['nodes'][0]['id']
        ident=subscriptions.select(sub['id'],key)['id']
        self.assertEqual(self.add(ident)['name'], '订阅 · 个人订阅 · 香港 01')
        with self.assertRaises(launcher_presets.RegistrationError):
            launcher_presets.save_preset(self.directory,self.script,'two')
        self.assertEqual(len(json.loads(self.path.read_text())['proxies']),1)

    def test_existing_manual_entry_and_corrupt_data(self):
        entry={'id':'previous','name':'我的节点','python_connection':{'profile':'one','script':str(self.script),'python':''}}
        self.path.write_text(json.dumps({'proxies':[entry]}))
        self.assertEqual(self.add('one'),{'name':'我的节点','status':'existing'})
        self.path.write_bytes(b'bad json')
        with self.assertRaises(launcher_presets.RegistrationError):
            self.add('one')
        self.assertEqual(self.path.read_bytes(), b'bad json')

    def test_reconcile_saved_names_and_legacy_follow_without_rebinding(self):
        import contextlib
        import os
        from types import SimpleNamespace
        directory = self.root / 'CCLauncher'
        self.directory.rename(directory)
        self.directory = directory
        self.path = directory / 'presets.json'
        fixed = self.add('one')
        self.assertEqual(fixed['status'], 'created')
        data = json.loads(self.path.read_text())
        ident = data['proxies'][0]['id']
        follow = {'id': 'cc-python-follow-portable', 'name': 'Python 连接 · 跟随当前连接',
                  'python_connection': {'profile': 'follow-current', 'script': str(self.script)}}
        other = {'id': 'other-copy', 'name': '别的安装', 'python_connection':
                 {'profile': 'one', 'script': str(self.root / 'other' / 'ai-connection.py')}}
        data['proxies'] += [follow, other]
        self.path.write_text(json.dumps(data))
        project = self.directory / 'config.json'
        project.write_text(json.dumps({'version': 2, 'projects': [{'config': {'codex_proxy_preset_id': ident}}]}))
        before = project.read_bytes()
        cfg, creds, _ = profiles.load('one')
        profiles.save('one', dict(cfg, name='办公室'), creds, profiles.revision('one'))
        with patch.object(launcher_presets, '__file__', str(self.script.with_name('launcher_presets.py'))), \
             patch.object(launcher_presets, 'sys', SimpleNamespace(platform='win32')), \
             patch.dict(os.environ, APPDATA=str(self.root)), patch.object(launcher_presets, 'windows_lock', contextlib.nullcontext):
            self.assertEqual(len(launcher_presets.sync_names()['launcher_names']), 2)
            first, following, unrelated = json.loads(self.path.read_text())['proxies']
            self.assertEqual((first['id'], first['name']), (ident, '云 · 办公室'))
            self.assertEqual(following['name'], '跟随当前 · 云 · 办公室')
            self.assertEqual(unrelated, other)
            self.assertEqual(launcher_presets.sync_names(), {})
            profiles.use('two')
            self.assertEqual(launcher_presets.sync_names(follow_only=True)['launcher_names'], ['跟随当前 · 云 · 开发'])
            self.assertEqual(project.read_bytes(), before)
