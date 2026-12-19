package me.momonong.wisp;

import java.util.List;

/** Runs directly with javac/java. No device, credentials or network needed. */
public final class ChatBlocksTest {
    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    public static void main(String[] args) {
        String card = "::wisp-task{id=\"0123456789abcdef0123456789abcdef\"}";
        List<ChatBlocks.Block> rows = ChatBlocks.parse(
                "## 可用範圍\r\n\r\n已儲存。\n- 再檢查\n\n" + card + "\n"
                        + "```text\n" + card + "\n    - 原樣保留\n```\n結束");
        check(rows.size() == 6);
        check(rows.get(0).kind.equals("heading") && rows.get(0).text.equals("可用範圍"));
        check(rows.get(1).text.equals("已儲存。"));
        check(rows.get(2).kind.equals("bullet") && rows.get(2).text.equals("再檢查"));
        check(rows.get(3).kind.equals("card") && !rows.get(3).text.contains("012345"));
        check(rows.get(4).kind.equals("code") && rows.get(4).text.equals(card + "\n    - 原樣保留"));
        check(rows.get(5).text.equals("結束"));
        check(ChatBlocks.parse("一般文字 " + card).get(0).text.endsWith(card));
        check(ChatBlocks.parse("::wisp-task{id=\"fake\"}").get(0).kind.equals("text"));
        check(ChatBlocks.parse("    " + card).get(0).text.contains(card));
        check(ChatBlocks.parse("~~~\n" + card).get(0).text.equals(card));
        check(ChatBlocks.parse("   \n  \n").isEmpty());
        check(ChatBlocks.parse("測試\n第二行").get(0).text.equals("測試\n第二行"));
        check(ChatBlocks.parse("### 標題\n> 注意").get(1).kind.equals("quote"));
        check(ChatBlocks.parse(new String(new char[80000]).replace('\0', 'x')).get(0).text.length() == 80000);
        System.out.println("ChatBlocks OK");
    }
}
