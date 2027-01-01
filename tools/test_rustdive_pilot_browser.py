"""Offline contracts for pilot selection, exact binary identity and evidence separation."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


HERE = Path(__file__).resolve().parent
POLICY = runpy.run_path(str(HERE / 'rustdive_pilot_browser.py'))
Refusal = POLICY['Refusal']
IDENTITY = ('Opera GX Internet Browser', 'Opera Software', '127.0.5778.41')


class BrowserResolverTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.local_appdata = Path(tmp).resolve() / 'Local'
        self.root = self.local_appdata / 'Programs' / 'Opera GX'
        self.env = {'LOCALAPPDATA': str(self.local_appdata)}
        self.read_identity = Mock(return_value=IDENTITY)

    def executable(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def test_prefers_versioned_gx_image_and_allows_exact_direct_install(self):
        direct = self.executable(self.root / 'opera.exe')
        resolve = POLICY['resolve_browser']
        self.assertEqual(resolve('opera-gx', self.env, self.read_identity), (direct, IDENTITY[2]))
        versioned = self.executable(self.root / IDENTITY[2] / 'opera.exe')
        self.executable(self.root / '99.19.0000.91' / 'opera.exe')
        self.assertEqual(resolve('opera-gx', self.env, self.read_identity), (versioned, IDENTITY[2]))
        self.read_identity.assert_called_with(versioned)

    def test_unsupported_ids_and_unrelated_executables_are_not_examined(self):
        normal = self.executable(self.root.with_name('Opera') / 'opera.exe')
        unrelated = self.executable(self.local_appdata / 'Other' / 'Opera GX' / 'opera.exe')
        nested = self.executable(self.root / 'Subdir' / IDENTITY[2] / 'opera.exe')
        launcher = self.executable(self.root / 'launcher.exe')
        for key in ('opera', 'chrome', 'Opera GX', str(normal)):
            with self.subTest(key=key), self.assertRaisesRegex(Refusal, 'unsupported_pilot_browser'):
                POLICY['resolve_browser'](key, self.env, self.read_identity)
        for path in (normal, unrelated, nested, launcher, Path('opera.exe')):
            with self.subTest(path=path), self.assertRaises(Refusal):
                POLICY['opera_gx_identity'](path, self.local_appdata, self.read_identity)
        self.read_identity.assert_not_called()

    def test_gx_install_path_does_not_make_regular_opera_a_gx_product(self):
        self.executable(self.root / 'opera.exe')
        for value in (('Opera Internet Browser', IDENTITY[1], IDENTITY[2]),
                      ('Opera GX Internet Browser Clone', IDENTITY[1], IDENTITY[2]),
                      (IDENTITY[0], 'Other Vendor', IDENTITY[2]),
                      (IDENTITY[0], IDENTITY[1], 'unknown')):
            with self.subTest(value=value), self.assertRaisesRegex(Refusal, 'gx_product_identity_mismatch'):
                POLICY['resolve_browser']('opera-gx', self.env, Mock(return_value=value))

    def test_version_directory_mismatch_does_not_fall_back_to_root(self):
        self.executable(self.root / 'opera.exe')
        versioned = self.executable(self.root / '128.0.0000.1' / 'opera.exe')
        with self.assertRaisesRegex(Refusal, 'gx_version_directory_mismatch'):
            POLICY['resolve_browser']('opera-gx', self.env, self.read_identity)
        self.read_identity.assert_called_once_with(versioned)

    def test_launcher_only_or_missing_localappdata_refuses(self):
        self.executable(self.root / 'launcher.exe')
        resolve = POLICY['resolve_browser']
        with self.assertRaisesRegex(Refusal, 'gx_browser_image_missing'):
            resolve('opera-gx', self.env, self.read_identity)
        for env in ({}, {'LOCALAPPDATA': 'relative'}):
            with self.assertRaisesRegex(Refusal, 'absolute_localappdata_required'):
                resolve('opera-gx', env, self.read_identity)
        self.read_identity.assert_not_called()

    def test_gx_profile_must_be_fresh_and_initialized_by_the_expected_image(self):
        path = self.executable(self.root / 'opera.exe')
        scratch = self.local_appdata / 'scratch' / 'opera-gx-profile'
        args = POLICY['browser_command']('opera-gx', path, scratch, 'http://127.0.0.1:49152/nonce/page1.html')
        self.assertEqual(args[0], str(path))
        self.assertIn(f'--user-data-dir={scratch}', args)
        self.assertIn('--proxy-server=http://127.0.0.1:9', args)
        self.assertIn('--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', args)
        self.assertFalse(any('msEdge' in opt or 'remote-debugging' in opt for opt in args))
        for url in ('https://example.com/p', 'http://localhost:49152/p', 'http://127.0.0.1:49152@evil.example/p',
                    self.local_appdata.as_uri()):
            with self.subTest(url=url), self.assertRaisesRegex(Refusal, 'pilot_requires_local_fixture'):
                POLICY['browser_command']('opera-gx', path, scratch, url)
        proc = SimpleNamespace(pid=42, poll=lambda: None)
        ready = POLICY['owned_profile_ready']
        self.assertFalse(ready(proc, path, scratch, 'opera-gx', lambda _: path))
        self.executable(scratch / 'Local State')
        self.assertTrue(ready(proc, path, scratch, 'opera-gx', lambda _: path))
        with self.assertRaisesRegex(Refusal, 'owned_browser_image_changed_or_process_exited'):
            ready(proc, path, scratch, 'opera-gx', lambda _: self.root.with_name('Opera') / 'opera.exe')
        with self.assertRaisesRegex(Refusal, 'owned_browser_image_changed_or_process_exited'):
            ready(SimpleNamespace(pid=42, poll=lambda: 0), path, scratch, 'opera-gx', lambda _: path)
        with self.assertRaisesRegex(Refusal, 'new_browser_profile_required'):
            POLICY['browser_command']('opera-gx', path, scratch, args[-1])

    def test_cleanup_removes_readonly_owned_files_but_leaves_evidence(self):
        root = self.local_appdata / 'pilot'
        file = self.executable(root / 'work' / 'profile' / 'browser-data')
        file.chmod(0o444)
        if __import__('os').name == 'nt':
            # Opera GX creates a read-only Downloads directory inside the profile.
            (file.parent / 'Downloads').mkdir()
            (file.parent / 'Downloads').chmod(0o444)
        record = root / 'witness.json'
        record.write_text('{}', encoding='utf-8')
        POLICY['remove_owned_work'](root)
        self.assertFalse((root / 'work').exists())
        self.assertEqual(record.read_text(encoding='utf-8'), '{}')

    def test_cleanup_rejects_non_directory_work(self):
        root = self.local_appdata / 'pilot'
        self.executable(root / 'work')
        with self.assertRaisesRegex(Refusal, 'disposable_work_identity_changed'):
            POLICY['remove_owned_work'](root)
        self.assertTrue((root / 'work').is_file())


class PilotCaseTests(unittest.TestCase):
    def test_cli_defaults_and_output_case_identity_even_when_host_is_refused(self):
        pilots = [('acceptance', 'RD-083', []), ('tabs', 'RD-086', ['--runner', 'windows-2022']),
                  ('form', 'RD-089', [])]
        corpus = json.loads((HERE / 'rustdive_desktop_cases.json').read_text(encoding='utf-8'))['cases']
        canonical_ids = {row['id'] for row in corpus}
        gx_ids = set()
        for pilot, case, options in pilots:
            script = HERE / f'rustdive_edge_{pilot}.py'
            module = runpy.run_path(str(script))
            argv = ['--scratch', 'not-an-absolute-path', *options]
            self.assertEqual(module['parse_args'](argv).browser, 'edge')
            self.assertEqual(module['parse_args'](argv + ['--browser', 'opera-gx']).browser, 'opera-gx')
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                module['parse_args'](argv + ['--browser', 'opera'])
            self.assertEqual(error.exception.code, 2)
            for extra in ([], ['--browser', 'opera-gx']):
                with self.subTest(pilot=pilot, browser=extra), redirect_stdout(StringIO()) as stdout:
                    # Refuse before scratch creation on every platform, with no GUI or Popen.
                    with patch('sys.argv', [str(script), *argv, *extra]), patch('sys.platform', 'linux'):
                        self.assertEqual(module['main'](), 1)
                    output = json.loads(stdout.getvalue())
                    row = output if pilot == 'acceptance' else output['execution']
                    witness = row if pilot == 'acceptance' else output['witness']
                    if extra:
                        self.assertEqual((row['case'], row['browser'], row['app'], row['canonical_case']),
                                         ('GX-' + case[3:], 'opera-gx', 'Opera GX Internet Browser', False))
                        self.assertEqual(witness['case'], row['case'])
                        gx_ids.add(row['case'])
                    else:
                        self.assertEqual(row['case'], case)
                        self.assertEqual(witness['case'], case)
                        self.assertNotIn('canonical_case', row)
                        self.assertNotIn('browser', row)
        self.assertEqual(gx_ids, {'GX-083', 'GX-086', 'GX-089'})
        self.assertTrue(gx_ids.isdisjoint(canonical_ids))


if __name__ == '__main__':
    unittest.main()
