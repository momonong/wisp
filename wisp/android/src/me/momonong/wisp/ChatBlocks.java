package me.momonong.wisp;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

final class ChatBlocks {
    private static final String TASK_PREFIX = "::wisp-task{id=\"";

    static final class Block {
        final String kind;
        final String text;

        Block(String kind, String text) {
            this.kind = kind;
            this.text = text;
        }
    }

    private ChatBlocks() {}

    static List<Block> parse(String input) {
        List<Block> blocks = new ArrayList<>();
        if (input == null || input.isEmpty()) return blocks;

        String normalized = input.replace("\r\n", "\n").replace('\r', '\n');
        List<String> lines = Arrays.asList(normalized.split("\n", -1));
        StringBuilder paragraph = new StringBuilder();
        for (int i = 0; i < lines.size(); i++) {
            String raw = lines.get(i);
            String line = stripIndent(raw);
            if (line.trim().isEmpty()) {
                flushText(blocks, paragraph);
                continue;
            }

            char marker = line.charAt(0);
            int width = (marker == '`' || marker == '~') ? runLength(line, marker) : 0;
            if (width >= 3 && (marker != '`' || line.indexOf('`', width) < 0)) {
                flushText(blocks, paragraph);
                int start = i + 1;
                while (++i < lines.size() && !closesFence(lines.get(i), marker, width)) {
                    // Only a matching fence has meaning inside code.
                }
                blocks.add(new Block("code", String.join("\n", lines.subList(start, i))));
                continue;
            }

            Block block = singleLine(line);
            if (block != null) {
                flushText(blocks, paragraph);
                blocks.add(block);
            } else {
                if (paragraph.length() > 0) paragraph.append('\n');
                paragraph.append(raw);
            }
        }
        flushText(blocks, paragraph);
        return blocks;
    }

    private static void flushText(List<Block> blocks, StringBuilder paragraph) {
        if (paragraph.length() == 0) return;
        blocks.add(new Block("text", paragraph.toString()));
        paragraph.setLength(0);
    }

    // Leave at least one leading space on lines indented four or more spaces.
    private static String stripIndent(String line) {
        int i = 0;
        while (i < 3 && i < line.length() && line.charAt(i) == ' ') i++;
        return line.substring(i);
    }

    private static int runLength(String line, char marker) {
        int i = 0;
        while (i < line.length() && line.charAt(i) == marker) i++;
        return i;
    }

    private static boolean closesFence(String raw, char marker, int width) {
        String line = stripIndent(raw);
        int count = runLength(line, marker);
        if (count < width) return false;
        for (int i = count; i < line.length(); i++) {
            if (!isSpace(line.charAt(i))) return false;
        }
        return true;
    }

    private static boolean isSpace(char c) {
        return c == ' ' || c == '\t';
    }

    private static Block singleLine(String line) {
        if (isTask(line)) return new Block("card", "查看任務卡");
        char first = line.charAt(0);
        if (first == '>') return new Block("quote", line.substring(1).trim());
        if (first == '#') {
            int n = runLength(line, '#');
            if (n <= 6 && n < line.length() && isSpace(line.charAt(n))) {
                return new Block("heading", line.substring(n).trim());
            }
        }
        if ((first == '-' || first == '*' || first == '+')
                && line.length() > 1 && isSpace(line.charAt(1))) {
            return new Block("bullet", line.substring(1).trim());
        }
        return null;
    }

    private static boolean isTask(String line) {
        int start = TASK_PREFIX.length();
        if (line.length() != start + 32 + 2 || !line.startsWith(TASK_PREFIX)
                || !line.endsWith("\"}")) return false;
        for (int i = start; i < start + 32; i++) {
            char c = line.charAt(i);
            if (!(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f')) return false;
        }
        return true;
    }
}
