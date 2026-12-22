"""Check the native renderer's platform boundary. Behaviour is in ChatBlocksTest.java."""
from pathlib import Path
import re
import unittest


class ReaderBoundaryTests(unittest.TestCase):
    def test_assistant_content_is_display_only(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / 'android/src/me/momonong/wisp/ChatBlocks.java').read_text(encoding='utf-8')
        self.assertIn('class ChatBlocks', source)
        self.assertIn('List<Block> parse(', source)
        self.assertTrue(set(re.findall(r'^import (.*);', source, re.M)).issubset({
            'java.util.ArrayList', 'java.util.Arrays', 'java.util.List', 'java.util.Collections',
        }))
        self.assertNotRegex(source, r'android\.|java\.(?:net|io|nio|lang\.reflect)|Runtime\.|ProcessBuilder|WebView')
        self.assertNotIn('getRuntime(', source)


class ConversationCardBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        cls.source = (root / 'android/src/me/momonong/wisp/NativeWorkspace.java').read_text(encoding='utf-8')

    def method(self, name):
        match = re.search(r'^    private [^(\n]+ ' + name + r'\(.*?^    \}', self.source, re.M | re.S)
        self.assertIsNotNone(match, name)
        return ' '.join(match.group().split())

    def test_conversation_scope_checked_before_empty_or_rows(self):
        cards = self.method('cards')
        self.assertNotIn('tasks?session_id=', self.source)
        self.assertIn('WorkspaceApi.PLUGIN + "conversation-cards?session_id=" + Uri.encode(', cards)
        self.assertIn('"&offset="', cards)
        self.assertIn('"&limit=', cards)
        before_rows = cards[:cards.index('getJSONArray("items")')]
        self.assertRegex(before_rows, r'String (\w+) = sid; .*?!\1\.equals\(result\.opt\("session_id"\)\)\) throw ')
        self.assertIn('fetch(', cards)
        self.assertIn('this::draw', cards)

    def test_paging_rejects_coercion_and_nonadvancing_offsets(self):
        cursor = self.method('nextCardOffset')
        self.assertIn('opt("next_offset")', cursor)
        self.assertNotRegex(cursor, r'(?:opt|get)(?:Int|Long)\(')
        self.assertIn('JSONObject.NULL', cursor)
        self.assertRegex(cursor, r'instanceof (?:Integer|Long)')
        self.assertRegex(cursor, r'<= offset .*?Integer.MAX_VALUE\) throw ')
        cards = self.method('cards')
        self.assertIn('nextCardOffset(', cards)
        self.assertIn('較早的任務卡', cards)
        self.assertIn('較新的任務卡', cards)

    def test_original_identity_required_before_open_and_before_trusting_detail(self):
        selection = self.method('cardItem')
        details = self.method('details')
        document = self.method('loadDocument')
        self.assertNotRegex(selection + details + document, r'\bsid\b')
        guard = selection[:selection.index('item(')]
        before_use = details[:details.index('card = task;')]
        for key, parameter in [('session_id', 'session_id'), ('objective_id', 'task_id')]:
            with self.subTest(key=key):
                self.assertIn(f'!validCardId(task.opt("{key}"))', guard)
                self.assertIn('return;', guard)
                origin = re.search(r'String (\w+) = card\.optString\("' + key + r'"\);', before_use)
                self.assertIsNotNone(origin)
                self.assertIn(f'Uri.encode({origin[1]})', before_use)
                self.assertIn(f'!{origin[1]}.equals(task.opt("{key}"))', before_use)
                self.assertIn(f'appendQueryParameter("{parameter}", card.optString("{key}"))', document)
        self.assertIn('throw ', before_use.split('task ->', 1)[1])

    def test_goal_expansion_keeps_full_text_local_to_details(self):
        details = self.method('details')
        goal = self.method('originalGoal')
        self.assertIn('str(task, "objective",', details)
        self.assertIn('str(spec, "objective",', details)
        self.assertIn('originalGoal(', details)
        self.assertIn('查看原始目標', goal)
        self.assertIn('收合原始目標', goal)
        self.assertIn('View.VISIBLE', goal)
        self.assertIn('View.GONE', goal)
        self.assertNotRegex(goal, r'brief\(|substring\(|replaceAll\(|fromHtml\(|fetch\(|draw\(')
        self.assertNotIn('brief(', details)

    def test_long_instructions_are_detail_only(self):
        summary = self.method('cardSummary') + self.method('cardStatus') + self.method('progress')
        self.assertNotRegex(summary, r'next_step|下一步|objective|\\n|無必驗項目')
        self.assertIn('"tests"', summary)
        self.assertIn('"manual_acceptance"', summary)
        self.assertIn('"WAITING_APPROVAL"', summary)
        details = self.method('details')
        self.assertIn('cardHint(task, "next_step")', details)
        self.assertIn('cardHint(delivery, "next_step")', details)
        self.assertNotIn('brief(', self.method('cardHint'))

    def test_card_navigation_is_read_only(self):
        for name in ('openConversationCards', 'cards', 'cardItem', 'details', 'originalGoal', 'loadDocument'):
            with self.subTest(name=name):
                self.assertNotRegex(self.method(name), r'\bsid\s*=(?!=)|\b(?:action|assign|sendMessage)\(')
        document = self.method('loadDocument')
        for key in ('path', 'sha256', 'version'):
            self.assertRegex(document, r'v\.get(?:String|Int)\("' + key + r'"\)')


if __name__ == '__main__':
    unittest.main()
