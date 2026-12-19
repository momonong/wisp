from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_core import load_core


@unittest.skipUnless(importlib.util.find_spec('hermes_state'), 'Hermes SessionDB is required')
class ConversationBriefTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / 'profile'
        load_core()
        import wisp_test_core as core
        from wisp_test_core import conversation_briefs
        from wisp_test_core.store import Store

        self.core = core
        self.briefs = conversation_briefs
        self.store = Store(self.home / 'plugin-data/wisp-core')
        service = patch.object(core, 'get_service', return_value=SimpleNamespace(store=self.store))
        service.start()
        self.addCleanup(service.stop)
        ctx = SimpleNamespace(register_tool=lambda **tool: self.tools.update({tool['name']: tool}),
                              register_hook=lambda *args: None, register_middleware=lambda *args: None,
                              register_system_prompt_section=lambda *args: None)
        self.tools = {}
        core.register(ctx)
        self.tool = self.tools[self.briefs.TOOL_NAME]['handler']

    def make_chats(self, *sessions, messages=None, titles=None, rotated=()):
        from hermes_state import SessionDB

        db = SessionDB(self.home / 'state.db')
        try:
            for session in sessions:
                db.create_session(session, 'desktop')
            for session, title in (titles or {}).items():
                db.set_session_title(session, title)
            for session, values in (messages or {}).items():
                for role, text in values:
                    db.append_message(session, role=role, content=text)
            for root, tip in rotated:
                db.end_session(root, 'compression')
                db.create_session(tip, 'desktop', parent_session_id=root)
        finally:
            db.close()

    def entries(self):
        from wisp_test_core.conversation_projects import lineage, session_db
        with session_db(self.store) as db:
            rows = db.list_sessions_rich(compact_rows=True)
        entries = [dict(id=row['id'], key=lineage(row)[0], title=row.get('title'), project=None) for row in rows]
        self.briefs.enrich(self.store, rows, entries)
        return {entry['key']: entry for entry in entries}

    def prepare(self, session, task, user, earlier=()):
        return self.core.prepare_conversation_brief(session_id=session, task_id=task, platform='desktop',
            user_message=user, conversation_history=[
                *({'role': role, 'content': content} for role, content in earlier),
                {'role': 'user', 'content': user}])

    def save(self, session, task, title, summary, turn=1):
        return json.loads(self.tool({'title': title, 'summary': summary, 'human_turn': turn},
                                    session_id=session, task_id=task))

    def test_later_clear_choice_writes_one_brief_on_untasked_lineage(self):
        greeting = '你好！' + '這是無關的開場背景。' * 150
        opening = [('user', greeting), ('assistant', '我們先聊需求。')]
        options = ('assistant', 'A. 新增獨立畫面；B. 在設定頁顯示版本。')
        self.make_chats('goal-root', 'other-chat', messages={'goal-root': opening},
                        rotated=[('goal-root', 'goal-tip')])
        self.assertIsNone(self.prepare('goal-tip', 'discussion', '我想討論怎麼做比較好。', opening))
        self.assertIsNone(self.prepare('goal-tip', 'polite-ack', '好，謝謝。', [*opening, options]))
        self.assertIsNotNone(self.prepare('goal-tip', 'decision', '我選 B。', [*opening, options]))
        self.assertEqual(self.save('other-chat', 'decision', '測試跨對話寫入', '這個結果不應該保存。'),
                         {'error': 'CONVERSATION_DIRECTION_UNCONFIRMED'})
        self.assertEqual(self.save('goal-tip', 'decision', '在設定頁顯示版本', '從設定頁查看目前安裝的應用程式版本。'),
                         {'status': 'saved'})
        self.assertEqual(self.save('goal-tip', 'decision', '不應覆寫舊標題', '請保留第一個已保存的概要。'),
                         {'status': 'already_saved'})
        rows = self.entries()
        self.assertEqual(rows['goal-root']['id'], 'goal-tip')
        self.assertEqual(rows['goal-root']['title'], '在設定頁顯示版本')
        self.assertEqual(rows['goal-root']['summary'], '從設定頁查看目前安裝的應用程式版本。')
        self.assertEqual(rows['goal-root']['brief_source'], 'confirmed')
        self.assertIsNone(self.prepare('goal-tip', 'following', '請整理另一個頁面。'))
        with self.store.connection(immediate=False) as conn:
            self.assertEqual(conn.execute('SELECT session,title,summary FROM conversation_briefs').fetchall(),
                             [('goal-root', '在設定頁顯示版本', '從設定頁查看目前安裝的應用程式版本。')])
            self.assertEqual(conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 0)
        self.assertNotIn(greeting, json.dumps(rows, ensure_ascii=False))

    def test_manual_title_remains_even_after_a_brief_or_conversation_rotation(self):
        manual_name = '手動命名的對話' + '另有名稱補充' * 8
        self.make_chats('named-chat', 'started-chat', titles={'named-chat': manual_name},
                        rotated=[('named-chat', 'named-tip')])
        options = [('assistant', 'A. 卡片；B. 清單；C. 設定。')]
        self.assertIsNone(self.prepare('named-tip', 'choice-no-context', '對啊，就是 C。那接下來呢？'))
        self.assertIsNone(self.prepare('named-tip', 'unsure', '對，我還在想 C。', options))
        self.assertIsNotNone(self.prepare('named-tip', 'manual', '對啊，就是 C。那接下來呢？', options))
        self.assertEqual(self.save('named-tip', 'manual', '在設定頁顯示版本', '從設定頁確認目前版本。')['status'],
                         'saved')
        self.assertIsNotNone(self.prepare('started-chat', 'start', '請加入版本資訊。'))
        self.assertEqual(self.save('started-chat', 'start', '顯示版本號', '在工作頁顯示應用程式版本。')['status'], 'saved')
        from hermes_state import SessionDB
        db = SessionDB(self.home / 'state.db')
        try:
            db.set_session_title('started-chat', '我的工作紀錄')
            self.assertEqual(db.get_session('named-chat')['title'], manual_name)
        finally:
            db.close()
        rows = self.entries()
        self.assertEqual(rows['named-chat']['title'], manual_name[:self.briefs.MAX_TITLE - 1] + '…')
        self.assertEqual(rows['named-chat']['summary'], '從設定頁確認目前版本。')
        self.assertEqual(rows['named-chat']['brief_source'], 'manual')
        self.assertEqual(rows['started-chat']['title'], '我的工作紀錄')
        self.assertEqual(rows['started-chat']['summary'], '在工作頁顯示應用程式版本。')
        self.assertEqual(rows['started-chat']['brief_source'], 'manual')

    def test_natural_confirmations_and_unsettled_discussion_use_the_same_evidence(self):
        self.make_chats('natural-chat')
        options = [('assistant', 'A. 依日期排列；B. 依狀態排列；C. 按專案分類。')]
        for index, (message, direction) in enumerate([
                ('好啊，那就用專案分類對話。', '專案分類對話'),
                ('我希望手機和桌面都按專案分類。', '手機和桌面都按專案分類')]):
            with self.subTest(message=message):
                self.assertIsNotNone(self.prepare('natural-chat', f'confirmed-{index}', message))
                self.assertEqual(self.briefs._direction(message), direction)
        for index, message in enumerate([
                '我希望先討論怎樣分類比較好。',
                '好啊，那你覺得呢？',
                '好啊。',
                '對，就是 C 嗎？']):
            with self.subTest(message=message):
                self.assertIsNone(self.prepare('natural-chat', f'unsettled-{index}', message, options))
                self.assertEqual(self.briefs._direction(message), '')
        choice = '對啊，就是 C。那接下來呢？'
        self.assertEqual(self.briefs._direction(choice), '')
        self.assertIsNone(self.prepare('natural-chat', 'unbound-choice', choice))
        self.assertIsNotNone(self.prepare('natural-chat', 'bound-choice', choice, options))

    def test_delivery_replaces_only_unsettled_caption_and_preserves_human_title(self):
        self.make_chats('work-chat', titles={'work-chat':'手機對話排版'},
                        messages={'work-chat':[('user','可以在手機上看了嗎？')]})
        with self.store.connection() as conn:
            body = json.dumps({'integration':{'status':'APPLIED'},'updated_at':12})
            conn.execute('INSERT INTO tasks VALUES (?,?,?)', ('a', 'work-chat', body))
        def current():
            from wisp_test_core.conversation_projects import describe, session_db
            with session_db(self.store) as db:
                rows = db.list_sessions_rich(compact_rows=True)
            return describe(self.store, rows)[0]
        item = current()
        self.assertEqual(item['title'], '手機對話排版')
        self.assertEqual(item['summary'], '修改已套回本機專案。')
        with self.store.connection() as conn:
            conn.execute('INSERT INTO tasks VALUES (?,?,?)', ('b', 'work-chat',
                         json.dumps({'status':'RUNNING','updated_at':19})))
        self.assertNotIn('已套回', current()['summary'])

    def test_offline_legacy_backfill_uses_direction_lock_semantic_title_and_provisional(self):
        self.make_chats('decided-chat', 'locked-chat', 'semantic-chat', 'provisional-chat', 'casual-chat',
            titles={'semantic-chat': 'Improve offline exports'}, messages={
                'decided-chat': [('user', '你好！' + '開場描述和後續目標無關。' * 150),
                                 ('assistant', '也許能加上一份報告。'),
                                 ('user', '我決定新增可離線讀取的報表。')],
                'semantic-chat': [('user', 'Hello, I have a question about an old account.')],
                'provisional-chat': [('user', '嗨！\n我想討論手機通知，' + '尚未確認細節' * 100),
                                      ('assistant', '我建議開始發布並擴大使用範圍。')],
                'casual-chat': [('user', '你好！')],
            })
        with closing(sqlite3.connect(self.home / 'state.db')) as conn, conn:
            conn.execute("UPDATE sessions SET title_source='llm' WHERE id='semantic-chat'")
        with self.store.connection() as conn:
            body = json.dumps({'objective': '修復離線資料匯出', 'locked_spec': {}, 'locked_at': 10,
                               'approval_actor': 'human'})
            conn.execute('INSERT INTO tasks VALUES (?,?,?)', ('goal-task', 'locked-chat', body))
            conn.execute('INSERT INTO tasks VALUES (?,?,?)', ('other-task', 'locked-chat',
                json.dumps({'objective': '舊的未定稿方向', 'status': 'DRAFT'})))
        rows = self.entries()
        self.assertEqual(rows['decided-chat']['title'], '新增可離線讀取的報表')
        self.assertEqual(rows['decided-chat']['brief_source'], 'historical_direction')
        self.assertEqual(rows['locked-chat']['title'], '修復離線資料匯出')
        self.assertEqual(rows['locked-chat']['brief_source'], 'locked_goal')
        self.assertEqual(rows['semantic-chat']['title'], 'Improve offline exports')
        self.assertEqual(rows['semantic-chat']['brief_source'], 'hermes_title')
        self.assertIn('手機通知', rows['provisional-chat']['title'])
        self.assertLessEqual(len(rows['provisional-chat']['title']), self.briefs.MAX_TITLE)
        self.assertEqual(rows['provisional-chat']['brief_source'], 'provisional')
        self.assertNotEqual(rows['provisional-chat']['title'], rows['casual-chat']['title'])
        self.assertTrue(all(row['summary'] for row in rows.values()))
        with self.store.connection(immediate=False) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM conversation_briefs').fetchone()[0], 0)

    def test_concurrent_retry_leaves_exactly_one_first_brief(self):
        self.make_chats('concurrent-chat')
        self.assertIsNotNone(self.prepare('concurrent-chat', 'active', '請建立可搜尋的資料清單。'))
        summaries = [('建立可搜尋的資料清單', '可以從清單快速搜尋本機資料。'),
                     ('搜尋本機資料', '從一份清單搜尋和開啟本機資料。')]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda pair: self.save('concurrent-chat', 'active', *pair)['status'], summaries))
        self.assertCountEqual(outcomes, ['saved', 'already_saved'])
        root = self.entries()['concurrent-chat']
        self.assertEqual((root['title'], root['summary']), summaries[outcomes.index('saved')])

    def test_missing_provenance_does_not_rename_the_conversation(self):
        # SQLite from older Hermes versions may have no title_source column.
        with closing(sqlite3.connect(self.home / 'state.db')) as conn, conn:
            conn.execute('CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT)')
            conn.execute('INSERT INTO sessions VALUES (?,?)', ('legacy', '使用者原來的名稱'))
        rows = [{'id': 'legacy'}]
        entries = [{'id':'legacy', 'key':'legacy', 'title':'使用者原來的名稱', 'project': None}]
        self.briefs.enrich(self.store, rows, entries)
        self.assertEqual(entries[0]['title'], '使用者原來的名稱')
        self.assertEqual(entries[0]['brief_source'], 'manual')
