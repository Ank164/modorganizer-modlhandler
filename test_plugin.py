"""Offline checks against MO2's bundled Qt; no installed mods are changed."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
import unicodedata  # Load the test interpreter's extension before MO2's library path.
from unittest.mock import patch

REPO = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('MO2_DIR', str(REPO.parents[1])))
os.environ['QT_QPA_PLATFORM'] = 'windows'
os.environ['QT_QPA_PLATFORM_PLUGIN_PATH'] = str(ROOT / 'platforms')
handles = [os.add_dll_directory(str(ROOT / p)) for p in ('dlls', 'plugins/plugin_python/dlls', '.')]
sys.path.insert(0, str(ROOT / 'plugins/plugin_python/libs'))
sys.modules['mobase'] = types.SimpleNamespace(IPlugin=object, IPluginInstallerSimple=object,
    InstallResult=types.SimpleNamespace(SUCCESS='success', CANCELED='canceled', NOT_ATTEMPTED='not-attempted'),
    VersionInfo=lambda *args: args)
from PyQt6.QtCore import QSettings
from PyQt6.QtGui import QStandardItem, QStandardItemModel
from PyQt6.QtWidgets import QApplication, QMenu, QTreeView, QAbstractItemView
spec = importlib.util.spec_from_file_location('plugin', REPO / 'nexus_author_metadata.py')
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)
app = QApplication([])
app.addLibraryPath(str(ROOT / 'dlls'))


class Tests(unittest.TestCase):
    def test_blank_ok_skips_unknown_and_preserves_other_authors_in_batch(self):
        with tempfile.TemporaryDirectory() as folder:
            paths, mods = {}, {}
            for name, author in [('Found', ''), ('Unknown', ''), ('Existing', 'Known Author')]:
                directory = Path(folder) / name
                directory.mkdir()
                paths[name] = directory / 'meta.ini'
                paths[name].write_text(f'[General]\nauthor={author}\n', encoding='utf-8')
                mods[name] = types.SimpleNamespace(
                    absolutePath=lambda directory=directory: str(directory), nexusId=lambda: 0,
                    gameName=lambda: 'SkyrimSE', repository=lambda: '')
            unchanged = {name: paths[name].read_bytes() for name in ('Unknown', 'Existing')}
            obj = plugin.NexusAuthorMetadata()
            refreshed = []
            obj.organizer = types.SimpleNamespace(
                modList=lambda: types.SimpleNamespace(getMod=mods.get), pluginDataPath=lambda: folder,
                refresh=lambda: refreshed.append(True), onNextRefresh=lambda done, immediate: done())
            def lookup(row, done):
                done({'author': 'Fetched Creator', 'url': 'https://dwemermods.com/mods/1'}
                     if row['mod'] == 'Found' else {})
            with patch.object(plugin.DwemerClient, 'lookup', side_effect=lookup), \
                 patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()), \
                 patch.object(plugin, 'confirm_overwrite', return_value=True), \
                 patch.object(plugin, 'ask_author', side_effect=[('ok', '   '), ('ok', '')]):
                obj.start(list(mods))
            self.assertEqual(plugin.metadata(paths['Found'])['author'], 'Fetched Creator')
            self.assertEqual([row['status'] for row in obj.rows], ['Updated', 'Skipped: no author entered', 'Skipped: no author entered'])
            self.assertTrue(all(paths[name].read_bytes() == original for name, original in unchanged.items()))
            self.assertEqual(refreshed, [True])

    def test_blank_ok_accepts_dialog_but_all_remains_disabled(self):
        dialog = plugin.AuthorDialog(None, 'Unknown', 'No author found', 2)
        self.assertTrue(dialog.ok.isEnabled())
        self.assertFalse(dialog.all.isEnabled())
        dialog.ok.click()
        self.assertEqual(dialog.action, 'ok')
        self.assertEqual(dialog.result(), plugin.QDialog.DialogCode.Accepted)

    def test_browser_transport_keeps_requests_separate_and_ignores_cancelled_reply(self):
        from PyQt6.QtCore import QProcess
        with tempfile.TemporaryDirectory() as profile, patch.object(plugin, 'QProcess') as process_type:
            browser = plugin.DwemerBrowser(ROOT, Path(profile))
            process = process_type.return_value
            first, second = unittest.mock.Mock(), unittest.mock.Mock()
            one = browser.get('https://dwemermods.com/mods/1', first)
            two = browser.get('https://dwemermods.com/mods/2', second)
            self.assertNotEqual(one, two)
            process.write.assert_not_called()
            browser.receive({'event': 'ready'})
            self.assertEqual(process.write.call_count, 1)
            sent = [__import__('json').loads(call.args[0]) for call in process.write.call_args_list]
            self.assertEqual([item['url'] for item in sent], ['https://dwemermods.com/mods/1'])
            browser.cancel(one)
            sent = [__import__('json').loads(call.args[0]) for call in process.write.call_args_list]
            self.assertEqual([item['url'] for item in sent if item['action'] == 'fetch'],
                             ['https://dwemermods.com/mods/1', 'https://dwemermods.com/mods/2'])
            browser.receive({'id': one, 'html': 'Wrong row', 'error': ''})
            browser.receive({'id': two, 'html': 'Second row', 'error': ''})
            first.assert_not_called()
            second.assert_called_once_with('Second row', '')
            browser.timer.stop()

    def test_session_client_uses_browser_caches_result_and_cancels_pending_fetch(self):
        callbacks = []
        browser = types.SimpleNamespace(get=unittest.mock.Mock(side_effect=lambda url, done: callbacks.append(done) or 'request'),
                                        cancel=unittest.mock.Mock())
        client = plugin.DwemerClient(browser=browser)
        found = []
        client.get('https://dwemermods.com/mods/1', lambda html, error: found.append((html, error)))
        callbacks[0]('Creator page', '')
        client.get('https://dwemermods.com/mods/1', lambda html, error: found.append((html, error)))
        self.assertEqual(browser.get.call_count, 1)
        self.assertEqual(found, [('Creator page', ''), ('Creator page', '')])
        client.get('https://dwemermods.com/mods/2', lambda html, error: found.append((html, error)))
        client.close()
        browser.cancel.assert_called_once_with('request')
        callbacks[-1]('Late page', '')
        self.assertEqual(len(found), 2)

    def test_helper_allows_only_dwemer_catalogue_and_detail_requests(self):
        spec = importlib.util.spec_from_file_location('browser_helper', REPO / 'nexus_author_support' / 'dwemer_browser.py')
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        for url in ['https://dwemermods.com/mods?search=Example', 'https://dwemermods.com/mods/123?lang=en']:
            self.assertTrue(helper.allowed_url(url))
        for url in ['https://example.com/', 'https://dwemermods.com/login', 'http://dwemermods.com/mods/1',
                    'https://dwemermods.com.evil.test/mods/1', 'https://dwemermods.com@evil.test/mods/1']:
            self.assertFalse(helper.allowed_url(url))

    def test_author_update_waits_until_sign_in_window_is_closed(self):
        obj = plugin.NexusAuthorMetadata()
        obj.browser = types.SimpleNamespace(login_open=True)
        with patch.object(plugin.QMessageBox, 'information') as message:
            obj.start(['Example'])
        self.assertFalse(obj.busy)
        self.assertEqual(message.call_count, 1)

    def test_manual_batch_saves_when_meta_ini_is_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            mods, paths = {}, {}
            for name in ("RB's set N4 - PBR", "RB's set N8 - PBR"):
                directory = Path(folder) / name
                directory.mkdir()
                paths[name] = directory / 'meta.ini'
                mods[name] = types.SimpleNamespace(
                    absolutePath=lambda directory=directory: str(directory), nexusId=lambda: -1,
                    gameName=lambda: 'SkyrimSE', repository=lambda: '')
            obj = plugin.NexusAuthorMetadata()
            refreshed = []
            obj.organizer = types.SimpleNamespace(
                modList=lambda: types.SimpleNamespace(getMod=mods.get), pluginDataPath=lambda: folder,
                refresh=lambda: refreshed.append(True), onNextRefresh=lambda done, immediate: done())
            with patch.object(plugin.DwemerClient, 'lookup', side_effect=lambda row, done: done({})), \
                 patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()), \
                 patch.object(plugin, 'ask_author', return_value=('all', 'RB')):
                obj.start(list(mods))
            self.assertEqual([row['status'] for row in obj.rows], ['Updated', 'Updated'])
            self.assertTrue(all(plugin.metadata(path)['author'] == 'RB' for path in paths.values()))
            self.assertTrue(all([p.name for p in path.parent.iterdir()] == ['meta.ini'] for path in paths.values()))
            self.assertEqual(refreshed, [True])

    def test_missing_metadata_save_preserves_a_competing_new_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'meta.ini'
            original_link = plugin.os.link
            def competing_create(temporary, destination):
                path.write_text('[General]\nauthor=Someone else\n', encoding='utf-8')
                original_link(temporary, destination)
            with patch.object(plugin.os, 'link', side_effect=competing_create):
                with self.assertRaisesRegex(OSError, 'created during update'):
                    plugin.write_author(path, 'RB', expected_author='')
            self.assertEqual(plugin.metadata(path)['author'], 'Someone else')
            self.assertEqual([p.name for p in path.parent.iterdir()], ['meta.ini'])

    def test_selected_dwemer_page_with_named_creator_saves_without_manual_prompt(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'meta.ini'
            path.write_text('[General]\nauthor=\n', encoding='utf-8')
            mod = types.SimpleNamespace(absolutePath=lambda: folder, nexusId=lambda: 0,
                                        gameName=lambda: 'SkyrimSE', repository=lambda: '')
            obj = plugin.NexusAuthorMetadata()
            obj.organizer = types.SimpleNamespace(
                modList=lambda: types.SimpleNamespace(getMod=lambda name: mod),
                pluginDataPath=lambda: folder, refresh=lambda: None,
                onNextRefresh=lambda done, immediate: done())
            url = 'https://dwemermods.com/mods/5242?lang=en'
            detail = self.dwemer_detail('Firon').replace('/known-authors/?q=creator', '/known-authors/firon')
            def get(client, requested, done):
                done(self.search_card("Firon&#39;sFactory Hetz-Hexe 3BA SMP", 5242)
                     if '/mods?' in requested else detail, '')
            with patch.object(plugin.DwemerClient, 'get', new=get), \
                 patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()), \
                 patch.object(plugin, 'choose_dwemer', return_value=url) as picker, \
                 patch.object(plugin, 'ask_author') as manual:
                obj.start(["Firon'sFactory Hetz-Hexe"])
            self.assertEqual(picker.call_count, 1)
            manual.assert_not_called()
            self.assertEqual(plugin.metadata(path)['author'], 'Firon')
            self.assertEqual(obj.rows[0]['source'], 'dwemer')
            self.assertFalse(obj.busy)

    def test_existing_authors_require_confirmation_before_lookups(self):
        for decision in ('cancel', 'overwrite', 'cancel_manual'):
            with self.subTest(decision=decision), tempfile.TemporaryDirectory() as folder:
                mods, paths = {}, {}
                for name, author in [('Existing', 'Old Author'), ('Blank', '')]:
                    directory = Path(folder) / name
                    directory.mkdir()
                    paths[name] = directory / 'meta.ini'
                    paths[name].write_text(f'[General]\nauthor={author}\n', encoding='utf-8')
                    mods[name] = types.SimpleNamespace(
                        absolutePath=lambda directory=directory: str(directory), nexusId=lambda: 0,
                        gameName=lambda: 'SkyrimSE', repository=lambda: '')
                obj = plugin.NexusAuthorMetadata()
                refresh = unittest.mock.Mock()
                obj.organizer = types.SimpleNamespace(
                    modList=lambda: types.SimpleNamespace(getMod=mods.get), pluginDataPath=lambda: folder,
                    refresh=refresh, onNextRefresh=lambda done, immediate: done())
                confirmed = []
                def confirm(parent, rows):
                    self.assertEqual([(row['mod'], row['original_author']) for row in rows], [('Existing', 'Old Author')])
                    confirmed.append(True)
                    return decision != 'cancel'
                def lookup(row, done):
                    self.assertTrue(confirmed)
                    self.assertEqual(plugin.metadata(paths['Existing'])['author'], 'Old Author')
                    done({})
                with patch.object(plugin, 'confirm_overwrite', side_effect=confirm) as confirm_box, \
                     patch.object(plugin.DwemerClient, 'lookup', side_effect=lookup) as search, \
                     patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()), \
                     patch.object(plugin, 'ask_author', return_value=('cancel', '') if decision == 'cancel_manual' else ('all', 'New Author')):
                    obj.start(list(mods))
                self.assertEqual(confirm_box.call_count, 1)
                self.assertEqual(search.call_count, 0 if decision == 'cancel' else 2)
                self.assertFalse(obj.busy)
                self.assertEqual(plugin.metadata(paths['Existing'])['author'], 'New Author' if decision == 'overwrite' else 'Old Author')
                self.assertEqual(plugin.metadata(paths['Blank'])['author'], 'New Author' if decision == 'overwrite' else '')
                self.assertEqual(refresh.call_count, int(decision == 'overwrite'))

    def test_overwrite_rechecks_author_snapshot_and_preserves_unrelated_values(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'meta.ini'
            path.write_text('[General]\nauthor=Old\nmodid=123\nnotes=Keep me\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'changed since confirmation'):
                plugin.write_author(path, 'New', expected_author='Wrong snapshot')
            self.assertEqual(plugin.metadata(path)['author'], 'Old')
            self.assertTrue(plugin.write_author(path, 'Créateur, Team', expected_author='Old'))
            self.assertEqual(plugin.metadata(path)['author'], 'Créateur, Team')
            settings = QSettings(str(path), QSettings.Format.IniFormat)
            self.assertEqual(settings.value('modid'), '123')
            self.assertEqual(settings.value('notes'), 'Keep me')
            self.assertFalse(plugin.write_author(path, 'Créateur, Team', expected_author='Créateur, Team'))
            with self.assertRaisesRegex(ValueError, 'changed since confirmation'):
                plugin.write_author(path, 'Another', expected_author='Old')

    def test_overwrite_dialog_cancel_default_and_buttons(self):
        from PyQt6.QtCore import QTimer
        for overwrite in (False, True):
            def click():
                dialog = app.activeModalWidget()
                self.assertEqual(dialog.defaultButton(), dialog.button(plugin.QMessageBox.StandardButton.Cancel))
                if overwrite:
                    next(button for button in dialog.buttons() if button.text() == 'Overwrite').click()
                else:
                    dialog.reject()
            QTimer.singleShot(0, click)
            self.assertEqual(plugin.confirm_overwrite(None, [{'mod': 'Example', 'original_author': 'Old'}]), overwrite)

    def test_dwemer_batch_saves_found_and_manual_authors_or_cancels_all(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel), tempfile.TemporaryDirectory() as folder:
                mods = {}
                paths = {}
                for name in ('Found', 'Unresolved'):
                    directory = Path(folder) / name
                    directory.mkdir()
                    paths[name] = directory / 'meta.ini'
                    paths[name].write_text('[General]\nauthor=\n', encoding='utf-8')
                    mods[name] = types.SimpleNamespace(
                        absolutePath=lambda directory=directory: str(directory), nexusId=lambda: 0,
                        gameName=lambda: 'SkyrimSE', repository=lambda: '')
                obj = plugin.NexusAuthorMetadata()
                refreshed = []
                obj.organizer = types.SimpleNamespace(
                    modList=lambda: types.SimpleNamespace(getMod=mods.get), pluginDataPath=lambda: folder,
                    refresh=lambda: refreshed.append(True), onNextRefresh=lambda done, immediate: done())
                def lookup(row, done):
                    # Neither earlier lookups nor prompts may write before completion.
                    self.assertTrue(all(plugin.metadata(path)['author'] == '' for path in paths.values()))
                    done({'author': 'Found Creator', 'url': 'https://dwemermods.com/mods/1'}
                         if row['mod'] == 'Found' else {})
                with patch.object(plugin.DwemerClient, 'lookup', side_effect=lookup), \
                     patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()), \
                     patch.object(plugin, 'ask_author', return_value=('cancel', '') if cancel else ('all', 'Manual Creator')):
                    obj.start(list(mods))
                self.assertFalse(obj.busy)
                self.assertEqual(plugin.metadata(paths['Found'])['author'], '' if cancel else 'Found Creator')
                self.assertEqual(plugin.metadata(paths['Unresolved'])['author'], '' if cancel else 'Manual Creator')
                self.assertEqual(len(refreshed), 0 if cancel else 1)

    def dwemer_detail(self, author='Real Creator'):
        return ('<script type="application/ld+json">{"author":{"name":"Uploader"}}</script>'
                '<div class="mod-meta-row"><span>Uploaded by: '
                '<a class="mod-author-link" href="/users/uploader">Uploader</a></span>'
                '<span>Created by: <a class="mod-category-link" href="/known-authors/?q=creator">'
                + author + '</a></span></div>'
                '<a class="mod-category-link" href="/known-authors/?q=other">Description credit</a>')

    def search_card(self, title, modid):
        return f'<h3 class="mod-title"><a href="/mods/{modid}">{title}</a></h3>'

    def dwemer_lookup(self, row, search_html):
        client = plugin.DwemerClient()
        urls, results = [], []
        def get(url, callback):
            urls.append(url)
            callback(search_html if '/mods?' in url else self.dwemer_detail(), '')
        client.get = get
        with patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()):
            client.lookup(row, results.append)
        return urls, results[0]

    def test_dwemer_reads_creator_not_uploader_or_description_credits(self):
        page = plugin.DwemerPage(self.dwemer_detail('Cr&eacute;ateur &amp; Team'))
        self.assertEqual(page.author, 'Créateur & Team')
        self.assertEqual(plugin.DwemerPage('<script>{"author":"Uploader"}</script>').author, '')

    def test_dwemer_plain_text_creator_is_read_without_accepting_uploader(self):
        html = ('<div class="mod-meta-row"><span class="mod-meta-uploader">'
                '<span class="mod-category-link">Uploader</span></span>'
                '<span class="mod-meta-creator"><strong>Created by:</strong>'
                '<span class="mod-category-link">Dint999</span></span></div>'
                '<span class="mod-category-link">Description author</span>')
        self.assertEqual(plugin.DwemerPage(html).author, 'Dint999')
        self.assertEqual(plugin.DwemerPage(html.replace('Dint999', '—')).author, '')

    def test_automatic_lookup_reuses_existing_plugin_session_without_signin(self):
        obj = plugin.NexusAuthorMetadata()
        obj.browser = unittest.mock.Mock()
        with patch.object(plugin, 'DwemerClient') as client:
            result = obj.automatic_dwemer_client()
        client.assert_called_once_with(browser=obj.browser)
        self.assertIs(result, client.return_value)
        obj.browser.sign_in.assert_not_called()

    def test_automatic_lookup_uses_saved_profile_and_does_not_create_a_new_one(self):
        for saved in (False, True):
            with self.subTest(saved=saved), tempfile.TemporaryDirectory() as folder:
                obj = plugin.NexusAuthorMetadata()
                obj.browser_profile_path = lambda: Path(folder) if saved else Path(folder) / 'absent'
                browser = unittest.mock.Mock()
                with patch.object(obj, 'get_browser', return_value=browser) as get_browser, patch.object(plugin, 'DwemerClient') as client:
                    obj.automatic_dwemer_client()
                client.assert_called_once_with(browser=browser if saved else None)
                self.assertEqual(get_browser.call_count, int(saved))
                browser.sign_in.assert_not_called()

    def test_dwemer_saved_url_avoids_name_search(self):
        urls, result = self.dwemer_lookup({'mod': 'Renamed', 'url': 'https://www.dwemermods.com/mods/3354#files'}, '')
        self.assertEqual(urls, ['https://dwemermods.com/mods/3354?lang=en'])
        self.assertEqual(result['author'], 'Real Creator')
        for url in ['https://evil.com/mods/1', 'https://dwemermods.com.evil.com/mods/1',
                    'https://dwemermods.com@evil.com/mods/1', 'https://dwemermods.com/mods', 'http://[']:
            self.assertEqual(plugin.dwemer_url(url), '')

    def test_dwemer_title_or_unverified_archive_cannot_auto_assign_author(self):
        for row in [{'mod': 'Example Armor'}, {'mod': 'My renamed mod', 'installationFile': r'C:\Downloads\Example Armor.7z'}]:
            urls, result = self.dwemer_lookup(row, self.search_card('Example Armor', 12))
            self.assertNotIn('author', result)

    def test_dwemer_ambiguous_partial_and_paginated_results_need_picker(self):
        for html in [self.search_card('Example Armor', 1) + self.search_card('Example Armor', 2),
                     self.search_card('Example Armor Recolor', 1),
                     self.search_card('Example Armor', 1) + '<a href="/mods?search=Example&amp;page=2">2</a>']:
            urls, result = self.dwemer_lookup({'mod': 'Example Armor'}, html)
            self.assertNotIn('author', result)
            self.assertTrue(result['candidates'])
            self.assertTrue(all('/mods?' in url for url in urls))

    def test_dwemer_search_uses_cleaned_archive_and_skips_other_games(self):
        urls, result = self.dwemer_lookup({'mod': 'Renamed', 'installationFile': 'Example_Armor-12345-1-0.7z'}, '')
        self.assertTrue(any('search=Example+Armor' in url for url in urls))
        self.assertIn('No unique exact', result['error'])
        urls, result = self.dwemer_lookup({'mod': 'Example Armor', 'game': 'Fallout4'}, '')
        self.assertEqual(urls, [])
        self.assertIn('supports Skyrim', result['error'])

    def test_dwemer_result_picker_and_cancel(self):
        for choice in (None, '', 'https://dwemermods.com/mods/12?lang=en'):
            obj = plugin.NexusAuthorMetadata()
            obj.busy = True
            obj.token = 'batch'
            obj.rows = [{'mod': 'Test', 'status': 'Failed: Nexus'}]
            obj.progress = types.SimpleNamespace(hide=lambda: None, show=lambda: None)
            obj.finish = lambda: setattr(obj, 'busy', False)
            obj.dwemer = types.SimpleNamespace(detail=unittest.mock.Mock())
            with patch.object(plugin, 'choose_dwemer', return_value=choice), patch.object(plugin.QTimer, 'singleShot') as schedule:
                obj.dwemer_result('batch', obj.rows[0], {'candidates': [{'title': 'Test', 'url': 'url'}]})
            if choice is None:
                self.assertFalse(obj.busy)
                schedule.assert_not_called()
            elif choice:
                self.assertEqual(obj.dwemer.detail.call_args.args[0], choice)
            else:
                self.assertIn('dwemer_status', obj.rows[0])
                self.assertEqual(schedule.call_count, 1)

    def test_dwemer_picker_can_select_page_manual_or_cancel(self):
        candidates = [{'title': 'Example Armor', 'url': 'https://dwemermods.com/mods/12?lang=en'}]
        for index, accepted, expected in [(1, True, candidates[0]['url']), (0, True, ''), (0, False, None)]:
            with patch.object(plugin.QInputDialog, 'getItem', side_effect=lambda parent, title, label, items, current, editable: (items[index], accepted)):
                self.assertEqual(plugin.choose_dwemer(None, 'Installed name', candidates), expected)

    def test_batch_falls_back_when_nexus_unavailable_or_mod_has_no_id(self):
        for modid in (0, 123):
            with self.subTest(modid=modid), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'meta.ini'
                path.write_text('[General]\nauthor=\n', encoding='utf-8')
                mod = types.SimpleNamespace(absolutePath=lambda: folder, nexusId=lambda: modid,
                                            gameName=lambda: 'SkyrimSE', repository=lambda: 'Nexus')
                obj = plugin.NexusAuthorMetadata()
                bridge = unittest.mock.Mock(side_effect=RuntimeError('Offline'))
                obj.organizer = types.SimpleNamespace(
                    modList=lambda: types.SimpleNamespace(getMod=lambda name: mod),
                    pluginDataPath=lambda: folder, refresh=lambda: None,
                    onNextRefresh=lambda callback, immediate: callback(), createNexusBridge=bridge)
                with patch.object(plugin, 'ask_author', return_value=('ok', 'Manual Author')) as prompt, \
                     patch.object(plugin.DwemerClient, 'lookup', side_effect=lambda row, done: done({})), \
                     patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, callback: callback()):
                    obj.start(['Local mod'])
                self.assertEqual(prompt.call_count, 1)
                self.assertEqual(bridge.call_count, int(modid > 0))
                self.assertEqual(plugin.metadata(path)['author'], 'Manual Author')
                self.assertFalse(obj.busy)

    def test_manual_fallback_saves_author_without_nexus_id(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'meta.ini'
            path.write_text('[General]\nauthor=\nmodid=0\ngameName=\n', encoding='utf-8')
            mod = types.SimpleNamespace(absolutePath=lambda: folder, nexusId=lambda: 0, gameName=lambda: '')
            obj = plugin.NexusAuthorMetadata()
            obj.window = None
            obj.busy = True
            obj.token = 'test'
            obj.rows = [{'mod': 'Local mod', 'path': str(path), 'game': '', 'modid': 0,
                         'status': 'Skipped: no Nexus game/mod ID'}]
            refreshed = []
            obj.organizer = types.SimpleNamespace(
                modList=lambda: types.SimpleNamespace(getMod=lambda name: mod),
                pluginDataPath=lambda: folder, refresh=lambda: refreshed.append(True))
            obj.finish = lambda: None
            with patch.object(plugin, 'ask_author', return_value=('ok', 'Créateur, Team')) as prompt:
                obj.prompt_missing_authors()
            self.assertIn('Local mod', prompt.call_args.args[1])
            obj.apply()
            self.assertEqual(plugin.metadata(path)['author'], 'Créateur, Team')
            self.assertEqual(obj.rows[0]['status'], 'Updated')
            self.assertEqual(refreshed, [True])

    def manual_batch(self):
        obj = plugin.NexusAuthorMetadata()
        obj.rows = [dict(mod=str(i), game='SkyrimSE', modid=i, status=status)
                    for i, status in enumerate([
                        'Failed: unavailable', 'Skipped: Nexus returned no author',
                        'Skipped: no Nexus game/mod ID', 'Ready', 'Skipped: author already present'])]
        return obj

    def test_all_sets_remaining_mods_and_preserves_other_authors(self):
        obj = self.manual_batch()
        untouched = [dict(row) for row in obj.rows[3:]]
        with patch.object(plugin, 'ask_author', return_value=('all', 'Team')) as prompt:
            self.assertTrue(obj.prompt_missing_authors())
        self.assertEqual(prompt.call_count, 1)
        self.assertEqual(prompt.call_args.args[3], 3)
        self.assertEqual([row['author'] for row in obj.rows[:3]], ['Team'] * 3)
        self.assertEqual(obj.rows[3:], untouched)

    def test_ok_advances_and_all_only_sets_remaining_mods(self):
        obj = self.manual_batch()
        with patch.object(plugin, 'ask_author', side_effect=[('ok', 'First'), ('all', 'Team')]) as prompt:
            self.assertTrue(obj.prompt_missing_authors())
        self.assertEqual(prompt.call_count, 2)
        self.assertEqual([row['author'] for row in obj.rows[:3]], ['First', 'Team', 'Team'])

    def test_cancel_discards_entire_batch_before_saving(self):
        obj = self.manual_batch()
        obj.busy = True
        obj.dwemer_queue = []
        obj.token = 'test'
        obj.progress = types.SimpleNamespace(hide=lambda: None)
        obj.finish = lambda: setattr(obj, 'busy', False)
        obj.organizer = types.SimpleNamespace(onNextRefresh=unittest.mock.Mock())
        with patch.object(plugin, 'ask_author', side_effect=[('ok', 'First'), ('cancel', '')]) as prompt:
            obj.next_dwemer('test')
        self.assertFalse(obj.busy)
        obj.organizer.onNextRefresh.assert_not_called()
        self.assertEqual(prompt.call_count, 2)
        self.assertEqual(obj.rows[0]['status'], 'Cancelled: no change made')
        self.assertEqual(obj.rows[3]['status'], 'Cancelled: no change made')

    def test_dialog_buttons_and_blank_author(self):
        for action in ('ok', 'all', 'cancel'):
            with self.subTest(action=action):
                dialog = plugin.AuthorDialog(None, 'Test mod', 'Nexus unavailable', 3)
                self.assertTrue(dialog.ok.isEnabled())
                self.assertFalse(dialog.all.isEnabled())
                dialog.author.setText('   ')
                self.assertTrue(dialog.ok.isEnabled())
                dialog.author.setText('  Author  ')
                self.assertTrue(dialog.ok.isEnabled())
                self.assertTrue(dialog.all.isEnabled())
                if action == 'cancel':
                    dialog.reject()
                    self.assertEqual(dialog.result(), plugin.QDialog.DialogCode.Rejected)
                else:
                    getattr(dialog, action).click()
                    self.assertEqual(dialog.action, action)
                    self.assertEqual(dialog.result(), plugin.QDialog.DialogCode.Accepted)

    def test_timeout_offers_manual_fallback_and_preserves_fetched_authors(self):
        obj = plugin.NexusAuthorMetadata()
        obj.busy = True
        obj.current = ('SkyrimSE', 1)
        obj.groups = {obj.current: [{'status': ''}], ('SkyrimSE', 2): [{'status': ''}]}
        obj.queue = [('SkyrimSE', 2)]
        ready = {'status': 'Ready', 'author': 'Fetched'}
        obj.rows = [ready, *obj.groups[obj.current], *obj.groups[obj.queue[0]]]
        with patch.object(plugin.QTimer, 'singleShot') as schedule:
            obj.timeout()
        self.assertEqual(ready['status'], 'Ready')
        self.assertIn('timed out', obj.rows[1]['status'])
        self.assertIn('timeout', obj.rows[2]['status'])
        self.assertEqual(obj.queue, [])
        self.assertIsNone(obj.current)
        self.assertEqual(schedule.call_args.args[1], obj.next_request)

    def test_blank_repository_with_nexus_id_is_eligible(self):
        self.assertEqual(plugin.nexus_skip_reason('skyrimse', 35978, ''), '')
        self.assertEqual(plugin.nexus_skip_reason('SkyrimSE', 35978, ' Nexus '), '')
        self.assertEqual(plugin.nexus_skip_reason('SkyrimSE', 0, ''), 'Skipped: no Nexus game/mod ID')
        self.assertEqual(plugin.nexus_skip_reason('SkyrimSE', 35978, 'Other'), 'Skipped: non-Nexus repository')

    def test_qt_metadata_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'meta.ini'
            original = b'[General]\r\nmodid=123\r\ngameName=SkyrimSE\r\nauthor=\r\nnotes="a,b"\r\n\r\n[Plugins]\r\nTest\\value=hello\r\n'
            path.write_bytes(original)
            before = QSettings(str(path), QSettings.Format.IniFormat)
            expected = {key: before.value(key) for key in before.allKeys() if key != 'author'}
            del before
            author = 'Créateur, "Name" \\ Team'
            self.assertTrue(plugin.write_author(path, author))
            after = QSettings(str(path), QSettings.Format.IniFormat)
            self.assertEqual(after.value('author'), author)
            self.assertEqual({key: after.value(key) for key in after.allKeys() if key != 'author'}, expected)
            self.assertFalse(plugin.write_author(path, 'Replacement'))
            self.assertEqual([p.name for p in Path(folder).iterdir()], ['meta.ini'])

    def test_nexus_game_name_reply_completes_request(self):
        from PyQt6.QtCore import QTimer
        obj = plugin.NexusAuthorMetadata()
        obj.busy = True
        obj.token = 'batch'
        obj.current = ('SkyrimSE', 108546)
        row = {}
        obj.groups = {obj.current: [row]}
        obj.timer = QTimer()
        obj.timer.start(60000)
        obj.total = 1
        obj.queue = []
        values = []
        obj.progress = types.SimpleNamespace(setValue=values.append)
        obj.next_request = lambda: None
        obj.received('skyrimspecialedition', 108546, 'batch', {'author': 'Author'})
        self.assertEqual(row, {'status': 'Ready', 'author': 'Author'})
        self.assertFalse(obj.timer.isActive())
        self.assertIsNone(obj.current)
        self.assertEqual(values, [1])

    def test_nexus_error_game_name_stops_batch(self):
        from PyQt6.QtCore import QTimer
        obj = plugin.NexusAuthorMetadata()
        obj.busy = True
        obj.token = 'batch'
        obj.current = ('SkyrimSE', 1)
        first, second = {}, {}
        obj.groups = {obj.current: [first], ('SkyrimSE', 2): [second]}
        obj.queue = [('SkyrimSE', 2)]
        obj.timer = QTimer()
        obj.total = 2
        obj.progress = types.SimpleNamespace(setValue=lambda value: None)
        obj.next_request = lambda: None
        obj.failed('skyrimspecialedition', 1, 0, 'batch', 429, 'Rate limit')
        self.assertEqual(first['status'], 'Failed: Rate limit')
        self.assertFalse(obj.queue)
        self.assertIn('rate limit', second['status'])

    def test_menu_selection_and_no_duplicate(self):
        mod = types.SimpleNamespace(isSeparator=lambda: False, isForeign=lambda: False, isBackup=lambda: False, isOverwrite=lambda: False)
        obj = plugin.NexusAuthorMetadata()
        obj.organizer = types.SimpleNamespace(modList=lambda: types.SimpleNamespace(getMod=lambda name: mod))
        view = QTreeView()
        view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        view.setObjectName('modList')
        model = QStandardItemModel()
        model.appendRow(QStandardItem('First'))
        model.appendRow(QStandardItem('Second'))
        view.setModel(model)
        view.selectAll()
        menu = QMenu(view)
        obj.add_menu(menu, view)
        obj.add_menu(menu, view)
        actions = [action for action in menu.actions() if not action.isSeparator()]
        self.assertEqual(len(actions), 2)
        self.assertEqual(actions[1].text(), 'Sign in to Dwemer…')
        self.assertTrue(actions[0].isEnabled())
        captured = []
        obj.start = lambda names: captured.extend(names)
        actions[0].trigger()
        app.processEvents()
        self.assertEqual(captured, ['First', 'Second'])

    def test_late_response_is_ignored(self):
        obj = plugin.NexusAuthorMetadata()
        obj.busy = False
        obj.received('SkyrimSE', 1, 'stale', {'author': 'Wrong'})
        obj.failed('SkyrimSE', 1, 0, 'stale', 429, 'limit')


class DownloadMetadataTests(unittest.TestCase):
    dwemer_detail = Tests.dwemer_detail
    search_card = Tests.search_card

    def test_reinstall_seeds_blank_archive_author_before_mo2_overwrites_installed_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / 'archive.7z'
            sidecar = Path(str(archive) + '.meta')
            sidecar.write_text('[General]\nauthor=\nurl=https://dwemermods.com/d/token/archive.7z\nversion=\n', encoding='utf-8')
            mod_dir = Path(folder) / 'mod'
            mod_dir.mkdir()
            meta = mod_dir / 'meta.ini'
            meta.write_text('[General]\nauthor=My Known Author\nversion=d2026.12.16.0\n', encoding='utf-8')
            mod = types.SimpleNamespace(absolutePath=lambda: str(mod_dir), name=lambda: 'Mod', installationFile=lambda: str(archive))
            obj = plugin.NexusAuthorMetadata()
            obj.onInstallationStart(str(archive), True, mod)
            # Model MO2's unconditional copy from archive .meta into installed meta.ini.
            author_from_archive = QSettings(str(sidecar), QSettings.Format.IniFormat).value('author')
            self.assertEqual(author_from_archive, 'My Known Author')
            ini = QSettings(str(meta), QSettings.Format.IniFormat)
            ini.setValue('author', author_from_archive)
            ini.sync()
            plugin.write_installed_metadata(meta, {'version': '1.0', '_dwemer': True})
            self.assertEqual(plugin.metadata(meta)['author'], 'My Known Author')
            self.assertEqual(QSettings(str(meta), QSettings.Format.IniFormat).value('version'), '1.0')

    def test_reinstall_end_restores_erased_author_but_preserves_nonblank_new_author(self):
        for new_author, expected in (('', 'Preserved Author'), ('New Valid Author', 'New Valid Author')):
            with self.subTest(new_author=new_author), tempfile.TemporaryDirectory() as folder:
                archive = Path(folder) / 'archive.7z'
                meta = Path(folder) / 'meta.ini'
                meta.write_text('[General]\nauthor=Preserved Author\nrepository=Dwemer\n', encoding='utf-8')
                mod = types.SimpleNamespace(absolutePath=lambda: folder, name=lambda: 'Mod', installationFile=lambda: str(archive))
                obj = plugin.NexusAuthorMetadata()
                obj.organizer = types.SimpleNamespace(modList=lambda: types.SimpleNamespace(getMod=lambda name: mod),
                    downloadsPath=lambda: folder, onNextRefresh=lambda done, immediate: done(), refresh=lambda: None)
                obj.onInstallationStart(str(archive), True, mod)
                installed = QSettings(str(meta), QSettings.Format.IniFormat)
                installed.setValue('author', new_author)
                installed.sync()
                with patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()):
                    obj.onInstallationEnd(plugin.mobase.InstallResult.SUCCESS, mod)
                self.assertEqual(plugin.metadata(meta)['author'], expected)

    def test_manual_author_sync_updates_archive_for_next_reinstall(self):
        from nexus_author_support.download_metadata import sync_archive_author
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / 'archive.7z'
            sidecar = Path(str(archive) + '.meta')
            sidecar.write_text('[General]\nauthor=Old Author\nurl=https://dwemermods.com/d/token/archive.7z\nversion=2.0\n', encoding='utf-8')
            self.assertFalse(sync_archive_author(archive, 'Chosen Author'))
            self.assertTrue(sync_archive_author(archive, 'Chosen Author', overwrite=True))
            ini = QSettings(str(sidecar), QSettings.Format.IniFormat)
            self.assertEqual(ini.value('author'), 'Chosen Author')
            self.assertEqual(ini.value('version'), '2.0')

    def test_preservation_observer_never_claims_archive_or_restores_canceled_install(self):
        obj = plugin.NexusAuthorMetadata()
        self.assertFalse(obj.isArchiveSupported(object()))
        self.assertFalse(obj.isManualInstaller())
        self.assertEqual(obj.install(), plugin.mobase.InstallResult.NOT_ATTEMPTED)
        obj.preserved_install_author = (Path('archive.7z'), 'Author')
        with patch.object(plugin.QTimer, 'singleShot') as schedule:
            obj.onInstallationEnd(plugin.mobase.InstallResult.CANCELED, None)
        schedule.assert_not_called()
        self.assertIsNone(obj.preserved_install_author)
    def file_card(self, filename='Example Armor.7z', version='1.2', file_id='10'):
        return (f'<article class="file-item file-card" data-file-id="{file_id}">'
                f'<span class="file-name">{filename}</span><span class="file-version-chip">'
                f'<i class="bi bi-tag"></i>{version}</span></article>')

    def archive_lookup(self, files, search=None, details=None):
        from nexus_author_support.download_metadata import ArchiveLookup
        results = []
        def get(url, done):
            if '/mods?' in url:
                done(search if search is not None else self.search_card('Example Armor', 12), '')
            elif '/tab/files' in url:
                done(files, '')
            else:
                done(details if details is not None else self.dwemer_detail(), '')
        lookup = ArchiveLookup(types.SimpleNamespace(get=get), plugin.DwemerPage)
        with patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()):
            lookup.lookup('example-armor.7z', results.append)
        return results[0]

    def test_file_version_is_from_exact_archive_not_main_version(self):
        result = self.archive_lookup(self.file_card('Example Armor Main.7z', '9.0') + self.file_card(version='1.2'))
        self.assertEqual(result['version'], '1.2')
        self.assertEqual(result['author'], 'Real Creator')
        self.assertEqual(result['file_id'], '10')

    def test_other_body_version_or_extension_is_not_a_match(self):
        for name in ('Example Armor UBE.7z', 'Example Armor v2.7z', 'Example Armor.zip'):
            self.assertIn('error', self.archive_lookup(self.file_card(name)))

    def test_duplicate_archive_names_or_paginated_search_are_rejected(self):
        self.assertIn('error', self.archive_lookup(self.file_card() + self.file_card(file_id='11')))
        search = self.search_card('Example Armor', 12) + '<a href="/mods?page=2">2</a>'
        self.assertIn('error', self.archive_lookup(self.file_card(), search=search))

    def test_missing_creator_does_not_use_uploader_or_filename_guess(self):
        result = self.archive_lookup(self.file_card(), details='<div class="mod-meta-row"><a href="/users/uploader">Uploader</a></div>')
        self.assertEqual(result['author'], '')
        self.assertEqual(result['version'], '1.2')

    def test_signed_urls_are_only_accepted_from_dwemer_download_hosts(self):
        from nexus_author_support.download_metadata import download_name, archive_key
        self.assertEqual(download_name('https://cdn.dwemermods.com/d/token/example-armor.7z?key=private'), 'example-armor.7z')
        for url in ('https://dwemermods.com.evil.org/d/t/a.7z', 'https://evil.com/d/t/a.7z', 'http://dwemermods.com/d/t/a.7z'):
            self.assertEqual(download_name(url), '')
        self.assertEqual(archive_key('[Author] Example_Armor.7z'), archive_key('author-example-armor.7z'))

    def test_year_inside_archive_title_is_not_stripped_as_a_version(self):
        from nexus_author_support.download_metadata import ArchiveLookup
        lookup = ArchiveLookup(types.SimpleNamespace(get=lambda url, done: None), plugin.DwemerPage)
        lookup.lookup('kirax-bdor-2024-female-collection.rar', lambda result: None)
        self.assertIn('bdor 2024 female collection', lookup.queries)

    def test_legacy_main_and_additional_urls_keep_mod_and_file_ids_separate(self):
        from nexus_author_support.download_metadata import download_name, download_page
        main = 'https://dwemermods.com/downloads/mod/3546/beyond-reach-lotd-display.zip'
        extra = 'https://dwemermods.com/downloads/additional/814/baka-new-keywords-manual.7z'
        self.assertEqual(download_name(main), 'beyond-reach-lotd-display.zip')
        self.assertEqual(download_page(main), 'https://dwemermods.com/mods/3546?lang=en')
        self.assertEqual(download_name(extra), 'baka-new-keywords-manual.7z')
        self.assertEqual(download_page(extra), '')

    def test_moved_downloads_folder_resolves_existing_archive_sidecar(self):
        from nexus_author_support.download_metadata import resolve_archive
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'Example.7z'
            Path(str(path) + '.meta').write_text('[General]\n', encoding='utf-8')
            self.assertEqual(resolve_archive('Z:/old-downloads/Example.7z', folder), path)

    def test_atomic_installed_update_preserves_existing_author_version_and_other_keys(self):
        from nexus_author_support.download_metadata import write_installed_metadata
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'meta.ini'
            path.write_text('[General]\nauthor=My Author\nversion=3.4\ncategory=42\n', encoding='utf-8')
            result = {'author': 'Site Author', 'version': '1.2', 'url': 'https://dwemermods.com/mods/12'}
            self.assertTrue(write_installed_metadata(path, result))
            ini = QSettings(str(path), QSettings.Format.IniFormat)
            self.assertEqual(ini.value('author'), 'My Author')
            self.assertEqual(ini.value('version'), '3.4')
            self.assertEqual(ini.value('category'), '42')
            self.assertEqual(ini.value('url'), result['url'])
            self.assertFalse(write_installed_metadata(path, result))

    def test_installed_date_placeholder_is_replaced_by_exact_file_version(self):
        from nexus_author_support.download_metadata import write_installed_metadata
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'meta.ini'
            path.write_text('[General]\nauthor=\nversion=d2026.12.16\n', encoding='utf-8')
            self.assertTrue(write_installed_metadata(path, {'author': 'Creator', 'version': '1.2'}))
            ini = QSettings(str(path), QSettings.Format.IniFormat)
            self.assertEqual(ini.value('version'), '1.2')
            self.assertEqual(ini.value('author'), 'Creator')

    def test_mo2_four_component_date_placeholder_updates_preserving_beate_author(self):
        from nexus_author_support.download_metadata import write_installed_metadata
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'meta.ini'
            path.write_text('[General]\nauthor=StrangerT\nversion=d2026.12.16.0\ncategory=42\n', encoding='utf-8')
            self.assertTrue(write_installed_metadata(path, {'author': 'StrangerT', 'version': '1.0'}))
            ini = QSettings(str(path), QSettings.Format.IniFormat)
            self.assertEqual(ini.value('version'), '1.0')
            self.assertEqual(ini.value('author'), 'StrangerT')
            self.assertEqual(ini.value('category'), '42')

    def test_missing_or_failed_version_lookup_defaults_to_one_without_guessing_author(self):
        from nexus_author_support.download_metadata import AutomaticDwemerMetadata
        for response in ({'error': 'No unique exact match'},
                         {'version': '', 'author': '', 'url': 'https://dwemermods.com/mods/1'},
                         {'version': '2.3', 'url': 'https://dwemermods.com/mods/1'}):
            with self.subTest(response=response), tempfile.TemporaryDirectory() as folder:
                archive = Path(folder) / 'ube-bdor-beate.rar'
                meta = Path(str(archive) + '.meta')
                url = 'https://dwemermods.com/d/token/ube-bdor-beate.rar'
                meta.write_text(f'[General]\nurl={url}\nversion=\nauthor=StrangerT\n', encoding='utf-8')
                mod_path = Path(folder) / 'mod'
                mod_path.mkdir()
                (mod_path / 'meta.ini').write_text('[General]\nauthor=StrangerT\nversion=d2026.12.16.0\n', encoding='utf-8')
                mod = types.SimpleNamespace(name=lambda: 'Bete UBE', installationFile=lambda: str(archive), absolutePath=lambda: str(mod_path))
                organizer = types.SimpleNamespace(
                    downloadManager=lambda: types.SimpleNamespace(onDownloadComplete=lambda callback: None),
                    modList=lambda: types.SimpleNamespace(onModInstalled=lambda callback: None, getMod=lambda name: mod),
                    downloadsPath=lambda: folder, onNextRefresh=lambda done, immediate: done(), refresh=lambda: None)
                auto = AutomaticDwemerMetadata(types.SimpleNamespace(organizer=organizer), None, None)
                auto.active = archive
                auto.active_urls = url
                auto.client = types.SimpleNamespace(close=lambda: None, deleteLater=lambda: None)
                auto.waiting_mods[str(archive)] = {'Bete UBE'}
                auto.finished(dict(response))
                expected = response.get('version') or '1.0'
                self.assertEqual(QSettings(str(meta), QSettings.Format.IniFormat).value('version'), expected)
                ini = QSettings(str(mod_path / 'meta.ini'), QSettings.Format.IniFormat)
                self.assertEqual(ini.value('version'), expected)
                self.assertEqual(ini.value('author'), 'StrangerT')

    def test_ube_localized_date_version_is_replaced_but_real_version_is_preserved(self):
        from nexus_author_support.download_metadata import write_installed_metadata
        for current, expected in (('12.0.0.0/16/2026', '1.0'), ('12/16/2026', '1.0'), ('2.4.1', '2.4.1')):
            with self.subTest(current=current), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'meta.ini'
                path.write_text(f'[General]\nauthor=StrangerT\nversion={current}\n', encoding='utf-8')
                write_installed_metadata(path, {'version': '1.0'})
                self.assertEqual(QSettings(str(path), QSettings.Format.IniFormat).value('version'), expected)

    def test_dwemer_link_enables_native_menu_and_clears_false_nexus_updates(self):
        from nexus_author_support.download_metadata import write_installed_metadata
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'meta.ini'
            path.write_text('[General]\nmodid=0\nversion=1.0\nnewestVersion=99\nnexusFileStatus=0\n'
                            'url=https://original.example/mod\nhasCustomURL=false\n', encoding='utf-8')
            result = {'url': 'https://dwemermods.com/mods/1747?lang=en', '_dwemer': True}
            self.assertTrue(write_installed_metadata(path, result))
            ini = QSettings(str(path), QSettings.Format.IniFormat)
            self.assertEqual(ini.value('url'), 'https://dwemermods.com/mods/1747')
            self.assertEqual(ini.value('hasCustomURL'), 'true')
            self.assertEqual(ini.value('dwemerOriginalURL'), 'https://original.example/mod')
            self.assertEqual(ini.value('nexusFileStatus'), '1')
            self.assertEqual(ini.value('newestVersion'), '')
            self.assertEqual(ini.value('dwemerUpdateStatus'), 'not-checked')
            self.assertFalse(write_installed_metadata(path, result))

    def test_nexus_backed_mod_keeps_real_nexus_update_metadata(self):
        from nexus_author_support.download_metadata import write_installed_metadata
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'meta.ini'
            path.write_text('[General]\nmodid=123\nversion=1.0\nnewestVersion=2.0\nnexusFileStatus=4\n', encoding='utf-8')
            self.assertFalse(write_installed_metadata(path, {'_dwemer': True}))
            ini = QSettings(str(path), QSettings.Format.IniFormat)
            self.assertEqual(ini.value('nexusFileStatus'), '4')
            self.assertEqual(ini.value('newestVersion'), '2.0')

    def test_dobart_long_archive_discovers_short_title_and_keeps_exact_file_check(self):
        from urllib.parse import parse_qs, urlsplit
        from nexus_author_support.download_metadata import ArchiveLookup
        for title in ('', 'BDOR Dobart'):
            results = []
            def get(url, done):
                if '/mods?' in url:
                    query = parse_qs(urlsplit(url).query)['search'][0].casefold()
                    done(self.search_card('BDOR Dobart 3BA, BHUNP', 3422) if query == 'bdor dobart' else '', '')
                elif '/tab/files' in url:
                    done(self.file_card('DM BDOR Dobart by Team TAL 1.3.7z', '1.0'), '')
                else:
                    done(self.dwemer_detail('Tullius Channel, Team TAL'), '')
            lookup = ArchiveLookup(types.SimpleNamespace(get=get), plugin.DwemerPage)
            with patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()):
                lookup.lookup('dm-bdor-dobart-by-team-tal-1-3.7z', results.append, title=title)
            self.assertEqual(results[0]['author'], 'Tullius Channel, Team TAL')
            self.assertEqual(results[0]['version'], '1.0')

    def test_griffith_short_name_fallback_still_requires_the_downloaded_archive(self):
        from urllib.parse import parse_qs, urlsplit
        from nexus_author_support.download_metadata import ArchiveLookup
        for card_name, found in (('Griffith Armour SSE fixed and updated.7z', True),
                                 ('Griffith Armour SSE fixed and updated.zip', False)):
            results = []
            def get(url, done):
                if '/mods?' in url:
                    query = parse_qs(urlsplit(url).query)['search'][0].casefold()
                    done(self.search_card('DM BDOR Griffith Armor by Team Tal converted to SE', 4238) if query == 'griffith' else '', '')
                elif '/tab/files' in url:
                    done(self.file_card(card_name, '1'), '')
                else:
                    done(self.dwemer_detail('Team Tal'), '')
            lookup = ArchiveLookup(types.SimpleNamespace(get=get), plugin.DwemerPage)
            with patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()):
                lookup.lookup('griffith-armour-sse-fixed-and-updated.7z', results.append, title='BDOR - griffith')
            if found:
                self.assertEqual(results[0]['author'], 'Team Tal')
            else:
                self.assertIn('error', results[0])

    def test_dahlia_word_discovery_ignores_broad_words_but_verifies_exact_file(self):
        from urllib.parse import parse_qs, urlsplit
        from nexus_author_support.download_metadata import ArchiveLookup
        results = []
        def get(url, done):
            if '/mods?' in url:
                query = parse_qs(urlsplit(url).query)['search'][0].casefold()
                if query == 'dahlia':
                    done(self.search_card('DahliaOfTheNight', 99), '')
                elif query in ('night', 'sorceress'):
                    done(self.search_card('Unrelated Night Outfit', 2) + '<a href="/mods?page=2">2</a>', '')
                else:
                    done('', '')
            elif '/mods/99/tab/files' in url:
                done(self.file_card('BDO Sorceress DahliaOfTheNight SE.7z'), '')
            else:
                done(self.dwemer_detail('Verified Creator'), '')
        lookup = ArchiveLookup(types.SimpleNamespace(get=get), plugin.DwemerPage)
        with patch.object(plugin.QTimer, 'singleShot', side_effect=lambda delay, done: done()):
            lookup.lookup('bdo-sorceress-dahliaofthenight-se.7z', results.append, title='BDO Sorceress Dahlia of the Night')
        self.assertEqual(results[0]['author'], 'Verified Creator')

    def test_install_name_retries_failed_inflight_download_lookup(self):
        from nexus_author_support.download_metadata import AutomaticDwemerMetadata
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / 'dobart.7z'
            url = 'https://dwemermods.com/d/token/dobart.7z'
            Path(str(archive) + '.meta').write_text(f'[General]\nurl={url}\n', encoding='utf-8')
            organizer = types.SimpleNamespace(
                downloadManager=lambda: types.SimpleNamespace(onDownloadComplete=lambda callback: None),
                modList=lambda: types.SimpleNamespace(onModInstalled=lambda callback: None))
            client = types.SimpleNamespace(close=lambda: None, deleteLater=lambda: None)
            auto = AutomaticDwemerMetadata(types.SimpleNamespace(organizer=organizer), lambda: client, plugin.DwemerPage)
            auto.active, auto.active_filename, auto.active_urls = archive, archive.name, url
            auto.client = client
            auto.pending.add(str(archive))
            auto.waiting_mods[str(archive)] = {'BDOR Dobart'}
            with patch.object(plugin.QTimer, 'singleShot'):
                auto.finished({'error': 'Filename title search failed'})
            self.assertIn(str(archive), auto.pending)
            with patch('nexus_author_support.download_metadata.ArchiveLookup') as lookup:
                auto.next()
                self.assertEqual(lookup.return_value.lookup.call_args.kwargs['title'], 'BDOR Dobart')

    def test_completion_and_install_while_lookup_pending_share_result(self):
        from nexus_author_support.download_metadata import AutomaticDwemerMetadata
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'Example Armor.7z'
            meta = Path(str(archive) + '.meta')
            meta.write_text('[General]\nurl=https://cdn.dwemermods.com/d/token/example-armor.7z\nauthor=\nversion=\n', encoding='utf-8')
            mod_dir = Path(directory) / 'Renamed Mod'
            mod_dir.mkdir()
            (mod_dir / 'meta.ini').write_text('[General]\nauthor=\nversion=d2026.12.16\ncategory=42\n', encoding='utf-8')
            callbacks, installed, refreshed = [], [], []
            dm = types.SimpleNamespace(onDownloadComplete=callbacks.append, downloadPath=lambda _id: str(archive))
            mod = types.SimpleNamespace(name=lambda: 'Renamed Mod', installationFile=lambda: str(archive), absolutePath=lambda: str(mod_dir))
            mod_list = types.SimpleNamespace(onModInstalled=installed.append, getMod=lambda name: mod)
            organizer = types.SimpleNamespace(downloadManager=lambda: dm, modList=lambda: mod_list,
                downloadsPath=lambda: directory, refresh=lambda: refreshed.append(True),
                onNextRefresh=lambda done, immediate: done())
            client = types.SimpleNamespace(close=lambda: None, deleteLater=lambda: None)
            with patch('nexus_author_support.download_metadata.ArchiveLookup') as lookup_type:
                auto = AutomaticDwemerMetadata(types.SimpleNamespace(organizer=organizer), lambda: client, plugin.DwemerPage)
                callbacks[0](1)
                installed[0](mod)
                self.assertEqual(lookup_type.return_value.lookup.call_count, 1)
                auto.finished({'author': 'Creator', 'version': '1.2', 'modName': 'Example Armor', 'url': 'https://dwemermods.com/mods/12'})
            ini = QSettings(str(meta), QSettings.Format.IniFormat)
            self.assertEqual(ini.value('author'), 'Creator')
            self.assertEqual(ini.value('version'), '1.2')
            self.assertEqual(plugin.metadata(mod_dir / 'meta.ini')['author'], 'Creator')
            self.assertEqual(QSettings(str(mod_dir / 'meta.ini'), QSettings.Format.IniFormat).value('version'), '1.2')
            self.assertEqual(refreshed, [True])


if __name__ == '__main__':
    unittest.main()
