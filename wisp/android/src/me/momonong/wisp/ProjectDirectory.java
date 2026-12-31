package me.momonong.wisp;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/** A view of the loaded catalogue. Never narrows the list used to move a conversation. */
final class ProjectDirectory {
    static final class Project {
        final String group, name, category;

        Project(String group, String name) {
            this(group, name, "");
        }

        Project(String group, String name, String category) {
            this.group = group;
            this.name = name;
            this.category = category == null ? "" : category.trim();
        }
    }

    // null selects every category. The empty string selects named projects without a category.
    final String selected;
    final Map<String, Integer> counts = new LinkedHashMap<>();
    final Map<String, ArrayList<Project>> sections = new LinkedHashMap<>();
    int total, shown;

    ProjectDirectory(Iterable<Project> projects, String filter, String query) {
        for (Project p : projects) {
            if (p.group == null) continue;
            counts.put(p.category, counts.getOrDefault(p.category, 0) + 1);
            total++;
        }
        selected = counts.containsKey(filter) ? filter : null;
        String term = query.trim().toLowerCase(Locale.ROOT);
        for (Project p : projects) {
            if (p.group == null || (selected != null && !selected.equals(p.category))) continue;
            if (!p.name.toLowerCase(Locale.ROOT).contains(term)) continue;
            sections.computeIfAbsent(p.category, ignored -> new ArrayList<>()).add(p);
            shown++;
        }
    }

    static String title(String category) {
        if (category == null) return "全部類別";
        return category.isEmpty() ? "未設類別" : category;
    }
}
