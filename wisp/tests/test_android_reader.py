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


if __name__ == '__main__':
    unittest.main()
