package me.momonong.wisp;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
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
        System.out.println("ProjectDirectory OK");
    }
}
