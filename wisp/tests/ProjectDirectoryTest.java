package me.momonong.wisp;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import me.momonong.wisp.ProjectDirectory.Folds;
import me.momonong.wisp.ProjectDirectory.Project;

/** Run with javac/java alongside ChatBlocksTest. */
public final class ProjectDirectoryTest {
    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    public static void main(String[] args) {
        String[] names = {"AI 與開發", "研究與寫作", "創作與興趣", "生活與財務", "系統與服務"};
        int[] counts = {4, 4, 9, 4, 4};
        List<Project> rows = new ArrayList<>();
        for (int n = 0; n < 9; n++) {
            for (int i = 0; i < names.length; i++) {
                if (n < counts[i]) rows.add(new Project("g" + i + "-" + n,
                        n == 0 ? "同名專案" : "Project " + i + "-" + n, names[i]));
            }
        }
        ProjectDirectory all = new ProjectDirectory(rows, null, "");
        check(all.total == 25 && all.shown == 25 && all.selected == null);
        check(new ArrayList<>(all.sections.keySet()).equals(Arrays.asList(names)));
        for (int i = 0; i < names.length; i++) {
            ProjectDirectory dir = new ProjectDirectory(rows, names[i], "");
            check(dir.counts.equals(all.counts) && dir.total == 25 && dir.shown == counts[i]);
            check(dir.sections.size() == 1 && dir.sections.get(names[i]).get(0).group.equals("g" + i + "-0"));
        }
        ProjectDirectory matches = new ProjectDirectory(rows, names[2], " PROJECT 2-8 ");
        check(matches.shown == 1 && matches.sections.get(names[2]).get(0).group.equals("g2-8"));
        check(new ProjectDirectory(rows, names[0], "Project 2-8").shown == 0);
        check(new ProjectDirectory(rows, null, "同名").shown == 5);
        check(new ProjectDirectory(rows, "已消失", "").selected == null);
        check(new ProjectDirectory(rows, "已消失", "").shown == 25);
        all.toggle(names[1]);
        ProjectDirectory restored = new ProjectDirectory(rows, null, " ", all.collapsed);
        check(!restored.filtered && restored.collapsed.contains(names[1]) && !restored.allCollapsed());
        check(restored.shown == 25 && restored.sections.get(names[1]).size() == 4);
        restored.toggleAll();
        check(restored.allCollapsed() && all.collapsed.size() == 1);
        ProjectDirectory found = new ProjectDirectory(rows, null, "同名", restored.collapsed);
        check(found.filtered && found.collapsed.isEmpty() && found.shown == 5);
        found.toggle(names[1]);
        check(restored.allCollapsed());
        ProjectDirectory selected = new ProjectDirectory(rows, names[1], "", restored.collapsed);
        check(selected.filtered && selected.collapsed.isEmpty() && selected.shown == 4);
        rows.add(new Project(null, "未分類"));
        rows.add(new Project("empty", "新專案"));
        rows.add(new Project("custom", "Custom", " 自訂類別 "));
        ProjectDirectory unassigned = new ProjectDirectory(rows, "", "");
        check(unassigned.shown == 1 && unassigned.total == 27 && unassigned.selected.equals(""));
        check(ProjectDirectory.title(null).equals("全部類別") && ProjectDirectory.title("").equals("未設類別"));
        check(new ProjectDirectory(rows, "自訂類別", "Custom").shown == 1);
        check(new ProjectDirectory(new ArrayList<>(), "自訂類別", "").shown == 0);
        ProjectDirectory added = new ProjectDirectory(rows, null, "", restored.collapsed);
        check(!added.allCollapsed() && !added.collapsed.contains("自訂類別"));
        added.toggle("");
        check(new ProjectDirectory(rows, null, "", added.collapsed).collapsed.contains(""));
        added.toggleAll();
        check(added.allCollapsed() && added.collapsed.size() == 7);
        added.toggleAll();
        check(added.collapsed.isEmpty() && !added.allCollapsed());
        check(!new ProjectDirectory(rows, "已消失", "", restored.collapsed).filtered);
        check(rows.size() == 28);

        Folds local = new Folds(-1, restored.collapsed, Collections.emptySet());
        local.receive(0, Collections.emptySet(), null, Collections.emptySet());
        Folds.Change seed = local.next();
        check(seed.initialize && seed.revision == 0 && seed.changes.size() == 5);
        // Another device initialized first. Its nonempty revision wins even when all are open.
        local.receive(1, Collections.emptySet(), seed, Collections.emptySet());
        check(local.collapsed.isEmpty() && local.next() == null);
        Folds empty = new Folds(-1, Collections.emptySet(), Collections.emptySet());
        empty.receive(0, Collections.emptySet(), null, Collections.emptySet());
        check(empty.next() == null);
        Folds existing = new Folds(-1, restored.collapsed, Collections.emptySet());
        existing.receive(2, Collections.singleton(""), null, Collections.emptySet());
        check(existing.collapsed.equals(Collections.singleton("")) && existing.next() == null);

        ProjectDirectory view = new ProjectDirectory(rows, null, "", local.collapsed);
        view.toggle("");
        local.update(view);
        Folds.Change first = local.next();
        check(!first.initialize && first.changes.equals(Collections.singletonMap("", true)));
        view.toggle("");
        view.toggle(names[0]);
        local.update(view);
        local.receive(2, Collections.singleton(""), first, Collections.singleton(""));
        check(!local.collapsed.contains("") && local.collapsed.contains(names[0]));
        // A second edit on a different key keeps its original revision, even after restart.
        Folds reopened = new Folds(local.revision, local.collapsed, local.edits());
        reopened.receive(3, new HashSet<>(Arrays.asList("", names[1])), null, Collections.emptySet());
        Folds.Change other = reopened.next();
        check(other.revision == 1 && other.changes.equals(Collections.singletonMap(names[0], true)));
        check(reopened.collapsed.contains(names[1]));
        // Server retained a concurrent expansion. Do not retry on top of it.
        reopened.receive(3, new HashSet<>(Arrays.asList("", names[1])), other, Collections.emptySet());
        check(!reopened.collapsed.contains(names[0]));
        Folds.Change second = reopened.next();
        check(second.revision == 2 && second.changes.equals(Collections.singletonMap("", false)));
        reopened.receive(4, Collections.singleton(names[1]), second, Collections.emptySet());
        reopened.receive(3, Collections.emptySet(), null, Collections.emptySet());
        reopened.update(found);
        check(reopened.next() == null && reopened.collapsed.equals(Collections.singleton(names[1])));
        view = new ProjectDirectory(rows, null, "", reopened.collapsed);
        view.toggleAll();
        reopened.update(view);
        check(reopened.next().changes.size() == 6);
        reopened.receive(5, view.collapsed, null, Collections.emptySet());
        check(reopened.next() == null); // Lost reply, already applied.
        Folds conflict = new Folds(0, Collections.emptySet(), Collections.emptySet());
        view = new ProjectDirectory(rows, null, "", conflict.collapsed);
        view.toggle("");
        conflict.update(view);
        Folds.Change stale = conflict.next();
        view.toggle("");
        conflict.update(view);
        conflict.receive(1, Collections.singleton(""), stale, Collections.emptySet());
        check(conflict.next() == null && conflict.collapsed.contains(""));
        System.out.println("ProjectDirectory OK");
    }
}
