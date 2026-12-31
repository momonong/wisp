package me.momonong.wisp;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/** A view of the loaded catalogue. Never narrows the list used to move a conversation. */
final class ProjectDirectory {
    /** Main-thread state. Preserve the original base of each offline edit across refreshes. */
    static final class Folds {
        static final class Change {
            final long revision;
            final boolean initialize;
            final Map<String, Boolean> changes = new LinkedHashMap<>();

            Change(long base) {
                initialize = base == -1;
                revision = Math.max(0, base);
            }
        }

        long revision;
        final Set<String> collapsed;
        private final Map<String, Long> pending = new LinkedHashMap<>();

        Folds(long revision, Set<String> saved, Set<String> edits) {
            this.revision = revision;
            collapsed = new HashSet<>(saved);
            for (String edit : edits) {
                int split = edit.indexOf(':');
                if (split < 1) continue;
                try {
                    long base = Long.parseLong(edit.substring(0, split));
                    if (base >= -1 && base <= revision) pending.put(edit.substring(split + 1), base);
                } catch (NumberFormatException invalid) {
                    // A damaged local entry must not block the rest of the project list.
                }
            }
        }

        Set<String> edits() {
            Set<String> saved = new HashSet<>();
            pending.forEach((key, base) -> saved.add(base + ":" + key));
            return saved;
        }

        void update(ProjectDirectory view) {
            if (view.filtered) return;
            for (String key : view.sections.keySet()) {
                boolean closed = view.collapsed.contains(key);
                if (collapsed.contains(key) == closed) continue;
                if (closed) collapsed.add(key);
                else collapsed.remove(key);
                if (revision >= 0) pending.put(key, revision);
            }
        }

        boolean hasEdits() {
            return !pending.isEmpty();
        }

        Change next() {
            if (pending.isEmpty()) return null;
            long base = Collections.min(pending.values());
            Change batch = new Change(base);
            pending.forEach((key, version) -> {
                if (version == base && batch.changes.size() < 256)
                    batch.changes.put(key, collapsed.contains(key));
            });
            return batch;
        }

        void receive(long version, Set<String> remote, Change sent, Set<String> accepted) {
            if (version < revision) return;
            // -1 marks pre-sync preferences. Import only into a new profile.
            if (revision == -1 && version == 0) {
                for (String key : collapsed) pending.put(key, -1L);
            }
            revision = version;
            if (sent != null) {
                sent.changes.forEach((key, closed) -> {
                    // A successful response is final even if a newer edit won on the server.
                    if (collapsed.contains(key) == closed || !accepted.contains(key)) pending.remove(key);
                    else {
                        // We tapped again while the first write was in flight.
                        pending.put(key, version);
                    }
                });
            }
            if (version > 0) {
                // An earlier response may have been lost before lock or restart.
                pending.entrySet().removeIf(edit -> edit.getValue() == -1
                        || (edit.getValue() < version
                        && collapsed.contains(edit.getKey()) == remote.contains(edit.getKey())));
            }
            Set<String> merged = new HashSet<>(remote);
            for (String key : pending.keySet()) {
                if (collapsed.contains(key)) merged.add(key);
                else merged.remove(key);
            }
            collapsed.clear();
            collapsed.addAll(merged);
        }
    }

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
    final boolean filtered;
    final Set<String> collapsed;
    final Map<String, Integer> counts = new LinkedHashMap<>();
    final Map<String, ArrayList<Project>> sections = new LinkedHashMap<>();
    int total, shown;

    ProjectDirectory(Iterable<Project> projects, String filter, String query) {
        this(projects, filter, query, Collections.emptySet());
    }

    ProjectDirectory(Iterable<Project> projects, String filter, String query, Set<String> saved) {
        for (Project p : projects) {
            if (p.group == null) continue;
            counts.put(p.category, counts.getOrDefault(p.category, 0) + 1);
            total++;
        }
        selected = counts.containsKey(filter) ? filter : null;
        String term = query.trim().toLowerCase(Locale.ROOT);
        filtered = selected != null || !term.isEmpty();
        // Never mutate the set owned by SharedPreferences or hide matches behind saved folds.
        collapsed = filtered ? new HashSet<>() : new HashSet<>(saved);
        for (Project p : projects) {
            if (p.group == null || (selected != null && !selected.equals(p.category))) continue;
            if (!p.name.toLowerCase(Locale.ROOT).contains(term)) continue;
            sections.computeIfAbsent(p.category, ignored -> new ArrayList<>()).add(p);
            shown++;
        }
    }

    void toggle(String category) {
        if (!collapsed.add(category)) collapsed.remove(category);
    }

    boolean allCollapsed() {
        return !sections.isEmpty() && collapsed.containsAll(sections.keySet());
    }

    void toggleAll() {
        if (allCollapsed()) collapsed.removeAll(sections.keySet());
        else collapsed.addAll(sections.keySet());
    }

    static String title(String category) {
        if (category == null) return "全部類別";
        return category.isEmpty() ? "未設類別" : category;
    }
}
